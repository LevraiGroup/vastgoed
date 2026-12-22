"""
VA-113: de top 20 (VA-112, GET /api/top) als eigen blok bovenaan de werklijst. Bewaar of Verberg haalt een lead er
meteen uit; na het opslaan vraagt het blok de top opnieuw en staat de volgende erin. Zijn de leads van vandaag op,
dan zegt het blok dat, zonder de grootte van de werklijst (VA-102). Een lead met verrijkt === false (VA-114) zegt
"Nog niet verrijkt". In de top tellen de cijfers van de server, ook de regel 'Eigendomsduur' (VA-111).

Wat het blok toont (topStand) en de score-opbouw met een item van de server (opbouwHTML) worden hier echt
gedraaid, in Node. Zonder Node slaan alleen die tests over; de bronpinnen blijven. Het gedrag in een browser
(klikken, herladen, telefoon en donker thema) staat in de close-out.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
sys.path.insert(0, str(HIER))

import build_dashboard as bd  # noqa: E402
import eigendom  # noqa: E402
from selectie import load_config  # noqa: E402
from test_dashboard_bewaren import blok, payload_uit, werklijst  # noqa: E402
from test_dashboard_nederland import TOTALEN, cfg, pand  # noqa: E402

NODE = shutil.which("node")
T = bd.TEMPLATE


def top_js():
    i = T.index("/* ============================ TOP 20 (VA-113)")
    return T[i:T.index("/* ============================ einde TOP 20", i)]


def draai(js: str, uitdrukking: str, ctx: dict):
    """Draai `js` in Node met `ctx` als globale waarden en geef de JSON van `uitdrukking` terug."""
    prog = """
const vm = require("vm"), fs = require("fs");
const inv = JSON.parse(fs.readFileSync(0, "utf8"));
const ctx = Object.assign({JSON, Number, String, Array, Set, Map}, inv.ctx);
vm.createContext(ctx);
vm.runInContext(inv.js + "\\n;globalThis.__uit = (" + inv.uit + ");", ctx);
process.stdout.write(JSON.stringify(ctx.__uit));
"""
    r = subprocess.run([NODE, "-e", prog], input=json.dumps({"js": js, "uit": uitdrukking, "ctx": ctx}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class Kopij(unittest.TestCase):
    def test_teksten_uit_python_in_de_payload(self):
        html = bd.render({"gebied": "Delft", "peildatum": "Peildatum onbekend", "peildatum_tip": "",
                          "kpi": [], "cats": [], "facts": [], "leads": [], "bron": None})
        self.assertEqual(payload_uit(html)["top"], {"tekst": bd.TOP_TEKST})
        # Een oude payload met eigen teksten krijgt toch die van deze code (zoals de leadadministratie).
        html = bd.render({"gebied": "Delft", "peildatum": "Peildatum onbekend", "peildatum_tip": "", "kpi": [],
                          "cats": [], "facts": [], "leads": [], "bron": None, "top": {"tekst": {"titel": "oud"}}})
        self.assertEqual(payload_uit(html)["top"]["tekst"], bd.TOP_TEKST)

    def test_geen_grootte_van_de_werklijst(self):
        # VA-102: geen cijfer voor de werklijst. Het enige getal is {n}, uit het antwoord van de server.
        for k, t in bd.TOP_TEKST.items():
            self.assertNotRegex(t, r"\d", k)
            self.assertNotIn("{totaal}", t, k)
        self.assertIn("{n}", bd.TOP_TEKST["titel"])
        self.assertIn("{n}", bd.TOP_TEKST["op"])
        self.assertIn("Morgen", bd.TOP_TEKST["op"])   # crit. 3: wanneer er nieuwe komen
        self.assertIn("Morgen", bd.TOP_TEKST["op.leeg"])

    def test_nederlands_en_verrijkt(self):
        self.assertEqual(bd.TOP_TEKST["verrijkt.niet"].lower(), "nog niet verrijkt")   # crit. 4, de woorden van de story
        for t in bd.TOP_TEKST.values():
            self.assertNotRegex(t.lower(), r"\b(the|today|tomorrow|saved|hidden|enriched)\b")

    def test_script_schrijft_geen_tekst_zelf(self):
        js = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", top_js(), flags=re.S))
        for t in bd.TOP_TEKST.values():
            self.assertNotIn(t, js)
        for k in ("titel", "zin", "verrijkt.niet", "verrijkt.niet.tip", "buiten"):
            self.assertIn(f'T.{k}' if "." not in k else f'T["{k}"]', js)


class Html(unittest.TestCase):
    """Crit. 1: het blok staat bovenaan de werklijst, vóór de filters; alleen op de landelijke werklijst."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.map = Path(self._tmp.name)
        for p in (mock.patch.object(bd, "DATA", self.map), mock.patch.object(bd, "load_config", cfg)):
            p.start()
            self.addCleanup(p.stop)

    def test_landelijk_bovenaan(self):
        lijst = [pand(1, "Amsterdam"), pand(2, "Amsterdam")]
        (self.map / "panden_nederland.json").write_text(json.dumps(
            {"gebied": "Nederland", "totalen": TOTALEN, "werklijst": lijst, "proef": lijst}), encoding="utf-8")
        (self.map / "panden_nederland.bron.json").write_text(json.dumps(
            [{"woonplaats": "Nederland", "bestand": "bag_nl_2026-11-01.sqlite", "ophaaldatum": "2026-11-01"}]),
            encoding="utf-8")
        html = bd.render(bd.bouw_payload())
        wl = html[html.index('<div class="wl">'):]
        self.assertEqual(html.count('id="top20"'), 1)
        self.assertLess(wl.index('id="top20"'), wl.index('class="wl-knop"'))   # vóór het filterpaneel
        self.assertLess(wl.index('id="top20"'), wl.index('id="bwBalk"'))
        self.assertLess(wl.index('id="top20"'), wl.index('id="leads"'))
        self.assertIn('<section class="top-blok" id="top20" aria-labelledby="t-top20" hidden>', html)   # weg tot de server antwoordt
        self.assertIn('<div class="bw-status top-status" id="topStatus" role="status"></div>', html)

    def test_stad_zonder_blok(self):
        html = bd.render({"gebied": "Delft", "peildatum": "Peildatum onbekend", "peildatum_tip": "",
                          "kpi": [], "cats": [], "facts": [], "leads": [], "bron": None})
        self.assertNotIn('id="top20"', html)
        self.assertNotIn("__TOP__", html)

    def test_gebouwde_pagina_heeft_het_blok(self):
        html = (HIER.parent / "design" / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html.count('id="top20"'), 1)
        self.assertEqual(payload_uit(html)["top"], {"tekst": bd.TOP_TEKST})


class Bron(unittest.TestCase):
    """Crit. 1 en 2 in de bron: één kaart per pand, de werklijst laat de top weg, opnieuw vragen na het opslaan."""

    def test_een_kaart_per_pand(self):
        self.assertIn("const KAARTEN = new Map();", top_js())
        self.assertIn('gebouwd = KAARTEN;', werklijst())
        self.assertIn("lijst = lijst.filter(d => !TOP.heeft(d.id));", werklijst())
        self.assertIn("TOP.op(() => werk(false, true));", werklijst())
        self.assertIn("TOP.op(() => alles(true));", werklijst())

    def test_meteen_eruit_en_daarna_de_volgende(self):
        js = top_js()
        self.assertIn("BW.opAlles(teken);", js)   # de stand in deze pagina: meteen
        self.assertIn("BW.opOpgeslagen(haal);", js)   # de server heeft het: opnieuw vragen
        self.assertIn('fetch("/api/top", {credentials: "same-origin", cache: "no-store"})', js)
        self.assertIn("if (n === vraag && j && Array.isArray(j.top))", js)   # alleen het laatste antwoord
        # Alleen een geslaagde schrijfactie op de server laat de top opnieuw vragen.
        self.assertIn("else if (server) opgeslagen.forEach(f => f(id)); }); }", blok())

    def test_alleen_de_top_te_zien(self):
        # Ayman 12-11: "ik wil ook alleen maar de top 20 zien en niet alle 500". Filters, Bewaar-balk en kaarten
        # staan in één wikkel die verdwijnt zodra de top van de server er staat, met het aantal en de zin in de kop.
        for html in (T, (HIER.parent / "design" / "index.html").read_text(encoding="utf-8")):
            wl = html[html.index('<div class="wl">'):html.index('<p class="foothint">')]
            rest = wl.index('<div class="wl-rest" id="wlRest">')
            self.assertLess(wl.index('<!-- einde TOP 20 -->' if html is not T else "__TOP__"), rest)
            for el in ('id="bwBalk"', 'id="leads"', 'class="schildwacht"'):
                self.assertLess(rest, wl.index(el))
            self.assertEqual(wl.count("<div"), wl.count("</div>"))
            self.assertIn(".wl-rest[hidden]{display:none}", html)
        self.assertIn('for (const el of [$("wlRest"), $("secmeta"), ', top_js())
        self.assertIn("if (el) el.hidden = true;", top_js())

    def test_status_en_focus_in_het_blok(self):
        js = blok()
        self.assertIn('inTop = !inPand && !!b.closest("#top20")', js)
        self.assertIn("else if ((inTop || !b.isConnected) && ongedaan) ongedaan.focus();", js)

    def test_pand_venster_gebruikt_de_server(self):
        self.assertIn("const inTop = TOP.item(d.id);", T)
        self.assertIn('ob.innerHTML = opbouwHTML(d, inTop);', T)


@unittest.skipUnless(NODE, "node staat niet op het pad; topStand en opbouwHTML worden niet gedraaid")
class Stand(unittest.TestCase):
    """topStand: welke leads het blok toont, en welke melding (crit. 2 en 3)."""

    @staticmethod
    def a(n, nog, grootte=20, per_dag=20):
        return {"top": [{"id": f"{i:016d}"} for i in range(1, n + 1)], "nog_vandaag": nog, "grootte": grootte,
                "per_dag": per_dag}

    def stand(self, antwoord, behandeld=()):
        js = top_js()
        js = js[js.index("function topStand("):js.index("const TOP = (")]
        return draai(js, "topStand(inv_a, id => inv_b.includes(id) ? 'bewaard' : '')",
                     {"inv_a": antwoord, "inv_b": list(behandeld)})

    def ids(self, s):
        return [r["id"] for r in s["top"]]

    def test_vol(self):
        s = self.stand(self.a(20, 0))
        self.assertEqual((len(s["top"]), s["melding"], s["grootte"], s["perDag"]), (20, "", 20, 20))

    def test_behandeld_gaat_er_meteen_uit(self):
        s = self.stand(self.a(20, 3), behandeld=["0000000000000001"])
        self.assertEqual(len(s["top"]), 19)
        self.assertNotIn("0000000000000001", self.ids(s))
        self.assertEqual(s["melding"], "")   # er mag vandaag nog iemand bij: de volgende komt met het volgende antwoord

    def test_op_voor_vandaag(self):
        s = self.stand(self.a(20, 0), behandeld=["0000000000000001"])
        self.assertEqual((len(s["top"]), s["melding"]), (19, "op"))
        self.assertEqual(self.stand(self.a(12, 0))["melding"], "op")

    def test_leeg(self):
        self.assertEqual(self.stand(self.a(0, 0))["melding"], "op.leeg")
        self.assertEqual(self.stand(self.a(1, 0), behandeld=["0000000000000001"])["melding"], "op.leeg")
        self.assertEqual(self.stand(self.a(0, 5))["melding"], "leeg")   # geen kandidaten meer, niet de dag

    def test_kandidaten_in_onderzoek(self):
        # Levrai deel 7: alleen leads vanaf 70. Wat er nog onder zit, staat niet in beeld; de melding zegt het.
        def a(n, onderzoek, wacht="", nog=0):
            return {**self.a(n, nog), "in_onderzoek": onderzoek, "onderzoek_wacht": wacht, "aanleveren": 70}
        s = self.stand(a(3, 17))
        self.assertEqual((s["melding"], s["n"], s["drempel"], s["bezig"]), ("onderzoek", 17, 70, True))
        for wacht in ("week", "morgen", "uit"):
            with self.subTest(wacht=wacht):
                s = self.stand(a(0, 20, wacht))
                self.assertEqual((s["melding"], s["bezig"]), (f"onderzoek.{wacht}", False))   # stil: niet blijven vragen
        s = self.stand(a(20, 0))
        self.assertEqual((s["melding"], s["bezig"]), ("", False))

    def test_elke_melding_heeft_een_tekst(self):
        js = top_js()
        for m in ("op", "op.leeg", "leeg", "onderzoek", "onderzoek.week", "onderzoek.morgen", "onderzoek.uit"):
            self.assertIn(m, bd.TOP_TEKST)
        self.assertIn("{n}", bd.TOP_TEKST["onderzoek"])
        self.assertIn("{drempel}", bd.TOP_TEKST["zin"])
        self.assertIn("setTimeout(", js)   # zolang het onderzoek loopt, vraagt de pagina de stand opnieuw

    def test_vreemde_antwoorden(self):
        self.assertIsNone(self.stand(None))
        self.assertIsNone(self.stand({"fout": "geen opslag"}))
        a = self.a(3, 2)
        a["top"].append({"id": "<b>"})
        a["top"].append(None)
        self.assertEqual(len(self.stand(a)["top"]), 3)
        a = self.a(5, 0)
        del a["nog_vandaag"]   # onbekend: dan zeggen we niet dat het op is
        self.assertEqual(self.stand(a)["melding"], "")


@unittest.skipUnless(NODE, "node staat niet op het pad; opbouwHTML wordt niet gedraaid")
class Opbouw(unittest.TestCase):
    """VA-111 in de score-opbouw: de regel en de cijfers komen van de server (eigendom.py), de pagina rekent niets."""

    S = load_config()["score"]

    def maak(self, r, hc=True):
        js = T[T.index("const CRIT = PAYLOAD.criteria || [];"):T.index('const lb=document.getElementById("leads");')]
        crit = [["Locatie en verkoopbaarheid", 25, "behaald", "Amsterdam"],
                [eigendom.LABEL, eigendom.maximum(self.S), "inactief", "bron nodig: Kadaster"]]
        d = {"ob": [0, 1], "raw": 70, "kl": "A", "bt": 40, "hc": hc}
        uit = draai(js, "opbouwHTML(inv_d, inv_r)", {"PAYLOAD": {"criteria": crit}, "BUDGET": 100, "inv_d": d, "inv_r": r})
        regels = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in re.findall(r"<li.*?</li>", uit, re.S)]
        voet = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", uit[uit.index('class="brkfoot">') + len('class="brkfoot">'):])).strip()
        return regels, voet, uit

    def server(self, verkocht):
        """Wat /api/top meestuurt: eigendom.regel() en eigendom.pas_toe() op een lead van de werklijst-CSV."""
        cfg = load_config()
        r = eigendom.regel(verkocht, date(2026, 12, 10), self.S)
        lead = {"leadscore": 70, "klasse": "A", "betrouwbaarheid": "40", "onbekende_criteria": eigendom.LABEL}
        return {**eigendom.pas_toe(lead, r, cfg), "eigendom": r}

    def test_zonder_server_zoals_de_werklijst(self):
        regels, voet, _ = self.maak(None)
        self.assertIn("onbekend · 0 van 15", regels[1])
        self.assertTrue(voet.startswith("Leadscore 70/100, klasse A · betrouwbaarheid 40% · handmatige controle."), voet)

    def test_lang_niet_verkocht_de_trap_van_de_server(self):
        r = self.server(date(2001, 3, 4))
        self.assertEqual((r["leadscore"], r["klasse"], r["betrouwbaarheid"]), (81, "A", 55))
        regels, voet, uit = self.maak(r)
        self.assertEqual(regels[1], "✓ Eigendomsduur laatst verkocht 2001-03-04 (Kadaster) +11")
        self.assertIn('<li class="ok">', uit)
        # De cijfers van de server; 'handmatige controle' niet meer uit de werklijst, want de betrouwbaarheid is anders.
        self.assertTrue(voet.startswith("Leadscore 81/100, klasse A · betrouwbaarheid 55%."), voet)
        self.assertIn("81 van 100 punten · klasse A", uit)

    def test_kort_geleden_verkocht_nul(self):
        r = self.server(date(2020, 5, 5))
        regels, voet, _ = self.maak(r)
        self.assertEqual(regels[1], "✕ Eigendomsduur laatst verkocht 2020-05-05 (Kadaster) 0")
        # 0 punten, maar geverifieerd: de betrouwbaarheid stijgt (pas_toe), dus de vlag van de werklijst geldt niet meer.
        self.assertTrue(voet.startswith("Leadscore 70/100, klasse A · betrouwbaarheid 55%."), voet)

    def test_vlag_van_de_server_wint(self):
        r = dict(self.server(date(2001, 3, 4)), handmatige_controle=True)
        self.assertIn("· handmatige controle.", self.maak(r)[1])

    def test_lege_waarden_van_de_csv(self):
        # Een lead zonder verrijking: de CSV-waarden als tekst, betrouwbaarheid mag leeg zijn.
        regels, voet, _ = self.maak({"leadscore": 70, "klasse": "A", "betrouwbaarheid": "", "eigendom": None})
        self.assertIn("onbekend · 0 van 15", regels[1])
        self.assertTrue(voet.startswith("Leadscore 70/100, klasse A · betrouwbaarheid 40% · handmatige controle."), voet)

    def test_tekst_van_de_server_wordt_niet_als_html_gelezen(self):
        r = {"leadscore": 70, "eigendom": {"label": eigendom.LABEL, "status": "niet", "punten": 10,
                                           "detail": "<img src=x onerror=alert(1)>"}}
        _, _, uit = self.maak(r)
        self.assertNotIn("<img", uit)
        self.assertIn("&lt;img", uit)

    def test_label_is_dat_van_de_pagina(self):
        # De regel wordt op label gevonden: het label van eigendom.py staat zo in de criteria van de gebouwde pagina.
        p = payload_uit((HIER.parent / "design" / "index.html").read_text(encoding="utf-8"))
        self.assertIn(eigendom.LABEL, [c[0] for c in p["criteria"]])


if __name__ == "__main__":
    unittest.main()

"""
VA-111 (Ayman 12-10) met de trappen van Levrai: de eigendomsduur uit een bewaard Kadaster-antwoord. eigendom.py
op met de hand gemaakte antwoorden; de top 20 (top20.py, /api/top) en /api/eigendom met een gemaakt volume.
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import betaald  # noqa: E402
import eigendom  # noqa: E402
import selectie  # noqa: E402

BASIS = Path(__file__).resolve().parent.parent
with open(BASIS / "config.yaml", encoding="utf-8") as _f:
    CFG = yaml.safe_load(_f)
S = CFG["score"]
VANDAAG = date(2026, 12, 10)


def koopsom(*datums, status="gevonden") -> dict:
    """Een bewaard Koopsom-antwoord zoals betaald.Antwoorden het opslaat (VA-84), de nieuwste verkoop eerst."""
    return {"opgezocht": "2026-12-10T10:00:00+01:00",
            "resultaat": {"status": status, "fout": "", "adres": "Straat 1, Delft",
                          "verkopen": [{"datum": d, "adres": "Straat 1, Delft"} for d in datums]}}


class Regel(unittest.TestCase):
    def regel(self, antwoorden):
        d, _ = eigendom.laatste_overdracht(antwoorden)
        return eigendom.regel(d, VANDAAG, S, geen_verkoop=d is None and eigendom.geen_verkoop_bekend(antwoorden))

    def test_15_jaar_en_een_dag_geeft_de_punten_geverifieerd(self):
        r = self.regel({"koopsom": koopsom("2011-12-09")})
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"], r["datum"]), (8, "geverifieerd", "behaald", "2011-12-09"))
        self.assertIn("2011-12-09", r["detail"])

    def test_de_trappen_van_levrai_op_de_grens(self):
        # Levrai deel 4: langer dan 30 jaar zeer hoog, 20-30 hoog, 15-20 middelhoog, daaronder laag (0 punten).
        for datum, punten in (("1996-12-09", 15), ("1996-12-10", 11), ("2006-12-09", 11), ("2006-12-10", 8),
                              ("2011-12-09", 8), ("2011-12-10", 0), ("2024-01-01", 0)):
            with self.subTest(datum=datum):
                r = self.regel({"koopsom": koopsom(datum)})
                self.assertEqual((r["verdiend"], r["max"], r["zekerheid"]), (punten, 15, "geverifieerd"))

    def test_precies_15_jaar_geeft_0_geverifieerd(self):
        r = self.regel({"koopsom": koopsom("2011-12-10")})
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (0, "geverifieerd", "niet"))

    def test_een_antwoord_zonder_datum_blijft_onbekend(self):
        for a in ({"kadaster_eigenaar": {"resultaat": {"status": "geen", "fout": "", "verkopen": []}}},   # geen perceel
                  {"koopsom": {"resultaat": {"verkopen": [{"datum": None}]}}},
                  {"koopsom": {"resultaat": {"verkopen": [{"datum": "2005"}]}}}, {"kvk": {"resultaat": {"status": "x"}}}):
            with self.subTest(a=a):
                r = self.regel(a)
                self.assertEqual((r["verdiend"], r["zekerheid"], r["datum"]), (0, "onbekend", None))

    def test_koopsom_geen_verkoop_bekend_geeft_de_punten_geverifieerd(self):
        # Ayman 12-10, op "geen verkoop met koopsom bekend sinds 1993": "Ja, +10".
        r = self.regel({"kadaster_koopsom": koopsom(status="geen")})
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"], r["behaald"], r["datum"]),
                         (15, "geverifieerd", "behaald", True, None))
        self.assertEqual(r["detail"], "geen verkoop bekend sinds 1993 (Kadaster)")

    def test_geen_verkoop_alleen_zonder_fout_en_zonder_datum(self):
        fout = {"kadaster_koopsom": {"resultaat": {"status": "geen", "fout": "x", "verkopen": []}}}
        self.assertFalse(eigendom.geen_verkoop_bekend(fout))
        for status in ("fout", "sleutel_geweigerd", "limiet_kadaster", "gevonden"):
            with self.subTest(status=status):
                self.assertFalse(eigendom.geen_verkoop_bekend({"kadaster_koopsom": koopsom(status=status)}))
        # een datum gaat altijd voor: dan beslist de 15-jaarregel
        r = self.regel({"kadaster_koopsom": koopsom(status="geen"), "transactie": {"resultaat": {"laatste_overdracht": "2020-01-01"}}})
        self.assertEqual((r["verdiend"], r["datum"]), (0, "2020-01-01"))

    def test_geen_verkoop_telt_in_score_klasse_en_betrouwbaarheid(self):
        lead = {"leadscore": 65, "klasse": "B", "betrouwbaarheid": "40",
                "onbekende_criteria": f"{eigendom.LABEL} | Renovatiebehoefte"}
        uit = eigendom.pas_toe(lead, self.regel({"kadaster_koopsom": koopsom(status="geen")}), CFG)
        self.assertEqual((uit["leadscore"], uit["klasse"], uit["betrouwbaarheid"]), (80, "A", 55))

    def test_geen_antwoord_blijft_onbekend_zoals_de_maandrun(self):
        r = self.regel({})
        pand = {"bouwjaar": 1900, "totale_oppervlakte": 100, "aantal_per_functie": {"woon": 1}, "aantal_vbo": 1}
        maandrun = next(x for x in selectie.criteria(pand, CFG) if x["sleutel"] == "eigendom")
        self.assertEqual(r, {**maandrun, "datum": None})   # dezelfde regel als selectie.py, niets geraden

    def test_de_nieuwste_datum_over_alle_bronnen_telt(self):
        d, bron = eigendom.laatste_overdracht({"koopsom": koopsom("2001-03-01", "1990-01-01"),
                                               "transactie": {"resultaat": {"laatste_overdracht": "2015-06-30"}}})
        self.assertEqual((d, bron), (date(2015, 6, 30), "transactie"))

    def test_29_februari(self):
        self.assertEqual(eigendom.jaren_terug(date(2028, 2, 29), 15), date(2013, 2, 28))

    def test_het_label_is_dat_van_selectie(self):
        pand = {"bouwjaar": 1900, "totale_oppervlakte": 100, "aantal_per_functie": {"woon": 1}, "aantal_vbo": 1}
        labels = [x["label"] for x in selectie.criteria(pand, CFG)]
        self.assertIn(eigendom.LABEL, labels)


class GeenVerkoopWordtBewaard(unittest.TestCase):
    """VA-84 bewaart een Koopsom-antwoord "geen verkoop bekend" (404, of 200 zonder datum): het is geleverd, geen fout."""

    def test_404_en_200_zonder_datum_bewaard_en_de_hoogste_trap(self):
        from bronnen import koopsom as ks
        for reactie in ((404, b""), (200, json.dumps({"Content": {"Data": [{"Geleverde producten": "200", "Datum": None}]}}).encode())):
            with self.subTest(reactie=reactie[0]), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                (root / "output" / "w.csv").write_text(
                    "bag_pand_id;hoofdadres;gekoppelde_adressen;woonplaats;postcode;datapeildatum\n"
                    "0503100000000001;Teststraat 1, 2611AA Delft;;Delft;2611AA;2026-11-01\n", encoding="utf-8")
                calls = []

                def zoek_bron(pand, sleutel):
                    return ks.zoek_voor_bewaker(pand, sleutel, omgeving={},
                                                http_get=lambda *a: calls.append(a) or reactie)
                b = betaald.Bewaker({"KADASTER_KOOPSOM_KEY": "nep", "VASTGOED_GROOTBOEK": str(root / "g.json")},
                                    BASIS / "config.yaml", root / "output", Path(__file__).parent,
                                    lambda: 1_796_893_200.0, bronnen={"kadaster_koopsom": betaald.Bron(ks.aantal_bevragingen, zoek_bron)},
                                    log=lambda *a: None)
                status, a = b.zoek("kadaster_koopsom", "0503100000000001")
                self.assertEqual((status, a["resultaat"]["status"], a["kosten_cent"]), (200, "geen", 45))
                self.assertEqual(b.antwoorden.haal("kadaster_koopsom", "0503100000000001")["resultaat"]["status"], "geen")
                r = eigendom.alle_regels(b.antwoorden, "2026-12-10", CFG)["0503100000000001"]
                self.assertEqual((r["verdiend"], r["zekerheid"]), (15, "geverifieerd"))
                self.assertEqual(len(calls), 1)


class PasToe(unittest.TestCase):
    LEAD = {"id": "0202100000226764", "leadscore": 65, "klasse": "B", "betrouwbaarheid": "40",
            "onbekende_criteria": f"{eigendom.LABEL} | Renovatiebehoefte"}

    def test_punten_nieuwe_klasse_en_betrouwbaarheid(self):
        r = eigendom.regel(date(2001, 1, 1), VANDAAG, S)
        uit = eigendom.pas_toe(self.LEAD, r, CFG)
        self.assertEqual((uit["leadscore"], uit["klasse"], uit["betrouwbaarheid"]), (76, "A", 55))
        self.assertEqual(uit["onbekende_criteria"], "Renovatiebehoefte")
        self.assertEqual(selectie.klasse(76, CFG)[0], "A")

    def test_recent_verkocht_alleen_de_betrouwbaarheid(self):
        uit = eigendom.pas_toe(self.LEAD, eigendom.regel(date(2020, 1, 1), VANDAAG, S), CFG)
        self.assertEqual((uit["leadscore"], uit["klasse"], uit["betrouwbaarheid"]), (65, "B", 55))

    def test_onbekend_of_al_meegeteld_verandert_niets(self):
        self.assertEqual(eigendom.pas_toe(self.LEAD, eigendom.regel(None, VANDAAG, S), CFG), self.LEAD)
        al = {**self.LEAD, "onbekende_criteria": "Renovatiebehoefte"}
        self.assertEqual(eigendom.pas_toe(al, eigendom.regel(date(2001, 1, 1), VANDAAG, S), CFG), al)

    def test_nooit_boven_de_schaal(self):
        uit = eigendom.pas_toe({**self.LEAD, "leadscore": 95}, eigendom.regel(date(2001, 1, 1), VANDAAG, S), CFG)
        self.assertEqual(uit["leadscore"], 100)


# ------------------------------------------------------------------ de top 20 en /api/eigendom
import http.client  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import bewaard  # noqa: E402
import serve  # noqa: E402
import top20  # noqa: E402
from test_serve import GEHEIM, Server  # noqa: E402

KOP = "bag_pand_id;hoofdadres;woonplaats;leadscore;klasse;betrouwbaarheid;onbekende_criteria;datapeildatum;bag_viewer_url"
ONBEKEND = f"{eigendom.LABEL} | Renovatiebehoefte"


def pid(n: int) -> str:
    return f"0363100000{n:06d}"


def werklijst(output: Path, scores: list[int]) -> list[str]:
    rijen = [KOP] + [f"{pid(i)};Straat {i}, Amsterdam;Amsterdam;{s};C;40;{ONBEKEND};2026-11-01;https://x"
                     for i, s in enumerate(scores, start=1)]
    (output / "werklijst_nederland_2026-11.csv").write_text("\n".join(rijen) + "\n", encoding="utf-8-sig")
    return [pid(i) for i in range(1, len(scores) + 1)]


class Top(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.map = Path(t.name)
        (self.map / "output").mkdir()
        self.antwoorden = betaald.Antwoorden(self.map / "opgezocht_betaald.json")
        self.klok = lambda: datetime(2026, 12, 10, 9, tzinfo=timezone.utc).timestamp()
        self.log = []

    def top(self):
        return top20.Top(self.map / "top20.json", bewaard.Opslag(self.map / "bewaard.json"), BASIS / "config.yaml",
                         self.map / "output", klok=self.klok, antwoorden=self.antwoorden,
                         log=lambda *a, **k: self.log.append(a[0]))

    def antwoord(self, id_, r):
        self.antwoorden.zet("kadaster_koopsom", id_, "2026-12-10T10:00:00+01:00", r["resultaat"])

    def op_schijf(self):
        return [r["id"] for r in json.loads((self.map / "top20.json").read_text(encoding="utf-8"))["top"]]

    def test_een_kandidaat_onder_de_70_is_in_onderzoek_en_staat_niet_in_beeld(self):
        ids = werklijst(self.map / "output", [72, 61, 60])
        s = self.top().stand()
        self.assertEqual((s["ids"], s["in_onderzoek"], s["aanleveren"]), ([ids[0]], 2, 70))
        self.assertIsNone(s["top"][0]["eigendom"])              # geen antwoord: onbekend, niets geraden
        self.assertEqual(self.op_schijf(), ids)                 # de kandidaten houden wel hun plaats
        self.assertEqual(s["onderzoek_wacht"], "uit")           # er is geen verrijker die het Kadaster vraagt

    def test_een_bewaard_antwoord_maakt_er_een_lead_van_of_laat_hem_afvallen(self):
        ids = werklijst(self.map / "output", [60] * 25)
        self.antwoord(ids[24], koopsom("2001-05-01"))           # 25 jaar: +11
        self.antwoord(ids[0], koopsom("2020-05-01"))            # 6 jaar: 0
        s = self.top().stand()
        self.assertEqual(s["ids"], [ids[24]])
        eerste = s["top"][0]
        self.assertEqual((eerste["leadscore"], eerste["klasse"], eerste["betrouwbaarheid"]), (71, "A", 55))
        self.assertEqual((eerste["eigendom"]["verdiend"], eerste["eigendom"]["datum"]), (11, "2001-05-01"))
        self.assertEqual(s["in_onderzoek"], 19)
        self.assertNotIn(ids[0], self.op_schijf())              # 60 met een antwoord: geen lead, geen plaats
        self.assertIn(ids[19], self.op_schijf())                # de volgende kreeg die plaats

    def test_een_antwoord_dat_later_komt_verandert_de_top_meteen(self):
        ids = werklijst(self.map / "output", [60, 59, 58])
        t = self.top()
        self.assertEqual((t.stand()["ids"], t.stand()["in_onderzoek"]), ([], 3))
        self.antwoord(ids[2], koopsom("1990-01-01"))            # +15 = 73
        self.assertEqual(t.stand()["ids"], [ids[2]])            # geen maand- of nachtrun nodig
        self.antwoord(ids[0], koopsom("2005-01-01"))            # +11 = 71
        self.assertEqual(t.stand()["ids"], [ids[2], ids[0]])    # beste eerst
        self.antwoord(ids[1], koopsom("2022-01-01"))            # 59 blijft 59
        s = t.stand()
        self.assertEqual((s["ids"], s["in_onderzoek"]), ([ids[2], ids[0]], 0))
        s = t.stand()                                           # en hij komt niet terug, ook al is er plaats
        self.assertEqual((s["in_onderzoek"], self.op_schijf()), (0, [ids[2], ids[0]]))

    def test_onleesbare_antwoorden_niemand_erbij_en_een_logregel(self):
        ids = werklijst(self.map / "output", [72, 59, 58])
        t = self.top()
        t.stand()
        self.antwoord(ids[1], koopsom("2022-01-01"))
        t.stand()                                               # ids[1] valt af
        (self.map / "opgezocht_betaald.json").write_text("kapot", encoding="utf-8")
        s = t.stand()
        self.assertEqual([r["leadscore"] for r in s["top"]], [72])
        self.assertEqual(self.op_schijf(), [ids[0], ids[2]])    # zonder antwoorden is een afvaller niet te herkennen
        self.assertEqual(len(self.log), 1)
        self.assertIn("niet te lezen", self.log[0])


class Api(Server):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.volume = Path(t.name)
        self.omgeving = {**GEHEIM, "RAILWAY_VOLUME_MOUNT_PATH": str(self.volume)}
        super().setUp()
        _, koppen, _ = self.inloggen()
        self.sessie = self.cookie_uit(koppen)[0]

    def get(self, cookie=True):
        status, _, body = self.vraag("GET", "/api/eigendom", cookie=self.sessie if cookie else None)
        return status, json.loads(body)

    def test_elk_pand_met_een_datum(self):
        self.assertEqual(self.get(), (200, {"eigendom": {}}))
        a = self.server.bewaker.antwoorden
        a.zet("koopsom", pid(1), "2026-12-10T10:00:00+01:00", koopsom("1950-01-01")["resultaat"])   # de testklok staat in januari 1970
        a.zet("koopsom", pid(2), "2026-12-10T10:00:00+01:00", koopsom(status="geen")["resultaat"])   # geen Koopsom-bron
        a.zet("kadaster_koopsom", pid(3), "2026-12-10T10:00:00+01:00", koopsom(status="geen")["resultaat"])
        status, uit = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(sorted(uit["eigendom"]), [pid(1), pid(3)])
        g = uit["eigendom"][pid(3)]
        self.assertEqual((g["verdiend"], g["zekerheid"], g["datum"]), (15, "geverifieerd", None))
        r = uit["eigendom"][pid(1)]
        self.assertEqual((r["verdiend"], r["zekerheid"], r["datum"]), (11, "geverifieerd", "1950-01-01"))   # ruim 20 jaar vóór januari 1970

    def test_zonder_inlog_niets(self):
        self.assertEqual(self.get(cookie=False)[0], 401)


if __name__ == "__main__":
    unittest.main()

"""
VA-84 + VA-57 (Ayman 2026-12-08: "ook als ik dus 1 van deze knoppen gebruik moet het wel de gegevens bewaren"):
een geslaagd betaald antwoord staat per bron en pand op het volume, naast het grootboek, en komt daarna gratis
terug, ook na een herstart en ook als de week op is. Alleen "opnieuw" betaalt. Standaardbibliotheek, geen netwerk.
"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import betaald  # noqa: E402
import serve  # noqa: E402

PAND = "0503100000000001"
SLEUTEL = "NEPSLEUTEL-opgezocht-77c1"
GEHEIM = {"VASTGOED_GEBRUIKER": "levrai", "VASTGOED_WACHTWOORD": "juist-wachtwoord",
          "VASTGOED_SESSIESLEUTEL": "testsleutel-" + "y" * 40}
MAANDAG = 1796630400.0  # een vaste tijd in één week


class Bron:
    """Een nepbron die zijn calls telt; geeft een eigenaar met naam en adres, of een fout."""

    def __init__(self):
        self.calls = 0
        self.fout = ""
        self.gooi = None

    def zoek(self, pand, sleutel):
        assert sleutel == SLEUTEL
        self.calls += 1
        if self.gooi:
            raise self.gooi
        return {"status": "gevonden" if not self.fout else "fout", "fout": self.fout, "geleverd": True,
                "eigenaren": [{"naam": "Jan Pieter de Fictief", "adres": "Verzonnenlaan 7b, 1234AB Nergensdorp"}],
                "nummer": self.calls}

    def bron(self):
        return betaald.Bron(aantal=lambda pand: 1, zoek=self.zoek)


def schrijf_omgeving(root: Path):
    (root / "output").mkdir()
    (root / "output" / "w.csv").write_text("bag_pand_id;hoofdadres;datapeildatum\n"
                                           f"{PAND};Teststraat 1, 2611AA Delft;2026-12-01\n", encoding="utf-8")
    (root / "config.yaml").write_text('betaalde_bronnen:\n  nep:\n    naam: "Nep"\n    prijs_cent: 296\n'
                                      "    sleutel_variabele: NEP_KEY\n", encoding="utf-8")
    (root / "volume").mkdir()
    (root / "app").mkdir()


class Opzet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        schrijf_omgeving(self.root)
        self.nep = Bron()
        self.logs = []
        self.omg = {"NEP_KEY": SLEUTEL, "VASTGOED_GROOTBOEK": str(self.root / "volume" / "grootboek_betaald.json")}

    def bewaker(self, **extra):
        return betaald.Bewaker({**self.omg, **extra}, self.root / "config.yaml", self.root / "output",
                               self.root / "app", klok=lambda: MAANDAG, bronnen={"nep": self.nep.bron()},
                               log=self.logs.append)

    @property
    def bestand(self) -> Path:
        return self.root / "volume" / betaald.ANTWOORDEN_BESTAND

    def week(self) -> int:
        boek = json.loads((self.root / "volume" / "grootboek_betaald.json").read_text(encoding="utf-8"))
        return sum(p["cent"] for w in boek["weken"].values() for p in w)


class Bewaren(Opzet):
    def test_eerste_keer_betaald_daarna_gratis_ook_na_herstart(self):
        status, a = self.bewaker().zoek("nep", PAND)
        self.assertEqual((status, a["kosten_cent"], self.nep.calls), (200, 296, 1))
        self.assertTrue(a["opgezocht"].startswith("2026-12-"))
        status, b = self.bewaker().zoek("nep", PAND)  # een nieuwe bewaker: een herstart of deploy
        self.assertEqual((status, b["kosten_cent"], b["onthouden"], self.nep.calls), (200, 0, True, 1))
        self.assertEqual(b["resultaat"], a["resultaat"])
        self.assertEqual(b["opgezocht"], a["opgezocht"])
        self.assertEqual(self.week(), 296)

    def test_ook_als_de_week_op_is(self):
        self.bewaker().zoek("nep", PAND)
        status, b = self.bewaker(VASTGOED_WEEKLIMIET_CENT="0").zoek("nep", PAND)
        self.assertEqual((status, b["kosten_cent"], self.nep.calls), (200, 0, 1))

    def test_opnieuw_betaalt_en_vervangt(self):
        bw = self.bewaker()
        bw.zoek("nep", PAND)
        status, b = bw.zoek("nep", PAND, opnieuw=True)
        self.assertEqual((status, b["kosten_cent"], b["resultaat"]["nummer"], self.nep.calls), (200, 296, 2, 2))
        self.assertEqual(self.bewaker().zoek("nep", PAND)[1]["resultaat"]["nummer"], 2)
        self.assertEqual(self.week(), 592)

    def test_opnieuw_die_mislukt_laat_het_oude_antwoord_staan(self):
        bw = self.bewaker()
        bw.zoek("nep", PAND)
        self.nep.fout = "Kadaster antwoordde met HTTP 500"
        bw.zoek("nep", PAND, opnieuw=True)
        self.assertEqual(self.bewaker().zoek("nep", PAND)[1]["resultaat"]["nummer"], 1)

    def test_fout_of_weigering_wordt_niet_bewaard(self):
        self.nep.fout = "Kadaster antwoordde met HTTP 400"
        self.bewaker().zoek("nep", PAND)
        self.nep.gooi = betaald.NietVerstuurd("niets", melding="niets gekocht")
        self.bewaker().zoek("nep", PAND)
        self.assertFalse(self.bestand.exists() and PAND in self.bestand.read_text(encoding="utf-8"))
        self.nep.fout, self.nep.gooi = "", None
        status, a = self.bewaker().zoek("nep", PAND)
        self.assertEqual((status, a["kosten_cent"]), (200, 296))  # dus opnieuw te proberen

    def test_naam_staat_in_het_bestand_op_het_volume_en_niet_in_grootboek_of_log(self):
        self.bewaker().zoek("nep", PAND)
        self.assertEqual(self.bestand.parent, self.root / "volume")
        self.assertIn("Jan Pieter de Fictief", self.bestand.read_text(encoding="utf-8"))
        boek = (self.root / "volume" / "grootboek_betaald.json").read_text(encoding="utf-8")
        for geheim in ("Fictief", "Verzonnenlaan", SLEUTEL):
            self.assertNotIn(geheim, boek)
            self.assertNotIn(geheim, "\n".join(self.logs))
        self.assertNotIn(SLEUTEL, self.bestand.read_text(encoding="utf-8"))

    def test_per_adres_naast_een_oud_antwoord_per_pand(self):
        # Ayman 12-09: per adres. Een eerder (IVK-)antwoord per pand blijft staan; niets wordt overschreven.
        a = betaald.Antwoorden(self.bestand)
        a.zet("nep", PAND, "2026-12-08T10:00:00+01:00", {"oud": True})
        a.zet("nep", PAND, "2026-12-09T10:00:00+01:00", {"nieuw": 1}, adres="2611AA 1")
        a.zet("nep", PAND, "2026-12-09T11:00:00+01:00", {"nieuw": 2}, adres="2611AA 3")
        self.assertEqual(a.haal("nep", PAND)["resultaat"], {"oud": True})
        self.assertEqual(a.haal("nep", PAND, "2611AA 1")["resultaat"], {"nieuw": 1})
        self.assertIsNone(a.haal("nep", PAND, "2611AA 2"))
        self.assertEqual(sorted(a.van_pand(PAND)["nep"]["adressen"]), ["2611AA 1", "2611AA 3"])

    def test_onleesbaar_bestand_weigert_zonder_call(self):
        self.bestand.write_text("{kapot", encoding="utf-8")
        status, a = self.bewaker().zoek("nep", PAND)
        self.assertEqual((status, a["kosten_cent"], self.nep.calls), (503, 0, 0))
        self.assertEqual(a["fout"], betaald.ANTWOORDEN_ONLEESBAAR)

    def test_niet_te_schrijven_geeft_toch_het_antwoord_en_een_logregel(self):
        bw = self.bewaker()
        with mock.patch.object(betaald.Antwoorden, "_schrijf", side_effect=OSError("schijf vol")):
            status, a = bw.zoek("nep", PAND)
        self.assertEqual((status, a["kosten_cent"]), (200, 296))
        self.assertTrue(any("antwoord niet bewaard" in r for r in self.logs))

    def test_zonder_grootboekpad_geen_opslag(self):
        bw = betaald.Bewaker({"NEP_KEY": SLEUTEL}, self.root / "config.yaml", self.root / "output",
                             self.root / "app", klok=lambda: MAANDAG, bronnen={"nep": self.nep.bron()},
                             log=self.logs.append)
        self.assertIsNone(bw.antwoorden.pad)
        self.assertEqual(bw.zoek("nep", PAND)[0], 503)
        self.assertEqual(self.nep.calls, 0)

    def test_twee_tegelijk_een_call(self):
        binnen, verder = threading.Event(), threading.Event()
        oud = self.nep.zoek

        def traag(pand, sleutel):
            binnen.set()
            verder.wait(10)
            return oud(pand, sleutel)
        self.nep.zoek = traag
        bw = self.bewaker()
        eerste = []
        t = threading.Thread(target=lambda: eerste.append(bw.zoek("nep", PAND)))
        t.start()
        self.assertTrue(binnen.wait(10))
        self.assertEqual(bw.zoek("nep", PAND)[0], 409)
        verder.set()
        t.join(10)
        self.assertEqual((eerste[0][0], self.nep.calls), (200, 1))
        self.assertEqual(bw.zoek("nep", PAND)[1]["kosten_cent"], 0)


class ViaDeServer(Opzet):
    def setUp(self):
        super().setUp()
        (self.root / "design").mkdir()
        (self.root / "design" / "index.html").write_text("dashboard", encoding="utf-8")
        self.server = serve.maak_server(0, host="127.0.0.1", map_=self.root / "design",
                                        omgeving={**GEHEIM, **self.omg}, klok=lambda: MAANDAG,
                                        config=self.root / "config.yaml", output=self.root / "output",
                                        bronnen={"nep": self.nep.bron()}, log=self.logs.append)
        stil = mock.patch.object(serve.Handler, "log_message", lambda *a, **k: None)
        stil.start()
        self.addCleanup(stil.stop)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.cookie = self.server.sessies.nieuw(3600)

    def vraag(self, methode, pad, body=None, cookie=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        koppen = {}
        if cookie:
            koppen["Cookie"] = f"{serve.COOKIE}={self.cookie}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            koppen["Content-Type"] = "application/json"
        conn.request(methode, pad, body=data, headers=koppen)
        r = conn.getresponse()
        tekst = r.read().decode("utf-8")
        conn.close()
        return r.status, (json.loads(tekst) if tekst.startswith("{") else tekst)

    def test_get_geeft_het_bewaarde_antwoord_zonder_call(self):
        self.assertEqual(self.vraag("GET", f"/api/opgezocht?bag_pand_id={PAND}"), (200, {"antwoorden": {}}))
        status, a = self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND})
        self.assertEqual((status, a["kosten_cent"]), (200, 296))
        status, b = self.vraag("GET", f"/api/opgezocht?bag_pand_id={PAND}")
        self.assertEqual(status, 200)
        self.assertEqual(b["antwoorden"]["nep"]["resultaat"]["nummer"], 1)
        self.assertEqual(b["antwoorden"]["nep"]["opgezocht"], a["opgezocht"])
        self.assertEqual(self.nep.calls, 1)

    def test_opnieuw_via_post_en_ongeldig_opnieuw(self):
        self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND})
        status, a = self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND})
        self.assertEqual((status, a["kosten_cent"]), (200, 0))
        status, a = self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND, "opnieuw": True})
        self.assertEqual((status, a["kosten_cent"], self.nep.calls), (200, 296, 2))
        self.assertEqual(self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND, "opnieuw": "ja"})[0], 400)
        self.assertEqual(self.nep.calls, 2)

    def test_per_adres_via_post_en_get(self):
        per = betaald.Bron(aantal=lambda pand: 1, adressen=lambda pand: ["2611AA 1"],
                           zoek=lambda pand, sleutel, adres: {**self.nep.zoek(pand, sleutel), "adres": adres})
        self.server.bewaker.bronnen = {"nep": per}
        status, a = self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND, "adres": "2611AA 1"})
        self.assertEqual((status, a["kosten_cent"], a["adres"]), (200, 296, "2611AA 1"))
        status, b = self.vraag("GET", f"/api/opgezocht?bag_pand_id={PAND}")
        self.assertEqual(b["antwoorden"]["nep"]["adressen"]["2611AA 1"]["resultaat"]["adres"], "2611AA 1")
        for fout in ({"adres": "2611aa 1"}, {"adres": 1}, {"adres": "x" * 50}, {"adres": "2611AA 1", "extra": 1}):
            with self.subTest(fout=fout):
                self.assertEqual(self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND, **fout})[0], 400)
        self.assertEqual(self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND,
                                                              "adres": "2611AA 2"})[0], 404)
        self.assertEqual(self.nep.calls, 1)

    def test_adres_bij_een_bron_per_pand_is_400(self):
        status, a = self.vraag("POST", "/api/opzoeken", {"bron": "nep", "bag_pand_id": PAND, "adres": "2611AA 1"})
        self.assertEqual((status, a["fout"], self.nep.calls), (400, betaald.GEEN_PER_ADRES.format(naam="Nep"), 0))

    def test_get_vraagt_inlog_en_een_geldig_id(self):
        self.assertEqual(self.vraag("GET", f"/api/opgezocht?bag_pand_id={PAND}", cookie=False)[0], 401)
        self.assertEqual(self.vraag("GET", "/api/opgezocht?bag_pand_id=12")[0], 400)
        self.assertEqual(self.vraag("GET", "/api/opgezocht")[0], 400)

    def test_get_onleesbaar_is_503(self):
        self.bestand.write_text("[]", encoding="utf-8")
        self.assertEqual(self.vraag("GET", f"/api/opgezocht?bag_pand_id={PAND}")[0], 503)


class Pagina(unittest.TestCase):
    def test_elke_knop_toont_het_bewaarde_antwoord_en_opnieuw(self):
        import build_dashboard as bd
        for blok in (bd.kvk_blok(), bd.kadaster_blok(), bd.eigenaar_blok()):
            self.assertIn("{datum}", blok["tekst"]["opgezocht"])
            self.assertEqual(blok["tekst"]["opnieuw"], "Opnieuw opzoeken")
        bron = (Path(__file__).resolve().parent.parent / "build_dashboard.py").read_text(encoding="utf-8")
        self.assertIn('"/api/opgezocht?bag_pand_id="', bron)
        for b in ("kvk", "kadaster_koopsom"):
            self.assertIn(f'body: JSON.stringify({{bron: "{b}", bag_pand_id: d.id, opnieuw}})', bron)
            self.assertIn(f'bewaardAntwoord(d, "{b}"', bron)
        # Kadaster eigenaar per adres (Ayman 12-09): het bewaarde antwoord per adres uit dezelfde GET
        self.assertIn('body: JSON.stringify({bron: "kadaster_eigenaar", bag_pand_id: d.id, adres: sleutel, opnieuw})', bron)
        self.assertIn("a.kadaster_eigenaar && a.kadaster_eigenaar.adressen", bron)


    def test_mislukt_krijgt_geen_opgezocht_op(self):
        # Ayman 12-08: onder "Kadaster gaf geen bruikbaar antwoord (HTTP 400)" stond "Opgezocht op ..." alsof het
        # bewaard was. Een fout wordt niet bewaard (test_fout_of_weigering_wordt_niet_bewaard), dus ook geen datum.
        bron = (Path(__file__).resolve().parent.parent / "build_dashboard.py").read_text(encoding="utf-8")
        self.assertIn("if (j && j.opgezocht && !(j.resultaat && j.resultaat.fout)) uit.appendChild(", bron)
        pagina = (Path(__file__).resolve().parent.parent / "design" / "index.html").read_text(encoding="utf-8")
        self.assertIn("!(j.resultaat && j.resultaat.fout)", pagina)

if __name__ == "__main__":
    unittest.main()

"""
Kadaster eigenaar (Ayman 12-07, Q40): bronnen/eigenaar.py en de bron achter betaald.py, offline. Antwoorden in
de vorm van PDOK's Locatieserver en Kadaster's IVK-schema, met verzonnen gegevens; geen sleutel, geen netwerk.
"""
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import betaald  # noqa: E402
from bronnen import eigenaar  # noqa: E402

SLEUTEL = "NEPSLEUTEL-eigenaar-41d2"  # mag nergens terugkomen
PAND = {"bag_pand_id": "0503100000000001", "hoofdadres": "Hippolytusbuurt 1, 2611HM Delft"}
PDOK_ADRES = json.dumps({"response": {"docs": [
    {"postcode": "2611HM", "huisnummer": 1, "huisletter": "A", "centroide_ll": "POINT(4.1 52.1)"},
    {"postcode": "2611HM", "huisnummer": 1, "centroide_ll": "POINT(4.35729052 52.01157878)"}]}}).encode()
PDOK_PERCEEL = json.dumps({"response": {"docs": [{"kadastrale_gemeentenaam": "Delft", "kadastrale_sectie": "C",
                                                  "perceelnummer": 3521, "afstand": 0.0}]}}).encode()
PRODUCTEN = json.dumps([{"code": "IVK-UITGEBREID", "naam": "Uitgebreide informatie", "prijs": 2.96},
                        {"code": "IVK-EIGENDOM", "naam": "Eigendom", "prijs": 0.24}]).encode()
PERCEEL = json.dumps({"kadastraalObjectId": "1", "rechthebbenden": [
    {"rechtsvorm": "Eigendom (recht van)", "aandeelTeller": 1, "aandeelNoemer": 2, "voornamen": "Jan Pieter",
     "voorvoegselsAchternaam": "de", "achternaam": "Fictief",
     "adresgegevens": {"straat": "Verzonnenlaan", "huisnummer": 7, "huisletter": "b", "postcode": "1234AB",
                       "stad": "Nergensdorp"}},
    {"rechtsvorm": "Eigendom (recht van)", "aandeelTeller": 1, "aandeelNoemer": 2,
     "statutaireNaam": "Voorbeeld Vastgoed B.V.", "adresgegevens": {"postbusNummer": "99", "postcode": "9999ZZ",
                                                                   "stad": "Ergens"}}]}).encode()


class Nep:
    """Antwoordt per URL-deel; houdt alle aanroepen bij."""

    def __init__(self, **reacties):
        self.reacties, self.aanroepen = reacties, []

    def __call__(self, url, koppen, timeout, body=None):
        self.aanroepen.append((url, koppen, body))
        for deel, r in self.reacties.items():
            if deel in url:
                if isinstance(r, BaseException):
                    raise r
                return r
        raise AssertionError(f"onverwachte URL {url}")


def nep(**over):
    r = {"/free?": (200, PDOK_ADRES), "/reverse?": (200, PDOK_PERCEEL), "/producten/": (200, PRODUCTEN),
         "koopPerceel": (200, PERCEEL)}
    r.update({{"free": "/free?", "reverse": "/reverse?", "producten": "/producten/", "koop": "koopPerceel"}[k]: v
              for k, v in over.items()})
    return Nep(**r)


def zoek(n, pand=PAND, config=None):
    return eigenaar.zoek_voor_bewaker(pand, SLEUTEL, omgeving={}, http=n,
                                      **({"config": config} if config else {}))


def kopen(n):
    return [a for a in n.aanroepen if "koopPerceel" in a[0]]


class Gevonden(unittest.TestCase):
    def test_eigenaren_perceel_en_een_aankoop(self):
        n = nep()
        r = zoek(n)
        self.assertEqual(r["status"], eigenaar.GEVONDEN)
        self.assertEqual(r["perceel"], "Delft C 3521")
        self.assertEqual(r["product"], "Eigendom")
        self.assertTrue(r["geleverd"])
        self.assertEqual(r["eigenaren"], [
            {"naam": "Jan Pieter de Fictief", "soort": "persoon", "recht": "Eigendom (recht van)", "aandeel": "1/2",
             "adres": "Verzonnenlaan 7b, 1234AB Nergensdorp"},
            {"naam": "Voorbeeld Vastgoed B.V.", "soort": "organisatie", "recht": "Eigendom (recht van)",
             "aandeel": "1/2", "adres": "Postbus 99, 9999ZZ Ergens"}])
        (url, koppen, body), = kopen(n)
        self.assertTrue(url.endswith("/api/percelen/v1/koopPerceelInformatieViaAanduiding"))
        self.assertEqual(json.loads(body), {"kadastraleAanduiding": {"kadastraleGemeente": "Delft", "sectie": "C",
                                                                     "perceelnummer": 3521},
                                            "productCode": "IVK-EIGENDOM"})
        self.assertEqual(koppen["X-API-KEY"], SLEUTEL)
        for url, koppen, _ in n.aanroepen:
            self.assertNotIn(SLEUTEL, url)
            if "pdok" in url:
                self.assertNotIn("X-API-KEY", koppen)  # PDOK krijgt de sleutel nooit

    def test_pdok_kiest_het_adres_zonder_huisletter(self):
        n = nep()
        zoek(n)
        reverse = next(u for u, _, _ in n.aanroepen if "/reverse?" in u)
        self.assertIn("lat=52.01157878", reverse)
        self.assertIn("lon=4.35729052", reverse)

    def test_geen_rechthebbenden_is_geen(self):
        r = zoek(nep(koop=(200, b'{"rechthebbenden": null}')))
        self.assertEqual(r["status"], eigenaar.GEEN)
        self.assertTrue(r["geleverd"])


class NietsGekocht(unittest.TestCase):
    def assertNiets(self, n, melding_deel, **kw):
        with self.assertRaises(betaald.NietVerstuurd) as ctx:
            zoek(n, **kw)
        self.assertIn(melding_deel, ctx.exception.melding)
        self.assertEqual(kopen(n), [])

    def test_adres_niet_bij_pdok(self):
        self.assertNiets(nep(free=(200, b'{"response": {"docs": []}}')), "PDOK kent het hoofdadres")

    def test_geen_perceel_onder_het_punt(self):
        doc = {"kadastrale_gemeentenaam": "Delft", "kadastrale_sectie": "C", "perceelnummer": 1, "afstand": 3.6}
        self.assertNiets(nep(reverse=(200, json.dumps({"response": {"docs": [doc]}}).encode())), "geen perceel")

    def test_pdok_weg(self):
        self.assertNiets(nep(free=socket.timeout()), "PDOK gaf geen antwoord")
        self.assertNiets(nep(reverse=(500, b"")), "PDOK gaf geen antwoord")

    def test_productlijst_sleutel_geweigerd_of_weg(self):
        self.assertNiets(nep(producten=(401, b"")), "weigerde onze sleutel")
        self.assertNiets(nep(producten=ConnectionResetError()), "productlijst niet")
        self.assertNiets(nep(producten=(200, b"geen json")), "productlijst niet")

    def test_alleen_duurdere_producten(self):
        duur = json.dumps([{"code": "IVK-UITGEBREID", "naam": "Uitgebreid", "prijs": 2.96}]).encode()
        self.assertNiets(nep(producten=(200, duur)), "€ 0,24 of minder")

    def test_geen_hoofdadres(self):
        self.assertNiets(nep(), "PDOK kent", pand={"bag_pand_id": "1", "hoofdadres": "Ergens zonder nummer"})

    def test_config_zonder_prijs(self):
        with tempfile.TemporaryDirectory() as d:
            pad = Path(d) / "config.yaml"
            pad.write_text("betaalde_bronnen: {}\n", encoding="utf-8")
            self.assertNiets(nep(), "geen eigenaarsproduct", config=pad)


class KiesProduct(unittest.TestCase):
    LIJST = [{"code": "A", "naam": "a", "prijs": 0.24}, {"code": "B", "naam": "b", "prijs": 0.10},
             {"code": "C", "naam": "c", "prijs": 2.96}, {"code": "D", "prijs": True}, "rommel"]

    def test_goedkoopste_binnen_prijs(self):
        self.assertEqual(eigenaar.kies_product(self.LIJST, 24, "")["code"], "B")

    def test_ingestelde_code_maar_nooit_duurder(self):
        self.assertEqual(eigenaar.kies_product(self.LIJST, 24, "A")["code"], "A")
        self.assertIsNone(eigenaar.kies_product(self.LIJST, 24, "C"))
        self.assertIsNone(eigenaar.kies_product(self.LIJST, 24, "X"))
        self.assertIsNone(eigenaar.kies_product(None, 24, ""))


class NaDeAankoop(unittest.TestCase):
    def test_403_soorten(self):
        for detail, status in (("Het perceel is overgegaan in appartementsrechten", eigenaar.APPARTEMENT),
                               ("Afgeschermde persoonsgegevens (APG)", eigenaar.AFGESCHERMD),
                               ("Maximaal aantal producten overschreden", eigenaar.LIMIET)):
            r = zoek(nep(koop=(403, json.dumps({"status": 403, "detail": detail}).encode())))
            self.assertEqual(r["status"], status)
            self.assertFalse(r["geleverd"])
            self.assertTrue(r["fout"])

    def test_401_500_timeout_en_onleesbaar(self):
        self.assertEqual(zoek(nep(koop=(401, b"")))["status"], eigenaar.SLEUTEL)
        self.assertEqual(zoek(nep(koop=(500, b"")))["status"], eigenaar.FOUT)
        self.assertEqual(zoek(nep(koop=socket.timeout()))["status"], eigenaar.FOUT)
        self.assertEqual(zoek(nep(koop=(200, b'{"rechthebbenden": "x"}')))["status"], eigenaar.FOUT)

    def test_nooit_een_tweede_poging(self):
        n = nep(koop=socket.timeout())
        zoek(n)
        self.assertEqual(len(kopen(n)), 1)


class AchterDeBewaker(unittest.TestCase):
    """Via betaald.Bewaker: 24 cent gereserveerd, vrijgegeven als niets is gekocht, geen naam in het grootboek."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "output").mkdir()
        (t / "output" / "x.csv").write_text("bag_pand_id;hoofdadres;datapeildatum\n"
                                            f"{PAND['bag_pand_id']};{PAND['hoofdadres']};2026-12-01\n",
                                            encoding="utf-8")
        self.boek = t / "boek" / "grootboek.json"
        self.boek.parent.mkdir()
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def bewaker(self, n):
        bron = betaald.Bron(aantal=eigenaar.aantal_bevragingen,
                            zoek=lambda p, s: eigenaar.zoek_voor_bewaker(p, s, omgeving={}, http=n))
        omg = {"KADASTER_EIGENAAR_KEY": SLEUTEL, "VASTGOED_GROOTBOEK": str(self.boek)}
        basis = Path(__file__).resolve().parent.parent
        return betaald.Bewaker(omg, basis / "config.yaml", Path(self.tmp.name) / "output", Path(self.tmp.name) / "app",
                               klok=lambda: 1796630400.0, bronnen={"kadaster_eigenaar": bron}, log=self.logs.append)

    def test_gekocht_24_cent_en_geen_naam_in_grootboek_of_log(self):
        b = self.bewaker(nep())
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual(status, 200)
        self.assertEqual(antwoord["kosten_cent"], 24)
        self.assertEqual(antwoord["resultaat"]["eigenaren"][0]["naam"], "Jan Pieter de Fictief")
        boek = self.boek.read_text(encoding="utf-8")
        log = "\n".join(self.logs)
        for geheim in ("Fictief", "Voorbeeld Vastgoed", "Verzonnenlaan", SLEUTEL):
            self.assertNotIn(geheim, boek)
            self.assertNotIn(geheim, log)
        self.assertEqual(json.loads(boek)["weken"]["2026-W50"][0]["geleverd"], True)
        status, nog = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])  # deze week nog eens: gratis
        self.assertEqual((status, nog["kosten_cent"], nog.get("onthouden")), (200, 0, True))

    def test_niets_gekocht_is_vrijgegeven_met_eigen_melding(self):
        b = self.bewaker(nep(reverse=(200, b'{"response": {"docs": []}}')))
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual((status, antwoord["kosten_cent"]), (502, 0))
        self.assertIn("geen perceel", antwoord["fout"])
        self.assertEqual(json.loads(self.boek.read_text(encoding="utf-8"))["weken"].get("2026-W50", []), [])

    def test_de_negende_van_de_week_wordt_geweigerd(self):
        b = self.bewaker(nep())
        for i in range(8):
            b._onthouden.clear()
            self.assertEqual(b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])[0], 200, i)
        b._onthouden.clear()
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual(status, 429)
        self.assertEqual(antwoord["fout"], betaald.WEEKLIMIET)


class Gekoppeld(unittest.TestCase):
    def test_in_config_en_in_de_bewaker(self):
        prijzen, afgekeurd, melding = betaald.lees_config(Path(__file__).resolve().parent.parent / "config.yaml")
        self.assertEqual(prijzen["kadaster_eigenaar"], betaald.Prijs("Kadaster eigenaar", 24, "KADASTER_EIGENAAR_KEY"))
        self.assertIn("kadaster_eigenaar", betaald.GEKOPPELD)
        self.assertEqual(eigenaar.lees_productinstelling(), (24, ""))


if __name__ == "__main__":
    unittest.main()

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
PRODUCTEN = json.dumps([{"code": "IVK-UITGEBREID", "naam": "Uitgebreide informatie", "prijs": 4.50},
                        {"code": "IVK-RECHTEN", "naam": "Rechten", "prijs": 2.96},
                        {"code": "IVK-EIGENDOM", "naam": "Eigendom", "prijs": 0.24}]).encode()
PERCEEL = json.dumps({"kadastraalObjectId": "1", "grootte": 1234, "opmerking": "Verzonnen opmerking",
                      "kadastraleAanduiding": {"kadastraleGemeente": "Delft", "sectie": "C", "perceelnummer": 3521},
                      "perceelAdressen": [{"straat": "Hippolytusbuurt", "huisnummer": 1, "postcode": "2611HM",
                                           "stad": "Delft"}],
                      "rechthebbenden": [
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
        self.assertEqual(r["product"], "Rechten")
        self.assertTrue(r["geleverd"])
        self.assertEqual(r["eigenaren"], [
            {"naam": "Jan Pieter de Fictief", "soort": "persoon", "recht": "Eigendom (recht van)", "aandeel": "1/2",
             "aandeel_breuk": "½", "adres": "Verzonnenlaan 7b, 1234AB Nergensdorp"},
            {"naam": "Voorbeeld Vastgoed B.V.", "soort": "organisatie", "recht": "Eigendom (recht van)",
             "aandeel": "1/2", "aandeel_breuk": "½", "adres": "Postbus 99, 9999ZZ Ergens"}])
        self.assertEqual(r["perceelinfo"], {"aanduiding": "Delft C 3521", "object_id": "1", "grootte_m2": 1234,
                                            "adressen": ["Hippolytusbuurt 1, 2611HM Delft"],
                                            "opmerking": "Verzonnen opmerking"})
        (url, koppen, body), = kopen(n)
        self.assertTrue(url.endswith("/api/percelen/v1/koopPerceelInformatieViaAanduiding"))
        self.assertEqual(json.loads(body), {"kadastraleAanduiding": {"kadastraleGemeente": "Delft", "sectie": "C",
                                                                     "perceelnummer": 3521},
                                            "productCode": "IVK-RECHTEN",
                                            "referentie": "VASTGOED 0503100000000001"})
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
        duur = json.dumps([{"code": "IVK-UITGEBREID", "naam": "Uitgebreid", "prijs": 4.50},
                           {"code": "IVK-RECHTEN", "naam": "Rechten", "prijs": 2.97}]).encode()
        self.assertNiets(nep(producten=(200, duur)), "€ 2,96 of minder")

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

    def test_zonder_rechten_het_duurste_binnen_prijs(self):
        self.assertEqual(eigenaar.kies_product(self.LIJST, 24, "")["code"], "A")
        self.assertEqual(eigenaar.kies_product(self.LIJST, 296, "")["code"], "C")
        self.assertEqual(eigenaar.kies_product(self.LIJST, 295, "")["code"], "A")

    def test_rechten_op_naam_ook_als_er_een_duurder_binnen_prijs_is(self):
        lijst = [{"code": "IVK-EIGENDOM", "naam": "Eigendom", "prijs": 0.24},
                 {"code": "IVK-RECHTEN", "naam": "Rechten", "prijs": 2.96},
                 {"code": "IVK-UITGEBREID", "naam": "Uitgebreide informatie", "prijs": 4.50},
                 {"code": "IVK-X", "naam": "Iets anders", "prijs": 2.99}]
        self.assertEqual(eigenaar.kies_product(lijst, 300, "")["code"], "IVK-RECHTEN")
        self.assertEqual(eigenaar.kies_product(lijst, 296, "")["code"], "IVK-RECHTEN")
        self.assertEqual(eigenaar.kies_product(lijst, 295, "")["code"], "IVK-EIGENDOM")  # nooit duurder

    def test_uitgebreid_zonder_recht_in_de_naam(self):
        # Kadaster's schema: code "IVK-UITGEBREID", naam "Uitgebreide informatie" (Ayman 12-08, € 2,96)
        lijst = [{"code": "IVK-EIGENDOM", "naam": "Eigendom", "prijs": 0.24},
                 {"code": "IVK-UITGEBREID", "naam": "Uitgebreide informatie", "prijs": 2.96},
                 {"code": "IVK-X", "naam": "Iets anders", "prijs": 1.00}]
        self.assertEqual(eigenaar.kies_product(lijst, 296, "")["code"], "IVK-UITGEBREID")
        self.assertEqual(eigenaar.kies_product(lijst, 295, "")["code"], "IVK-X")  # nooit duurder

    def test_ingestelde_code_maar_nooit_duurder(self):
        self.assertEqual(eigenaar.kies_product(self.LIJST, 24, "A")["code"], "A")
        self.assertIsNone(eigenaar.kies_product(self.LIJST, 24, "C"))
        self.assertIsNone(eigenaar.kies_product(self.LIJST, 24, "X"))
        self.assertIsNone(eigenaar.kies_product(None, 24, ""))


class AlleVelden(unittest.TestCase):
    """Ayman 12-08: alles wat Rechten (PlotInformation) geeft, komt op de pagina; niets verzonnen."""

    def test_aandeel_als_breuk_en_zonder_aandeel(self):
        e = eigenaar.lees_eigenaren([{"achternaam": "A", "aandeelTeller": 3, "aandeelNoemer": 7},
                                     {"achternaam": "B", "aandeelTeller": 1, "aandeelNoemer": 1},
                                     {"achternaam": "C", "aandeelTeller": True, "aandeelNoemer": 2},
                                     {"achternaam": "D"}])
        self.assertEqual([(x["aandeel"], x["aandeel_breuk"]) for x in e],
                         [("3/7", "3/7"), ("1/1", "geheel"), ("", ""), ("", "")])

    def test_perceel_zonder_velden(self):
        self.assertEqual(eigenaar.lees_perceel({}), {"aanduiding": "", "object_id": "", "grootte_m2": None,
                                                     "adressen": [], "opmerking": ""})

    def test_pagina_toont_elk_veld(self):
        import build_dashboard
        tekst = build_dashboard.eigenaar_blok()["tekst"]
        for sleutel in ("objectId", "grootte", "perceelAdressen", "opmerking", "nietGeleverd", "aandeel", "adres"):
            self.assertIn(sleutel, tekst)
        bron = (Path(__file__).resolve().parent.parent / "build_dashboard.py").read_text(encoding="utf-8")
        for veld in ("pi.object_id", "pi.grootte_m2", "pi.adressen", "pi.opmerking", "e.aandeel_breuk", "e.adres",
                     "e.recht", "e.naam"):
            self.assertIn(veld, bron)
        self.assertEqual(build_dashboard.eigenaar_blok()["prijs"], 296)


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


class DeRedenTelt(unittest.TestCase):
    """Live 12-08: de pagina zei alleen "geen bruikbaar antwoord". Nu staan status en Kadaster's titel erin."""

    def test_400_met_titel(self):
        body = json.dumps({"status": 400, "title": "Het bestelde product is niet bekend"}).encode()
        r = zoek(nep(koop=(400, body)))
        self.assertEqual(r["status"], eigenaar.FOUT)
        self.assertEqual(r["fout"], "Kadaster antwoordde met HTTP 400: Het bestelde product is niet bekend")

    def test_400_validatiefout_noemt_het_veld(self):
        # Live 12-08 (Vughterstraat 54, 's-Hertogenbosch G 8550): alleen "HTTP 400: Bad Request". Nu ook errors.
        body = json.dumps({"type": "https://tools.ietf.org/html/rfc9110#section-15.5.1", "status": 400,
                           "title": "One or more validation errors occurred.", "traceId": "00-abc-01",
                           "errors": {"referentie": ["The referentie field is required."],
                                      "$.kadastraleAanduiding.kadastraleGemeente": ["Onbekend", "Nog een"]}}).encode()
        r = zoek(nep(koop=(400, body)))
        self.assertEqual(r["status"], eigenaar.FOUT)
        self.assertEqual(r["fout"], "Kadaster antwoordde met HTTP 400: One or more validation errors occurred. - "
                                    "referentie: The referentie field is required. - "
                                    "$.kadastraleAanduiding.kadastraleGemeente: Onbekend; Nog een")
        self.assertNotIn("00-abc-01", r["fout"])

    def test_400_extra_velden_en_platte_tekst(self):
        body = json.dumps({"title": "Bad Request", "melding": "Referentie ontbreekt", "code": 12}).encode()
        self.assertEqual(zoek(nep(koop=(400, body)))["fout"],
                         "Kadaster antwoordde met HTTP 400: Bad Request - melding: Referentie ontbreekt - code: 12")
        self.assertEqual(zoek(nep(koop=(400, b"<h1>Bad Request</h1> ongeldige  sectie")))["fout"],
                         "Kadaster antwoordde met HTTP 400: Bad Request ongeldige sectie")

    def test_foutdetail_kort_en_zonder_sleutel(self):
        body = json.dumps({"title": "Bad Request", "detail": f"sleutel {SLEUTEL} " + "x" * 1000}).encode()
        r = zoek(nep(koop=(400, body)))
        self.assertNotIn(SLEUTEL, r["fout"])
        self.assertLessEqual(len(r["fout"]), len("Kadaster antwoordde met HTTP 400: ") + eigenaar.PROBLEEM_MAX)

    def test_referentie_altijd_mee_en_hoogstens_35(self):
        self.assertEqual(eigenaar.referentie("0796100000271234"), "VASTGOED 0796100000271234")
        self.assertEqual(len(eigenaar.referentie("9" * 60)), 35)
        self.assertEqual(eigenaar.referentie(""), "VASTGOED")
        n = nep()
        zoek(n, pand={"hoofdadres": PAND["hoofdadres"]})
        (_, _, body), = kopen(n)
        self.assertEqual(json.loads(body)["referentie"], "VASTGOED")

    def test_500_zonder_body_en_403_met_titel(self):
        self.assertEqual(zoek(nep(koop=(500, b"")))["fout"], "Kadaster antwoordde met HTTP 500")
        body = json.dumps({"title": "Forbidden", "detail": "Perceel is overgegaan in appartementsrechten"}).encode()
        r = zoek(nep(koop=(403, body)))
        self.assertEqual(r["status"], eigenaar.APPARTEMENT)
        self.assertIn("HTTP 403: Forbidden - Perceel is overgegaan in appartementsrechten", r["fout"])

    def test_bom_is_geen_onleesbaar_antwoord(self):
        r = zoek(nep(koop=(200, b"\xef\xbb\xbf" + PERCEEL)))
        self.assertEqual(r["status"], eigenaar.GEVONDEN)

    def test_onleesbaar_zegt_waarom(self):
        r = zoek(nep(koop=(200, b"<html>")))
        self.assertEqual(r["status"], eigenaar.FOUT)
        self.assertIn("JSONDecodeError", r["fout"])

    def test_betaalde_call_krijgt_ruimere_timeout(self):
        gezien = []
        n = nep()
        oud = n.__call__

        def http(url, koppen, timeout, body=None):
            gezien.append((url, timeout))
            return oud(url, koppen, timeout, body)
        eigenaar.zoek_voor_bewaker(PAND, SLEUTEL, omgeving={}, http=http)
        self.assertEqual([t for u, t in gezien if "koopPerceel" in u], [eigenaar.TIMEOUT_KOOP])

    def test_pagina_toont_de_reden(self):
        import build_dashboard
        for blok in (build_dashboard.eigenaar_blok(), build_dashboard.kadaster_blok()):
            self.assertIn("{reden}", blok["tekst"]["fout"])
            self.assertNotIn("Probeer het later opnieuw", blok["tekst"]["fout"])
        bron = (Path(__file__).resolve().parent.parent / "build_dashboard.py").read_text(encoding="utf-8")
        self.assertIn('zet(EIG_T[st] || EIG_T.fout, {perceel: r.perceel, reden: r.fout || "onbekend"})', bron)
        self.assertIn('zet(KAD_T[st] || KAD_T.fout, {reden: r.fout || "onbekend"})', bron)


class AchterDeBewaker(unittest.TestCase):
    """Via betaald.Bewaker: 296 cent gereserveerd, vrijgegeven als niets is gekocht, geen naam in het grootboek."""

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

    def test_gekocht_296_cent_en_geen_naam_of_adres_in_grootboek_of_log(self):
        b = self.bewaker(nep())
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual(status, 200)
        self.assertEqual(antwoord["kosten_cent"], 296)
        self.assertEqual(antwoord["resultaat"]["eigenaren"][0]["naam"], "Jan Pieter de Fictief")
        boek = self.boek.read_text(encoding="utf-8")
        log = "\n".join(self.logs)
        for geheim in ("Fictief", "Voorbeeld Vastgoed", "Verzonnenlaan", "Nergensdorp", "Postbus 99",
                       "Verzonnen opmerking", SLEUTEL):
            self.assertNotIn(geheim, boek)
            self.assertNotIn(geheim, log)
        self.assertEqual(json.loads(boek)["weken"]["2026-W50"][0]["geleverd"], True)
        bewaard = (self.boek.parent / betaald.ANTWOORDEN_BESTAND).read_text(encoding="utf-8")
        self.assertIn("Fictief", bewaard)  # Ayman 12-08: bewaard op het volume, naast het grootboek
        status, nog = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])  # nog eens: gratis, uit het bestand
        self.assertEqual((status, nog["kosten_cent"], nog.get("onthouden")), (200, 0, True))

    def test_mislukte_call_geeft_een_logregel_zonder_sleutel_of_naam(self):
        body = json.dumps({"title": "Het bestelde product is niet bekend"}).encode()
        b = self.bewaker(nep(koop=(400, body)))
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual((status, antwoord["resultaat"]["status"]), (200, eigenaar.FOUT))
        regels = [r for r in self.logs if r.startswith("BETAALD mislukt:")]
        self.assertEqual(regels, [f"BETAALD mislukt: kadaster_eigenaar {PAND['bag_pand_id']}: "
                                  "Kadaster antwoordde met HTTP 400: Het bestelde product is niet bekend"])
        self.assertNotIn(SLEUTEL, "\n".join(self.logs))

    def test_niets_gekocht_is_vrijgegeven_met_eigen_melding(self):
        b = self.bewaker(nep(reverse=(200, b'{"response": {"docs": []}}')))
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual((status, antwoord["kosten_cent"]), (502, 0))
        self.assertIn("geen perceel", antwoord["fout"])
        self.assertEqual(json.loads(self.boek.read_text(encoding="utf-8"))["weken"].get("2026-W50", []), [])

    def test_de_zeventiende_van_de_week_wordt_geweigerd(self):
        b = self.bewaker(nep())
        for i in range(16):  # 16 x 296 = 4736 <= 5000 (Ayman 12-09); 17 x 296 = 5032
            self.assertEqual(b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], opnieuw=True)[0], 200, i)
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], opnieuw=True)
        self.assertEqual(status, 429)
        self.assertEqual(antwoord["fout"], betaald.WEEKLIMIET)


class Gekoppeld(unittest.TestCase):
    def test_in_config_en_in_de_bewaker(self):
        prijzen, afgekeurd, melding = betaald.lees_config(Path(__file__).resolve().parent.parent / "config.yaml")
        self.assertEqual(prijzen["kadaster_eigenaar"], betaald.Prijs("Kadaster eigenaar", 296, "KADASTER_EIGENAAR_KEY"))
        self.assertIn("kadaster_eigenaar", betaald.GEKOPPELD)
        self.assertEqual(eigenaar.lees_productinstelling(), (296, ""))


if __name__ == "__main__":
    unittest.main()

"""
Kadaster eigenaar per adres (Ayman 12-07; per adres 12-09): bronnen/eigenaar.py en de bron achter betaald.py,
offline. Antwoorden in de vorm van Kadaster Objectinformatie's swagger (gelezen 2026-12-09), met verzonnen
gegevens; geen sleutel, geen netwerk.
"""
import json
import re
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import betaald  # noqa: E402
from bronnen import eigenaar  # noqa: E402

BASIS = Path(__file__).resolve().parent.parent
SLEUTEL = "NEPSLEUTEL-eigenaar-41d2"  # mag nergens terugkomen
PAND = {"bag_pand_id": "0503100000000001", "hoofdadres": "Nieuwstraat 20, 2611HK Delft",
        "gekoppelde_adressen": ["Nieuwstraat 20, 2611HK Delft", "Nieuwstraat 22A-2, 2611HK Delft",
                                "Nieuwstraat 22a-2, 2611HK Delft", "Zonder Nummer, Delft"]}
ADRES = "2611HK 20"
PRODUCTEN = json.dumps({"products": [{"code": "rechten", "name": "Rechten", "price": "2.96"},
                                     {"code": "waarde", "name": "Koopsom", "price": "0.45"}]}).encode()
PERSOON = {"naam": "Fictief", "voornamen": "Jan Pieter", "naamVoorvoegsel": "de", "adelijkeTitelOfPredikaat": None,
           "geboorteDatum": "1950-03-04T00:00:00", "geboortePlaats": "Nergensdorp", "indicatieOverleden": True,
           "overlijdensDatum": "2020-01-02T00:00:00", "aandeel": "1/2", "rechtsVorm": None, "akrSubjectNr": "99",
           "objecten": [], "address": {"isForeignAddress": False, "postcode": "1234AB", "street": "Verzonnenlaan",
                                       "housenumber": 7, "housenumberLetter": "b", "suffix": "3",
                                       "city": "Nergensdorp", "county": None, "country": None}}
ENTITEIT = {"statutaireNaam": "Voorbeeld Vastgoed B.V.", "zetel": "Ergens", "kvkNummer": "12345678",
            "actief": True, "objecten": [{"x": 1}],
            "address": {"isForeignAddress": True, "street": "Rue Fausse", "housenumber": 1, "postcode": "75000",
                        "city": "Parijs", "country": "Frankrijk"}}
RAPPORT = {"document": {"general": {"isAppartementsRecht": True, "base64KadastralImage": "AAAA"}, "rechten": {
    "rechten": [{"omschrijving": "Eigendom (recht van)", "aandeelInRecht": "1/1",
                 "aanduiding": {"kadastraleAanduiding": "Delft C 3521 A 2"}, "persons": [PERSOON],
                 "entities": [ENTITEIT], "documentGebaseerdOp": {"displayName": "Register Hyp4"}}],
    "rechtenOverig": [{"omschrijving": "Erfpacht (recht van)", "aandeelInRecht": "1/1", "aanduiding": None,
                       "persons": [], "entities": [{"naam": "Gemeente Verzonnen"}]}],
    "koopovereenkomsten": [], "beslag": False, "bijzonderHeden": None, "mandeligheden": [],
    "heeftAantekeningen": True, "doelbinding": False, "title": "Rechten"}}, "pdf": None, "samenvatting": {}}


class Nep:
    """Antwoordt per URL-deel; houdt alle aanroepen bij."""

    def __init__(self, **reacties):
        self.reacties, self.aanroepen = reacties, []

    def __call__(self, url, koppen, timeout, body=None):
        self.aanroepen.append((url, koppen, body, timeout))
        for deel, r in self.reacties.items():
            if deel in url:
                if isinstance(r, BaseException):
                    raise r
                return r
        raise AssertionError(f"onverwachte URL {url}")


def nep(producten=(200, PRODUCTEN), rapport=(200, json.dumps(RAPPORT).encode())):
    return Nep(**{"/api/v1/products": producten, "/api/v1/report": rapport})


def zoek(n, adres=ADRES, pand=PAND, config=None):
    return eigenaar.zoek_voor_bewaker(pand, SLEUTEL, adres, omgeving={}, http=n,
                                      **({"config": config} if config else {}))


def kopen(n):
    return [a for a in n.aanroepen if "/api/v1/report" in a[0]]


def config(tmp: str, blok: str) -> Path:
    pad = Path(tmp) / "config.yaml"
    pad.write_text("betaalde_bronnen:\n  kadaster_eigenaar:\n" + blok, encoding="utf-8")
    return pad


class Adressen(unittest.TestCase):
    def test_elk_adres_een_keer_met_letter_en_toevoeging(self):
        self.assertEqual(eigenaar.adressen(PAND), [("2611HK 20", "Nieuwstraat 20, 2611HK Delft"),
                                                   ("2611HK 22A-2", "Nieuwstraat 22A-2, 2611HK Delft")])
        self.assertEqual(eigenaar.adres_sleutels(PAND), ["2611HK 20", "2611HK 22A-2"])
        self.assertEqual(eigenaar.aantal_bevragingen(PAND), 1)  # één adres per klik, nooit een reeks

    def test_zonder_gekoppelde_adressen_het_hoofdadres(self):
        self.assertEqual(eigenaar.adressen({"hoofdadres": "Hippolytusbuurt 1, 2611HM Delft"}),
                         [("2611HM 1", "Hippolytusbuurt 1, 2611HM Delft")])
        self.assertEqual(eigenaar.adressen({"hoofdadres": "Ergens, Delft"}), [])
        self.assertEqual(eigenaar.aantal_bevragingen({}), 0)

    def test_sleutel_past_op_het_patroon_van_de_server(self):
        import serve
        self.assertEqual(serve.ADRES_PATROON, eigenaar.SLEUTEL_PATROON)
        for s in ("2611HK 20", "2611HK 22A-2", "1072CX 90-1"):
            self.assertTrue(re.fullmatch(eigenaar.SLEUTEL_PATROON, s), s)

    def test_dezelfde_adressen_uit_de_csv_als_op_de_pagina(self):
        # De pagina krijgt ze uit data/panden_*.json (build_dashboard), de server uit output/*.csv (betaald.py).
        import build_dashboard as bd
        with tempfile.TemporaryDirectory() as tmp:   # alleen het Delftse bestand: dat verandert niet met een nieuwe maand
            shutil.copy(BASIS / "output" / "mastervoorraad_delft.csv", tmp)
            pand = betaald.lees_panden(Path(tmp))["0503100000020062"]  # Achterom 59A, 11 adressen
        self.assertEqual([s for s, _ in bd.eigenaar_adressen_lead(pand)], eigenaar.adres_sleutels(pand))
        self.assertEqual(len(eigenaar.adres_sleutels(pand)), 11)


class Gevonden(unittest.TestCase):
    def test_een_adres_een_aankoop_met_pht_en_referentie(self):
        n = nep()
        r = zoek(n, adres="2611HK 22A-2")
        self.assertEqual(r["status"], eigenaar.GEVONDEN)
        self.assertEqual(r["adres"], "Nieuwstraat 22A-2, 2611HK Delft")
        (url, koppen, body, timeout), = kopen(n)
        self.assertEqual(url, eigenaar.STANDAARD_BASIS + "/api/v1/report")
        self.assertEqual(json.loads(body), {
            "pht": {"postalcode": "2611HK", "houseNumber": "22", "houseLetter": "A", "houseNumberAddition": "2"},
            "selection": [{"code": "rechten", "deliver": "OnlyComplete"}], "includePdf": False})
        # Zonder e-facturatie weigert Kadaster efac-velden (HTTP 400 live, 2026-12-10)
        self.assertNotIn("efacReferentie", json.loads(body))
        self.assertNotIn("efacOrderNr", json.loads(body))
        self.assertEqual(koppen["X-API-KEY"], SLEUTEL)
        self.assertEqual(timeout, eigenaar.TIMEOUT_KOOP)
        for url, _, _, _ in n.aanroepen:
            self.assertNotIn(SLEUTEL, url)
        self.assertEqual([a[0] for a in n.aanroepen], [eigenaar.STANDAARD_BASIS + "/api/v1/products",
                                                      eigenaar.STANDAARD_BASIS + "/api/v1/report"])

    def test_zonder_letter_of_toevoeging_staan_ze_niet_in_het_verzoek(self):
        n = nep()
        zoek(n)
        (_, _, body, _), = kopen(n)
        self.assertEqual(json.loads(body)["pht"], {"postalcode": "2611HK", "houseNumber": "20"})

    def test_alles_wat_geleverd_is_en_niets_meer(self):
        r = zoek(nep())
        recht, overig = r["rechten"]
        self.assertEqual({k: recht[k] for k in ("omschrijving", "aandeel", "aanduiding")},
                         {"omschrijving": "Eigendom (recht van)", "aandeel": "1/1", "aanduiding": "Delft C 3521 A 2"})
        self.assertEqual(recht["personen"], [{
            "naam": "Fictief", "voornamen": "Jan Pieter", "voorvoegsel": "de", "geboorteplaats": "Nergensdorp",
            "aandeel": "1/2", "geboortedatum": "1950-03-04", "overleden": True, "overlijdensdatum": "2020-01-02",
            "adres": "Verzonnenlaan 7b-3, 1234AB Nergensdorp"}])
        self.assertEqual(recht["entiteiten"], [{"naam": "Voorbeeld Vastgoed B.V.", "velden": [
            ["statutaireNaam", "Voorbeeld Vastgoed B.V."], ["zetel", "Ergens"], ["kvkNummer", "12345678"],
            ["actief", "ja"], ["address", "Rue Fausse 1, 75000 Parijs, Frankrijk"]]}])
        self.assertEqual(overig, {"omschrijving": "Erfpacht (recht van)", "aandeel": "1/1", "personen": [],
                                  "entiteiten": [{"naam": "Gemeente Verzonnen",
                                                  "velden": [["naam", "Gemeente Verzonnen"]]}]})
        self.assertEqual((r["beslag"], r["aantekeningen"], r["geleverd"]), (False, True, True))
        tekst = json.dumps(r)
        for nooit in ("akrSubjectNr", "Hyp4", "base64", "AAAA", "titel", "rechtsvorm"):
            self.assertNotIn(nooit, tekst)

    def test_niet_geleverde_vlaggen_staan_er_niet(self):
        rapport = json.loads(json.dumps(RAPPORT))
        for k in ("beslag", "heeftAantekeningen"):
            del rapport["document"]["rechten"][k]
        r = zoek(nep(rapport=(200, json.dumps(rapport).encode())))
        self.assertNotIn("beslag", r)
        self.assertNotIn("aantekeningen", r)

    def test_geen_rechthebbenden_is_geen(self):
        rapport = {"document": {"rechten": {"rechten": [], "rechtenOverig": [], "beslag": False}}}
        r = zoek(nep(rapport=(200, json.dumps(rapport).encode())))
        self.assertEqual((r["status"], r["fout"]), (eigenaar.GEEN, ""))

    def test_rechten_niet_geleverd_is_geen_met_kadasters_melding(self):
        rapport = {"document": {"general": {}, "rechten": None}, "samenvatting": {"rechten": "Niet beschikbaar"}}
        r = zoek(nep(rapport=(200, json.dumps(rapport).encode())))
        self.assertEqual((r["status"], r["geleverd"], r["melding"]), (eigenaar.GEEN, False, "Niet beschikbaar"))

    def test_bom_is_geen_onleesbaar_antwoord(self):
        r = zoek(nep(rapport=(200, b"\xef\xbb\xbf" + json.dumps(RAPPORT).encode())))
        self.assertEqual(r["status"], eigenaar.GEVONDEN)

    def test_basis_url_uit_de_omgeving(self):
        n = nep()
        eigenaar.zoek_voor_bewaker(PAND, SLEUTEL, ADRES, omgeving={"KADASTER_OBJECTINFO_URL": "http://stub/oi/"},
                                   http=n)
        self.assertEqual([a[0] for a in n.aanroepen], ["http://stub/oi/api/v1/products", "http://stub/oi/api/v1/report"])


class NietsGekocht(unittest.TestCase):
    """Alles vóór de betaalde call: NietVerstuurd met een eigen melding, en er gaat geen POST uit."""

    def nietsgekocht(self, n, **kw):
        with self.assertRaises(betaald.NietVerstuurd) as ctx:
            zoek(n, **kw)
        self.assertEqual(kopen(n), [])
        return ctx.exception.melding

    def test_adres_niet_van_dit_pand(self):
        self.assertEqual(self.nietsgekocht(nep(), adres="2611HK 99"), eigenaar.ADRES_ONBRUIKBAAR)

    def test_productlijst_weg_of_sleutel_geweigerd(self):
        self.assertEqual(self.nietsgekocht(nep(producten=socket.timeout())),
                         "Kadaster gaf de productlijst niet (TimeoutError). Er is niets gekocht.")
        self.assertEqual(self.nietsgekocht(nep(producten=(401, b'{"message": "Ongeldige API-key"}'))),
                         eigenaar.SLEUTEL_WEG)
        self.assertEqual(self.nietsgekocht(nep(producten=(500, b'{"message": "Internal server error."}'))),
                         "Kadaster gaf de productlijst niet (HTTP 500: Internal server error.). Er is niets gekocht.")

    def test_rechten_niet_in_de_lijst(self):
        lijst = json.dumps({"products": [{"code": "waarde", "name": "Koopsom", "price": "0.45"}]}).encode()
        self.assertEqual(self.nietsgekocht(nep(producten=(200, lijst))), eigenaar.GEEN_PRODUCT)

    def test_nooit_duurder_dan_prijs_cent(self):
        lijst = json.dumps({"products": [{"code": "rechten", "name": "Rechten", "price": "2.97"}]}).encode()
        self.assertEqual(self.nietsgekocht(nep(producten=(200, lijst))),
                         "Kadaster rekent € 2,97 voor Rechten, meer dan de ingestelde € 2,96. Er is niets gekocht.")

    def test_prijs_als_tekst_of_getal(self):
        self.assertEqual([eigenaar.prijs_in_cent(p) for p in ("2.96", "2,96", 2.96, "0", "x", None, True, "-1")],
                         [296, 296, 296, 0, None, None, None, None])

    def test_config_zonder_prijs(self):
        with tempfile.TemporaryDirectory() as tmp:
            pad = config(tmp, '    naam: "x"\n')
            self.assertEqual(self.nietsgekocht(nep(), config=pad), eigenaar.GEEN_INSTELLING)


class NaDeAankoop(unittest.TestCase):
    """Elke fout van Kadaster: een eigen status, de echte reden, en de sleutel nooit in de tekst."""

    def fout(self, status, body):
        return zoek(nep(rapport=(status, json.dumps(body).encode() if isinstance(body, dict) else body)))

    def test_404_409_412_403_401(self):
        for status, body, uitkomst, geleverd in (
                (404, {"message": "Geen adres gevonden bij opgegeven Postcode/Huisnummer", "identifier": "a1"},
                 eigenaar.ONBEKEND_ADRES, False),
                (409, {"message": "Dit is afgeschermde informatie", "identifier": "a2"}, eigenaar.AFGESCHERMD, False),
                (409, {"message": "Eén of meer onbekende producten opgegeven"}, eigenaar.FOUT, None),
                (412, {"message": "Kadata internet producten kunnen standaard voor een totaal van maximaal"},
                 eigenaar.LIMIET, False),
                (403, {"title": "Forbidden"}, eigenaar.GEWEIGERD, False),
                (401, {"message": "Ongeldige API-key"}, eigenaar.SLEUTEL, False),
                (406, {"message": "Ontbrekende parameter: API-key"}, eigenaar.SLEUTEL, False)):
            with self.subTest(status=status, uitkomst=uitkomst):
                r = self.fout(status, body)
                self.assertEqual((r["status"], r["geleverd"]), (uitkomst, geleverd))
                self.assertIn(f"HTTP {status}", r["fout"])

    def test_de_reden_staat_erin(self):
        self.assertEqual(self.fout(409, {"message": "Dit is afgeschermde informatie", "identifier": "7c3c1712"})["fout"],
                         "Kadaster leverde niet (HTTP 409: Dit is afgeschermde informatie - kenmerk 7c3c1712)")
        self.assertEqual(self.fout(500, b"")["fout"], "Kadaster antwoordde met HTTP 500")
        self.assertEqual(self.fout(422, {"message": "Het request bevat ongeldige elementen"})["fout"],
                         "Kadaster antwoordde met HTTP 422: Het request bevat ongeldige elementen")

    def test_400_validatiefout_noemt_het_veld(self):
        body = {"type": "https://tools.ietf.org/html/rfc7231#section-6.5.1", "status": 400, "traceId": "00-abc-01",
                "title": "One or more validation errors occurred.",
                "errors": {"pht.postalcode": ["Postcode is een verplicht veld"]}}
        r = self.fout(400, body)
        self.assertEqual((r["status"], r["fout"]), (eigenaar.FOUT, "Kadaster antwoordde met HTTP 400: One or more "
                                                    "validation errors occurred. - pht.postalcode: Postcode is een "
                                                    "verplicht veld"))

    def test_platte_tekst_kort_en_zonder_sleutel(self):
        self.assertEqual(self.fout(400, b"<h1>Bad Request</h1> ongeldige  postcode")["fout"],
                         "Kadaster antwoordde met HTTP 400: Bad Request ongeldige postcode")
        r = self.fout(400, {"message": f"sleutel {SLEUTEL} " + "x" * 1000})
        self.assertNotIn(SLEUTEL, r["fout"])
        self.assertLessEqual(len(r["fout"]), len("Kadaster antwoordde met HTTP 400: ") + eigenaar.PROBLEEM_MAX)

    def test_timeout_en_onleesbaar(self):
        self.assertEqual(zoek(nep(rapport=socket.timeout()))["status"], eigenaar.FOUT)
        r = self.fout(200, b"<html>")
        self.assertEqual(r["status"], eigenaar.FOUT)
        self.assertIn("JSONDecodeError", r["fout"])
        self.assertEqual(self.fout(200, {"document": {"rechten": {"rechten": "x"}}})["status"], eigenaar.FOUT)

    def test_nooit_een_tweede_poging(self):
        n = nep(rapport=socket.timeout())
        zoek(n)
        self.assertEqual(len(kopen(n)), 1)

    def test_referentie_hoogstens_35(self):
        self.assertEqual(eigenaar.referentie("0796100000271234"), "VASTGOED 0796100000271234")
        self.assertEqual(len(eigenaar.referentie("9" * 60)), 35)
        self.assertEqual(eigenaar.referentie(""), "VASTGOED")


class Geboortegegevens(unittest.TestCase):
    """Ayman 12-09: nog niet besloten. Standaard op de pagina, niet in het bestand."""

    def test_standaard_niet_bewaard_namen_wel(self):
        r = zoek(nep())
        bewaard = eigenaar.voor_opslag(r)
        p = bewaard["rechten"][0]["personen"][0]
        for veld in eigenaar.GEBOORTEVELDEN:
            self.assertNotIn(veld, p)
            self.assertIn(veld, r["rechten"][0]["personen"][0])  # het antwoord voor de pagina is heel
        self.assertEqual((p["naam"], p["adres"]), ("Fictief", "Verzonnenlaan 7b-3, 1234AB Nergensdorp"))
        self.assertTrue(bewaard["geboortegegevens_niet_bewaard"])

    def test_alleen_bij_een_echte_true(self):
        r = zoek(nep())
        with tempfile.TemporaryDirectory() as tmp:
            for waarde, bewaard in (("true", True), ("false", False), ('"true"', False), ("1", False), ("", False)):
                pad = config(tmp, f"    prijs_cent: 296\n    bewaar_geboortegegevens: {waarde}\n")
                with self.subTest(waarde=waarde):
                    uit = eigenaar.voor_opslag(r, config=pad)
                    self.assertEqual("geboortedatum" in uit["rechten"][0]["personen"][0], bewaard)

    def test_zonder_geboortegegevens_geen_vlag(self):
        self.assertNotIn("geboortegegevens_niet_bewaard", eigenaar.voor_opslag({"status": "geen", "rechten": []}))

    def test_config_staat_op_false(self):
        self.assertEqual(eigenaar.lees_productinstelling(), (296, "rechten", False))


class Pagina(unittest.TestCase):
    def test_teksten_en_velden(self):
        import build_dashboard as bd
        blok = bd.eigenaar_blok()
        self.assertEqual((blok["prijs"], blok["bewaarGeboorte"]), (296, False))
        t = blok["tekst"]
        self.assertEqual((t["knop"], t["adresKnop"]), ("Zoek eigenaar op", "Zoek eigenaar van dit adres"))
        for st in ("geen", "adres_onbekend", "afgeschermd", "geweigerd", "sleutel_geweigerd", "limiet_kadaster", "fout"):
            self.assertIn(st, t)
        self.assertIn("{reden}", t["fout"])
        bron = (BASIS / "build_dashboard.py").read_text(encoding="utf-8")
        for veld in ("p.voornamen", "p.voorvoegsel", "p.titel", "p.geboortedatum", "p.geboorteplaats", "p.overleden",
                     "p.overlijdensdatum", "p.rechtsvorm", "p.adres", "x.omschrijving", "x.aandeel", "x.aanduiding",
                     "e.velden", "r.beslag", "r.aantekeningen", "r.geboortegegevens_niet_bewaard"):
            self.assertIn(veld, bron)
        self.assertIn('body: JSON.stringify({bron: "kadaster_eigenaar", bag_pand_id: d.id, adres: sleutel, opnieuw})',
                      bron)
        self.assertNotIn("perceelinfo", bron)  # IVK is weg

    def test_elke_lead_heeft_zijn_adressen(self):
        import build_dashboard as bd
        self.assertEqual(bd.eigenaar_adressen_lead(PAND), [["2611HK 20", "Nieuwstraat 20, 2611HK Delft"],
                                                           ["2611HK 22A-2", "Nieuwstraat 22A-2, 2611HK Delft"]])
        pagina = (BASIS / "design" / "index.html").read_text(encoding="utf-8")
        self.assertIn('"eig":[["', pagina)
        self.assertIn("Zoek eigenaar van dit adres", pagina)


class AchterDeBewaker(unittest.TestCase):
    """Via betaald.Bewaker: één adres per klik, 296 cent, per pand en adres bewaard, geen naam in grootboek of log."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "output").mkdir()
        (t / "output" / "x.csv").write_text(
            "bag_pand_id;hoofdadres;gekoppelde_adressen;datapeildatum\n"
            f"{PAND['bag_pand_id']};{PAND['hoofdadres']};{' | '.join(PAND['gekoppelde_adressen'])};2026-12-01\n",
            encoding="utf-8")
        self.boek = t / "boek" / "grootboek.json"
        self.boek.parent.mkdir()
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def bewaker(self, n):
        bron = betaald.Bron(aantal=eigenaar.aantal_bevragingen, adressen=eigenaar.adres_sleutels,
                            opslag=eigenaar.voor_opslag,
                            zoek=lambda p, s, a: eigenaar.zoek_voor_bewaker(p, s, a, omgeving={}, http=n))
        omg = {"KADASTER_EIGENAAR_KEY": SLEUTEL, "VASTGOED_GROOTBOEK": str(self.boek)}
        return betaald.Bewaker(omg, BASIS / "config.yaml", Path(self.tmp.name) / "output",
                               Path(self.tmp.name) / "app", klok=lambda: 1796630400.0,
                               bronnen={"kadaster_eigenaar": bron}, log=self.logs.append)

    def test_een_adres_296_cent_bewaard_per_adres_zonder_geboortegegevens(self):
        n = nep()
        b = self.bewaker(n)
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)
        self.assertEqual((status, antwoord["kosten_cent"], antwoord["adres"], len(kopen(n))), (200, 296, ADRES, 1))
        self.assertEqual(antwoord["resultaat"]["rechten"][0]["personen"][0]["geboortedatum"], "1950-03-04")
        boek = self.boek.read_text(encoding="utf-8")
        log = "\n".join(self.logs)
        for geheim in ("Fictief", "Jan Pieter", "Voorbeeld Vastgoed", "Verzonnenlaan", "Nergensdorp", "1950", SLEUTEL):
            self.assertNotIn(geheim, boek)
            self.assertNotIn(geheim, log)
        post, = json.loads(boek)["weken"]["2026-W50"]
        self.assertEqual((post["adres"], post["cent"], post["geleverd"]), (ADRES, 296, True))
        bewaard = json.loads((self.boek.parent / betaald.ANTWOORDEN_BESTAND).read_text(encoding="utf-8"))
        per = bewaard["antwoorden"]["kadaster_eigenaar"][PAND["bag_pand_id"]]["adressen"]
        self.assertEqual(list(per), [ADRES])
        tekst = json.dumps(per)
        self.assertIn("Fictief", tekst)  # Ayman 12-08: namen en adressen bewaard
        for nooit in ("1950-03-04", "geboorteplaats", "2020-01-02", '"overleden"'):
            self.assertNotIn(nooit, tekst)
        status, nog = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)  # nog eens: gratis
        self.assertEqual((status, nog["kosten_cent"], nog.get("onthouden"), len(kopen(n))), (200, 0, True, 1))
        self.assertTrue(nog["resultaat"]["geboortegegevens_niet_bewaard"])

    def test_ander_adres_van_hetzelfde_pand_betaalt_en_laat_het_eerste_staan(self):
        n = nep()
        b = self.bewaker(n)
        b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)
        status, a = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres="2611HK 22A-2")
        self.assertEqual((status, a["kosten_cent"], len(kopen(n))), (200, 296, 2))
        per = b.opgeslagen(PAND["bag_pand_id"])["kadaster_eigenaar"]["adressen"]
        self.assertEqual(sorted(per), [ADRES, "2611HK 22A-2"])

    def test_opnieuw_betaalt_weer(self):
        n = nep()
        b = self.bewaker(n)
        b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)
        status, a = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES, opnieuw=True)
        self.assertEqual((status, a["kosten_cent"], len(kopen(n))), (200, 296, 2))

    def test_zonder_adres_of_vreemd_adres_niets(self):
        n = nep()
        b = self.bewaker(n)
        status, a = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"])
        self.assertEqual((status, a["fout"], a["kosten_cent"]), (400, betaald.KIES_ADRES, 0))
        status, a = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres="2611HK 99")
        self.assertEqual((status, a["fout"], a["kosten_cent"]), (404, betaald.ONBEKEND_ADRES, 0))
        self.assertEqual(n.aanroepen, [])

    def test_mislukte_call_een_logregel_zonder_sleutel_of_naam_en_niet_bewaard(self):
        b = self.bewaker(nep(rapport=(409, b'{"message": "Dit is afgeschermde informatie", "identifier": "x9"}')))
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)
        self.assertEqual((status, antwoord["resultaat"]["status"]), (200, eigenaar.AFGESCHERMD))
        self.assertEqual([r for r in self.logs if r.startswith("BETAALD mislukt:")],
                         [f"BETAALD mislukt: kadaster_eigenaar {PAND['bag_pand_id']} {ADRES}: "
                          "Kadaster leverde niet (HTTP 409: Dit is afgeschermde informatie - kenmerk x9)"])
        self.assertNotIn(SLEUTEL, "\n".join(self.logs))
        self.assertEqual(b.opgeslagen(PAND["bag_pand_id"]), {})

    def test_niets_gekocht_is_vrijgegeven_met_eigen_melding(self):
        lijst = json.dumps({"products": [{"code": "rechten", "name": "Rechten", "price": "3.58"}]}).encode()
        b = self.bewaker(nep(producten=(200, lijst)))
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES)
        self.assertEqual((status, antwoord["kosten_cent"]), (502, 0))
        self.assertIn("€ 3,58", antwoord["fout"])
        self.assertEqual(json.loads(self.boek.read_text(encoding="utf-8"))["weken"].get("2026-W50", []), [])

    def test_de_zeventiende_van_de_week_wordt_geweigerd(self):
        b = self.bewaker(nep())
        for i in range(27):  # 27 x 296 = 7992 <= 8000 (Ayman 12-10); 28 x 296 = 8288
            self.assertEqual(b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES, opnieuw=True)[0], 200, i)
        status, antwoord = b.zoek("kadaster_eigenaar", PAND["bag_pand_id"], adres=ADRES, opnieuw=True)
        self.assertEqual(status, 429)
        self.assertEqual(antwoord["fout"], betaald.WEEKLIMIET)


class Gekoppeld(unittest.TestCase):
    def test_in_config_en_in_de_bewaker_per_adres(self):
        prijzen, afgekeurd, melding = betaald.lees_config(BASIS / "config.yaml")
        self.assertEqual(prijzen["kadaster_eigenaar"], betaald.Prijs("Kadaster eigenaar", 296, "KADASTER_EIGENAAR_KEY"))
        bron = betaald.GEKOPPELD["kadaster_eigenaar"]
        self.assertIs(bron.adressen, eigenaar.adres_sleutels)
        self.assertIs(bron.opslag, eigenaar.voor_opslag)
        self.assertIsNone(betaald.GEKOPPELD["kvk"].adressen)  # KVK en Koopsom blijven per pand

    def test_ivk_en_pdok_zijn_weg(self):
        bron = (BASIS / "bronnen" / "eigenaar.py").read_text(encoding="utf-8")
        for oud in ("def zoek_perceel", "def zoek_punt", "def lees_perceel", "koopPerceelInformatieViaAanduiding",
                    "PDOK_LOCATIESERVER_URL"):
            self.assertNotIn(oud, bron)


if __name__ == "__main__":
    unittest.main()

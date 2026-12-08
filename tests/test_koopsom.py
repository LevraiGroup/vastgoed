"""
VA-59: bronnen/koopsom.py en de Kadaster-bron achter betaald.py, offline. Antwoorden in de vorm van
Kadaster's gepubliceerde schema met verzonnen gegevens; geen sleutel, geen netwerk, geen echte call.
"""
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import betaald  # noqa: E402
from bronnen import koopsom  # noqa: E402

SLEUTEL = "NEPSLEUTEL-kadaster-7c1e"  # mag nergens terugkomen
OMG = {"KADASTER_KOOPSOM_KEY": SLEUTEL}
PAND = {"bag_pand_id": "0503100000000001", "hoofdadres": "Hippolytusbuurt 1, 2611HM Delft",
        "gekoppelde_adressen": ["Hippolytusbuurt 1, 2611HM Delft", "Hippolytusbuurt 3, 2611HM Delft"]}


def item(datum="20050808", straat="Fictiefstraat", nr="1", toev="", plaats="Delft", geleverd="200",
         koopsom=123456):
    return {"Geleverde producten": geleverd, "Straat": straat, "Huisnummer": nr, "Toevoeging": toev,
            "Plaats": plaats, "Datum": datum, "Koopsom": koopsom}


def antwoord(*items, data="lijst"):
    inhoud = list(items) if data == "lijst" else data
    return json.dumps({"Authentication": {"Result": {"Status": "OK", "Reason": ""}, "RelationNumber": "0"},
                       "Content": {"Result": {"Status": "OK", "Reason": ""}, "Data": inhoud}}).encode("utf-8")


class Nep:
    def __init__(self, *reacties):
        self.reacties, self.aanroepen = list(reacties), []

    def __call__(self, url, koppen, timeout):
        self.aanroepen.append((url, koppen, timeout))
        r = self.reacties.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def zoek(nep, pand=PAND):
    return koopsom.zoek_voor_bewaker(pand, SLEUTEL, omgeving={}, http_get=nep)


class Hoofdadres(unittest.TestCase):
    def test_huisletter_en_toevoeging_direct_achter_het_nummer(self):
        a = koopsom.hoofdadres({"hoofdadres": "Houttil 7a, 1811 jl Alkmaar"})
        self.assertEqual(a, koopsom.Adres("1811JL", 7, "A", ""))
        self.assertEqual(a.kadaster_huisnummer(), "7A")
        b = koopsom.hoofdadres({"hoofdadres": "Albert Cuypstraat 90-1, 1072CX Amsterdam"})
        self.assertEqual((b.huisnummer, b.toevoeging, b.kadaster_huisnummer()), (90, "1", "901"))
        self.assertEqual(koopsom.hoofdadres({"hoofdadres": "Laan 12B-3, 2611AA Delft"}).kadaster_huisnummer(), "12B3")

    def test_zonder_postcode_of_hoofdadres_geen_call_en_geen_ander_adres(self):
        # Kadaster vraagt postcode én huisnummer; een ander adres van het pand komt er nooit voor in de plaats.
        for pand in ({"hoofdadres": "Banstraat 1A, Amsterdam", "gekoppelde_adressen": ["Banstraat 3, 1071JX Amsterdam"]},
                     {"hoofdadres": ""}, {}):
            with self.subTest(pand=pand):
                self.assertIsNone(koopsom.hoofdadres(pand))
                self.assertEqual(koopsom.aantal_bevragingen(pand), 0)

    def test_een_bevraging_per_pand_ook_met_meer_adressen(self):
        self.assertEqual(koopsom.aantal_bevragingen(PAND), 1)


class Verzoek(unittest.TestCase):
    def test_url_en_kop(self):
        nep = Nep((200, antwoord(item())))
        zoek(nep, {"hoofdadres": "Laan 12B, 2611AA Delft"})
        url, koppen, timeout = nep.aanroepen[0]
        self.assertEqual(url, "https://kadatawebservice.kadaster.nl/kadastercheck/vastgoed/v2/koopsom"
                              "?Producten=200&Postcode=2611AA&Huisnummer=12B")
        self.assertEqual(koppen["X-API-KEY"], SLEUTEL)
        self.assertNotIn(SLEUTEL, url)  # nooit in de URL, dus nooit in een toegangslog
        self.assertNotIn("EFac", url)
        self.assertEqual(timeout, koopsom.TIMEOUT_SECONDEN)

    def test_basis_uit_de_omgeving(self):
        nep = Nep((404, b""))
        koopsom.zoek_voor_bewaker(PAND, SLEUTEL, omgeving={"KADASTER_KOOPSOM_URL": "https://nep.test/k/"},
                                  http_get=nep)
        self.assertTrue(nep.aanroepen[0][0].startswith("https://nep.test/k/vastgoed/v2/koopsom?"))

    def test_zonder_sleutel_niets_verstuurd(self):
        nep = Nep()
        with self.assertRaises(betaald.NietVerstuurd):
            koopsom.zoek_voor_bewaker(PAND, "", omgeving={}, http_get=nep)
        self.assertEqual(nep.aanroepen, [])


class Uitkomsten(unittest.TestCase):
    def test_gevonden_zonder_koopsom(self):
        r = zoek(Nep((200, antwoord(item()))))
        self.assertEqual((r["status"], r["verkopen"], r["geleverd"], r["fout"]),
                         ("gevonden", [{"datum": "2005-08-08", "adres": "Fictiefstraat 1, Delft"}], True, ""))
        self.assertNotIn("123456", json.dumps(r))  # de koopsom gaat nergens heen (crit. 6)
        self.assertNotIn("oopsom\"", json.dumps(r))

    def test_meer_items_niets_valt_weg_nieuwste_eerst(self):
        r = zoek(Nep((200, antwoord(item("19990101"), item("20210315", toev="A"), item(None)))))
        self.assertEqual([v["datum"] for v in r["verkopen"]], ["2021-03-15", "1999-01-01"])
        self.assertEqual(r["verkopen"][0]["adres"], "Fictiefstraat 1A, Delft")

    def test_datum_null_of_lege_data_is_geen_informatie(self):
        for body in (antwoord(item(None, geleverd="")), antwoord(), antwoord(data=None)):
            with self.subTest(body=body):
                r = zoek(Nep((200, body)))
                self.assertEqual((r["status"], r["fout"], r["geleverd"]), ("geen", "", False))

    def test_404_is_geen_informatie(self):
        r = zoek(Nep((404, b'{"message": "niet bekend"}')))
        self.assertEqual((r["status"], r["adres"]), ("geen", "Hippolytusbuurt 1, 2611HM Delft"))

    def test_401_403_en_fouten_zijn_nooit_geen_verkoop(self):
        gevallen = {401: "sleutel_geweigerd", 403: "limiet_kadaster", 400: "fout", 424: "fout", 500: "fout"}
        for code, status in gevallen.items():
            with self.subTest(code=code):
                r = zoek(Nep((code, b"{}")))
                self.assertEqual(r["status"], status)
                self.assertTrue(r["fout"])
                self.assertEqual(r["verkopen"], [])
                self.assertNotIn(SLEUTEL, json.dumps(r))

    def test_timeout_en_netwerkfout(self):
        for fout in (socket.timeout("t"), TimeoutError(), ConnectionResetError()):
            with self.subTest(fout=type(fout).__name__):
                r = zoek(Nep(fout))
                self.assertEqual(r["status"], "fout")
                self.assertIn("geen antwoord", r["fout"])

    def test_onleesbaar_antwoord_en_onleesbare_datum(self):
        for body in (b"geen json", b'{"Content": {}}', b'{"Content": {"Data": "x"}}', antwoord(item("8-8-2005")),
                     antwoord(item("20051308"))):
            with self.subTest(body=body):
                self.assertEqual(zoek(Nep((200, body)))["status"], "fout")

    def test_een_call_nooit_opnieuw(self):
        nep = Nep((500, b""), (200, antwoord(item())))
        zoek(nep)
        self.assertEqual(len(nep.aanroepen), 1)


class AchterDeBewaker(unittest.TestCase):
    """De echte prijs uit config.yaml (45 cent), een nep-Kadaster, een tijdelijk grootboek."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "output").mkdir()
        regels = ["bag_pand_id;hoofdadres;gekoppelde_adressen;woonplaats;postcode;datapeildatum"]
        for i in range(1, 8):
            regels.append(f"05031000000{i:05d};Teststraat {i}, 2611AA Delft;Teststraat {i}, 2611AA Delft;"
                          f"Delft;2611AA;2026-11-01")
        regels.append("0503100000099999;Teststraat 9, Delft;Teststraat 9, Delft;Delft;;2026-11-01")
        (root / "output" / "w.csv").write_text("\n".join(regels) + "\n", encoding="utf-8")
        self.grootboek = root / "grootboek.json"
        self.calls = []
        self.reactie = (200, antwoord(item()))

        def zoek_bron(pand, sleutel):
            def http_get(url, koppen, timeout):
                self.calls.append(url)
                return self.reactie
            return koopsom.zoek_voor_bewaker(pand, sleutel, omgeving={}, http_get=http_get)

        self.log = []
        self.bewaker = betaald.Bewaker(
            {"KADASTER_KOOPSOM_KEY": SLEUTEL, "VASTGOED_GROOTBOEK": str(self.grootboek),
             "VASTGOED_WEEKLIMIET_CENT": "200"},  # de oude grens, zodat de vijfde wordt geweigerd
            Path(__file__).resolve().parent.parent / "config.yaml", root / "output", Path(__file__).parent,
            lambda: 1_763_283_600.0,  # een vaste tijd: één week
            bronnen={"kadaster_koopsom": betaald.Bron(koopsom.aantal_bevragingen, zoek_bron)},
            log=self.log.append)

    def posten(self):
        return [p for w in json.loads(self.grootboek.read_text("utf-8"))["weken"].values() for p in w]

    def test_vier_panden_180_cent_de_vijfde_geweigerd_zonder_call(self):
        for i in range(1, 5):
            status, a = self.bewaker.zoek("kadaster_koopsom", f"05031000000{i:05d}")
            self.assertEqual((status, a["kosten_cent"]), (200, 45))
        self.assertEqual(sum(p["cent"] for p in self.posten()), 180)
        status, a = self.bewaker.zoek("kadaster_koopsom", "0503100000000005")
        self.assertEqual((status, a["fout"]), (429, betaald.WEEKLIMIET))
        self.assertEqual(len(self.calls), 4)

    def test_geleverd_staat_in_het_grootboek_en_de_koopsom_nergens(self):
        self.bewaker.zoek("kadaster_koopsom", "0503100000000001")
        self.assertEqual(self.posten()[0]["geleverd"], True)
        tekst = self.grootboek.read_text("utf-8") + "\n".join(self.log)
        self.assertNotIn("123456", tekst)
        self.assertNotIn(SLEUTEL, tekst)

    def test_pand_zonder_postcode_kost_niets(self):
        status, a = self.bewaker.zoek("kadaster_koopsom", "0503100000099999")
        self.assertEqual((status, a["kosten_cent"]), (422, 0))
        self.assertEqual(self.calls, [])

    def test_fout_blijft_geteld_en_wordt_niet_onthouden(self):
        self.reactie = (500, b"")
        status, a = self.bewaker.zoek("kadaster_koopsom", "0503100000000001")
        self.assertEqual((status, a["resultaat"]["status"], a["kosten_cent"]), (200, "fout", 45))
        self.bewaker.zoek("kadaster_koopsom", "0503100000000001")
        self.assertEqual(len(self.calls), 2)  # een fout is geen antwoord: opnieuw vragen kost opnieuw

    def test_geen_informatie_wordt_onthouden_en_kost_daarna_niets(self):
        self.reactie = (404, b"")
        self.bewaker.zoek("kadaster_koopsom", "0503100000000001")
        status, a = self.bewaker.zoek("kadaster_koopsom", "0503100000000001")
        self.assertEqual((status, a["kosten_cent"], a.get("onthouden"), a["resultaat"]["status"]), (200, 0, True, "geen"))
        self.assertEqual(len(self.calls), 1)


class KnopOpHetDashboard(unittest.TestCase):
    """VA-83: de knop per pand, € 0,45 vóór de klik, en dezelfde telling als de server."""

    BASIS = Path(__file__).resolve().parent.parent

    def payload(self):
        import re
        html = (self.BASIS / "design" / "index.html").read_text(encoding="utf-8")
        return html, json.loads(re.search(r"const PAYLOAD = (\{.*?\});\r?\n", html, re.S).group(1))

    def test_prijs_uit_config(self):
        import build_dashboard
        self.assertEqual(build_dashboard.kadaster_blok()["prijs"], 45)

    def test_pagina_heeft_de_knop_met_de_prijs(self):
        html, payload = self.payload()
        self.assertIn("function kadasterSectie", html)
        self.assertIn('bron: "kadaster_koopsom"', html)
        self.assertEqual(payload["kadaster"]["prijs"], 45)

    def test_elk_pand_dezelfde_telling_als_de_server(self):
        _, payload = self.payload()
        server = betaald.lees_panden(self.BASIS / "output")
        self.assertTrue(payload["leads"])
        for lead in payload["leads"]:
            with self.subTest(pand=lead["id"]):
                self.assertEqual(lead["kad"], koopsom.aantal_bevragingen(server[lead["id"]]))

    def test_elke_uitkomst_heeft_een_nederlandse_regel(self):
        import build_dashboard
        t = build_dashboard.KADASTER_TEKST
        for sleutel in ("gevonden", "geen", "sleutel_geweigerd", "limiet_kadaster", "fout", "geenAdres",
                        "geenServer", "opgezocht", "opnieuw", "hoofdadres"):
            self.assertTrue(t.get(sleutel), sleutel)
        self.assertIn("hoofdadres", t["hoofdadres"])  # nooit te lezen als de verkoop van het hele gebouw
        tekst = " ".join(t.values()).lower()
        for woord in ("snapshot", "koopsom", "€", "cent", "budget"):  # geen bedrag, geen kostenregel (Ayman 11-19)
            self.assertNotIn(woord, tekst)


if __name__ == "__main__":
    unittest.main()

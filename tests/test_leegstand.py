"""
Leegstand zonder handwerk (Ayman 2027-01-02): leegstandvergunning.py (bekendmakingen van gemeenten, in de maandrun),
leegstand.py en kvk_controle.py (KVK voor winkels en kantoren, op de server). Nooit het netwerk: nep-antwoorden.
"""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

BASIS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASIS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import betaald  # noqa: E402
import bewaard  # noqa: E402
import kvk_controle  # noqa: E402
import leegstand  # noqa: E402
import leegstandvergunning as lv  # noqa: E402
import selectie  # noqa: E402
import top20  # noqa: E402
from bronnen import kvk  # noqa: E402
from test_leadscore import pand, regel  # noqa: E402

DATUM = "2027-02-01"
KOP = ("lead_id;bag_pand_id;hoofdadres;gekoppelde_adressen;woonplaats;gebruiksdoelen;leadscore;klasse;datapeildatum;"
       "bag_viewer_url;betrouwbaarheid;onbekende_criteria")


def cfg():
    return copy.deepcopy(selectie.load_config())


def stuk(titel, datum="2026-06-18", nr=1, plaats="", gemeente="Eindhoven"):
    return {"id": f"gmb-2026-{nr}", "titel": titel, "plaats": plaats, "gemeente": gemeente, "datum": datum}


def xml(stukken, totaal=None):
    """Een antwoord zoals repository.overheid.nl/sru het geeft (ingekort)."""
    rijen = "".join(
        "<sru:record><sru:recordData><gzd:gzd><dcterms:identifier>{id}</dcterms:identifier><dcterms:title>{titel}</dcterms:title>"
        '<dcterms:creator scheme="overheid:Gemeente">{gemeente}</dcterms:creator><dcterms:available>{datum}</dcterms:available>'
        "<overheidwetgeving:geometrielabel>{plaats}</overheidwetgeving:geometrielabel></gzd:gzd></sru:recordData></sru:record>"
        .format(**s) for s in stukken)
    return f"<r><sru:numberOfRecords>{len(stukken) if totaal is None else totaal}</sru:numberOfRecords>{rijen}</r>"


class Adressen(unittest.TestCase):
    def test_vormen_uit_echte_bekendmakingen(self):
        for tekst, verwacht in (
                ("Besluit, Piusstraat 158a, 5021JD Tilburg", ["5021JD 158A"]),
                ("aan Karrengas 56A-2, 6511GS Nijmegen", ["6511GS 56A2"]),
                ("Torentjeshoeve 6, 5018 TL Tilburg", ["5018TL 6"]),
                ("Hoogstraat 1, 5611JK en Hoogstraat 3, 5611JK", ["5611JK 1", "5611JK 3"]),
                ("Joost van den Vondellaan 1 tm 23 te Berkel-Enschot", []),
                ("perceel Schiekade ongenummerd", []), ("", [])):
            with self.subTest(tekst=tekst):
                self.assertEqual(lv.sleutels(tekst), verwacht)

    def test_een_ander_huisnummer_of_een_andere_letter_is_een_ander_adres(self):
        v = lv.Vergunningen({"5021JD 158A": {"datum": "2026-06-18", "id": "x", "gemeente": "Tilburg", "soort": "verleend"}})
        self.assertTrue(v.voor({"gekoppelde_adressen": ["Piusstraat 158A, 5021JD Tilburg"]}))
        for a in ("Piusstraat 158, 5021JD Tilburg", "Piusstraat 158B, 5021JD Tilburg", "Piusstraat 15, 5021JD Tilburg"):
            self.assertEqual(v.voor({"gekoppelde_adressen": [a]}), {})
        self.assertEqual(v.voor({}), {})


class Bekendmakingen(unittest.TestCase):
    def test_de_nieuwste_bekendmaking_per_adres_beslist(self):
        adres = "Torentjeshoeve 6, 5018TL Tilburg"
        aanvraag = stuk(f"Aanvraag Leegstandsvergunning, {adres}", "2026-11-01", 1)
        for titel in (f"Behandeling beëindigd van aanvraag tijdelijke verhuur leegstaande woonruimte, {adres}",
                      f"Weigering leegstandvergunning, {adres}", f"Intrekken leegstandvergunning {adres}"):
            with self.subTest(titel=titel):
                adressen, tel = lv.per_adres([stuk(titel, "2026-12-30", 2), aanvraag])
                self.assertEqual(lv.met_uitkomst(adressen, tel, self.nooit), {})
                self.assertEqual(tel["voorbij"], 1)
        opnieuw, tel = lv.per_adres([stuk(f"Weigering leegstandvergunning, {adres}", "2026-01-30", 2), aanvraag])
        opnieuw = lv.met_uitkomst(opnieuw, tel, self.nooit)   # van een aanvraag hoeft de tekst niet gelezen te worden
        self.assertEqual((opnieuw["5018TL 6"]["datum"], opnieuw["5018TL 6"]["soort"]), ("2026-11-01", "aangevraagd"))

    def test_de_uitkomst_staat_in_de_tekst_van_het_besluit(self):
        for tekst, verwacht in (   # zinnen uit echte bekendmakingen van 2026
                ("leegstandwet Besluit: Verleend Datum verzending: 10-08-2026", "verleend"),
                ("leegstandwet Besluit: Geweigerd Datum verzending", "voorbij"),
                ("leegstandwet Besluit: Ingetrokken aanvraag Datum verzending", "voorbij"),
                ("heeft een Leegstandsvergunning (art. 15 <b>Leegstandwet)</b>\n geweigerd. De gemeente", "voorbij"),
                ("ing tijdelijke verhuur leegstaande woning is toegekend. Waarom", "verleend"),
                ("verzoek om verlenging van verleende vergunning Besluit: Datum verzending: 07-07-2026", "besluit"),
                ("Besluit: Beschikking op aanvraag Bezwaar tegen verleend besluit Als u het niet eens bent", "besluit"),
                ("neemt een besluit. Als de vergunning wordt verleend, publiceert de gemeente dat", "besluit")):
            with self.subTest(tekst=tekst):
                self.assertEqual(lv.uitkomst(f"<gemeenteblad><al>{tekst}</al></gemeenteblad>"), verwacht)

    def test_verlenging_van_een_verleende_vergunning_aanvragen_is_geen_besluit(self):
        for titel, soort in (("Ingekomen aanvraag: verzoek om verlenging van verleende vergunning i.h.k.v. Leegstandwet", "aangevraagd"),
                             ("Besluit op aanvraag: verzoek om tijdelijke verhuur i.h.k.v. Leegstandwet", "besluit"),
                             ("Aanvraag vergunning toegekend voor het verlengen van de tijdelijke verhuur", "besluit")):
            with self.subTest(titel=titel):
                adressen, _ = lv.per_adres([stuk(f"{titel}, Straat 1, 5611AA Eindhoven")])
                self.assertEqual(adressen["5611AA 1"]["soort"], soort)

    def test_besluit_dat_niet_te_lezen_is_telt_niet_mee(self):
        def get(url):
            if "gmb-2026-2/" in url:
                raise lv.VergunningFout("geen antwoord")
            self.assertEqual(url, "https://repository.overheid.nl/frbr/officielepublicaties/gmb/2026/gmb-2026-1/1/xml/gmb-2026-1.xml")
            return "<al>Besluit: Verleend</al>"
        adressen, tel = lv.per_adres([stuk("Besluit Leegstandwet, Straat 1, 5611AA", nr=1), stuk("Besluit Leegstandwet, Straat 2, 5611AA", nr=2)])
        self.assertEqual({a: x["soort"] for a, x in lv.met_uitkomst(adressen, tel, get).items()}, {"5611AA 1": "verleend"})
        self.assertEqual((tel["onleesbaar"], tel["voorbij"]), (1, 0))

    @staticmethod
    def nooit(url):
        raise AssertionError("geen verzoek nodig")

    def test_iets_anders_dan_een_leegstandvergunning_telt_niet(self):
        for titel in ("Voornemen tot tijdelijke verhuur, Stadhuisplein 3, 5611EM Eindhoven",
                      "Omgevingsvergunning voor tijdelijke verhuur kamer, Kermisland 110, 6825JZ Arnhem"):
            with self.subTest(titel=titel):
                self.assertEqual(lv.per_adres([stuk(titel)])[0], {})

    def test_adres_uit_het_kaartlabel_als_de_titel_het_niet_heeft(self):
        a, _ = lv.per_adres([stuk("Besluit vergunning tijdelijke verhuur", plaats="Kerkstraat 2, 5611AA Eindhoven")])
        self.assertEqual(list(a), ["5611AA 2"])

    def test_alle_paginas_en_nooit_een_adres_in_de_vraag(self):
        alle = [stuk(f"Besluit Leegstandwet, Straat {i}, 5611AA Eindhoven", nr=i) for i in range(1, 502)]
        urls = []

        def get(url):
            urls.append(url)
            begin = 0 if "startRecord=1&" in url + "&" else 500
            return xml(alle[begin:begin + 500], 501)
        self.assertEqual(len(lv.haal("2026-02-01", DATUM, get)), 501)
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(u.startswith(lv.BRON + "?") and "5611" not in u for u in urls))

    def test_onvolledig_of_zonder_telling_is_een_fout(self):
        for antwoord in (xml([stuk("x")], 2), "<html>onderhoud</html>", xml([], 900)):
            with self.subTest(antwoord=antwoord[:20]), self.assertRaises(lv.VergunningFout):
                lv.haal("2026-02-01", DATUM, lambda url, a=antwoord: a)

    def test_maanden_terug(self):
        self.assertEqual(lv.maanden_terug("2027-02-01", 12), "2026-02-01")
        self.assertEqual(lv.maanden_terug("2027-03-31", 1), "2027-02-28")
        self.assertEqual(lv.maanden_terug("2027-01-15", 1), "2026-12-15")


class Ophalen(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.map = Path(t.name)
        self.cfg = cfg()
        self.cfg["bronnen"]["leegstandvergunning"]["map"] = str(self.map)
        self.pad = lv.bestand(self.map, DATUM)

    def ophalen(self, get):
        uit = io.StringIO()
        with contextlib.redirect_stdout(uit):
            code = lv.ophalen(DATUM, self.cfg, get)
        return code, uit.getvalue()

    def voor_datum(self):
        uit = io.StringIO()
        with contextlib.redirect_stdout(uit):
            v = lv.voor_datum(DATUM, self.cfg)
        return v, uit.getvalue()

    def test_schrijft_een_keer_en_overschrijft_nooit(self):
        goed = xml([stuk("Besluit Leegstandwet, Kerkstraat 2, 5611AA Eindhoven")])
        self.assertEqual(self.ophalen(lambda url: goed if url.startswith(lv.BRON) else "<al>Besluit: Verleend</al>")[0], 0)
        inhoud = self.pad.read_bytes()
        self.assertEqual(list(json.loads(inhoud)["adressen"]), ["5611AA 2"])

        def nooit(url):
            raise AssertionError("bestaat al: geen verzoek")
        self.assertEqual(self.ophalen(nooit)[0], 0)
        self.assertEqual(self.pad.read_bytes(), inhoud)

    def test_geen_antwoord_of_niets_gevonden_houdt_de_maandrun_niet_tegen_maar_zegt_het(self):
        def stuk_(url):
            raise lv.VergunningFout("repository.overheid.nl gaf geen bruikbaar antwoord (TimeoutError)")
        for get in (stuk_, lambda url: xml([])):
            code, tekst = self.ophalen(get)
            self.assertEqual(code, 0)
            self.assertTrue(tekst.startswith("LET OP: leegstandvergunningen niet opgehaald"), tekst)
            self.assertFalse(self.pad.exists())
        v, tekst = self.voor_datum()
        self.assertIsNone(v)
        self.assertTrue(tekst.startswith("LET OP"))

    def test_onleesbaar_bestand_is_een_fout_en_uit_is_uit(self):
        self.pad.write_text('{"versie": 1, "adressen": {"5611AA 2": {}}}', encoding="utf-8")
        with self.assertRaises(lv.VergunningFout):
            self.voor_datum()
        self.cfg["bronnen"]["leegstandvergunning"]["actief"] = False
        self.assertEqual(self.voor_datum(), (None, ""))


class Score(unittest.TestCase):
    V = {"datum": "2026-06-18", "id": "gmb-1", "gemeente": "Eindhoven", "soort": "verleend"}

    def test_vergunning_geeft_alle_punten_als_aanwijzing(self):
        r = regel(pand(leegstandvergunning=self.V), "leegstand")
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (20, "indicatief", "behaald"))
        self.assertEqual(r["detail"], "leegstandvergunning verleend, bekendgemaakt op 18 juni 2026 door de gemeente Eindhoven (indicatief)")
        for soort in lv.SOORTEN:
            d = regel(pand(leegstandvergunning={**self.V, "soort": soort}), "leegstand")["detail"]
            self.assertIn(soort, d)
            self.assertTrue(d.endswith("(indicatief)"))

    def test_bag_en_vergunning_samen_tellen_een_keer(self):
        r = regel(pand(pandstatus="Pand buiten gebruik", leegstandvergunning=self.V), "leegstand")
        self.assertEqual((r["verdiend"], r["detail"]), (20, leegstand.BAG_DETAIL))

    def test_zonder_teken_is_het_onbekend_en_vraagt_de_tekst_geen_handwerk(self):
        r = regel(pand(), "leegstand")
        self.assertEqual((r["verdiend"], r["zekerheid"]), (0, "onbekend"))
        self.assertNotRegex(r["detail"], "bezoek|bevestig|knop")


def antwoord(*aantallen, omgeving="productie", fout="", opgezocht="2027-01-02T10:00:00+00:00"):
    return {"opgezocht": opgezocht, "resultaat": {"omgeving": omgeving, "adressen": [
        {"adres": f"Straat {i}", "aantal": n, "vestigingen": [], "onvolledig": False, "fout": fout}
        for i, n in enumerate(aantallen)]}}


class KvkRegel(unittest.TestCase):
    def test_leeg_bezet_en_niets_te_zeggen(self):
        s = cfg()["score"]
        r = leegstand.kvk_regel(antwoord(0, 0), s)
        self.assertEqual((r["verdiend"], r["max"], r["zekerheid"], r["status"]), (10, 20, "indicatief", "behaald"))
        self.assertIn("2 januari 2027", r["detail"])
        r = leegstand.kvk_regel(antwoord(0, 3), s)
        self.assertEqual((r["verdiend"], r["status"]), (0, "niet"))
        for a in (antwoord(0, omgeving="test"), antwoord(0, fout="KVK gaf HTTP 500"), antwoord(), antwoord(None),
                  antwoord(True), antwoord(0, opgezocht="onzin"), None, {}, {"resultaat": "x"}):
            with self.subTest(a=a):
                self.assertIsNone(leegstand.kvk_regel(a, s))

    def test_alleen_winkel_of_kantoor(self):
        self.assertTrue(leegstand.winkel_of_kantoor("winkelfunctie | woonfunctie"))
        self.assertTrue(leegstand.winkel_of_kantoor("kantoorfunctie"))
        for d in ("woonfunctie", "industriefunctie | woonfunctie", "", None):
            self.assertFalse(leegstand.winkel_of_kantoor(d))

    def test_nooit_dubbel_en_betrouwbaarheid_blijft(self):
        c = cfg()
        r = leegstand.kvk_regel(antwoord(0), c["score"])
        lead = {"leadscore": 62, "klasse": "x", "betrouwbaarheid": "45", "onbekende_criteria": "Leegstand | Eigendomsduur"}
        uit = leegstand.pas_toe(lead, r, c)
        self.assertEqual((uit["leadscore"], uit["klasse"], uit["betrouwbaarheid"], uit["onbekende_criteria"]),
                         (72, selectie.klasse(72, c)[0], "45", "Eigendomsduur"))
        al = {**lead, "onbekende_criteria": "Eigendomsduur"}   # de BAG of een vergunning gaf de punten al
        self.assertEqual(leegstand.pas_toe(al, r, c), al)


class NepKvk:
    def __init__(self, aantal=0, fout="", omgeving="productie"):
        self.aantal, self.fout, self.omgeving, self.gevraagd = aantal, fout, omgeving, []

    def zoek(self, pand_, sleutel):
        self.gevraagd.append(pand_["bag_pand_id"])
        return antwoord(self.aantal, fout=self.fout, omgeving=self.omgeving)["resultaat"]


class OpDeServer(unittest.TestCase):
    """De echte bewaker, top 20 en controle, met een nep-KVK en een gemaakte werklijst."""

    extra = ()

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.map = Path(t.name)
        (self.map / "output").mkdir()
        rijen = [KOP]
        for i, (doel, score, onbekend) in enumerate((("winkelfunctie | woonfunctie", 62, "Leegstand | Eigendomsduur"),
                                                     ("woonfunctie", 80, "Leegstand"),
                                                     ("kantoorfunctie", 75, "Eigendomsduur"), *self.extra), start=1):
            pid = f"0363100000{i:06d}"
            a = f"Straat {i}, 1000AA Amsterdam"
            rijen.append(f"LEV-NL-{pid};{pid};{a};{a};Amsterdam;{doel};{score};B;2027-01-01;https://x;45;{onbekend}")
        (self.map / "output" / "werklijst_nederland_2027-01.csv").write_text("\n".join(rijen) + "\n", encoding="utf-8-sig")
        self.winkel, self.woning, self.kantoor = (f"0363100000{i:06d}" for i in (1, 2, 3))
        self.t = datetime(2027, 1, 2, 10, tzinfo=timezone.utc).timestamp()
        self.log = []

    def bouw(self, nep, config=None, **omg):
        omgeving = {"VASTGOED_GROOTBOEK": str(self.map / "grootboek_betaald.json"), "KVK_API_KEY": "fictief",
                    "KVK_BASIS": kvk.PRODUCTIE_BASIS, **omg}
        config = config or BASIS / "config.yaml"
        bron = betaald.Bron(aantal=lambda p: 1, zoek=nep.zoek)
        bewaker = betaald.Bewaker(omgeving, config, self.map / "output", BASIS, lambda: self.t, bronnen={"kvk": bron},
                                  log=lambda *a, **k: None)
        top = top20.Top(self.map / top20.BESTAND, bewaard.Opslag(self.map / "bewaard.json"), config, self.map / "output",
                        klok=lambda: self.t, antwoorden=bewaker.antwoorden, log=lambda *a, **k: self.log.append(a[0]))
        top.kvk = kvk_controle.Controle(bewaker, omgeving, klok=lambda: self.t, log=self.log.append, start=False)
        return top

    def ronde(self, top):
        top.stand()
        top.kvk.werk_af()
        return {r["id"]: r for r in top.stand()["top"]}

    def test_winkel_zonder_bedrijf_komt_vanzelf_in_beeld(self):
        nep = NepKvk(0)
        top = self.bouw(nep)
        self.assertNotIn(self.winkel, {r["id"] for r in top.stand()["top"]})   # 62 is onder de aanlevergrens
        na = self.ronde(top)
        self.assertEqual(sorted(nep.gevraagd), [self.winkel, self.kantoor])   # een woning nooit
        self.assertEqual((na[self.winkel]["leadscore"], na[self.winkel]["leegstand"]["verdiend"]), (72, 10))
        self.assertEqual((na[self.kantoor]["leadscore"], na[self.kantoor]["leegstand"]), (75, None))   # had de punten al
        self.assertEqual((na[self.woning]["leadscore"], na[self.woning]["leegstand"]), (80, None))
        posten = [p for w in json.loads((self.map / "grootboek_betaald.json").read_text("utf-8"))["weken"].values() for p in w]
        self.assertEqual({p["cent"] for p in posten}, {0})

    def test_met_een_bedrijf_erin_blijft_de_score(self):
        self.assertNotIn(self.winkel, self.ronde(self.bouw(NepKvk(2))))

    def test_dertig_dagen_geldig(self):
        nep = NepKvk(0)
        top = self.bouw(nep)
        self.ronde(top)
        self.t += 29 * 86400
        self.ronde(top)
        self.assertEqual(len(nep.gevraagd), 2)
        self.t += 2 * 86400
        self.ronde(top)
        self.assertEqual(len(nep.gevraagd), 4)

    def test_kvk_plat_een_poging_per_dag_en_geen_punten(self):
        nep = NepKvk(0, fout="KVK gaf HTTP 500")
        top = self.bouw(nep)
        self.assertNotIn(self.winkel, self.ronde(top))
        self.ronde(top)
        self.assertEqual(len(nep.gevraagd), 2)
        self.t += 86400
        self.ronde(top)
        self.assertEqual(len(nep.gevraagd), 4)

    def test_uit_zonder_sleutel_in_de_testomgeving_en_als_het_geld_kost(self):
        import yaml
        c = cfg()
        c["betaalde_bronnen"]["kvk"].update(prijs_cent=2, gratis=False)
        betaald_ = self.map / "betaald.yaml"
        betaald_.write_text(yaml.safe_dump(c, allow_unicode=True), encoding="utf-8")
        for config, omg, reden in ((None, {"KVK_API_KEY": ""}, "niet gezet"), (None, {"KVK_BASIS": ""}, "testomgeving"),
                                   (betaald_, {}, "niet gratis")):
            with self.subTest(reden=reden):
                nep = NepKvk(0)
                top = self.bouw(nep, config, **omg)
                self.assertIn(reden, top.kvk.reden)
                self.ronde(top)
                self.assertEqual(nep.gevraagd, [])


class VeelWinkels(OpDeServer):
    """Tien winkels erbij: een storing stopt na drie fouten, één slecht adres houdt de rest niet op."""
    extra = (("winkelfunctie", 60, "Leegstand"),) * 10
    test_winkel_zonder_bedrijf_komt_vanzelf_in_beeld = test_met_een_bedrijf_erin_blijft_de_score = None
    test_dertig_dagen_geldig = test_uit_zonder_sleutel_in_de_testomgeving_en_als_het_geld_kost = None

    def test_kvk_plat_een_poging_per_dag_en_geen_punten(self):
        nep = NepKvk(0, fout="KVK gaf HTTP 500")
        top = self.bouw(nep)
        for dag in (1, 2):
            self.ronde(top)
            self.assertEqual(len(nep.gevraagd), dag * kvk_controle.STIL_NA)
            self.t += 86400
        self.assertEqual(len(set(nep.gevraagd)), 6)   # de tweede dag andere panden dan de eerste

    def test_een_slecht_adres_houdt_de_rest_niet_op(self):
        nep = NepKvk(0)
        goed = nep.zoek
        nep.zoek = lambda p, s: (antwoord(0, fout="afgekeurd")["resultaat"] if p["bag_pand_id"] == self.winkel and not
                                 nep.gevraagd.append(p["bag_pand_id"]) else goed(p, s))
        self.ronde(self.bouw(nep))
        self.assertEqual(len(nep.gevraagd), 12)


class GeenHandwerk(unittest.TestCase):
    """Ayman: "haal de gehele handmatigheid weg"."""

    def test_geen_knop_geen_datum_en_geen_adres_om_leegstand_in_te_vullen(self):
        pagina = (BASIS / "design" / "index.html").read_text(encoding="utf-8")
        for woord in ("/api/leegstand", "Leegstand bevestigd", "na een bezoek", 'type="date"'):
            self.assertNotIn(woord, pagina)
        self.assertNotIn("/api/leegstand", (BASIS / "serve.py").read_text(encoding="utf-8"))

    def test_de_pagina_zegt_wat_er_gecontroleerd_is(self):
        pagina = (BASIS / "design" / "index.html").read_text(encoding="utf-8")
        self.assertIn(leegstand.GEEN_DETAIL, pagina)
        self.assertNotIn("leegstand niet bevestigd; de BAG toont", pagina)


if __name__ == "__main__":
    unittest.main()

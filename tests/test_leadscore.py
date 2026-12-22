"""
De leadscore van Levrai (aangescherpte acquisitiecriteria, december 2026): locaties, uitsluitingen, de acht
onderdelen met hun trappen, klassen en betrouwbaarheid, op handgemaakte panden.
"""
import copy
import unittest

import cbs_gemeenten
import selectie


def cfg():
    return copy.deepcopy(selectie.load_config())


def pand(**w):
    p = {"bag_pand_id": "0000100000000001", "totale_oppervlakte": 120.0, "bouwjaar": 1930, "aantal_vbo": 1,
         "aantal_adressen": 1, "aantal_per_functie": {"woon": 1}, "gebruiksdoelen": ["woonfunctie"],
         "pandstatus": "Pand in gebruik", "woonplaats": "Haarlem", "gemeentecode": "0392",
         "vbo_statussen": ["Verblijfsobject in gebruik"], "energielabel": "G", "datapeildatum": "2026-11-01"}
    p.update(w)
    return p


def regel(p, sleutel, c=None):
    return next(r for r in selectie.criteria(p, c or cfg()) if r["sleutel"] == sleutel)


class Locatie(unittest.TestCase):
    """Deel 1: alleen de genoemde steden; dorpen in dezelfde gemeente niet."""

    def test_de_21_steden(self):
        l = cfg()["locaties"]
        self.assertEqual([x["woonplaats"] for x in l["hoogste"]],
                         ["Amsterdam", "Rotterdam", "'s-Gravenhage", "Utrecht", "Haarlem", "Leiden", "Delft",
                          "Eindhoven", "Breda", "Wassenaar"])
        self.assertEqual([x["woonplaats"] for x in l["secundair"]],
                         ["Dordrecht", "Schiedam", "Amstelveen", "Amersfoort", "Arnhem", "Nijmegen", "Tilburg",
                          "Hilversum", "Maastricht", "Groningen", "'s-Hertogenbosch"])
        codes = [x["gemeentecode"] for r in l.values() for x in r]
        self.assertEqual(len(set(codes)), 21)

    def test_codes_horen_bij_de_gemeente(self):
        naam = {g["gemeentecode"]: g["gemeente"] for g in cbs_gemeenten.lees()}
        for rang in cfg()["locaties"].values():
            for l in rang:
                self.assertIn(l["woonplaats"], naam[l["gemeentecode"]])

    def test_prioriteit_en_punten(self):
        for plaats, code, rang, punten in (("Haarlem", "0392", "hoogste", 25), ("Arnhem", "0202", "secundair", 19),
                                           ("Apeldoorn", "0200", "", 0)):
            p = pand(woonplaats=plaats, gemeentecode=code)
            self.assertEqual(selectie.locatieprioriteit(p, cfg()), rang)
            self.assertEqual(regel(p, "locatie")["verdiend"], punten)
            self.assertEqual("locatie: buiten de steden van Levrai" in selectie.uitsluiten(p, cfg()), not rang)

    def test_dorp_in_dezelfde_gemeente_en_naamgenoot_vallen_af(self):
        for plaats, code in (("Hoek van Holland", "0599"), ("Vleuten", "0344"), ("Haarlem", "0200")):
            self.assertIn("locatie: buiten de steden van Levrai",
                          selectie.uitsluiten(pand(woonplaats=plaats, gemeentecode=code), cfg()))

    def test_zonder_gemeentecode_beslist_de_woonplaats(self):
        p = pand(woonplaats="Delft")
        del p["gemeentecode"]   # de WFS-route kent hem niet
        self.assertEqual(selectie.locatieprioriteit(p, cfg()), "hoogste")


class Uitsluiten(unittest.TestCase):
    """Deel 2 en 3."""

    def test_meer_dan_300_m2(self):
        self.assertEqual(selectie.uitsluiten(pand(totale_oppervlakte=300.0), cfg()), [])
        self.assertEqual(len(selectie.uitsluiten(pand(totale_oppervlakte=300.1), cfg())), 1)

    def test_geen_minimum_en_onbekend_sluit_niet_uit(self):
        for opp in (0, 1, 12):
            self.assertEqual(selectie.uitsluiten(pand(totale_oppervlakte=opp), cfg()), [], opp)

    def test_zonder_woonfunctie_alleen_als_het_leegstaat(self):
        winkel = {"gebruiksdoelen": ["winkelfunctie"], "aantal_per_functie": {"winkel": 1}}
        self.assertEqual(selectie.uitsluiten(pand(**winkel), cfg()), ["geen woonfunctie en niet leegstaand"])
        self.assertEqual(selectie.uitsluiten(pand(**winkel, pandstatus="Pand buiten gebruik"), cfg()), [])
        self.assertEqual(selectie.uitsluiten(pand(gebruiksdoelen=[], aantal_per_functie={}), cfg()), [])


class Criteria(unittest.TestCase):
    """Deel 3 t/m 7."""

    def test_acht_onderdelen_samen_100(self):
        regels = selectie.criteria(pand(), cfg())
        self.assertEqual([(r["sleutel"], r["max"]) for r in regels],
                         [("locatie", 25), ("leegstand", 20), ("eigendom", 15), ("renovatie", 15),
                          ("energielabel", 10), ("oppervlakte", 5), ("bouwjaar", 5), ("ontwikkeling", 5)])
        self.assertEqual(sum(r["max"] for r in regels), 100)
        self.assertEqual(cfg()["score"]["schaal_max"], 100)

    def test_bouwjaar_grenzen(self):
        for bj, punten in ((1944, 5), (1945, 4), (1969, 4), (1970, 3), (1990, 3), (1991, 0), (2020, 0)):
            self.assertEqual(regel(pand(bouwjaar=bj), "bouwjaar")["verdiend"], punten, bj)
        self.assertEqual(regel(pand(bouwjaar=0), "bouwjaar")["zekerheid"], "onbekend")

    def test_oppervlakte_grenzen(self):
        for opp, punten in ((2, 5), (150, 5), (150.5, 4), (200, 4), (250, 3), (250.5, 0), (300, 0)):
            self.assertEqual(regel(pand(totale_oppervlakte=opp), "oppervlakte")["verdiend"], punten, opp)
        for opp in (0, 1):   # 1 m² is de lege waarde van de BAG
            r = regel(pand(totale_oppervlakte=opp), "oppervlakte")
            self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (0, "onbekend", "inactief"))

    def test_energielabel_trappen(self):
        for label, punten in (("G", 10), ("F", 10), ("E", 8), ("D", 8), ("C", 0), ("A+++", 0)):
            r = regel(pand(energielabel=label), "energielabel")
            self.assertEqual((r["verdiend"], r["zekerheid"]), (punten, "geverifieerd"), label)
        r = regel(pand(energielabel=None), "energielabel")
        self.assertEqual((r["verdiend"], r["zekerheid"]), (0, "onbekend"))
        self.assertIn("nader onderzoeken", r["detail"])

    def test_leegstand_uit_de_bag_is_indicatief(self):
        r = regel(pand(pandstatus="Pand buiten gebruik"), "leegstand")
        self.assertEqual((r["verdiend"], r["zekerheid"]), (20, "indicatief"))
        r = regel(pand(vbo_statussen=["Verblijfsobject buiten gebruik"]), "leegstand")
        self.assertEqual(r["verdiend"], 20)
        r = regel(pand(), "leegstand")
        self.assertEqual((r["verdiend"], r["zekerheid"]), (0, "onbekend"))
        c = cfg()
        c["score"]["leegstand_bag_telt"] = False
        self.assertEqual(regel(pand(pandstatus="Pand buiten gebruik"), "leegstand", c)["verdiend"], 0)

    def test_renovatie_is_alleen_een_aanwijzing(self):
        r = regel(pand(), "renovatie")   # label G, 1930
        self.assertEqual((r["verdiend"], r["zekerheid"]), (11, "indicatief"))
        self.assertLess(r["verdiend"], r["max"])
        self.assertIn("onderhoud niet bekeken", r["detail"])
        for anders in ({"energielabel": "E"}, {"energielabel": None}, {"bouwjaar": 1970}, {"bouwjaar": 0}):
            r = regel(pand(**anders), "renovatie")
            self.assertEqual((r["verdiend"], r["zekerheid"]), (0, "onbekend"), anders)

    def test_ontwikkelpotentie_uit_de_bag(self):
        for w in ({"aantal_per_functie": {"woon": 1, "winkel": 1}},
                  {"aantal_per_functie": {"kantoor": 1}, "pandstatus": "Pand buiten gebruik"},
                  {"totale_oppervlakte": 151}):
            r = regel(pand(**w), "ontwikkeling")
            self.assertEqual((r["verdiend"], r["zekerheid"]), (5, "indicatief"), w)
            self.assertIn("indicatief", r["detail"])
        for w in ({}, {"totale_oppervlakte": 150}, {"totale_oppervlakte": 180, "aantal_vbo": 2, "aantal_per_functie": {"woon": 2}}):
            self.assertEqual(regel(pand(**w), "ontwikkeling")["zekerheid"], "onbekend", w)

    def test_eigendom_is_onbekend_tot_het_kadaster_antwoordt(self):
        r = regel(pand(), "eigendom")
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"], r["max"]), (0, "onbekend", "inactief", 15))

    def test_een_gewicht_uit_de_config_wordt_gelezen(self):
        c = cfg()
        c["score"]["locatie"]["hoogste"] = 7
        self.assertEqual(selectie.scoor(pand(), [], c)[0] - selectie.scoor(pand(), [], cfg())[0], 7 - 25)


class ScoreKlasseBetrouwbaarheid(unittest.TestCase):
    def verwerk(self, p):
        return selectie.verwerk_pand(p, cfg(), {}, "NL", p["datapeildatum"], None)

    def test_som_van_de_aangetoonde_criteria(self):
        # Haarlem 25 + aanwijzing renovatie 11 + label G 10 + 120 m² 5 + 1930 5 = 56: kandidaat, nog geen lead
        p = self.verwerk(pand())
        self.assertEqual((p["leadscore"], p["score100"], p["locatieprioriteit"]), (56, 56, "hoogste"))
        self.assertEqual((p["klasse"], p["klasse_actie"]), ("B", "Nader onderzoeken"))
        # geverifieerd: locatie 25, label 10, oppervlakte 5, bouwjaar 5 = 45 van 100
        self.assertEqual(p["betrouwbaarheid"], 45)
        self.assertFalse(p["handmatige_controle"])
        d = cfg()["drempels"]
        self.assertGreaterEqual(p["leadscore"], d["score_min_voor_werklijst"])
        self.assertLess(p["leadscore"], d["score_min_aanleveren"])

    def test_leeg_haalt_de_aanlevergrens_zonder_kadaster(self):
        p = self.verwerk(pand(pandstatus="Pand buiten gebruik"))
        self.assertEqual((p["leadscore"], p["klasse"]), (76, "A"))
        self.assertEqual(p["betrouwbaarheid"], 45)   # leegstand en renovatie zijn indicatief
        self.assertTrue(p["handmatige_controle"])

    def test_een_kandidaat_kan_met_eigendomsduur_de_grens_halen(self):
        # De kandidaatdrempel is de aanlevergrens min de hoogste trap voor eigendom.
        c = cfg()
        self.assertEqual(c["drempels"]["score_min_voor_werklijst"],
                         c["drempels"]["score_min_aanleveren"] - selectie.hoogste_punten(c["score"]["eigendom"]))

    def test_klassegrenzen(self):
        c = cfg()
        for score, k in ((100, "A+"), (85, "A+"), (84, "A"), (70, "A"), (69, "B"), (55, "B"), (54, "C"),
                         (40, "C"), (39, "D"), (0, "D")):
            self.assertEqual(selectie.klasse(score, c)[0], k, score)

    def test_werklijst_vraagt_geen_categorie_meer(self):
        p = self.verwerk(pand())
        self.assertEqual(p["categorieen"], [])
        lijst, n = selectie.werklijst([p], cfg(), "2026-11")
        self.assertEqual((len(lijst), n), (1, 1))


if __name__ == "__main__":
    unittest.main()

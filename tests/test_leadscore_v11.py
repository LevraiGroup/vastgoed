"""VA-108: de leadscore van Levrai-briefing v1.1 (0–100), klassen en betrouwbaarheid, op handgemaakte panden."""
import copy
import unittest

import selectie


def cfg():
    return copy.deepcopy(selectie.load_config())


def pand(**w):
    p = {"bag_pand_id": "0000100000000001", "totale_oppervlakte": 120.0, "bouwjaar": 1930, "aantal_vbo": 1,
         "aantal_adressen": 1, "aantal_per_functie": {"woon": 1}, "gebruiksdoelen": ["woonfunctie"],
         "pandstatus": "Pand in gebruik",
         "vbo_statussen": ["Verblijfsobject in gebruik"], "energielabel": "G", "datapeildatum": "2026-11-01"}
    p.update(w)
    return p


def regel(p, sleutel, c=None):
    return next(r for r in selectie.criteria(p, c or cfg()) if r["sleutel"] == sleutel)


class Criteria(unittest.TestCase):
    def test_negen_criteria_samen_100(self):
        regels = selectie.criteria(pand(), cfg())
        self.assertEqual([r["sleutel"] for r in regels],
                         ["woonfunctie", "leegstand", "energielabel", "bouwjaar", "eigendom", "oppervlakte",
                          "renovatie", "splitsing", "locatie"])
        self.assertEqual(sum(r["max"] for r in regels), 100)
        self.assertEqual(cfg()["score"]["schaal_max"], 100)

    def test_woonfunctie(self):
        self.assertEqual(regel(pand(), "woonfunctie")["verdiend"], 15)
        self.assertEqual(regel(pand(aantal_per_functie={"winkel": 1}), "woonfunctie")["verdiend"], 0)

    def test_bouwjaar_grenzen(self):
        for bj, punten in ((1944, 10), (1945, 8), (1969, 8), (1970, 5), (1990, 5), (1991, 0), (2020, 0)):
            self.assertEqual(regel(pand(bouwjaar=bj), "bouwjaar")["verdiend"], punten, bj)
        self.assertEqual(regel(pand(bouwjaar=0), "bouwjaar")["zekerheid"], "onbekend")

    def test_oppervlakte_hooguit_300(self):
        self.assertEqual(regel(pand(totale_oppervlakte=300.0), "oppervlakte")["verdiend"], 5)
        self.assertEqual(regel(pand(totale_oppervlakte=300.1), "oppervlakte")["verdiend"], 0)
        r = regel(pand(totale_oppervlakte=0), "oppervlakte")
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (0, "onbekend", "inactief"))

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

    def test_courante_locatie_alleen_als_de_gemeente_bekend_is(self):
        self.assertEqual(regel(pand(courante_locatie=True), "locatie")["verdiend"], 10)
        r = regel(pand(courante_locatie=False), "locatie")
        self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (0, "indicatief", "niet"))
        self.assertEqual(regel(pand(), "locatie")["zekerheid"], "onbekend")

    def test_zonder_bron_onbekend_en_0(self):
        for s in ("eigendom", "renovatie", "splitsing"):
            r = regel(pand(), s)
            self.assertEqual((r["verdiend"], r["zekerheid"], r["status"]), (0, "onbekend", "inactief"), s)

    def test_een_gewicht_uit_de_config_wordt_gelezen(self):
        c = cfg()
        c["score"]["woonfunctie"] = 7
        self.assertEqual(selectie.scoor(pand(), [], c)[0] - selectie.scoor(pand(), [], cfg())[0], 7 - 15)


class ScoreKlasseBetrouwbaarheid(unittest.TestCase):
    def verwerk(self, p, groot=None):
        return selectie.verwerk_pand(p, cfg(), {}, "NL", p["datapeildatum"], None, groot)

    def test_som_van_de_aangetoonde_criteria(self):
        # woon 15 + label G 10 + bouwjaar 1930 10 + 120 m² 5 = 40
        p = self.verwerk(pand())
        self.assertEqual(p["leadscore"], 40)
        self.assertEqual(p["score100"], 40)
        self.assertEqual((p["klasse"], p["klasse_actie"]), ("C", "Opslaan in database"))
        # geverifieerd: woon 15, label 10, bouwjaar 10, oppervlakte 5 = 40 van 100
        self.assertEqual(p["betrouwbaarheid"], 40)
        self.assertFalse(p["handmatige_controle"])

    def test_leeg_in_grote_gemeente_is_a_met_handmatige_controle(self):
        p = self.verwerk(pand(pandstatus="Pand buiten gebruik", gemeentecode="0363"), groot={"0363"})
        self.assertEqual(p["leadscore"], 70)
        self.assertEqual(p["klasse"], "A")
        self.assertEqual(p["betrouwbaarheid"], 40)  # leegstand en locatie zijn indicatief
        self.assertTrue(p["handmatige_controle"])

    def test_klassegrenzen(self):
        c = cfg()
        for score, k in ((100, "A+"), (85, "A+"), (84, "A"), (70, "A"), (69, "B"), (55, "B"), (54, "C"),
                         (40, "C"), (39, "D"), (0, "D")):
            self.assertEqual(selectie.klasse(score, c)[0], k, score)

    def test_onbekende_oppervlakte_sluit_niet_uit(self):
        p = self.verwerk(pand(totale_oppervlakte=0))
        self.assertNotIn("geen oppervlakte bekend", p["uitsluitredenen"])

    def test_werklijst_vraagt_geen_categorie_meer(self):
        c = cfg()
        p = self.verwerk(pand())
        self.assertEqual(p["categorieen"], [])
        lijst, n = selectie.werklijst([p], c, "2026-11")
        self.assertEqual((len(lijst), n), (1, 1))


if __name__ == "__main__":
    unittest.main()

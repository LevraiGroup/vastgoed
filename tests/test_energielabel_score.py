"""VA-101/VA-108: het energielabel in de score (F/G 10, D/E 8, beter 0; geen label is onbekend), en telt_mee_vanaf."""
import copy
import unittest

import selectie


def cfg(telt_mee=True, vanaf=""):
    c = copy.deepcopy(selectie.load_config())
    c["bronnen"]["energielabel"]["telt_mee"] = telt_mee
    c["bronnen"]["energielabel"]["telt_mee_vanaf"] = vanaf
    return c


def pand(label, peil="2026-12-01"):
    return {"energielabel": label, "datapeildatum": peil}


class EnergielabelPunten(unittest.TestCase):
    def test_d_t_m_g_krijgen_de_punten(self):
        for label, verwacht in (("D", 8), ("E", 8), ("F", 10), ("G", 10)):   # Levrai deel 6: hoog en zeer hoog
            punten, zekerheid, _ = selectie._energielabel(pand(label), cfg())
            self.assertEqual((punten, zekerheid), (verwacht, "geverifieerd"), label)

    def test_a_tot_c_krijgen_niets(self):
        for label in ("A+++", "A", "B", "C"):
            punten, zekerheid, _ = selectie._energielabel(pand(label), cfg())
            self.assertEqual((punten, zekerheid), (0, "geverifieerd"), label)

    def test_geen_label_is_onbekend(self):
        punten, zekerheid, uitleg = selectie._energielabel(pand(None), cfg())
        self.assertEqual((punten, zekerheid), (0, "onbekend"))
        self.assertIn("nader onderzoeken", uitleg)

    def test_bron_niet_gedraaid_is_onbekend(self):
        self.assertEqual(selectie._energielabel({"datapeildatum": "2026-12-01"}, cfg())[:2], (0, "onbekend"))

    def test_telt_mee_uit_verschuift_niets(self):
        punten, zekerheid, uitleg = selectie._energielabel(pand("G"), cfg(telt_mee=False))
        self.assertEqual((punten, zekerheid), (0, "onbekend"))
        self.assertIn("telt nog niet mee", uitleg)

    def test_schaal_max_is_100(self):
        self.assertEqual(selectie.load_config()["score"]["schaal_max"], 100)


class TeltMeeVanaf(unittest.TestCase):
    def test_voor_de_ingangsmaand_telt_het_niet(self):
        punten, _, uitleg = selectie._energielabel(pand("G", "2026-11-01"), cfg(vanaf="2026-12"))
        self.assertEqual(punten, 0)
        self.assertIn("telt mee vanaf december 2026", uitleg)

    def test_vanaf_de_ingangsmaand_telt_het(self):
        for peil in ("2026-12-01", "2027-01-01"):
            self.assertEqual(selectie._energielabel(pand("G", peil), cfg(vanaf="2026-12"))[0], 10, peil)

    def test_leeg_telt_meteen(self):
        self.assertEqual(selectie._energielabel(pand("F", "2026-11-01"), cfg(vanaf=""))[0], 10)

    def test_verkeerde_maand_stopt(self):
        with self.assertRaises(ValueError):
            selectie._energielabel(pand("F"), cfg(vanaf="december"))

    def test_de_gecommitte_config_telt_meteen(self):
        # Ayman 2026-12-08 koos de v1.1-score meteen (VA-108); "2026-12" is daarmee vervallen.
        self.assertEqual(selectie.telt_mee_vanaf(selectie.load_config()), "")


if __name__ == "__main__":
    unittest.main()

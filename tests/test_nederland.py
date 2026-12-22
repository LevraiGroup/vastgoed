"""
VA-37: de landelijke werklijst, alleen in de steden van Levrai (config.yaml, locaties), beste eerst en zonder
vast deel per groep, en de 'beste N' zonder alles vast te houden. Alleen standaardbibliotheek, geen data nodig.
"""
import copy
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import nederland  # noqa: E402
import selectie  # noqa: E402

MAAND = "2026-11"


def pand(i, score):
    return {"bag_pand_id": f"{i:016d}", "leadscore": score}


class Beste(unittest.TestCase):
    def test_gelijk_aan_sorteren(self):
        rng = random.Random(7)
        panden = [pand(i, rng.randint(0, 20)) for i in range(3000)]
        for sleutel in (selectie.mastervolgorde, selectie.werklijstvolgorde(MAAND)):
            with self.subTest(sleutel=sleutel):
                b = nederland.Beste(25, sleutel)
                for p in panden:
                    b.voeg_toe(copy.copy(p))
                self.assertEqual([p["bag_pand_id"] for p in b.lijst()],
                                 [p["bag_pand_id"] for p in sorted(panden, key=sleutel)[:25]])

    def test_nul(self):
        b = nederland.Beste(0, selectie.mastervolgorde)
        b.voeg_toe(pand(1, 9))
        self.assertEqual(b.lijst(), [])


class Kiezen(unittest.TestCase):
    def test_nederland_uit_config(self):
        self.assertTrue(nederland.is_nederland({"doelgebied": {"nederland": True}}))
        self.assertFalse(nederland.is_nederland({"doelgebied": {"steden": ["Delft"]}}))
        # VA-39: de gecommitte config.yaml kiest Nederland, want elke push deployt het dashboard en
        # Levrai hoort het land te zien (Ayman, 2026-11-08). Delft blijft de regressiebasis: die
        # tests kiezen Delft zelf (verwerk(["Delft"], ...) of een config met nederland: false).
        self.assertTrue(nederland.is_nederland(selectie.load_config()))


class DraaiMetStub(unittest.TestCase):
    """VA-37 crit. 3 en 7: draai() op een nagemaakte stroom, uitvoer in een tijdelijke map."""

    def setUp(self):
        import tempfile, types
        from unittest import mock
        import run_proef
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.map = Path(self.tmp.name)
        (self.map / "uit").mkdir()
        (self.map / "data").mkdir()
        snap = types.SimpleNamespace(pad=self.map / "snap.sqlite", ophaaldatum="2026-11-01", landelijk=True,
                                     omschrijving=lambda: "stub")
        self.run_proef = run_proef
        mock.patch.object(nederland, "nieuwste_snapshot", lambda cfg, keuze: snap).start()
        self.addCleanup(mock.patch.stopall)
        self.cfg = selectie.load_config()
        self.cfg["doelgebied"]["nederland"] = True
        self.steden = [(s["woonplaats"], s["gemeentecode"], s["prioriteit"]) for s in nederland.steden(self.cfg)]

    def stroom(self, steden, score=60):
        def maak(*a, **k):
            for i, (plaats, code, rang) in enumerate(steden):
                # Elke gemeente krijgt een pand met dezelfde laatste 8 cijfers: LEV-DE-… zou botsen.
                yield {"bag_pand_id": f"{code}100000{i % 7:06d}", "gemeentecode": code, "aantal_vbo": 1,
                       "uitsluitredenen": [], "uitgesloten": False, "categorieen": ["A"],
                       "leadscore": score(rang) if callable(score) else score, "locatieprioriteit": rang,
                       "hoofdadres": "", "woonplaats": plaats, "opp_per_functie": {}, "aantal_per_functie": {}}
        return maak

    def draai(self, steden, **k):
        from unittest import mock
        with mock.patch.object(selectie, "stroom_panden", self.stroom(steden, **k)):
            return nederland.draai(self.cfg, None, self.run_proef.KOLOMMEN, self.run_proef.csv_rij,
                                   self.map / "uit", self.map / "data",
                                   register_bestand=self.map / "register.csv")

    def test_21_steden(self):
        self.assertEqual([r for _, _, r in self.steden], ["hoogste"] * 10 + ["secundair"] * 11)

    def test_beste_eerst_zonder_vast_deel(self):
        import csv, json
        self.cfg["drempels"]["werklijst_max"] = 12
        self.assertEqual(self.draai(self.steden, score=lambda r: 61 if r == "hoogste" else 55), 0)
        with open(self.map / "uit" / "werklijst_nederland_2026-11.csv", encoding="utf-8-sig") as fh:
            rijen = list(csv.DictReader(fh, delimiter=";"))
        self.assertEqual([r["locatieprioriteit"] for r in rijen], ["hoogste"] * 10 + ["secundair"] * 2)
        t = json.loads((self.map / "data" / "panden_nederland.json").read_text(encoding="utf-8"))["totalen"]
        self.assertEqual({k: t[k] for k in ("geschikt", "geschikt_hoogste", "geschikt_secundair", "werklijst",
                                            "werklijst_hoogste", "werklijst_secundair", "steden_hoogste",
                                            "steden_secundair", "drempel", "aanleveren")},
                         {"geschikt": 21, "geschikt_hoogste": 10, "geschikt_secundair": 11, "werklijst": 12,
                          "werklijst_hoogste": 10, "werklijst_secundair": 2, "steden_hoogste": 10,
                          "steden_secundair": 11, "drempel": 55, "aanleveren": 70})
        # Een secundaire stad met meer punten gaat voor: er is geen voorrang buiten de score om.
        (self.map / "register.csv").unlink()
        self.assertEqual(self.draai(self.steden, score=lambda r: 60 if r == "hoogste" else 71), 0)
        with open(self.map / "uit" / "werklijst_nederland_2026-11.csv", encoding="utf-8-sig") as fh:
            self.assertEqual([r["locatieprioriteit"] for r in csv.DictReader(fh, delimiter=";")],
                             ["secundair"] * 11 + ["hoogste"])

    def test_lead_ids_uniek_en_beide_groepen(self):
        import csv
        self.assertEqual(self.draai(self.steden), 0)
        with open(self.map / "uit" / "mastervoorraad_nederland.csv", encoding="utf-8-sig") as fh:
            rijen = list(csv.DictReader(fh, delimiter=";"))
        ids = [r["lead_id"] for r in rijen]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(i.startswith("LEV-NL-") and len(i) == 7 + 16 for i in ids))
        self.assertEqual({r[nederland.PRIORITEIT] for r in rijen}, {"hoogste", "secundair"})

    def test_csvs_zeggen_ja_nee(self):
        # VA-79: ook de landelijke CSV's schrijven nooit True/False in de ja/nee-kolommen.
        import csv
        self.assertEqual(self.draai(self.steden), 0)
        for naam in ("mastervoorraad_nederland.csv", "werklijst_nederland_2026-11.csv",
                     "proefresultaat_20_nederland.csv"):
            with open(self.map / "uit" / naam, encoding="utf-8-sig") as fh:
                rijen = list(csv.DictReader(fh, delimiter=";"))
            self.assertTrue(rijen, naam)
            for kolom in selectie.JANEE_KOLOMMEN:
                self.assertEqual({r[kolom] for r in rijen}, {"nee"}, (naam, kolom))

    def test_ontbrekende_stad_schrijft_niets(self):
        with self.assertRaises(nederland.NederlandFout) as fout:
            self.draai(self.steden[1:])
        self.assertIn(f"{self.steden[0][0]} ({self.steden[0][1]})", str(fout.exception))
        self.assertEqual(list((self.map / "uit").iterdir()) + list((self.map / "data").iterdir()), [])


if __name__ == "__main__":
    unittest.main()

"""
VA-112 (Ayman 12-10): de gedeelde top 20 op de server. top20.py en GET /api/top in serve.py.
Gemaakte werklijsten in een tijdelijke map; nooit output/ of data/ van het project. Alleen localhost.
"""
import http.client
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bewaard  # noqa: E402
import serve  # noqa: E402
import top20  # noqa: E402
from test_serve import GEHEIM, Server  # noqa: E402

BASIS = Path(__file__).resolve().parent.parent
KOP = "lead_id;bag_pand_id;hoofdadres;woonplaats;leadscore;klasse;datapeildatum;bag_viewer_url"
CONFIG = """
doelgebied:
  steden: ["Delft"]
  nederland: true
drempels:
  score_min_voor_werklijst: 40
  score_min_aanleveren: {aanleveren}
score:
  formule: {formule}
  formule_vanaf: "{vanaf}"
werklijst:
  verberg_dagen: 30
  top_grootte: {grootte}
  top_per_dag: {per_dag}
"""


def utc(*a) -> float:
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def pid(n: int) -> str:
    return f"0363100000{n:06d}"


def schrijf_werklijst(output: Path, maand: str, scores: list[int], start: int = 1) -> list[str]:
    """Een werklijst-CSV zoals nederland.py hem schrijft: ; gescheiden, UTF-8 met BOM. Geeft de ids in bestandsvolgorde."""
    ids, rijen = [], [KOP]
    for i, s in enumerate(scores, start=start):
        ids.append(pid(i))
        rijen.append(f"LEV-NL-{pid(i)};{pid(i)};Straat {i}, 1000AA Amsterdam;Amsterdam;{s};C;{maand}-01;https://x/{pid(i)}")
    (output / f"werklijst_nederland_{maand}.csv").write_text("\n".join(rijen) + "\n", encoding="utf-8-sig")
    return ids


class Klok:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Basis(unittest.TestCase):
    grootte, per_dag = 20, 20
    aanleveren = 40   # gelijk aan de drempel: elke kandidaat is hier een lead (de route via het Kadaster: test_eigendom)

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.map = Path(t.name)
        self.output = self.map / "output"
        self.output.mkdir()
        self.volume = self.map / "volume"
        self.volume.mkdir()
        self.config = self.map / "config.yaml"
        self.schrijf_config()
        self.klok = Klok(utc(2026, 12, 10, 9, 0))   # 10:00 in Amsterdam
        self.bw = bewaard.Opslag(self.volume / "bewaard.json")

    def schrijf_config(self, formule="proef-1", vanaf=""):
        self.config.write_text(CONFIG.format(grootte=self.grootte, per_dag=self.per_dag, aanleveren=self.aanleveren,
                                             formule=formule, vanaf=vanaf), encoding="utf-8")

    def top(self) -> top20.Top:
        """Een nieuwe Top op hetzelfde volume, zoals na een redeploy."""
        return top20.Top(self.volume / top20.BESTAND, self.bw, self.config, self.output, klok=self.klok)

    def zet(self, id_, stand, sinds="2026-12-10T09:00:00.000Z"):
        self.bw.wijzig([{"id": id_, "waarde": {"stand": stand, "sinds": sinds}}])

    def wis(self, id_):
        self.bw.wijzig([{"id": id_, "waarde": None}])


class EersteVulling(Basis):
    def test_de_20_besten_in_scorevolgorde_en_de_werklijst_bij_gelijke_score(self):
        scores = [50] * 10 + [70, 60] + [50] * 18 + [30, 90]   # 32 leads; 30 haalt de drempel niet
        ids = schrijf_werklijst(self.output, "2026-11", scores)
        s = self.top().stand()
        verwacht = [ids[31], ids[10], ids[11]] + ids[0:10] + ids[12:19]
        self.assertEqual(s["ids"], verwacht)
        self.assertEqual(len(s["ids"]), 20)
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (20, 0))
        self.assertEqual([r["leadscore"] for r in s["top"]][:3], [90, 70, 60])
        self.assertEqual(s["top"][0]["hoofdadres"], "Straat 32, 1000AA Amsterdam")
        self.assertTrue(all(r["in_werklijst"] for r in s["top"]))
        self.assertEqual((s["dag"], s["maand"], s["grootte"], s["per_dag"]), ("2026-12-10", "2026-11", 20, 20))

    def test_onder_de_drempel_en_al_behandeld_komt_er_niet_in(self):
        ids = schrijf_werklijst(self.output, "2026-11", [80, 39, 60, 50])
        self.zet(ids[0], "bewaard")
        self.zet(ids[3], "verborgen")
        s = self.top().stand()
        self.assertEqual(s["ids"], [ids[2]])
        self.assertEqual(s["binnen_vandaag"], 1)

    def test_zonder_werklijst_een_lege_top(self):
        s = self.top().stand()
        self.assertEqual((s["ids"], s["nog_vandaag"], s["maand"]), ([], 20, ""))


class Behandelen(Basis):
    grootte, per_dag = 3, 5

    def test_bewaren_en_verbergen_laten_de_volgende_opschuiven(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90, 80, 70, 60, 50, 45, 44])
        t = self.top()
        self.assertEqual(t.stand()["ids"], ids[0:3])
        self.zet(ids[1], "bewaard")
        s = t.stand()
        self.assertEqual(s["ids"], [ids[0], ids[2], ids[3]])
        self.zet(ids[0], "verborgen")
        s = t.stand()
        self.assertEqual(s["ids"], [ids[2], ids[3], ids[4]])
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (5, 0))

    def test_een_betere_lead_die_later_komt_duwt_er_geen_uit(self):
        ids = schrijf_werklijst(self.output, "2026-11", [60, 55, 50, 45])
        t = self.top()
        self.assertEqual(t.stand()["ids"], ids[0:3])
        nieuw = schrijf_werklijst(self.output, "2026-12", [99, 98, 97], start=100)   # nieuwe maandrun, betere leads
        s = t.stand()
        self.assertEqual(s["ids"], ids[0:3])   # N7: blijft tot behandeld
        self.assertFalse(any(r["in_werklijst"] for r in s["top"]))
        self.assertEqual(s["top"][0]["hoofdadres"], "Straat 1, 1000AA Amsterdam")   # criterium 5: nog te tonen
        self.zet(ids[0], "bewaard")
        self.assertEqual(t.stand()["ids"], [nieuw[0], ids[1], ids[2]])   # de vrije plaats: de beste van nu

    def test_ongedaan_maken_geeft_de_binnenkomst_niet_terug(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90, 80, 70, 60, 50, 40, 40])
        t = self.top()
        t.stand()                                    # 3 binnen
        self.zet(ids[0], "bewaard")
        self.assertEqual(t.stand()["binnen_vandaag"], 4)
        self.wis(ids[0])                             # Bewaar ongedaan
        s = t.stand()
        self.assertEqual(s["binnen_vandaag"], 4)     # de teller zakt niet
        self.assertNotIn(ids[0], s["ids"])           # en hij duwt er niemand uit

    def test_de_volgorde_volgt_de_huidige_leadscore(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90, 80, 70, 60])
        t = self.top()
        t.stand()
        schrijf_werklijst(self.output, "2026-11", [90, 80, 95, 60])   # verrijking: de derde stijgt (N6)
        s = t.stand()
        self.assertEqual(s["ids"], [ids[2], ids[0], ids[1]])
        self.assertEqual(s["top"][0]["leadscore"], 95)


class PerDag(Basis):
    grootte, per_dag = 20, 20

    def test_de_21ste_binnenkomst_van_een_dag_wordt_geweigerd(self):
        ids = schrijf_werklijst(self.output, "2026-11", list(range(100, 70, -1)))   # 30 leads
        t = self.top()
        self.assertEqual(t.stand()["ids"], ids[0:20])
        self.zet(ids[0], "bewaard")
        s = t.stand()
        self.assertEqual(s["ids"], ids[1:20])        # 19: de plaats blijft leeg
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (20, 0))

    def test_middernacht_in_amsterdam(self):
        ids = schrijf_werklijst(self.output, "2026-11", list(range(100, 70, -1)))
        self.klok.t = utc(2026, 12, 10, 22, 59, 59)   # 23:59:59 in Amsterdam (wintertijd, UTC+1)
        t = self.top()
        t.stand()
        self.zet(ids[0], "bewaard")
        s = t.stand()
        self.assertEqual((len(s["ids"]), s["dag"]), (19, "2026-12-10"))
        self.klok.t = utc(2026, 12, 10, 23, 0, 0)      # 00:00 in Amsterdam, nog 10 december in UTC
        s = t.stand()
        self.assertEqual(s["dag"], "2026-12-11")
        self.assertEqual(s["ids"], ids[1:21])
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (1, 19))

    def test_zomertijd_middernacht(self):
        schrijf_werklijst(self.output, "2026-11", [90])
        self.klok.t = utc(2026, 7, 1, 21, 59, 59)
        self.assertEqual(self.top().stand()["dag"], "2026-07-01")
        self.klok.t = utc(2026, 7, 1, 22, 0, 0)
        self.assertEqual(self.top().stand()["dag"], "2026-07-02")


class VerlopenVerberg(Basis):
    grootte, per_dag = 2, 20

    def test_een_verlopen_verberg_is_weer_onbehandeld(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90, 80, 70])
        self.zet(ids[0], "verborgen", sinds="2026-11-10T09:00:01.000Z")   # 30 dagen min 1 s geleden
        t = self.top()
        self.assertEqual(t.stand()["ids"], [ids[1], ids[2]])
        self.zet(ids[1], "bewaard")
        self.klok.t = utc(2026, 12, 10, 9, 0, 1)      # nu precies 30 dagen: verlopen (N4, VA-97)
        s = t.stand()
        self.assertEqual(s["ids"], [ids[0], ids[2]])

    def test_verborgen_zonder_bruikbare_datum_telt_als_verborgen(self):
        for sinds in ("", "gisteren", "2027-01-01T00:00:00Z"):
            with self.subTest(sinds=sinds):
                self.assertTrue(top20.behandeld({"stand": "verborgen", "sinds": sinds}, self.klok(), 30))
        self.assertFalse(top20.behandeld(None, self.klok(), 30))
        self.assertFalse(top20.behandeld({"stand": "iets"}, self.klok(), 30))


class Redeploy(Basis):
    grootte, per_dag = 3, 4

    def test_top_en_teller_blijven_na_een_redeploy(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90, 80, 70, 60, 50, 40])
        self.top().stand()
        self.zet(ids[0], "bewaard")
        self.assertEqual(self.top().stand()["ids"], ids[1:4])   # een nieuwe Top, hetzelfde volume
        self.zet(ids[1], "bewaard")
        s = self.top().stand()                                   # nog een redeploy: teller 4 van 4
        self.assertEqual(s["ids"], ids[2:4])
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (4, 0))
        op_schijf = json.loads((self.volume / top20.BESTAND).read_text(encoding="utf-8"))
        self.assertEqual(([r["id"] for r in op_schijf["top"]], op_schijf["binnen_vandaag"]), (ids[2:4], 4))
        self.assertFalse((self.volume / (top20.BESTAND + ".nieuw")).exists())

    def test_een_onbegrijpelijk_bestand_wordt_niet_overschreven(self):
        schrijf_werklijst(self.output, "2026-11", [90])
        (self.volume / top20.BESTAND).write_text('{"versie": 9}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.top().stand()
        self.assertEqual((self.volume / top20.BESTAND).read_text(encoding="utf-8"), '{"versie": 9}')


class AnderePuntentelling(Basis):
    grootte, per_dag = 3, 5

    def test_een_andere_formule_begint_opnieuw_en_de_teller_loopt_door(self):
        oud = schrijf_werklijst(self.output, "2026-11", [90, 80, 70])
        self.zet(oud[2], "bewaard")
        self.assertEqual(self.top().stand()["ids"], oud[0:2])
        nieuw = schrijf_werklijst(self.output, "2026-12", [66, 65, 64, 63], start=100)
        self.assertEqual(self.top().stand()["ids"], oud[0:2] + nieuw[0:1])   # zelfde telling: N7, de oude blijven
        self.schrijf_config("proef-2")
        s = self.top().stand()
        self.assertEqual(s["ids"], nieuw[0:2])                   # de oude eruit; vandaag was er nog plaats voor 2
        self.assertEqual((s["binnen_vandaag"], s["nog_vandaag"]), (5, 0))
        self.assertEqual(self.bw.alles()[oud[2]]["stand"], "bewaard")   # wat bewaard is, blijft bewaard
        self.assertEqual(self.top().stand()["ids"], nieuw[0:2])  # één keer, niet bij elke vraag

    def test_een_bestand_van_voor_de_formule_begint_ook_opnieuw(self):
        ids = schrijf_werklijst(self.output, "2026-11", [90])
        (self.volume / top20.BESTAND).write_text(json.dumps(
            {"versie": 1, "dag": "2026-12-09", "binnen_vandaag": 1,
             "top": [{"id": pid(900), "binnen": "2026-12-09", "lead": {"leadscore": 75}}]}), encoding="utf-8")
        self.assertEqual(self.top().stand()["ids"], ids)


class Doorschuiven(Basis):
    """2026-12-22: wie in zijn maand niet is onderzocht, komt daarna alsnog aan de beurt; elk pand staat maar in één lijst."""
    grootte, per_dag = 4, 20

    def setUp(self):
        super().setUp()
        self.okt = schrijf_werklijst(self.output, "2026-10", [99], start=300)          # een oudere puntentelling
        self.nov = schrijf_werklijst(self.output, "2026-11", [50, 90, 80, 39], start=100)
        self.dec = schrijf_werklijst(self.output, "2026-12", [60, 55], start=200)
        self.schrijf_config(vanaf="2026-11")

    def test_eerst_de_nieuwste_lijst_dan_de_vorige_en_nooit_van_voor_de_telling(self):
        s = self.top().stand()
        self.assertEqual(set(s["ids"]), {*self.dec, self.nov[1], self.nov[2]})   # 50 past niet meer, 39 haalt de drempel niet
        self.assertEqual(s["ids"], [self.nov[1], self.nov[2], *self.dec])        # in beeld: de hoogste score eerst
        self.assertEqual({r["id"]: r["in_werklijst"] for r in s["top"]},
                         {self.nov[1]: False, self.nov[2]: False, self.dec[0]: True, self.dec[1]: True})
        self.assertEqual(s["top"][0]["hoofdadres"], "Straat 101, 1000AA Amsterdam")
        self.assertEqual(s["maand"], "2026-12")
        self.zet(self.dec[0], "bewaard")
        self.assertIn(self.nov[0], self.top().stand()["ids"])
        for i in (*self.dec, *self.nov):
            self.zet(i, "bewaard")
        self.assertEqual(self.top().stand()["ids"], [])

    def test_wie_al_onderzocht_of_behandeld_was_schuift_niet_door(self):
        self.zet(self.nov[2], "verborgen", sinds="2026-10-01T09:00:00.000Z")   # verlopen, maar wel bekeken
        with mock.patch.object(top20.Top, "_eigendom", return_value=({}, {self.nov[1]}, True, {}, {})):
            self.assertEqual(self.top().stand()["ids"], [*self.dec, self.nov[0]])

    def test_antwoorden_onleesbaar_dan_schuift_er_niemand_door(self):
        with mock.patch.object(top20.Top, "_eigendom", return_value=({}, set(), False, {}, {})):
            self.assertEqual(self.top().stand()["ids"], [])

    def test_een_pand_in_twee_lijsten_telt_een_keer_met_de_nieuwste_gegevens(self):
        schrijf_werklijst(self.output, "2026-12", [45], start=101)   # ook in november, daar met 90
        s = self.top().stand()
        self.assertEqual([(r["id"], r["leadscore"]) for r in s["top"]], [(self.nov[2], 80), (self.nov[0], 50), (pid(101), 45)])

    def test_zonder_formule_vanaf_alleen_de_nieuwste(self):
        self.schrijf_config()
        self.assertEqual(self.top().stand()["ids"], self.dec)

    def test_een_nieuwe_lijst_wordt_gezien_zonder_herstart(self):
        t = self.top()
        t.stand()
        jan = schrijf_werklijst(self.output, "2027-01", [70], start=400)
        self.zet(self.dec[0], "bewaard")
        s = t.stand()
        self.assertEqual((s["maand"], jan[0] in s["ids"]), ("2027-01", True))


class Instellingen(unittest.TestCase):
    def test_formule_vanaf_is_een_maand_met_een_werklijst(self):
        vanaf = top20.lees_config(BASIS / "config.yaml")["formule_vanaf"]
        self.assertTrue((BASIS / "output" / f"werklijst_nederland_{vanaf}.csv").is_file(), vanaf)
        cfg = {"doelgebied": {"nederland": True}, "drempels": {"score_min_voor_werklijst": 40, "score_min_aanleveren": 70},
               "werklijst": {"verberg_dagen": 30, "top_grootte": 20, "top_per_dag": 20}}
        self.assertEqual(top20.instellingen(cfg)["formule_vanaf"], "")
        for fout in ("2026", "2026-13", "november"):
            with self.subTest(fout), self.assertRaisesRegex(top20.Fout, "formule_vanaf"):
                top20.instellingen({**cfg, "score": {"formule_vanaf": fout}})

    def test_het_echte_config_yaml(self):
        ins = top20.lees_config(BASIS / "config.yaml")
        self.assertEqual((ins["grootte"], ins["per_dag"], ins["drempel"], ins["aanleveren"]), (20, 20, 55, 70))
        self.assertTrue(ins["formule"])
        self.assertEqual(ins["gebied"], "nederland")

    def test_een_ontbrekende_of_foute_sleutel_wordt_genoemd(self):
        goed = {"doelgebied": {"nederland": True}, "drempels": {"score_min_voor_werklijst": 40, "score_min_aanleveren": 70},
                "werklijst": {"verberg_dagen": 30, "top_grootte": 20, "top_per_dag": 20}}
        for sleutel, waarde in (("top_grootte", None), ("top_per_dag", 0), ("top_per_dag", True), ("top_grootte", 2.0)):
            cfg = json.loads(json.dumps(goed))
            if waarde is None:
                del cfg["werklijst"][sleutel]
            else:
                cfg["werklijst"][sleutel] = waarde
            with self.subTest(sleutel=sleutel, waarde=waarde), self.assertRaisesRegex(top20.Fout, sleutel):
                top20.instellingen(cfg)
        del goed["drempels"]["score_min_aanleveren"]
        with self.assertRaisesRegex(top20.Fout, "score_min_aanleveren"):
            top20.instellingen(goed)

    def test_een_stad_als_gebied(self):
        cfg = {"doelgebied": {"steden": ["'s-Gravenhage"], "nederland": False},
               "drempels": {"score_min_voor_werklijst": 40, "score_min_aanleveren": 70},
               "werklijst": {"verberg_dagen": 30, "top_grootte": 20, "top_per_dag": 20}}
        self.assertEqual(top20.instellingen(cfg)["gebied"], "sgravenhage")

    def test_pad(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(top20.opslag_pad({"RAILWAY_VOLUME_MOUNT_PATH": t}, Path(t) / "app")[0],
                             (Path(t) / "top20.json").resolve())
            self.assertIsNone(top20.opslag_pad({}, Path(t))[0])
            self.assertIsNone(top20.opslag_pad({"VASTGOED_TOP": str(Path(t) / "x.json")}, Path(t))[0])


class Api(Server):
    """GET /api/top op een echte server: twee apparaten (twee sessies) zien dezelfde top."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.volume = Path(t.name)
        self.omgeving = {**GEHEIM, "RAILWAY_VOLUME_MOUNT_PATH": str(self.volume)}
        super().setUp()
        self.output = self.volume / "output"
        self.output.mkdir()
        self.ids = schrijf_werklijst(self.output, "2026-11", list(range(100, 75, -1)))
        self.server.top.output = self.output   # de server leest de gemaakte werklijst, niet die van het project

    def sessie(self):
        _, koppen, _ = self.inloggen()
        return self.cookie_uit(koppen)[0]

    def vraag_json(self, methode, pad, sessie=None, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=5)
        self.addCleanup(conn.close)
        k = {"Content-Type": "application/json"}
        if sessie:
            k["Cookie"] = f"{serve.COOKIE}={sessie}"
        conn.request(methode, pad, body=None if data is None else json.dumps(data), headers=k)
        r = conn.getresponse()
        return r.status, json.loads(r.read() or b"null")

    def test_twee_apparaten_dezelfde_top_en_bewaren_schuift_op(self):
        laptop, telefoon = self.sessie(), self.sessie()
        status, a = self.vraag_json("GET", "/api/top", laptop)
        self.assertEqual(status, 200)
        self.assertEqual(a["ids"], self.ids[0:20])
        self.assertEqual(a["nog_vandaag"], 0)
        self.assertEqual(self.vraag_json("GET", "/api/top", telefoon)[1]["ids"], a["ids"])
        status, _ = self.vraag_json("POST", "/api/panden", telefoon,
                                    {"wijzigingen": [{"id": self.ids[0], "waarde": {"stand": "bewaard"}}]})
        self.assertEqual(status, 200)
        self.assertEqual(self.vraag_json("GET", "/api/top", laptop)[1]["ids"], self.ids[1:20])
        self.assertTrue((self.volume / "top20.json").is_file())

    def test_zonder_inlog_niets(self):
        self.assertEqual(self.vraag_json("GET", "/api/top")[0], 401)
        self.assertFalse((self.volume / "top20.json").exists())


class ApiZonderOpslag(Server):
    def test_503(self):
        _, koppen, _ = self.inloggen()
        status, _, body = self.vraag("GET", "/api/top", cookie=self.cookie_uit(koppen)[0])
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body), {"fout": "geen opslag"})


if __name__ == "__main__":
    unittest.main()

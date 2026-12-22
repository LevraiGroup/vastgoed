"""
VA-114 (Ayman 12-10, "20 per dag, plafond €80"): wie in de top 20 komt, krijgt één keer vanzelf Kadaster Koopsom,
door betaald.py heen. topverrijking.py, top20.py en GET /api/top met een nep-Kadaster: geen sleutel, geen netwerk.
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import betaald  # noqa: E402
import bewaard  # noqa: E402
import eigendom  # noqa: E402
import serve  # noqa: E402
import top20  # noqa: E402
import topverrijking  # noqa: E402
from bronnen import koopsom  # noqa: E402
from test_serve import GEHEIM, Server  # noqa: E402
from test_top20 import Klok, pid, utc  # noqa: E402

BASIS = Path(__file__).resolve().parent.parent
SLEUTEL = "NEPSLEUTEL-top20-9b2d"   # mag nergens terugkomen
KOP = "lead_id;bag_pand_id;hoofdadres;woonplaats;leadscore;klasse;betrouwbaarheid;onbekende_criteria;datapeildatum;bag_viewer_url"
DONDERDAG = utc(2026, 12, 10, 9, 0)     # 10:00 Amsterdam, week 2026-W50
VRIJDAG = utc(2026, 12, 11, 9, 0)
MAANDAG = utc(2026, 12, 14, 9, 0)       # 2026-W51


def werklijst(output: Path, scores: list[int]) -> list[str]:
    rijen = [KOP] + [f"LEV-{pid(i)};{pid(i)};Straat {i}, 1011AB Amsterdam;Amsterdam;{s};C;40;"
                                f"{eigendom.LABEL} | Renovatiebehoefte;2026-11-01;https://x"
                     for i, s in enumerate(scores, start=1)]
    (output / "werklijst_nederland_2026-11.csv").write_text("\n".join(rijen) + "\n", encoding="utf-8-sig")
    return [pid(i) for i in range(1, len(scores) + 1)]


def kadaster_200(datum="19980301"):
    return 200, json.dumps({"Content": {"Data": [{"Geleverde producten": "200", "Straat": "Straat", "Huisnummer": "1",
                                                  "Toevoeging": "", "Plaats": "Amsterdam", "Datum": datum,
                                                  "Koopsom": 98765}]}}).encode()


class NepKadaster:
    """De HTTP-laag van bronnen/koopsom.py vervangen: telt calls, geeft een vaste reactie, kan wachten."""

    def __init__(self, reactie=None):
        self.reactie = reactie or kadaster_200()
        self.urls = []
        self.wacht = None   # threading.Event: de call blijft hangen tot hij gezet is

    def bron(self) -> betaald.Bron:
        def zoek(pand, sleutel):
            return koopsom.zoek_voor_bewaker(pand, sleutel, omgeving={}, http_get=self.http_get)
        return betaald.Bron(koopsom.aantal_bevragingen, zoek)

    def http_get(self, url, koppen, timeout):
        assert koppen["X-API-KEY"] == SLEUTEL
        self.urls.append(url)
        if self.wacht is not None:
            self.wacht.wait(5)
        return self.reactie


class Basis(unittest.TestCase):
    scores = list(range(90, 65, -1))   # 25 leads, allemaal boven de drempel
    limiet = None

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.map = Path(t.name)
        self.output = self.map / "output"
        self.output.mkdir()
        self.volume = self.map / "volume"
        self.volume.mkdir()
        self.config = BASIS / "config.yaml"   # de echte: prijs 45 cent, score, klassen, top 20 en 20 per dag
        self.ids = werklijst(self.output, self.scores)
        self.klok = Klok(DONDERDAG)
        self.nep = NepKadaster()
        self.log = []
        self.bw = bewaard.Opslag(self.volume / "bewaard.json")
        self.opnieuw()

    def opnieuw(self):
        """Bewaker, top en verrijker opnieuw opgebouwd op hetzelfde volume: een redeploy."""
        omg = {"KADASTER_KOOPSOM_KEY": SLEUTEL, "VASTGOED_GROOTBOEK": str(self.volume / "grootboek_betaald.json")}
        if self.limiet:
            omg["VASTGOED_WEEKLIMIET_CENT"] = str(self.limiet)
        self.bewaker = betaald.Bewaker(omg, self.config, self.output, BASIS, self.klok,
                                       bronnen={"kadaster_koopsom": self.nep.bron()}, log=self.log.append)
        self.top = top20.Top(self.volume / top20.BESTAND, self.bw, self.config, self.output, klok=self.klok,
                             antwoorden=self.bewaker.antwoorden, log=lambda *a, **k: self.log.append(a[0]))
        self.top.verrijker = topverrijking.Verrijker(self.bewaker, klok=self.klok, log=self.log.append, start=False)

    def ronde(self) -> dict:
        """Iemand opent de werklijst (GET /api/top), daarna doet de achtergrond zijn werk. Geeft de stand van vóór
        die aankopen, zoals de pagina hem kreeg."""
        s = self.top.stand()
        self.top.verrijker.werk_af()
        return s

    def posten(self):
        pad = self.volume / "grootboek_betaald.json"
        if not pad.exists():
            return []
        return [p for w in json.loads(pad.read_text("utf-8"))["weken"].values() for p in w]

    def bewaren(self, id_):
        self.bw.wijzig([{"id": id_, "waarde": {"stand": "bewaard", "sinds": "2026-12-10T09:00:00.000Z"}}])


class EenKeerPerLead(Basis):
    def test_de_20_van_de_top_gekocht_bewaard_en_verrijkt(self):
        s = self.top.stand()
        self.assertEqual(self.nep.urls, [])                        # /api/top wacht nooit op Kadaster
        self.assertEqual([r["verrijkt"] for r in s["top"]], [False] * 20)
        self.top.verrijker.werk_af()
        self.assertEqual(len(self.nep.urls), 20)
        self.assertEqual(sorted(p["bag_pand_id"] for p in self.posten()), sorted(self.ids[:20]))
        self.assertEqual({p["cent"] for p in self.posten()}, {45})
        s = self.ronde()
        self.assertEqual([r["verrijkt"] for r in s["top"]], [True] * 20)
        self.assertEqual(len(self.nep.urls), 20)                   # nooit opnieuw gekocht
        # VA-111: de verkoop van 1998 is 28 jaar geleden: +11 (trap 20 tot en met 30 jaar), geverifieerd
        self.assertEqual({(r["eigendom"]["verdiend"], r["eigendom"]["zekerheid"]) for r in s["top"]}, {(11, "geverifieerd")})
        self.assertEqual(s["top"][0]["leadscore"], 100)

    def test_nooit_voor_een_lead_buiten_de_top(self):
        self.ronde()
        gekocht = {p["bag_pand_id"] for p in self.posten()}
        self.assertTrue(gekocht.isdisjoint(self.ids[20:]))

    def test_een_lead_die_eruit_gaat_voor_de_aankoop_wordt_niet_gekocht(self):
        self.top.stand()                         # 20 in de wachtrij
        self.bewaren(self.ids[0])
        self.top.stand()                         # de top weet nu dat hij eruit is (en vandaag komt er niemand bij)
        self.top.verrijker.werk_af()
        gekocht = {p["bag_pand_id"] for p in self.posten()}
        self.assertNotIn(self.ids[0], gekocht)
        self.assertEqual(len(gekocht), 19)

    def test_een_logregel_per_aankoop_zonder_sleutel_of_koopsom(self):
        self.ronde()
        regels = [r for r in self.log if r.startswith("TOP20 VERRIJKT:")]
        self.assertEqual(len(regels), 20)
        self.assertIn(f"kadaster_koopsom {self.ids[0]} gekocht (45 cent)", regels[0])
        alles = "\n".join(self.log) + (self.volume / "grootboek_betaald.json").read_text("utf-8")
        self.assertNotIn(SLEUTEL, alles)
        self.assertNotIn("98765", alles)

    def test_na_een_redeploy_niet_opnieuw(self):
        self.ronde()
        self.opnieuw()
        self.ronde()
        self.assertEqual(len(self.nep.urls), 20)

    def test_al_met_de_knop_opgezocht_kost_niets(self):
        self.assertEqual(self.bewaker.zoek("kadaster_koopsom", self.ids[0])[0], 200)   # de knop in het pandvenster
        self.ronde()
        self.assertEqual(len(self.nep.urls), 20)                   # 1 met de knop + 19 vanzelf
        self.assertEqual(len(self.posten()), 20)


class HoogstensTwintigPerDag(Basis):
    scores = list(range(95, 45, -1))   # 50 leads

    def test_wie_vandaag_opschuift_na_de_20_komt_er_pas_morgen_in(self):
        self.ronde()
        for id_ in self.ids[:20]:
            self.bewaren(id_)
        self.ronde()
        self.assertEqual(len(self.nep.urls), 20)                   # de top is leeg, vandaag komt er niemand meer bij
        self.klok.t = VRIJDAG
        s = self.ronde()
        self.assertEqual((len(s["ids"]), s["in_onderzoek"], s["onderzoek_wacht"]), (6, 14, ""))   # 75 t/m 70; 69 t/m 56
        self.assertEqual(len(self.nep.urls), 40)                   # ook wie nog in onderzoek is, wordt opgezocht
        s = self.ronde()                                           # +11: 59 en hoger is nu 70 of meer
        self.assertEqual((len(s["ids"]), s["in_onderzoek"], s["nog_vandaag"]), (17, 0, 0))
        self.assertEqual(min(r["leadscore"] for r in s["top"]), 70)
        self.ronde()
        self.assertEqual(len(self.nep.urls), 40)                   # de drie afvallers maken vandaag geen nieuwe koop
        self.klok.t = VRIJDAG + 86400
        s = self.ronde()
        self.assertEqual((len(s["ids"]), s["in_onderzoek"]), (17, 1))   # morgen de laatste kandidaat boven de 55
        self.assertTrue(set(self.ids[37:40]).isdisjoint(p["bag_pand_id"] for p in self.posten()[40:]))


class Weekplafond(Basis):
    limiet = 200   # mag alleen lager (betaald.py): 4 x 45 = 180 past, de vijfde niet

    def test_vol_dan_niets_meer_nog_niet_verrijkt_en_de_nieuwe_week_verder(self):
        s = self.ronde()
        self.assertEqual(len(self.nep.urls), 4)
        self.assertEqual(sum(p["cent"] for p in self.posten()), 180)
        s = self.ronde()
        self.assertEqual(len(self.nep.urls), 4)                    # geen andere lead in de plaats
        self.assertEqual([r["verrijkt"] for r in s["top"]].count(False), 16)
        self.assertEqual(sum(1 for r in self.log if "weekplafond bereikt" in r), 1)
        self.assertEqual(s["onderzoek_wacht"], "week")
        self.klok.t = VRIJDAG
        self.ronde()
        self.assertEqual(len(self.nep.urls), 4)                    # nog dezelfde week
        self.klok.t = MAANDAG
        s = self.ronde()
        self.assertEqual(s["onderzoek_wacht"], "")
        self.assertEqual(len(self.nep.urls), 8)                    # de nieuwe week: de volgende vier
        self.assertEqual([r["verrijkt"] for r in self.top.stand()["top"]].count(True), 8)


class Mislukt(Basis):
    def test_een_fout_niet_bewaard_en_hoogstens_een_keer_per_dag_opnieuw(self):
        self.nep.reactie = (500, b"")
        self.ronde()
        self.assertEqual(len(self.nep.urls), 20)
        self.assertEqual(sum(p["cent"] for p in self.posten()), 900)   # verstuurd: de kosten blijven geteld
        s = self.ronde()
        self.assertEqual(len(self.nep.urls), 20)                   # vandaag niet nog eens
        self.assertEqual([r["verrijkt"] for r in s["top"]], [False] * 20)
        self.opnieuw()                                             # ook niet na een redeploy (het grootboek weet het)
        self.ronde()
        self.assertEqual(len(self.nep.urls), 20)
        self.nep.reactie = kadaster_200()
        self.klok.t = VRIJDAG
        s = self.ronde()
        self.assertEqual(len(self.nep.urls), 40)
        self.assertEqual([r["verrijkt"] for r in self.top.stand()["top"]], [True] * 20)

    def test_sleutel_geweigerd_zet_alles_stil_tot_morgen(self):
        self.nep.reactie = (401, b"")
        self.ronde()
        self.assertEqual(self.ronde()["onderzoek_wacht"], "morgen")
        self.assertEqual(len(self.nep.urls), 1)                    # niet nog 19 keer 45 cent voor dezelfde fout
        self.klok.t = VRIJDAG
        self.ronde()
        self.assertEqual(len(self.nep.urls), 2)

    def test_zonder_sleutel_niets_en_een_logregel(self):
        self.bewaker._omgeving = {k: v for k, v in self.bewaker._omgeving.items() if k != "KADASTER_KOOPSOM_KEY"}
        self.ronde()
        self.assertEqual(self.ronde()["onderzoek_wacht"], "uit")   # de pagina zegt dat opzoeken niet aan staat
        self.assertEqual((self.nep.urls, self.posten()), ([], []))
        self.assertEqual(sum(1 for r in self.log if "tot morgen stil" in r), 1)


class GeenVerkoopBekend(Basis):
    def test_404_is_bewaard_verrijkt_en_de_hoogste_trap(self):
        self.nep.reactie = (404, b"")
        s = self.ronde()
        s = self.ronde()
        self.assertEqual(len(self.nep.urls), 20)
        eerste = s["top"][0]
        self.assertTrue(eerste["verrijkt"])
        self.assertEqual((eerste["eigendom"]["verdiend"], eerste["eigendom"]["detail"]),
                         (15, "geen verkoop bekend sinds 1993 (Kadaster)"))


class Achtergrond(Basis):
    def test_de_top_komt_terwijl_kadaster_nog_niet_antwoordde(self):
        self.nep.wacht = threading.Event()
        self.top.verrijker = topverrijking.Verrijker(self.bewaker, klok=self.klok, log=self.log.append)   # met draad
        s = self.top.stand()                                       # komt meteen terug, de call hangt
        self.assertEqual(len(s["ids"]), 20)
        self.nep.wacht.set()
        klaar = threading.Event()

        def wacht_op_twintig():
            for _ in range(3000):   # hoogstens een minuut; klaar zodra het klopt (op een drukke machine duurt het langer)
                if len(self.posten()) == 20 and all(self.top.verrijker.verrijkt(i) for i in self.ids[:20]):
                    klaar.set()
                    return
                threading.Event().wait(0.02)
        wacht_op_twintig()
        self.assertTrue(klaar.is_set())
        self.assertEqual(len(self.nep.urls), 20)


class Api(Server):
    """GET /api/top op een echte server: elke lead heeft `verrijkt`."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.volume = Path(t.name)
        self.omgeving = {**GEHEIM, "RAILWAY_VOLUME_MOUNT_PATH": str(self.volume)}
        super().setUp()

    def test_verrijkt_staat_bij_elke_lead(self):
        _, koppen, _ = self.inloggen()
        status, _, body = self.vraag("GET", "/api/top", cookie=self.cookie_uit(koppen)[0])
        a = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(all(r["verrijkt"] is False for r in a["top"]))   # geen sleutel in de test: niets gekocht
        self.assertIsNotNone(self.server.top.verrijker)


if __name__ == "__main__":
    unittest.main()

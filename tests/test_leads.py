"""
Ayman 12-03: "een leadgeneratie erbij koppelen: aangeschreven, gebeld, geclosed ja/nee, stand van zaken opbrengsten".
leads.py (de opslag en de stand), /api/leads in serve.py en de pagina Leads in het dashboard. Alleen localhost.
"""
import http.client
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_dashboard as bd  # noqa: E402
import leads  # noqa: E402
import serve  # noqa: E402
from test_serve import GEHEIM, Server  # noqa: E402

PAND, PAND2 = "0344100000047367", "0363100012345678"
LEAD = {"aangeschreven": "2026-12-01", "gebeld": "2026-12-03", "uitkomst": "geclosed", "opbrengst_cent": 250050,
        "notitie": "Eigenaar wil verkopen", "hoofdadres": "Amsterdamsestraatweg 305, 3551CH Utrecht", "woonplaats": "Utrecht"}
KLOK = lambda: datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)  # noqa: E731


class Pad(unittest.TestCase):
    def test_volume_of_eigen_pad_nooit_de_app_map(self):
        app = Path(tempfile.gettempdir()) / "app"
        self.assertEqual(leads.opslag_pad({}, app)[0], None)
        self.assertEqual(leads.opslag_pad({"RAILWAY_VOLUME_MOUNT_PATH": "/data"}, app)[0], Path("/data/leads.json").resolve())
        self.assertEqual(leads.opslag_pad({"VASTGOED_LEADS": "/x/l.json"}, app)[0], Path("/x/l.json").resolve())
        self.assertIsNone(leads.opslag_pad({"VASTGOED_LEADS": str(app / "l.json")}, app)[0])


class Opslag(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.o = leads.Opslag(Path(t.name) / "leads.json", klok=KLOK)

    def test_zetten_lezen_wissen(self):
        self.assertEqual(self.o.alles(), {})
        uit = self.o.zet(PAND, LEAD)
        self.assertEqual(uit[PAND], {**LEAD, "bijgewerkt": "2026-12-03T10:00:00+00:00"})
        self.assertEqual(self.o.alles(), uit)
        self.assertEqual(self.o.zet(PAND, None), {})

    def test_een_lege_lead_wordt_niet_bewaard(self):
        self.assertEqual(self.o.zet(PAND, {"uitkomst": "open", "notitie": "  "}), {})

    def test_ongeldig(self):
        slecht = [{**LEAD, "uitkomst": "misschien"}, {**LEAD, "aangeschreven": "3-12-2026"},
                  {**LEAD, "gebeld": "2026-02-30"}, {**LEAD, "opbrengst_cent": -1}, {**LEAD, "opbrengst_cent": 1.5},
                  {**LEAD, "opbrengst_cent": True}, {**LEAD, "uitkomst": "open"},  # opbrengst zonder close
                  {**LEAD, "extra": 1}, {**LEAD, "notitie": "x" * 2001}, "tekst"]
        for w in slecht:
            with self.subTest(w=w), self.assertRaises(leads.Ongeldig):
                self.o.zet(PAND, w)
        with self.assertRaises(leads.Ongeldig):
            self.o.zet("123", LEAD)
        self.assertFalse(self.o.pad.exists())

    def test_stand_van_zaken(self):
        self.o.zet(PAND, LEAD)
        self.o.zet(PAND2, {"aangeschreven": "2026-12-02", "uitkomst": "afgewezen"})
        self.o.zet("0363100099999999", {"aangeschreven": "2026-12-02"})
        st = leads.stand(self.o.alles())
        self.assertEqual(st, {"leads": 3, "aangeschreven": 3, "gebeld": 1, "open": 1, "geclosed": 1, "afgewezen": 1,
                              "conversie_pct": 50, "opbrengst_cent": 250050})
        self.assertIsNone(leads.stand({})["conversie_pct"])


class Api(Server):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.volume = Path(t.name)
        self.omgeving = {**GEHEIM, "RAILWAY_VOLUME_MOUNT_PATH": str(self.volume)}
        super().setUp()
        _, koppen, _ = self.inloggen()
        self.sessie = self.cookie_uit(koppen)[0]

    def json(self, methode, data=None, cookie=True, koppen=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=5)
        self.addCleanup(conn.close)
        k = {"Content-Type": "application/json", **(koppen or {})}
        if cookie:
            k["Cookie"] = f"{serve.COOKIE}={self.sessie}"
        conn.request(methode, "/api/leads", body=None if data is None else json.dumps(data), headers=k)
        r = conn.getresponse()
        return r.status, json.loads(r.read() or b"null")

    def test_bijhouden_en_terugzien(self):
        status, uit = self.json("GET")
        self.assertEqual((status, uit["leads"], uit["stand"]["leads"]), (200, {}, 0))
        status, uit = self.json("POST", {"id": PAND, "waarde": LEAD})
        self.assertEqual(status, 200)
        self.assertEqual(uit["leads"][PAND]["uitkomst"], "geclosed")
        self.assertEqual(uit["stand"]["opbrengst_cent"], 250050)
        self.assertEqual(self.json("GET")[1]["leads"], uit["leads"])
        self.assertTrue((self.volume / "leads.json").is_file())
        self.assertEqual(self.json("POST", {"id": PAND, "waarde": None})[1]["leads"], {})

    def test_zonder_inlog_of_van_elders_niets(self):
        self.assertEqual(self.json("GET", cookie=False)[0], 401)
        self.assertEqual(self.json("POST", {"id": PAND, "waarde": LEAD}, cookie=False)[0], 401)
        self.assertEqual(self.json("POST", {"id": PAND, "waarde": LEAD}, koppen={"Origin": "https://kwaad.example"})[0], 403)
        self.assertFalse((self.volume / "leads.json").exists())

    def test_ongeldig_verzoek(self):
        for data in ({"id": "1", "waarde": LEAD}, {"id": PAND}, [1], {"id": PAND, "waarde": {**LEAD, "uitkomst": "x"}}):
            with self.subTest(data=data):
                self.assertEqual(self.json("POST", data)[0], 400)
        self.assertFalse((self.volume / "leads.json").exists())


class ApiZonderOpslag(Server):
    def test_503(self):
        _, koppen, _ = self.inloggen()
        sessie = self.cookie_uit(koppen)[0]
        self.assertEqual(self.vraag("GET", "/api/leads", cookie=sessie)[0], 503)


class Dashboard(unittest.TestCase):
    def test_pagina_en_menu_alleen_landelijk(self):
        landelijk = bd.LIJST_LANDELIJK[0]
        html = bd.leads_html(landelijk)
        self.assertIn('id="opvolging"', html)
        self.assertIn('class="deel pagina', html)
        for k in ("aangeschreven", "gebeld", "geclosed", "afgewezen", "conversie", "opbrengst"):
            self.assertIn(f'id="ldTel-{k}"', html)
        self.assertEqual(bd.leads_html("proefresultaat"), "")
        groep = bd.menu_voor(landelijk)[-1]
        self.assertIn(bd.LEADS_PAGINA, groep["items"])
        self.assertIn('href="#opvolging"', bd.menu_html(landelijk))


if __name__ == "__main__":
    unittest.main()

"""
Betaalslot (Ayman 11-29): met config.yaml `betaalslot.actief: true` geeft serve.py op elk pad alleen de
slotpagina, ingelogd of niet. Geen dashboard, geen bestand uit design/, geen /api en geen opzoeking.
Alleen standaardbibliotheek, alleen localhost.
"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import serve  # noqa: E402

GEHEIM = {"VASTGOED_GEBRUIKER": "levrai", "VASTGOED_WACHTWOORD": "juist-wachtwoord",
          "VASTGOED_SESSIESLEUTEL": "testsleutel-" + "x" * 40}
GEHEIM_CIJFER = "GEHEIM-DASHBOARD-1.668"


class LeesBetaalslot(unittest.TestCase):
    def schrijf(self, tekst):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pad = Path(tmp.name) / "config.yaml"
        if tekst is not None:
            pad.write_text(tekst, encoding="utf-8")
        return pad

    def test_waarden(self):
        with mock.patch("builtins.print"):
            self.assertTrue(serve.lees_betaalslot(self.schrijf("betaalslot:\n  actief: true\n")))
            self.assertFalse(serve.lees_betaalslot(self.schrijf("betaalslot:\n  actief: false\n")))
            self.assertFalse(serve.lees_betaalslot(self.schrijf("bron: {}\n")))
            self.assertFalse(serve.lees_betaalslot(self.schrijf(None)))
            # Twijfel houdt hem dicht: een tikfout of een kapot bestand opent het dashboard niet.
            self.assertTrue(serve.lees_betaalslot(self.schrijf("betaalslot:\n  actief: ja graag\n")))
            self.assertTrue(serve.lees_betaalslot(self.schrijf("betaalslot: true\n")))
            self.assertTrue(serve.lees_betaalslot(self.schrijf("betaalslot: [\n")))

    def test_het_echte_config_zet_het_dashboard_open(self):
        # Ayman 12-02: het betaalslot is open; het werklijstslot van 5 panden blijft (zie tests/test_dashboard_slot.py).
        self.assertFalse(serve.lees_betaalslot(serve.CONFIG))


class Slot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "design").mkdir()
        (root / "design" / "index.html").write_text(GEHEIM_CIJFER, encoding="utf-8")
        (root / "design" / "brein.html").write_text(GEHEIM_CIJFER, encoding="utf-8")
        (root / "output").mkdir()
        config = root / "config.yaml"
        config.write_text("betaalslot:\n  actief: true\n", encoding="utf-8")
        stil = mock.patch.object(serve.Handler, "log_message", lambda *a, **k: None)
        stil.start()
        self.addCleanup(stil.stop)
        self.server = serve.maak_server(0, host="127.0.0.1", map_=root / "design", omgeving=dict(GEHEIM),
                                        config=config, output=root / "output", bronnen={}, log=lambda *_: None)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.poort = self.server.server_address[1]
        self.cookie = self.server.sessies.nieuw(86400)

    def vraag(self, methode, pad, body=None, ingelogd=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.poort, timeout=10)
        try:
            koppen = {"Cookie": f"{serve.COOKIE}={self.cookie}"} if ingelogd else {}
            if body is not None:
                koppen["Content-Type"] = "application/json"
            conn.request(methode, pad, body=body, headers=koppen)
            r = conn.getresponse()
            return r.status, r.read().decode("utf-8"), dict(r.getheaders())
        finally:
            conn.close()

    def test_de_server_weet_dat_hij_dicht_is(self):
        self.assertTrue(self.server.betaalslot)

    def test_elke_pagina_is_de_slotpagina_ook_ingelogd(self):
        for ingelogd in (True, False):
            for pad in ("/", "/index.html", "/brein.html", "/login", "/bestaat-niet", "/uitloggen"):
                status, tekst, koppen = self.vraag("GET", pad, ingelogd=ingelogd)
                self.assertEqual(status, 200, pad)
                self.assertIn(serve.SLOT_KOP, tekst, pad)
                self.assertIn(serve.SLOT_REGEL, tekst, pad)
                self.assertNotIn(GEHEIM_CIJFER, tekst, pad)
                self.assertEqual(koppen.get("Cache-Control"), "no-store")

    def test_head_geeft_geen_inhoud(self):
        status, tekst, _ = self.vraag("HEAD", "/")
        self.assertEqual((status, tekst), (200, ""))

    def test_api_geeft_402_en_kost_niets(self):
        for methode, pad, body in (("GET", serve.PAD_PANDEN, None), ("POST", serve.PAD_PANDEN, '{"wijzigingen": []}'),
                                   ("POST", serve.PAD_OPZOEKEN, '{"bron": "kvk", "bag_pand_id": "0503100000026198"}')):
            status, tekst, _ = self.vraag(methode, pad, body=body)
            self.assertEqual(status, 402, pad)
            antwoord = json.loads(tekst)
            self.assertEqual(antwoord["kosten_cent"], 0)
            self.assertEqual(antwoord["fout"], serve.SLOT_API)

    def test_inloggen_opent_niets(self):
        status, tekst, koppen = self.vraag("POST", "/login", body="gebruiker=levrai&wachtwoord=juist-wachtwoord",
                                           ingelogd=False)
        self.assertEqual(status, 200)
        self.assertIn(serve.SLOT_KOP, tekst)
        self.assertNotIn("Set-Cookie", koppen)


if __name__ == "__main__":
    unittest.main()

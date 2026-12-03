"""
Leadadministratie op de server: per pand aangeschreven, gebeld, de uitkomst en de opbrengst.

Ayman, 2026-12-03: "kan je in dit programma een leadgeneratie erbij koppelen? van aangeschreven, gebeld,
geclosed ja/nee, stand van zaken opbrengsten ... dat wij zelf als administratie bijhouden". Net als de
bewaarde panden (bewaard.py) is er één gedeelde administratie voor iedereen met de Levrai-inlog.

Het bestand staat op blijvende opslag, nooit in de app-map (die wordt bij elke deploy vervangen):

    VASTGOED_LEADS              pad naar het JSON-bestand; anders
    RAILWAY_VOLUME_MOUNT_PATH   de map van het Railway-volume, met leads.json erin

Zonder een van beide is er geen opslag: de API zegt dat met 503, en het dashboard zegt dat er niets
wordt bijgehouden. Er is geen terugval op de browser: een administratie die alleen op één apparaat
staat, is geen administratie.

Vorm op schijf:

    {"versie": 1, "leads": {"<bag_pand_id>": {
        "aangeschreven": "2026-12-03" | null,   # datum, JJJJ-MM-DD
        "gebeld": "2026-12-05" | null,
        "uitkomst": "open" | "geclosed" | "afgewezen",
        "opbrengst_cent": 250000 | null,        # hele centen, alleen bij geclosed
        "notitie": "...",
        "hoofdadres": "...", "woonplaats": "...",   # zodat de lijst leesbaar blijft als het pand uit de werklijst gaat
        "bijgewerkt": "2026-12-03T10:15:00+00:00"   # door de server gezet
    }}}

Een pand zonder enige stap (niet aangeschreven, niet gebeld, uitkomst open, geen notitie) wordt
verwijderd in plaats van bewaard. Alleen de standaardbibliotheek.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime, timezone
from pathlib import Path

VAR_LEADS = "VASTGOED_LEADS"
VAR_VOLUME = "RAILWAY_VOLUME_MOUNT_PATH"
BESTAND = "leads.json"
VERSIE = 1
MAX_LEADS = 20000
MAX_NOTITIE = 2000
MAX_TEKST = 300
MAX_OPBRENGST_CENT = 10_000_000_000   # € 100 miljoen: alles daarboven is een tikfout
UITKOMSTEN = ("open", "geclosed", "afgewezen")
PAND_ID = re.compile(r"[0-9]{16}")
VELDEN = ("aangeschreven", "gebeld", "uitkomst", "opbrengst_cent", "notitie", "hoofdadres", "woonplaats")


class Ongeldig(ValueError):
    """Een verzoek dat niet past; er is niets geschreven."""


def opslag_pad(omgeving: dict[str, str], verboden: Path) -> tuple[Path | None, str]:
    """Het pad van het bestand, of None met de reden. Een pad in de app-map (`verboden`) telt niet."""
    ruw = omgeving.get(VAR_LEADS, "").strip()
    if not ruw:
        volume = omgeving.get(VAR_VOLUME, "").strip()
        if not volume:
            return None, f"{VAR_LEADS} en {VAR_VOLUME} niet gezet; de leadadministratie staat uit"
        ruw = str(Path(volume) / BESTAND)
    pad = Path(ruw).resolve()
    if pad == verboden.resolve() or verboden.resolve() in pad.parents:
        return None, f"{pad} ligt in de app-map, die bij elke deploy wordt vervangen; de leadadministratie staat uit"
    return pad, ""


def _datum(waarde, veld: str) -> str | None:
    if waarde is None or waarde == "":
        return None
    if not isinstance(waarde, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", waarde):
        raise Ongeldig(f"{veld} is geen datum JJJJ-MM-DD")
    try:
        d = date.fromisoformat(waarde)
    except ValueError:
        raise Ongeldig(f"{veld} is geen bestaande datum") from None
    if not 2000 <= d.year <= 2100:
        raise Ongeldig(f"{veld} ligt buiten 2000-2100")
    return waarde


def _tekst(waarde, veld: str, maximum: int) -> str:
    if waarde is None:
        return ""
    if not isinstance(waarde, str) or len(waarde) > maximum:
        raise Ongeldig(f"{veld} is geen tekst van hoogstens {maximum} tekens")
    return waarde.strip()


def schoon(waarde) -> dict:
    """Een lead zoals het dashboard hem stuurt, met alleen de bekende velden; anders Ongeldig."""
    if not isinstance(waarde, dict) or not set(waarde) <= set(VELDEN):
        raise Ongeldig("onbekende velden")
    uitkomst = waarde.get("uitkomst") or "open"
    if uitkomst not in UITKOMSTEN:
        raise Ongeldig("uitkomst moet open, geclosed of afgewezen zijn")
    opbrengst = waarde.get("opbrengst_cent")
    if opbrengst is not None:
        if isinstance(opbrengst, bool) or not isinstance(opbrengst, int) or not 0 <= opbrengst <= MAX_OPBRENGST_CENT:
            raise Ongeldig("opbrengst_cent is geen heel, niet-negatief aantal centen")
        if uitkomst != "geclosed":
            raise Ongeldig("een opbrengst hoort alleen bij een geclosede lead")
    return {
        "aangeschreven": _datum(waarde.get("aangeschreven"), "aangeschreven"),
        "gebeld": _datum(waarde.get("gebeld"), "gebeld"),
        "uitkomst": uitkomst,
        "opbrengst_cent": opbrengst,
        "notitie": _tekst(waarde.get("notitie"), "notitie", MAX_NOTITIE),
        "hoofdadres": _tekst(waarde.get("hoofdadres"), "hoofdadres", MAX_TEKST),
        "woonplaats": _tekst(waarde.get("woonplaats"), "woonplaats", MAX_TEKST),
    }


def leeg(lead: dict) -> bool:
    """Geen enkele stap gezet: dan hoeft het pand niet in de administratie."""
    return (not lead["aangeschreven"] and not lead["gebeld"] and lead["uitkomst"] == "open"
            and lead["opbrengst_cent"] is None and not lead["notitie"])


def stand(leads: dict) -> dict:
    """De stand van zaken: aantallen per stap, conversie en opbrengst (in centen)."""
    w = list(leads.values())
    geclosed = [l for l in w if l.get("uitkomst") == "geclosed"]
    afgewezen = sum(1 for l in w if l.get("uitkomst") == "afgewezen")
    beslist = len(geclosed) + afgewezen
    return {
        "leads": len(w),
        "aangeschreven": sum(1 for l in w if l.get("aangeschreven")),
        "gebeld": sum(1 for l in w if l.get("gebeld")),
        "open": sum(1 for l in w if l.get("uitkomst") == "open"),
        "geclosed": len(geclosed),
        "afgewezen": afgewezen,
        "conversie_pct": round(100 * len(geclosed) / beslist) if beslist else None,
        "opbrengst_cent": sum(l.get("opbrengst_cent") or 0 for l in geclosed),
    }


class Opslag:
    """Leest en schrijft het bestand; één schrijver tegelijk, en een schrijfactie is heel of niet."""

    def __init__(self, pad: Path | None, klok=None):
        self.pad = pad
        self.reden = ""
        self._klok = klok or (lambda: datetime.now(timezone.utc))
        self._slot = threading.Lock()

    @property
    def aan(self) -> bool:
        return self.pad is not None

    def _lees(self) -> dict:
        if not self.pad.exists():
            if not self.pad.parent.is_dir():
                raise OSError(f"map {self.pad.parent} bestaat niet")
            return {}
        data = json.loads(self.pad.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("versie") != VERSIE or not isinstance(data.get("leads"), dict):
            raise ValueError("onbekende vorm of versie")
        return data["leads"]

    def _schrijf(self, leads: dict) -> None:
        tijdelijk = self.pad.with_name(self.pad.name + ".nieuw")
        with open(tijdelijk, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"versie": VERSIE, "leads": leads}, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tijdelijk, self.pad)

    def alles(self) -> dict:
        with self._slot:
            return self._lees()

    def zet(self, pand_id, waarde) -> dict:
        """Zet (of wist, met waarde None) de lead van één pand. Geeft alle leads na de wijziging."""
        if not isinstance(pand_id, str) or not PAND_ID.fullmatch(pand_id):
            raise Ongeldig("id is geen BAG-pand-ID")
        lead = None if waarde is None else schoon(waarde)
        with self._slot:
            leads = self._lees()
            if lead is None or leeg(lead):
                leads.pop(pand_id, None)
            else:
                lead["bijgewerkt"] = self._klok().isoformat(timespec="seconds")
                leads[pand_id] = lead
            if len(leads) > MAX_LEADS:
                raise Ongeldig(f"meer dan {MAX_LEADS} leads")
            self._schrijf(leads)
            return leads

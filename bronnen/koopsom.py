"""
Kadaster Koopsom — wanneer het hoofdadres van een pand voor het laatst is verkocht (VA-59).

Vers geschreven uit Kadaster's publieke OpenAPI-bestand ("Kadaster Check API 2.0", gelezen 2026-11-13,
https://kadatawebservice.kadaster.nl/kadastercheck/docs/v2/swagger.json); niet uit een oud .pyc-bestand.

Contract:
  GET {basis}/vastgoed/v2/koopsom?Producten=200&Postcode=2611HM&Huisnummer=1
  Header : X-API-KEY: <sleutel>                 (nooit in de URL, dus nooit in een toegangslog)
  200    : {"Content": {"Data": [{"Geleverde producten", "Straat", "Huisnummer", "Toevoeging",
            "Plaats", "Datum" (JJJJMMDD of null), "Koopsom"}]}}
  404    : geen koopsominformatie voor dit adres
  401    : sleutel geweigerd · 403: Kadaster's eigen bestedingsruimte op · 400/424/anders: fout

Omgevingsvariabelen (op Railway, nooit in een bestand):
  KADASTER_KOOPSOM_KEY   de sleutel
  KADASTER_KOOPSOM_URL   basis-URL; leeg = https://kadatawebservice.kadaster.nl/kadastercheck

Kosten: € 0,45 per adres, en alleen het hoofdadres wordt gevraagd: één call per pand (Nova, Q29).
Er is geen testomgeving, dus elke call kost geld: nooit een tweede poging, altijd een timeout.
De koopsom zelf komt in hetzelfde antwoord, maar wordt bewust weggegooid: hij gaat niet naar de
pagina, het grootboek, het geheugen of het log ("alleen de laatste transactiedatum is nodig").
Geen uitkomst verandert de score.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone

NAAM = "kadaster_koopsom"
STANDAARD_BASIS = "https://kadatawebservice.kadaster.nl/kadastercheck"
PAD = "/vastgoed/v2/koopsom"
PRODUCT = "200"  # "200 = koopsom", het enige product van dit endpoint
VAR_SLEUTEL = "KADASTER_KOOPSOM_KEY"
VAR_BASIS = "KADASTER_KOOPSOM_URL"
TIMEOUT_SECONDEN = 15

# Uitkomsten; de pagina kiest per status een eigen Nederlandse regel (VA-83).
GEVONDEN, GEEN, SLEUTEL, LIMIET, FOUT = "gevonden", "geen", "sleutel_geweigerd", "limiet_kadaster", "fout"

# "Albert Cuypstraat 90-1, 1072CX Amsterdam": huisnummer 90, huisletter "", toevoeging "1", postcode 1072CX.
# De vorm komt van selectie._adres(): "<straat> <nr><letter>[-<toevoeging>], <postcode> <plaats>".
_HOOFDADRES = re.compile(r"\s(?P<nr>\d{1,5})(?P<letter>[A-Za-z]?)(?:-(?P<toev>[0-9A-Za-z]{1,4}))?\s*,\s*"
                         r"(?P<pc>\d{4}\s?[A-Za-z]{2})\b")


class KoopsomFout(Exception):
    """Configuratie ontbreekt; er is niets aangeroepen."""


@dataclass(frozen=True)
class Adres:
    postcode: str
    huisnummer: int
    huisletter: str = ""
    toevoeging: str = ""

    def kadaster_huisnummer(self) -> str:
        """Zoals Kadaster het vraagt: "toevoegingen direct achter huisnummer plaatsen, b.v. 12I"."""
        return f"{self.huisnummer}{self.huisletter}{self.toevoeging}"

    def tekst(self) -> str:
        nr = f"{self.huisnummer}{self.huisletter}" + (f"-{self.toevoeging}" if self.toevoeging else "")
        return f"{nr}, {self.postcode}"


def instellingen(omgeving: dict[str, str] | None = None) -> tuple[str, str]:
    """(basis-URL, sleutel). Zonder sleutel: KoopsomFout, en er is niets aangeroepen."""
    omg = os.environ if omgeving is None else omgeving
    basis = (omg.get(VAR_BASIS) or "").strip().rstrip("/") or STANDAARD_BASIS
    sleutel = (omg.get(VAR_SLEUTEL) or "").strip()
    if not sleutel:
        raise KoopsomFout(f"{VAR_SLEUTEL} ontbreekt; er is niets bij Kadaster opgevraagd")
    return basis, sleutel


def hoofdadres(pand: dict) -> Adres | None:
    """
    Het hoofdadres van het pand, met postcode én huisnummer (Kadaster vraagt beide). Zonder een van
    beide: None, en nooit een ander adres van het pand in de plaats (VA-59 crit. 3, Nova 11-14).
    """
    m = _HOOFDADRES.search(" " + (pand.get("hoofdadres") or ""))
    if not m:
        return None
    return Adres(re.sub(r"\s", "", m.group("pc")).upper(), int(m.group("nr")),
                 m.group("letter").upper(), (m.group("toev") or "").upper())


def aantal_bevragingen(pand: dict) -> int:
    """1 voor een pand met een bruikbaar hoofdadres, anders 0 (dan weigert betaald.py zonder kosten)."""
    return 1 if hoofdadres(pand) else 0


def _http_get(url: str, koppen: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """Eén GET. Geeft (status, body); een netwerkfout of timeout gaat als exceptie door."""
    verzoek = urllib.request.Request(url, headers=koppen, method="GET")
    try:
        with urllib.request.urlopen(verzoek, timeout=timeout) as antwoord:
            return antwoord.status, antwoord.read()
    except urllib.error.HTTPError as fout:
        try:
            return fout.code, fout.read()
        finally:
            fout.close()


def lees_datum(waarde) -> str | None:
    """'20050808' -> '2005-08-08'. None/leeg -> None. Iets anders: ValueError (een fout, geen datum)."""
    if waarde is None or waarde == "":
        return None
    if not isinstance(waarde, str) or not re.fullmatch(r"\d{8}", waarde.strip()):
        raise ValueError(f"Datum {str(waarde)[:20]!r} is geen JJJJMMDD")
    t = waarde.strip()
    return date(int(t[:4]), int(t[4:6]), int(t[6:])).isoformat()


def _veld(item: dict, naam: str) -> str:
    w = item.get(naam)
    return "" if w is None else str(w).strip()


def _uitkomst(status: str, adres: Adres, fout: str = "", verkopen=None, geleverd=None) -> dict:
    return {"status": status, "fout": fout, "adres": adres.tekst(), "verkopen": verkopen or [],
            "geleverd": geleverd,
            "opgehaald": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def zoek_adres(adres: Adres, basis: str, sleutel: str, http_get=_http_get,
               timeout: float = TIMEOUT_SECONDEN) -> dict:
    """Eén bevraging, nooit opnieuw geprobeerd: een tweede poging is nog eens € 0,45."""
    query = urllib.parse.urlencode({"Producten": PRODUCT, "Postcode": adres.postcode,
                                    "Huisnummer": adres.kadaster_huisnummer()})
    url = f"{basis}{PAD}?{query}"
    try:
        status, body = http_get(url, {"X-API-KEY": sleutel, "Accept": "application/json"}, timeout)
    except (TimeoutError, OSError, http.client.HTTPException) as fout:  # URLError is een OSError
        return _uitkomst(FOUT, adres, f"Kadaster gaf geen antwoord ({type(fout).__name__})")
    if status == 404:
        return _uitkomst(GEEN, adres)
    if status == 401:
        return _uitkomst(SLEUTEL, adres, "Kadaster weigerde de sleutel (HTTP 401)")
    if status == 403:
        return _uitkomst(LIMIET, adres, "Kadaster meldt dat de eigen bestedingsruimte op is (HTTP 403)")
    if status != 200:
        return _uitkomst(FOUT, adres, f"Kadaster antwoordde met HTTP {status}")
    try:
        data = json.loads(body.decode("utf-8"))
        items = data["Content"]["Data"]
        if items is None:
            items = []
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ValueError("Content.Data is geen lijst")
        geleverd = any(PRODUCT in [p.strip() for p in _veld(i, "Geleverde producten").split(":")] for i in items)
        verkopen = []
        for i in items:
            datum = lees_datum(i.get("Datum"))
            if datum is None:
                continue
            nr = _veld(i, "Huisnummer") + _veld(i, "Toevoeging")
            verkopen.append({"datum": datum, "adres": ", ".join(
                d for d in (f"{_veld(i, 'Straat')} {nr}".strip(), _veld(i, "Plaats")) if d)})
            # De koopsom (i["Koopsom"]) wordt hier bewust niet overgenomen (VA-59 crit. 6).
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as fout:
        return _uitkomst(FOUT, adres, f"Kadaster-antwoord onleesbaar ({type(fout).__name__}: {fout})"[:200])
    if not verkopen:
        return _uitkomst(GEEN, adres, geleverd=geleverd)
    verkopen.sort(key=lambda v: v["datum"], reverse=True)  # de nieuwste eerst; geen enkele valt weg
    return _uitkomst(GEVONDEN, adres, verkopen=verkopen, geleverd=geleverd)


def zoek_voor_bewaker(pand: dict, sleutel: str, omgeving: dict[str, str] | None = None,
                      http_get=_http_get) -> dict:
    """
    De Kadaster-bron voor betaald.py: de sleutel komt van de bewaker, de basis-URL uit
    KADASTER_KOOPSOM_URL. Precies één call, voor het hoofdadres. Een JSON-baar antwoord.
    """
    from betaald import NietVerstuurd  # hier pas: betaald.py importeert deze module
    omg = dict(os.environ if omgeving is None else omgeving)
    omg[VAR_SLEUTEL] = sleutel
    adres = hoofdadres(pand)
    try:
        basis, sleutel = instellingen(omg)
        if adres is None:  # betaald.py weigert dit al via aantal_bevragingen; hier voor de zekerheid
            raise KoopsomFout("geen hoofdadres met postcode en huisnummer")
    except KoopsomFout as fout:
        raise NietVerstuurd(str(fout)) from None  # er is niets verstuurd, dus de reservering vervalt
    uit = zoek_adres(adres, basis, sleutel, http_get)
    uit["adres"] = (pand.get("hoofdadres") or "").strip() or uit["adres"]  # het hele hoofdadres, met straat
    return uit

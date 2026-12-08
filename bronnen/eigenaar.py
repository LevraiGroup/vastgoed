"""
Kadaster eigenaar — wie staat als eigenaar ingeschreven op het perceel onder het hoofdadres (Ayman 12-07).

Ayman, 2026-12-07: "halen we ook eigenaarsinformatie op via de kadasterknop? zo niet bouw het in", en na
Q40 (Kadaster's leveringsvoorwaarden, art. 7.2, noemen direct-mail en telemarketing): "Levrai bevestigt".

Bron: Kadaster "Inzicht via de kaart" (IVK), uit het publieke OpenAPI-bestand, gelezen 2026-12-07:
https://kadatawebservice.kadaster.nl/ivk/swagger/v1/swagger.json ("Kadaster.InzichtViaKaart.WebApi" v1).
IVK zoekt op perceel, niet op adres. Daarom eerst twee gratis vragen aan PDOK, dan één betaalde:

  1. PDOK Locatieserver, free   : het hoofdadres (postcode, huisnummer, huisletter, toevoeging) -> punt
  2. PDOK Locatieserver, reverse: het perceel waar dat punt in ligt (afstand 0) -> kadastrale aanduiding
  3. Kadaster IVK, gratis       : GET /api/producten/v1, de producten met hun prijs
  4. Kadaster IVK, betaald      : POST /api/percelen/v1/koopPerceelInformatieViaAanduiding
       body   {"kadastraleAanduiding": {"kadastraleGemeente", "sectie", "perceelnummer"}, "productCode",
               "referentie": "VASTGOED <bag_pand_id>"}  (max 35; sinds 12-08, zonder gaf Kadaster HTTP 400)
       header X-API-KEY: <sleutel>   (nooit in de URL)
       200    PlotInformation: {"kadastraalObjectId", "kadastraleAanduiding", "perceelAdressen", "grootte",
              "rechthebbenden": [{"rechtsvorm", "aandeelTeller", "aandeelNoemer", "voornamen",
              "voorvoegselsAchternaam", "achternaam", "statutaireNaam", "adresgegevens"}], "opmerking"}
              Dat is alles wat het schema kent (gelezen 2026-12-08); de pagina toont elk veld (Ayman 12-08:
              "laat dan alle info zien die ook in de kadaster eigendomsinformatie te zien is, behalve die punten
              die niet kunnen"). Niet in het schema, dus nooit getoond: geboortedatum en -plaats, akte/stukken,
              hypotheken en beslagen, erfdienstbaarheden, kwalitatieve verplichtingen, publiekrechtelijke
              beperkingen, koopsom (die heeft een eigen knop en wordt hier nooit bijgekocht).
       400    product niet bekend · 401 niet geautoriseerd · 403 te veel producten, appartementsrechten of
              afgeschermde persoonsgegevens (APG) · 500 interne fout

Mislukt stap 1, 2 of 3, of kost het product meer dan de prijs in config.yaml, dan is er niets gekocht:
NietVerstuurd, en betaald.py geeft de reservering vrij. Stap 4 wordt nooit opnieuw geprobeerd.

Product (Ayman 12-08): "Rechten", € 2,96 per perceel: eigenaren, aandeel, zakelijk recht en het adres van de
eigenaar. Eerder (12-07) "Eigendom" à € 0,24, dat alleen namen gaf. config.yaml
`betaalde_bronnen.kadaster_eigenaar.productcode` wint als die is ingevuld. Leeg = kies_product(): binnen
`prijs_cent` (296) eerst het product met "recht" of "uitgebreid" in naam of code, anders het duurste. Waarom het duurste en niet
het goedkoopste: Kadaster's producten lopen op van verkort ("Eigendom", 24) naar uitgebreider, en prijs_cent is
op precies Rechten gezet; het goedkoopste zou weer Eigendom kopen. Nooit duurder dan prijs_cent: Kadaster's
eigen productlijst wint nooit van onze prijs.

Privacy, GEWIJZIGD op 2026-12-08 (Ayman's besluit: "moet het wel de gegevens bewaren ipv dat het bij de volgende
keer vergeet"): namen en adressen van eigenaren worden nu BEWAARD, in opgezocht_betaald.json naast het grootboek op
het Railway-volume (betaald.py, VA-84), zodat het pand de volgende keer zonder kosten het antwoord toont, voor
iedereen met de inlog. Tot die dag stonden ze alleen in het geheugen. Nog steeds nooit in het grootboek, het log,
git of de app-map.

Omgevingsvariabelen (op Railway, nooit in een bestand):
  KADASTER_EIGENAAR_KEY   de sleutel voor Inzicht via de kaart (Kadata Internet, Mijn Kadaster)
  KADASTER_EIGENAAR_URL   basis-URL; leeg = https://kadatawebservice.kadaster.nl/ivk
  PDOK_LOCATIESERVER_URL  basis-URL; leeg = https://api.pdok.nl/bzk/locatieserver/search/v3_1
"""
from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from bronnen.koopsom import Adres, hoofdadres

NAAM = "kadaster_eigenaar"
VAR_SLEUTEL = "KADASTER_EIGENAAR_KEY"
VAR_BASIS = "KADASTER_EIGENAAR_URL"
VAR_PDOK = "PDOK_LOCATIESERVER_URL"
STANDAARD_BASIS = "https://kadatawebservice.kadaster.nl/ivk"
STANDAARD_PDOK = "https://api.pdok.nl/bzk/locatieserver/search/v3_1"
PAD_PRODUCTEN = "/api/producten/v1"
PAD_KOOP = "/api/percelen/v1/koopPerceelInformatieViaAanduiding"
TIMEOUT_SECONDEN = 15
TIMEOUT_KOOP = 30  # de betaalde call maakt bij Kadaster een order aan; een timeout kost toch geld, dus ruimer
CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"

# Uitkomsten; de pagina kiest per status een eigen Nederlandse regel.
GEVONDEN, GEEN, SLEUTEL, APPARTEMENT, AFGESCHERMD, LIMIET, FOUT = (
    "gevonden", "geen", "sleutel_geweigerd", "appartementsrechten", "afgeschermd", "limiet_kadaster", "fout")

# Wat de gebruiker ziet als er niets is gekocht (betaald.py toont het, de reservering vervalt).
GEEN_PUNT = "PDOK kent het hoofdadres ({adres}) niet. Er is niets bij Kadaster gekocht."
GEEN_PERCEEL = "Onder het hoofdadres ({adres}) ligt geen perceel bij PDOK. Er is niets bij Kadaster gekocht."
PDOK_WEG = "PDOK gaf geen antwoord, dus het perceel is niet bekend. Er is niets bij Kadaster gekocht."
GEEN_PRODUCT = ("Kadaster biedt geen eigenaarsproduct voor {prijs} of minder. Er is niets gekocht.")
SLEUTEL_WEG = "Kadaster weigerde onze sleutel. Er is niets gekocht; de sleutel in Railway moet worden gecontroleerd."
KADASTER_WEG = "Kadaster gaf de productlijst niet. Er is niets gekocht. Probeer het later opnieuw."


def _http(url: str, koppen: dict[str, str], timeout: float, body: bytes | None = None) -> tuple[int, bytes]:
    """Eén GET (body None) of POST. Geeft (status, body); een netwerkfout of timeout gaat als exceptie door."""
    verzoek = urllib.request.Request(url, data=body, headers=koppen, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(verzoek, timeout=timeout) as antwoord:
            return antwoord.status, antwoord.read()
    except urllib.error.HTTPError as fout:
        try:
            return fout.code, fout.read()
        finally:
            fout.close()


_NETWERK = (TimeoutError, OSError, http.client.HTTPException)  # URLError is een OSError


def aantal_bevragingen(pand: dict) -> int:
    """1 voor een pand met een hoofdadres met postcode en huisnummer, anders 0 (dan weigert betaald.py)."""
    return 1 if hoofdadres(pand) else 0


def instellingen(omgeving: dict[str, str]) -> tuple[str, str]:
    """(Kadaster-basis, PDOK-basis)."""
    basis = (omgeving.get(VAR_BASIS) or "").strip().rstrip("/") or STANDAARD_BASIS
    pdok = (omgeving.get(VAR_PDOK) or "").strip().rstrip("/") or STANDAARD_PDOK
    return basis, pdok


def lees_productinstelling(pad: Path = CONFIG) -> tuple[int | None, str]:
    """(prijs_cent, productcode) uit config.yaml. Niet te lezen: (None, ''), en dan wordt niets gekocht."""
    try:
        import yaml
        with open(pad, encoding="utf-8") as f:
            blok = yaml.safe_load(f)["betaalde_bronnen"][NAAM]
        cent = blok.get("prijs_cent")
        code = blok.get("productcode") or ""
    except Exception:  # noqa: BLE001 - geen instelling = geen aankoop
        return None, ""
    if isinstance(cent, bool) or not isinstance(cent, int) or cent < 1 or not isinstance(code, str):
        return None, ""
    return cent, code.strip()


# ------------------------------------------------------------------------------ PDOK (gratis)
def _json(body: bytes):
    return json.loads(body.decode("utf-8-sig"))  # -sig: een BOM voor de JSON is geen onleesbaar antwoord


PROBLEEM_MAX = 300
_PROBLEEM_STIL = {"type", "title", "status", "detail", "instance", "errors", "traceId", "traceid"}


def probleem(body: bytes) -> str:
    """
    Kadaster's eigen foutregel, ingekort; leeg als er niets in staat. ProblemDetails: title, detail, en bij een
    ASP.NET-validatiefout het `errors`-object ({"veld": ["melding", ...]}), zodat een 400 het veld noemt
    (Ayman 12-08: HTTP 400 "Bad Request" zonder meer). Overige tekstvelden van Kadaster gaan mee; geen JSON:
    het begin van de ruwe tekst. Een 4xx/5xx van Kadaster bevat geen eigenaarsnamen, alleen ons verzoek.
    """
    try:
        data = _json(body)
    except Exception:  # noqa: BLE001 - geen JSON: dan de ruwe tekst
        try:
            ruw = body.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""
        return " ".join(re.sub(r"<[^>]*>", " ", ruw).split())[:PROBLEEM_MAX]
    if isinstance(data, str):
        return " ".join(data.split())[:PROBLEEM_MAX]
    if not isinstance(data, dict):
        return ""
    delen = [x for x in (_tekst(data.get("title")), _tekst(data.get("detail"))) if x]
    fouten = data.get("errors")
    if isinstance(fouten, dict):
        for veld, meldingen in fouten.items():
            lijst = meldingen if isinstance(meldingen, list) else [meldingen]
            tekst = "; ".join(_tekst(m) for m in lijst if _tekst(m))
            delen.append(f"{_tekst(veld) or '?'}: {tekst}" if tekst else _tekst(veld))
    elif isinstance(fouten, list):
        delen.extend(_tekst(m) for m in fouten if _tekst(m) and not isinstance(m, (dict, list)))
    for k, w in data.items():
        if k not in _PROBLEEM_STIL and isinstance(w, (str, int, float)) and not isinstance(w, bool) and _tekst(w):
            delen.append(f"{k}: {_tekst(w)}")
    return " - ".join(x for x in delen if x)[:PROBLEEM_MAX]


def _punt(tekst: str) -> tuple[float, float] | None:
    m = re.fullmatch(r"\s*POINT\(\s*([-\d.]+)\s+([-\d.]+)\s*\)\s*", tekst or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def zoek_punt(adres: Adres, pdok: str, http=_http) -> tuple[float, float] | None:
    """(lon, lat) van precies dit adres bij PDOK, of None. Netwerkfout: exceptie."""
    fq = [("fq", "type:adres"), ("fq", f"postcode:{adres.postcode}"), ("fq", f"huisnummer:{adres.huisnummer}")]
    query = urllib.parse.urlencode([("q", f"{adres.postcode} {adres.huisnummer}"), *fq, ("rows", "20"),
                                    ("fl", "postcode,huisnummer,huisletter,huisnummertoevoeging,centroide_ll")])
    status, body = http(f"{pdok}/free?{query}", {"Accept": "application/json"}, TIMEOUT_SECONDEN)
    if status != 200:
        raise OSError(f"PDOK free HTTP {status}")
    for doc in _json(body)["response"]["docs"]:
        if (str(doc.get("postcode", "")).upper() == adres.postcode and doc.get("huisnummer") == adres.huisnummer
                and str(doc.get("huisletter") or "").upper() == adres.huisletter
                and str(doc.get("huisnummertoevoeging") or "").upper() == adres.toevoeging):
            return _punt(doc.get("centroide_ll", ""))
    return None


def zoek_perceel(punt: tuple[float, float], pdok: str, http=_http) -> dict | None:
    """Het perceel waar het punt in ligt (afstand 0): {gemeente, sectie, perceelnummer, tekst}, of None."""
    lon, lat = punt
    query = urllib.parse.urlencode({"lat": f"{lat:.8f}", "lon": f"{lon:.8f}", "type": "perceel", "rows": "1",
                                    "fl": "kadastrale_gemeentenaam,kadastrale_sectie,perceelnummer,afstand"})
    status, body = http(f"{pdok}/reverse?{query}", {"Accept": "application/json"}, TIMEOUT_SECONDEN)
    if status != 200:
        raise OSError(f"PDOK reverse HTTP {status}")
    docs = _json(body)["response"]["docs"]
    if not docs:
        return None
    d = docs[0]
    gemeente, sectie, nummer = d.get("kadastrale_gemeentenaam"), d.get("kadastrale_sectie"), d.get("perceelnummer")
    if (float(d.get("afstand", 1)) != 0.0 or not isinstance(gemeente, str) or not gemeente.strip()
            or not isinstance(sectie, str) or not sectie.strip() or isinstance(nummer, bool) or not isinstance(nummer, int)):
        return None
    return {"gemeente": gemeente.strip(), "sectie": sectie.strip(), "perceelnummer": nummer,
            "tekst": f"{gemeente.strip()} {sectie.strip()} {nummer}"}


# ------------------------------------------------------------------------------ Kadaster
def kies_product(producten, prijs_cent: int, code: str) -> dict | None:
    """
    Het product om te kopen, nooit duurder dan prijs_cent. De ingestelde code; anders het product met "recht" in
    of "uitgebreid" in naam of code (Rechten, Ayman 12-08), het duurste als er meer zijn; anders het duurste
    binnen de prijs.
    """
    bruikbaar = []
    for p in producten if isinstance(producten, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("code"), str):
            continue
        prijs = p.get("prijs")
        if isinstance(prijs, bool) or not isinstance(prijs, (int, float)) or prijs < 0:
            continue
        cent = round(prijs * 100)
        if cent <= prijs_cent:
            bruikbaar.append({"code": p["code"], "naam": str(p.get("naam") or p["code"]), "cent": cent})
    if code:
        return next((p for p in bruikbaar if p["code"] == code), None)
    # Kadaster's schema noemt "IVK-UITGEBREID" ("Uitgebreide informatie"), zonder "recht" in de naam
    rechten = [p for p in bruikbaar if any(w in (p["naam"] + " " + p["code"]).lower() for w in ("recht", "uitgebreid"))]
    return max(rechten or bruikbaar, key=lambda p: (p["cent"], p["code"]), default=None)


def _tekst(w) -> str:
    return "" if w is None else str(w).strip()


def _adres(a) -> str:
    if not isinstance(a, dict):
        return ""
    if _tekst(a.get("adresRegelBuitenland")):
        return ", ".join(x for x in (_tekst(a.get("adresRegelBuitenland")), _tekst(a.get("land"))) if x)
    nr = _tekst(a.get("huisnummer")) + _tekst(a.get("huisletter"))
    if _tekst(a.get("huisnummerToevoeging")):
        nr += "-" + _tekst(a.get("huisnummerToevoeging"))
    straat = f"Postbus {_tekst(a.get('postbusNummer'))}" if _tekst(a.get("postbusNummer")) else \
        f"{_tekst(a.get('straat'))} {nr}".strip()
    plaats = " ".join(x for x in (_tekst(a.get("postcode")), _tekst(a.get("stad"))) if x)
    return ", ".join(x for x in (straat, plaats) if x)


BREUKEN = {(1, 2): "½", (1, 3): "⅓", (2, 3): "⅔", (1, 4): "¼", (3, 4): "¾", (1, 5): "⅕", (1, 6): "⅙",
           (1, 8): "⅛", (1, 1): "geheel"}


def lees_eigenaren(rechthebbenden) -> list[dict]:
    """De rechthebbenden zoals Kadaster ze gaf, in dezelfde volgorde. Een organisatie heeft statutaireNaam."""
    if rechthebbenden is None:
        return []
    if not isinstance(rechthebbenden, list) or not all(isinstance(r, dict) for r in rechthebbenden):
        raise ValueError("rechthebbenden is geen lijst")
    uit = []
    for r in rechthebbenden:
        organisatie = _tekst(r.get("statutaireNaam"))
        persoon = " ".join(x for x in (_tekst(r.get("voornamen")), _tekst(r.get("voorvoegselsAchternaam")),
                                       _tekst(r.get("achternaam"))) if x)
        naam = organisatie or persoon
        if not naam:
            continue
        teller, noemer = r.get("aandeelTeller"), r.get("aandeelNoemer")
        heel = isinstance(teller, int) and isinstance(noemer, int) and not isinstance(teller, bool) \
            and not isinstance(noemer, bool) and noemer > 0
        aandeel = f"{teller}/{noemer}" if heel else ""
        uit.append({"naam": naam, "soort": "organisatie" if organisatie else "persoon",
                    "recht": _tekst(r.get("rechtsvorm")), "aandeel": aandeel,
                    "aandeel_breuk": BREUKEN.get((teller, noemer), aandeel) if heel else "",
                    "adres": _adres(r.get("adresgegevens"))})
    return uit


def lees_perceel(data: dict) -> dict:
    """Wat PlotInformation over het perceel zelf zegt: aanduiding, object-id, grootte, adressen, opmerking."""
    k = data.get("kadastraleAanduiding")
    aanduiding = " ".join(_tekst(k.get(x)) for x in ("kadastraleGemeente", "sectie", "perceelnummer")
                          if _tekst(k.get(x))) if isinstance(k, dict) else ""
    adressen = data.get("perceelAdressen")
    grootte = data.get("grootte")
    return {"aanduiding": aanduiding, "object_id": _tekst(data.get("kadastraalObjectId")),
            "grootte_m2": grootte if isinstance(grootte, int) and not isinstance(grootte, bool) and grootte > 0
            else None,
            "adressen": [a for a in (_adres(x) for x in adressen) if a] if isinstance(adressen, list) else [],
            "opmerking": _tekst(data.get("opmerking"))}


def _uitkomst(status: str, adres: str, perceel: str, product: str = "", fout: str = "",
              eigenaren=None, geleverd=None, perceelinfo=None) -> dict:
    return {"status": status, "fout": fout, "adres": adres, "perceel": perceel, "product": product,
            "eigenaren": eigenaren or [], "perceelinfo": perceelinfo or {}, "geleverd": geleverd,
            "opgehaald": datetime.now(timezone.utc).isoformat(timespec="seconds")}


REFERENTIE_MAX = 35  # KoopPerceelInformatieViaAanduidingRequest.referentie, maxLength 35


def referentie(pand_id: str) -> str:
    """Orderreferentie voor Kadaster's factuur: "VASTGOED <bag_pand_id>", max 35 tekens. Geen persoonsgegevens."""
    return f"VASTGOED {_tekst(pand_id)}".strip()[:REFERENTIE_MAX]


def koop(perceel: dict, product: dict, basis: str, sleutel: str, adres: str, http=_http,
         ref: str = "VASTGOED") -> dict:
    """
    De ene betaalde call. Nooit opnieuw geprobeerd: een tweede poging kost opnieuw. Altijd met `referentie`
    (Ayman 12-08: HTTP 400 zonder; Kadata's eigen winkel vraagt "Uw referentie" voor elke bestelling).
    """
    body = json.dumps({"kadastraleAanduiding": {"kadastraleGemeente": perceel["gemeente"],
                                                "sectie": perceel["sectie"],
                                                "perceelnummer": perceel["perceelnummer"]},
                       "productCode": product["code"],
                       "referentie": (ref or "VASTGOED")[:REFERENTIE_MAX]}).encode("utf-8")
    koppen = {"X-API-KEY": sleutel, "Accept": "application/json", "Content-Type": "application/json"}
    p, naam = perceel["tekst"], product["naam"]
    try:
        status, antwoord = http(f"{basis}{PAD_KOOP}", koppen, TIMEOUT_KOOP, body)
    except _NETWERK as fout:
        return _uitkomst(FOUT, adres, p, naam, f"Kadaster gaf geen antwoord ({type(fout).__name__})")
    titel = probleem(antwoord) if status != 200 else ""
    if sleutel and titel:
        titel = titel.replace(sleutel, "***")  # de sleutel nooit op de pagina of in het log
    reden = f"HTTP {status}" + (f": {titel}" if titel else "")
    if status == 401:
        return _uitkomst(SLEUTEL, adres, p, naam, f"Kadaster weigerde de sleutel ({reden})", geleverd=False)
    if status == 403:
        detail = titel.lower()
        soort = APPARTEMENT if "appartement" in detail else AFGESCHERMD if ("afgeschermd" in detail or "apg" in detail) \
            else LIMIET
        return _uitkomst(soort, adres, p, naam, f"Kadaster leverde niet ({reden})", geleverd=False)
    if status != 200:
        return _uitkomst(FOUT, adres, p, naam, f"Kadaster antwoordde met {reden}")
    try:
        data = _json(antwoord)
        if not isinstance(data, dict):
            raise ValueError("geen object")
        eigenaren = lees_eigenaren(data.get("rechthebbenden"))
        info = lees_perceel(data)
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as fout:
        return _uitkomst(FOUT, adres, p, naam, f"Kadaster-antwoord onleesbaar ({type(fout).__name__}: {fout})"[:200],
                         geleverd=True)
    return _uitkomst(GEVONDEN if eigenaren else GEEN, adres, p, naam, eigenaren=eigenaren, geleverd=True,
                     perceelinfo=info)


def zoek_voor_bewaker(pand: dict, sleutel: str, omgeving: dict[str, str] | None = None, http=_http,
                      config: Path = CONFIG) -> dict:
    """
    De eigenaarbron voor betaald.py. Eerst gratis (PDOK, Kadaster's productlijst); pas als het perceel en
    een product binnen de prijs vaststaan, de ene betaalde call. Daarvoor: NietVerstuurd, met een melding.
    """
    from betaald import NietVerstuurd  # hier pas: betaald.py importeert deze module
    omg = os.environ if omgeving is None else omgeving
    basis, pdok = instellingen(omg)
    adres = hoofdadres(pand)
    volledig = (pand.get("hoofdadres") or "").strip()
    if adres is None or not sleutel:
        raise NietVerstuurd("geen hoofdadres of geen sleutel", melding=GEEN_PUNT.format(adres=volledig or "-"))
    prijs_cent, code = lees_productinstelling(config)
    if prijs_cent is None:
        raise NietVerstuurd("prijs of productcode in config.yaml niet te lezen",
                            melding=GEEN_PRODUCT.format(prijs="de ingestelde prijs"))
    try:
        punt = zoek_punt(adres, pdok, http)
        perceel = zoek_perceel(punt, pdok, http) if punt else None
    except (*_NETWERK, ValueError, KeyError, TypeError, AttributeError) as fout:
        raise NietVerstuurd(f"PDOK ({type(fout).__name__})", melding=PDOK_WEG) from None
    if punt is None:
        raise NietVerstuurd("adres niet bij PDOK", melding=GEEN_PUNT.format(adres=volledig))
    if perceel is None:
        raise NietVerstuurd("geen perceel onder het adres", melding=GEEN_PERCEEL.format(adres=volledig))
    try:
        status, body = http(f"{basis}{PAD_PRODUCTEN}", {"X-API-KEY": sleutel, "Accept": "application/json"},
                            TIMEOUT_SECONDEN)
    except _NETWERK as fout:
        raise NietVerstuurd(f"productlijst ({type(fout).__name__})", melding=KADASTER_WEG) from None
    if status == 401:
        raise NietVerstuurd("productlijst HTTP 401", melding=SLEUTEL_WEG)
    try:
        producten = _json(body) if status == 200 else None
    except Exception:  # noqa: BLE001
        producten = None
    if producten is None:
        raise NietVerstuurd(f"productlijst HTTP {status}", melding=KADASTER_WEG)
    product = kies_product(producten, prijs_cent, code)
    if product is None:
        euro = f"€ {prijs_cent // 100},{prijs_cent % 100:02d}"
        raise NietVerstuurd("geen product binnen de prijs", melding=GEEN_PRODUCT.format(prijs=euro))
    return koop(perceel, product, basis, sleutel, volledig, http, ref=referentie(pand.get("bag_pand_id") or ""))

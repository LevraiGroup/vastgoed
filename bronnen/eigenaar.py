"""
Kadaster eigenaar per adres (Ayman 12-07, per adres sinds 12-09): wie rechthebbende is van één adres van een pand.

Ayman, 2026-12-07: "halen we ook eigenaarsinformatie op via de kadasterknop? zo niet bouw het in", en na Q40
(Kadaster's leveringsvoorwaarden, art. 7.2, noemen direct-mail en telemarketing): "Levrai bevestigt".
Ayman, 2026-12-09: "kan je dan niet bij klikken van de knop dat het aangeeft welke van de adressen, en dan pas
eigenaar daarbij hoort". Dus: de knop toont eerst de adressen van het pand (gratis, uit de BAG-gegevens die de
pagina al heeft), en per adres koopt één klik één keer Rechten voor dat ene adres. Nooit een reeks.

Bron: Kadaster Objectinformatie, uit het publieke OpenAPI-bestand, gelezen 2026-12-09:
https://kadatawebservice.kadaster.nl/objectinformatieapi/swagger/v1/swagger.json ("Kadaster Objectinformatie -
WebApi" v1). Het vervangt "Inzicht via de kaart" (IVK): IVK zocht per perceel en weigerde een perceel in
appartementsrechten (live 12-08, HTTP 403). Objectinformatie zoekt per adres, dus zonder perceelstap bij PDOK.

  1. gratis : GET  /api/v1/products   -> {"products": [{"code", "name", "price": "2.96"}]}  (prijs als tekst)
  2. betaald: POST /api/v1/report
       body   {"pht": {"postalcode", "houseNumber", "houseLetter"?, "houseNumberAddition"?},
               "selection": [{"code": "rechten", "deliver": "OnlyComplete"}], "includePdf": false}
              Geen efacReferentie/efacOrderNr: Levrai heeft geen e-facturatie, en dan weigert Kadaster ze
              (HTTP 400 "De velden 'efacReferentie' en 'efacOrderNr' mogen niet gevuld zijn", live 2026-12-10).
       header X-API-KEY: <sleutel>   (nooit in de URL)
       200    {"document": {"rechten": {"rechten": [{"omschrijving", "aandeelInRecht", "aanduiding":
              {"kadastraleAanduiding"}, "persons": [{"naam", "voornamen", "naamVoorvoegsel",
              "adelijkeTitelOfPredikaat", "geboorteDatum", "geboortePlaats", "indicatieOverleden",
              "overlijdensDatum", "aandeel", "rechtsVorm", "address": {...}}], "entities": [...]}],
              "rechtenOverig": [...], "beslag": bool, "heeftAantekeningen": bool, ...}, "general": {...}}}
              Het 200-antwoord heeft geen getypt schema, alleen twee geanonimiseerde voorbeelden; dit is de
              geleverde vorm, geen contract. `entities` (rechtspersonen) is in beide voorbeelden leeg: daarvan
              gaat elk enkelvoudig veld mee zoals het komt.
       400 validatie · 401/406 sleutel · 404 adres onbekend · 409 afgeschermd (APG) of onbekend product ·
       412 Kadata's eigen drempel (€ 10.000 per maand) · 422 ongeldig verzoek of doelbinding · 500 interne fout.
       403 staat niet in het schema; komt hij toch, dan staat hij met Kadaster's reden op de pagina.

Mislukt stap 1 of kost Rechten meer dan `prijs_cent` in config.yaml, dan is er niets gekocht: NietVerstuurd,
en betaald.py geeft de reservering vrij. Stap 2 wordt nooit opnieuw geprobeerd: een tweede poging kost opnieuw.

Privacy. Namen en adressen van eigenaren worden bewaard in opgezocht_betaald.json op het Railway-volume (Ayman
12-08, VA-84). Geboortedatum, geboorteplaats en overlijden (overleden ja/nee en datum) staan op de pagina bij
de opzoeking, maar gaan pas het bestand in als config.yaml
`betaalde_bronnen.kadaster_eigenaar.bewaar_geboortegegevens` op true staat; standaard false, want Ayman heeft
dat nog niet besloten (12-09). Nooit in het grootboek, het log, git of de app-map.

Omgevingsvariabelen (op Railway, nooit in een bestand):
  KADASTER_EIGENAAR_KEY      de Kadata-sleutel (dezelfde als voor IVK; Objectinformatie moet er in Mijn
                             Kadaster aan gekoppeld zijn)
  KADASTER_OBJECTINFO_URL    basis-URL; leeg = https://kadatawebservice.kadaster.nl/objectinformatieapi
"""
from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bronnen.koopsom import _HOOFDADRES, Adres

NAAM = "kadaster_eigenaar"
VAR_SLEUTEL = "KADASTER_EIGENAAR_KEY"
VAR_BASIS = "KADASTER_OBJECTINFO_URL"
STANDAARD_BASIS = "https://kadatawebservice.kadaster.nl/objectinformatieapi"
PAD_PRODUCTEN = "/api/v1/products"
PAD_RAPPORT = "/api/v1/report"
PRODUCT = "rechten"  # Objectinformatie's code voor Rechten (swagger: RequestProduct.code, voorbeeld "rechten")
TIMEOUT_SECONDEN = 15
TIMEOUT_KOOP = 30  # de betaalde call maakt bij Kadaster een order aan; een timeout kost toch geld, dus ruimer
CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"

# Uitkomsten; de pagina kiest per status een eigen Nederlandse regel.
GEVONDEN, GEEN, ONBEKEND_ADRES, SLEUTEL, AFGESCHERMD, LIMIET, GEWEIGERD, FOUT = (
    "gevonden", "geen", "adres_onbekend", "sleutel_geweigerd", "afgeschermd", "limiet_kadaster", "geweigerd",
    "fout")

# Wat de gebruiker ziet als er niets is gekocht (betaald.py toont het, de reservering vervalt).
GEEN_PRODUCT = "Kadaster biedt Rechten niet aan voor onze sleutel. Er is niets gekocht."
TE_DUUR = "Kadaster rekent {prijs} voor Rechten, meer dan de ingestelde {max}. Er is niets gekocht."
GEEN_INSTELLING = "De prijs of productcode van Kadaster eigenaar in config.yaml is niet te lezen. Er is niets gekocht."
SLEUTEL_WEG = "Kadaster weigerde onze sleutel. Er is niets gekocht; de sleutel in Railway moet worden gecontroleerd."
KADASTER_WEG = "Kadaster gaf de productlijst niet ({reden}). Er is niets gekocht."
ADRES_ONBRUIKBAAR = "Dit adres heeft geen postcode en huisnummer die Kadaster kan opzoeken. Er is niets gekocht."

# Velden die pas op het volume komen als bewaar_geboortegegevens true is (Ayman beslist nog, 12-09).
GEBOORTEVELDEN = ("geboortedatum", "geboorteplaats", "overleden", "overlijdensdatum")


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


# ------------------------------------------------------------------------------ adressen (gratis)
def adres_uit_tekst(tekst: str) -> Adres | None:
    """"Nieuwstraat 20A-2, 2611HK Delft" -> Adres(2611HK, 20, A, 2). Zonder postcode of huisnummer: None."""
    m = _HOOFDADRES.search(" " + (tekst or ""))
    if not m:
        return None
    return Adres(re.sub(r"\s", "", m.group("pc")).upper(), int(m.group("nr")),
                 m.group("letter").upper(), (m.group("toev") or "").upper())


def sleutel_van(a: Adres) -> str:
    """De vaste naam van een adres tussen pagina, server en opslag: "2611HK 20A-2"."""
    return f"{a.postcode} {a.huisnummer}{a.huisletter}" + (f"-{a.toevoeging}" if a.toevoeging else "")


SLEUTEL_PATROON = r"[1-9][0-9]{3}[A-Z]{2} [0-9]{1,5}[A-Z]?(?:-[0-9A-Z]{1,4})?"


def adressen(pand: dict) -> list[tuple[str, str]]:
    """
    De adressen van een pand als (sleutel, tekst), in de volgorde van de BAG-gegevens, elk één keer. Uit
    `gekoppelde_adressen`, anders het hoofdadres. Een adres zonder postcode en huisnummer valt weg: dat kan
    Kadaster niet zoeken. De pagina (build_dashboard.py) en de server (betaald.py) gebruiken allebei deze lijst.
    """
    regels = list(pand.get("gekoppelde_adressen") or []) or [pand.get("hoofdadres") or ""]
    uit: dict[str, str] = {}
    for regel in regels:
        a = adres_uit_tekst(str(regel))
        if a:
            uit.setdefault(sleutel_van(a), str(regel).strip())
    return list(uit.items())


def adres_sleutels(pand: dict) -> list[str]:
    return [s for s, _ in adressen(pand)]


def aantal_bevragingen(pand: dict) -> int:
    """Eén adres per klik: 1 als het pand een opzoekbaar adres heeft, anders 0 (dan weigert betaald.py)."""
    return 1 if adressen(pand) else 0


def instellingen(omgeving: dict[str, str]) -> str:
    """De Kadaster-basis-URL."""
    return (omgeving.get(VAR_BASIS) or "").strip().rstrip("/") or STANDAARD_BASIS


def lees_productinstelling(pad: Path = CONFIG) -> tuple[int | None, str, bool]:
    """
    (prijs_cent, productcode, bewaar_geboortegegevens) uit config.yaml. Prijs of code niet te lezen: (None, '',
    False), en dan wordt niets gekocht. bewaar_geboortegegevens is alleen True bij een echte true.
    """
    try:
        import yaml
        with open(pad, encoding="utf-8") as f:
            blok = yaml.safe_load(f)["betaalde_bronnen"][NAAM]
        cent = blok.get("prijs_cent")
        code = blok.get("productcode") or PRODUCT
        bewaar = blok.get("bewaar_geboortegegevens") is True
    except Exception:  # noqa: BLE001 - geen instelling = geen aankoop
        return None, "", False
    if isinstance(cent, bool) or not isinstance(cent, int) or cent < 1 or not isinstance(code, str):
        return None, "", False
    return cent, code.strip(), bewaar


# ------------------------------------------------------------------------------ Kadaster
def _json(body: bytes):
    return json.loads(body.decode("utf-8-sig"))  # -sig: een BOM voor de JSON is geen onleesbaar antwoord


def _tekst(w) -> str:
    return "" if w is None else str(w).strip()


PROBLEEM_MAX = 300
_PROBLEEM_STIL = {"type", "title", "status", "detail", "instance", "errors", "traceId", "traceid", "message",
                  "identifier"}


def probleem(body: bytes) -> str:
    """
    Kadaster's eigen foutregel, ingekort; leeg als er niets in staat. Objectinformatie geeft `message` (en een
    `identifier` voor Kadaster's helpdesk), of bij een validatiefout ProblemDetails met `errors` per veld. Overige
    tekstvelden gaan mee; geen JSON: het begin van de ruwe tekst. Een foutantwoord bevat geen eigenaarsnamen.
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
    delen = [x for x in (_tekst(data.get("message")), _tekst(data.get("title")), _tekst(data.get("detail"))) if x]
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
    if _tekst(data.get("identifier")):
        delen.append(f"kenmerk {_tekst(data.get('identifier'))}")  # voor Kadaster's klantcontact
    return " - ".join(x for x in delen if x)[:PROBLEEM_MAX]


def prijs_in_cent(prijs) -> int | None:
    """Objectinformatie geeft de prijs als tekst ("2.96"); ook een getal mag. Onleesbaar: None."""
    if isinstance(prijs, bool) or prijs is None:
        return None
    try:
        d = Decimal(str(prijs).strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d * 100).to_integral_value())


def kies_product(antwoord, prijs_cent: int, code: str) -> tuple[dict | None, str]:
    """
    (product, melding). Het product met de ingestelde code uit de gratis productlijst, en alleen als het niet
    meer kost dan prijs_cent. Kadaster's eigen lijst wint nooit van onze prijs.
    """
    lijst = antwoord.get("products") if isinstance(antwoord, dict) else antwoord
    for p in lijst if isinstance(lijst, list) else []:
        if isinstance(p, dict) and isinstance(p.get("code"), str) and p["code"].strip().lower() == code.lower():
            cent = prijs_in_cent(p.get("price"))
            if cent is None:
                return None, GEEN_PRODUCT
            if cent > prijs_cent:
                return None, TE_DUUR.format(prijs=euro(cent), max=euro(prijs_cent))
            return {"code": p["code"].strip(), "naam": _tekst(p.get("name")) or p["code"].strip(), "cent": cent}, ""
    return None, GEEN_PRODUCT


def euro(cent: int) -> str:
    return f"€ {cent // 100},{cent % 100:02d}"


def _adres(a) -> str:
    """Objectinformatie's adres: street, housenumber, housenumberLetter, suffix, postcode, city, country."""
    if not isinstance(a, dict):
        return ""
    nr = _tekst(a.get("housenumber")) + _tekst(a.get("housenumberLetter"))
    if _tekst(a.get("suffix")):
        nr += "-" + _tekst(a.get("suffix"))
    straat = f"{_tekst(a.get('street'))} {nr}".strip()
    plaats = " ".join(x for x in (_tekst(a.get("postcode")), _tekst(a.get("city"))) if x)
    land = (_tekst(a.get("country")) or _tekst(a.get("county"))) if a.get("isForeignAddress") is True else ""
    return ", ".join(x for x in (straat, plaats, land) if x)


def _datum(w) -> str:
    """"2035-10-27T00:00:00" -> "2035-10-27"; iets anders blijft de tekst zoals geleverd."""
    t = _tekst(w)
    m = re.match(r"(\d{4}-\d{2}-\d{2})", t)
    return m.group(1) if m else t


def lees_persoon(p: dict) -> dict:
    """Eén natuurlijk persoon, alleen de velden die Kadaster leverde (leeg = niet in het antwoord)."""
    uit = {}
    for veld, bron in (("naam", "naam"), ("voornamen", "voornamen"), ("voorvoegsel", "naamVoorvoegsel"),
                       ("titel", "adelijkeTitelOfPredikaat"), ("geboorteplaats", "geboortePlaats"),
                       ("aandeel", "aandeel"), ("rechtsvorm", "rechtsVorm")):
        if _tekst(p.get(bron)):
            uit[veld] = _tekst(p.get(bron))
    if _datum(p.get("geboorteDatum")):
        uit["geboortedatum"] = _datum(p.get("geboorteDatum"))
    if isinstance(p.get("indicatieOverleden"), bool):
        uit["overleden"] = p["indicatieOverleden"]
    if _datum(p.get("overlijdensDatum")):
        uit["overlijdensdatum"] = _datum(p.get("overlijdensDatum"))
    if _adres(p.get("address")):
        uit["adres"] = _adres(p.get("address"))
    return uit


def lees_entiteit(e: dict) -> dict:
    """
    Een rechtspersoon. Het schema kent de velden niet (de voorbeelden zijn leeg), dus elk enkelvoudig veld gaat
    mee zoals Kadaster het noemt, en een adres wordt één regel. Lijsten en geneste objecten vallen weg.
    """
    velden = []
    for k, w in e.items():
        if isinstance(w, dict) and ("street" in w or "postcode" in w):
            if _adres(w):
                velden.append([str(k), _adres(w)])
        elif isinstance(w, bool):
            velden.append([str(k), "ja" if w else "nee"])
        elif isinstance(w, (str, int, float)) and _tekst(w):
            velden.append([str(k), _tekst(w)])
    naam = next((_tekst(e.get(k)) for k in ("statutaireNaam", "naam", "name") if _tekst(e.get(k))), "")
    return {"naam": naam, "velden": velden}


def lees_rechten(sectie) -> dict:
    """De sectie `rechten` van het rapport -> wat de pagina toont. Geen sectie: ValueError."""
    if not isinstance(sectie, dict):
        raise ValueError("geen sectie rechten")
    lijst = [*(sectie.get("rechten") or []), *(sectie.get("rechtenOverig") or [])]
    if not all(isinstance(r, dict) for r in lijst):
        raise ValueError("rechten is geen lijst van objecten")
    rechten = []
    for r in lijst:
        aanduiding = r.get("aanduiding")
        personen = [lees_persoon(p) for p in (r.get("persons") or []) if isinstance(p, dict)]
        entiteiten = [lees_entiteit(e) for e in (r.get("entities") or []) if isinstance(e, dict)]
        recht = {k: v for k, v in (
            ("omschrijving", _tekst(r.get("omschrijving"))), ("aandeel", _tekst(r.get("aandeelInRecht"))),
            ("aanduiding", _tekst(aanduiding.get("kadastraleAanduiding")) if isinstance(aanduiding, dict) else ""))
            if v}
        recht["personen"] = [p for p in personen if p]
        recht["entiteiten"] = [e for e in entiteiten if e["naam"] or e["velden"]]
        if recht["personen"] or recht["entiteiten"] or recht.get("omschrijving"):
            rechten.append(recht)
    uit = {"rechten": rechten}
    for veld, bron in (("beslag", "beslag"), ("aantekeningen", "heeftAantekeningen")):
        if isinstance(sectie.get(bron), bool):
            uit[veld] = sectie[bron]
    return uit


def _uitkomst(status: str, adres: str, fout: str = "", geleverd=None, **rest) -> dict:
    return {"status": status, "fout": fout, "adres": adres, "geleverd": geleverd, **rest,
            "opgehaald": datetime.now(timezone.utc).isoformat(timespec="seconds")}


REFERENTIE_MAX = 35  # GobRequest.efacReferentie, maxLength 35


def referentie(pand_id: str) -> str:
    """Orderreferentie voor Kadaster's factuur: "VASTGOED <bag_pand_id>", max 35 tekens. Geen persoonsgegevens."""
    return f"VASTGOED {_tekst(pand_id)}".strip()[:REFERENTIE_MAX]


def verzoek(a: Adres, code: str, ref: str) -> dict:
    pht = {"postalcode": a.postcode, "houseNumber": str(a.huisnummer)}
    if a.huisletter:
        pht["houseLetter"] = a.huisletter
    if a.toevoeging:
        pht["houseNumberAddition"] = a.toevoeging
    # Geen efacReferentie: zonder e-facturatie weigert Kadaster dat veld (HTTP 400, live 2026-12-10).
    # `ref` blijft voor de log en het grootboek; het gaat niet mee naar Kadaster.
    return {"pht": pht, "selection": [{"code": code, "deliver": "OnlyComplete"}], "includePdf": False}


def koop(a: Adres, tekst: str, product: dict, basis: str, sleutel: str, http=_http, ref: str = "VASTGOED") -> dict:
    """De ene betaalde call voor één adres. Nooit opnieuw geprobeerd: een tweede poging kost opnieuw."""
    body = json.dumps(verzoek(a, product["code"], ref)).encode("utf-8")
    koppen = {"X-API-KEY": sleutel, "Accept": "application/json", "Content-Type": "application/json"}
    try:
        status, antwoord = http(f"{basis}{PAD_RAPPORT}", koppen, TIMEOUT_KOOP, body)
    except _NETWERK as fout:
        return _uitkomst(FOUT, tekst, f"Kadaster gaf geen antwoord ({type(fout).__name__})")
    titel = probleem(antwoord) if status != 200 else ""
    if sleutel and titel:
        titel = titel.replace(sleutel, "***")  # de sleutel nooit op de pagina of in het log
    reden = f"HTTP {status}" + (f": {titel}" if titel else "")
    if status in (401, 406):
        return _uitkomst(SLEUTEL, tekst, f"Kadaster weigerde de sleutel ({reden})", geleverd=False)
    if status == 404:
        return _uitkomst(ONBEKEND_ADRES, tekst, f"Kadaster kent dit adres niet ({reden})", geleverd=False)
    if status == 409 and "afgeschermd" in titel.lower():
        return _uitkomst(AFGESCHERMD, tekst, f"Kadaster leverde niet ({reden})", geleverd=False)
    if status == 412:
        return _uitkomst(LIMIET, tekst, f"Kadaster leverde niet ({reden})", geleverd=False)
    if status == 403:
        return _uitkomst(GEWEIGERD, tekst, f"Kadaster leverde niet ({reden})", geleverd=False)
    if status != 200:
        return _uitkomst(FOUT, tekst, f"Kadaster antwoordde met {reden}")
    try:
        data = _json(antwoord)
        document = data.get("document") if isinstance(data, dict) else None
        if not isinstance(document, dict):
            raise ValueError("geen document")
        if document.get("rechten") is None:  # OnlyComplete: Rechten niet geleverd voor dit adres
            melding = data.get("samenvatting") if isinstance(data.get("samenvatting"), dict) else {}
            return _uitkomst(GEEN, tekst, geleverd=False, melding=_tekst(melding.get(product["code"])))
        gelezen = lees_rechten(document["rechten"])
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as fout:
        return _uitkomst(FOUT, tekst, f"Kadaster-antwoord onleesbaar ({type(fout).__name__}: {fout})"[:200],
                         geleverd=True)
    heeft = any(r["personen"] or r["entiteiten"] for r in gelezen["rechten"])
    return _uitkomst(GEVONDEN if heeft else GEEN, tekst, geleverd=True, product=product["naam"], **gelezen)


def voor_opslag(resultaat, config: Path = CONFIG):
    """
    Wat er van een antwoord in opgezocht_betaald.json mag. Zonder `bewaar_geboortegegevens: true` vallen
    geboortedatum, geboorteplaats en overlijden weg (Ayman heeft dat nog niet besloten, 12-09); de pagina zegt
    dan dat ze niet zijn bewaard. Namen en adressen blijven (Ayman 12-08).
    """
    if not isinstance(resultaat, dict) or lees_productinstelling(config)[2]:
        return resultaat
    kopie = json.loads(json.dumps(resultaat))
    weg = False
    for r in kopie.get("rechten") or []:
        for p in r.get("personen") or []:
            for veld in GEBOORTEVELDEN:
                weg = p.pop(veld, None) is not None or weg
    if weg:
        kopie["geboortegegevens_niet_bewaard"] = True
    return kopie


def zoek_voor_bewaker(pand: dict, sleutel: str, adres: str, omgeving: dict[str, str] | None = None, http=_http,
                      config: Path = CONFIG) -> dict:
    """
    De eigenaarbron voor betaald.py, voor één adres (`adres` = sleutel_van()). Eerst gratis Kadaster's
    productlijst; pas als Rechten binnen de prijs vaststaat, de ene betaalde call. Daarvoor: NietVerstuurd.
    """
    from betaald import NietVerstuurd  # hier pas: betaald.py importeert deze module
    omg = os.environ if omgeving is None else omgeving
    basis = instellingen(omg)
    tekst = dict(adressen(pand)).get(adres)
    a = adres_uit_tekst(tekst or "")
    if a is None or sleutel_van(a) != adres or not sleutel:
        raise NietVerstuurd("adres niet van dit pand of geen sleutel", melding=ADRES_ONBRUIKBAAR)
    prijs_cent, code, _ = lees_productinstelling(config)
    if prijs_cent is None:
        raise NietVerstuurd("prijs of productcode in config.yaml niet te lezen", melding=GEEN_INSTELLING)
    try:
        status, body = http(f"{basis}{PAD_PRODUCTEN}", {"X-API-KEY": sleutel, "Accept": "application/json"},
                            TIMEOUT_SECONDEN)
    except _NETWERK as fout:
        raise NietVerstuurd(f"productlijst ({type(fout).__name__})",
                            melding=KADASTER_WEG.format(reden=type(fout).__name__)) from None
    if status in (401, 406):
        raise NietVerstuurd(f"productlijst HTTP {status}", melding=SLEUTEL_WEG)
    try:
        producten = _json(body) if status == 200 else None
    except Exception:  # noqa: BLE001
        producten = None
    if producten is None:
        titel = probleem(body).replace(sleutel, "***") if status != 200 else "onleesbaar"
        reden = f"HTTP {status}" + (f": {titel}" if titel else "")
        raise NietVerstuurd(f"productlijst {reden}", melding=KADASTER_WEG.format(reden=reden))
    product, melding = kies_product(producten, prijs_cent, code)
    if product is None:
        raise NietVerstuurd("Rechten niet binnen de prijs", melding=melding)
    return koop(a, tekst, product, basis, sleutel, http, ref=referentie(pand.get("bag_pand_id") or ""))

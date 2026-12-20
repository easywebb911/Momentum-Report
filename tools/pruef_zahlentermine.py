"""WEGWERF-PRUEFLAUF "Zahlentermine" -- reine Diagnose, aendert keine Daten.

FRAGE (Diagnose 20.12.2026): Liefert Yahoo ueber die festgenagelte
yfinance 0.2.65 fuer die Top-Titel verlaesslich den naechsten Termin der
Quartalszahlen -- genug fuer eine reine Tatsachen-Anzeige je Karte? Zwei
Entscheidungsfragen: "DE-Abdeckung ausreichend?" und "Drosselung tragbar?".

ABLAUF je Markt (us, de), in fester Reihenfolge:
  * juengstes eingefrorenes Ranking NUR lesend (ranking.latest_ranking),
    Titel nach `rang` sortiert: Top-5 und die obersten 50;
  * je Titel GENAU EIN Abruf `Ticker.calendar` (quoteSummary,
    Modul calendarEvents), feste Pause zwischen Abrufen, harte Obergrenze;
  * nur fuer die obersten 10: zusaetzlich `get_earnings_dates()` als
    Gegenprobe (kann intern einen Zeitzonen-Abruf nachziehen).

ROHANTWORT MITSCHNEIDEN, OHNE ZWEITEN ABRUF: yfinance wirft beim
calendar-Abruf das Merkmal "geschaetzt/bestaetigt" (falls Yahoo es
liefert) weg und verschluckt HTTP-Fehler (quote.py `_fetch`). Deshalb
haengt sich `installiere_mitschnitt()` an die EINE Methode, ueber die die
Antwort ohnehin laeuft (`YfData.get_raw_json`), merkt sich Antwort bzw.
Fehler und gibt beides unveraendert weiter. Kein zusaetzlicher Abruf,
kein geaenderter Ablauf.

SCHREIBT NICHTS ins Repository. Ausgabe nur ins Log und -- falls gesetzt
-- in GITHUB_STEP_SUMMARY. Den Zeitzonen-Zwischenspeicher von yfinance
legt das Skript bewusst in ein Wegwerf-Verzeichnis unter dem Runner-Temp,
nicht ins Repo. Kein Push, kein ntfy.

DETERMINISMUS: feste Titel-Reihenfolge (nach `rang` der eingefrorenen
Datei), feste Pause, gepinnte yfinance. Fremdgroessen sind nur Yahoos
Antworten, das heutige Datum (fuer "Abstand in Tagen") und die Laufzeit.
"""

from __future__ import annotations

import datetime as _dt
import os
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from momentum.ranking import RANKING_DIR, latest_ranking

Date = _dt.date
MAERKTE = ("us", "de")
BOERSENZEIT = {"us": ZoneInfo("America/New_York"), "de": ZoneInfo("Europe/Berlin")}
TOP_KARTE = 5
TOP_BREIT = 50
TOP_GEGENPROBE = 10
PAUSE_SEKUNDEN = 1.5
# 2 Maerkte x 50 calendar + 2 x 10 Gegenprobe = 120; darueber hinaus wird
# NICHT mehr abgerufen, sondern als "Obergrenze" gezaehlt.
OBERGRENZE_ABRUFE = 130

# Faustregeln NUR fuer die Kurzbewertung in der Summary -- keine Schwelle
# des Tools, nur damit die beiden Entscheidungssaetze eindeutig sind.
FAUSTREGEL_ABDECKUNG = 0.8
FAUSTREGEL_DROSSELUNG = 0.05


def log(text: str = "") -> None:
    print(text, flush=True)


class Mitschnitt:
    """Letzte Rohantwort bzw. letzter Fehler des Abrufs eines Titels."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.antwort: dict | None = None
        self.fehler: BaseException | None = None


def installiere_mitschnitt(mitschnitt: Mitschnitt) -> None:  # pragma: no cover - echter Netzpfad
    from yfinance.data import YfData

    daten = YfData()
    original = daten.get_raw_json

    def get_raw_json(url, *args, **kwargs):
        try:
            antwort = original(url, *args, **kwargs)
        except BaseException as exc:
            mitschnitt.fehler = exc
            raise
        mitschnitt.antwort = antwort
        return antwort

    daten.get_raw_json = get_raw_json


def fehlerart(exc: BaseException) -> str:
    if type(exc).__name__ == "YFRateLimitError":
        return "drosselung"
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if code == 429:
        return "drosselung"
    if code is not None:
        return f"http_{code}"
    return f"sonstige_{type(exc).__name__}"


@dataclass
class Titel:
    symbol: str
    rang: int
    art: str = "nicht_abgerufen"  # datum | spanne | vergangen | kein_termin | fehler | obergrenze
    termine: list[Date] = field(default_factory=list)
    abstand_tage: int | None = None
    fehler: str | None = None
    felder: list[str] = field(default_factory=list)
    roh: list[int] = field(default_factory=list)
    gegenprobe: str | None = None
    gegen_termin: Date | None = None


def _roh_earnings(antwort: dict | None) -> dict | None:
    try:
        return antwort["quoteSummary"]["result"][0]["calendarEvents"]["earnings"]
    except (KeyError, IndexError, TypeError):
        return None


def pruefe_kalender(titel: Titel, ticker, mitschnitt: Mitschnitt, heute: Date) -> None:
    mitschnitt.reset()
    try:
        kalender = ticker.calendar or {}
    except BaseException as exc:  # noqa: BLE001 - jeder Fehlschlag wird gezaehlt
        titel.art, titel.fehler = "fehler", fehlerart(exc)
        return
    if mitschnitt.fehler is not None:
        titel.art, titel.fehler = "fehler", fehlerart(mitschnitt.fehler)
        return
    roh = _roh_earnings(mitschnitt.antwort)
    if roh is not None:
        titel.felder = sorted(roh.keys())
        titel.roh = [int(x) for x in roh.get("earningsDate", []) if isinstance(x, (int, float))]
    termine = [d for d in kalender.get("Earnings Date", []) if isinstance(d, Date)]
    titel.termine = sorted(termine)
    if not termine:
        titel.art = "kein_termin"
        return
    kuenftig = [d for d in titel.termine if d >= heute]
    if not kuenftig:
        titel.art = "vergangen"
        return
    titel.art = "datum" if len(titel.termine) == 1 else "spanne"
    titel.abstand_tage = (kuenftig[0] - heute).days


def pruefe_gegenprobe(titel: Titel, ticker, heute: Date) -> None:
    try:
        df = ticker.get_earnings_dates(limit=12)
    except BaseException as exc:  # noqa: BLE001
        titel.gegenprobe = f"fehler ({fehlerart(exc)})"
        return
    kuenftig = []
    if df is not None and len(df):
        for stempel in df.index:
            tag = stempel.date() if hasattr(stempel, "date") else stempel
            if tag >= heute:
                kuenftig.append(tag)
    titel.gegen_termin = min(kuenftig) if kuenftig else None
    eigener = min((d for d in titel.termine if d >= heute), default=None)
    if eigener is None and titel.gegen_termin is None:
        titel.gegenprobe = "beide fehlen"
    elif eigener is None or titel.gegen_termin is None:
        titel.gegenprobe = "einer fehlt"
    else:
        diff = abs((eigener - titel.gegen_termin).days)
        titel.gegenprobe = "gleicher Tag" if diff == 0 else ("±1 Tag" if diff == 1 else f"abweichend ({diff} Tage)")


def zaehle(titel: list[Titel]) -> dict:
    z = {k: 0 for k in ("datum", "spanne", "vergangen", "kein_termin", "fehler", "obergrenze")}
    fehler: dict[str, int] = {}
    for t in titel:
        z[t.art] = z.get(t.art, 0) + 1
        if t.fehler:
            fehler[t.fehler] = fehler.get(t.fehler, 0) + 1
    abstaende = [t.abstand_tage for t in titel if t.abstand_tage is not None]
    return {
        **z,
        "gesamt": len(titel),
        "mit_termin": z["datum"] + z["spanne"],
        "fehlerarten": fehler,
        "abstand": (min(abstaende), statistics.median(abstaende), max(abstaende)) if abstaende else None,
    }


def _datum_in(stempel: int, tz) -> str:
    return _dt.datetime.fromtimestamp(stempel, tz).date().isoformat()


def bericht(ergebnis: dict, abrufe: int, gedrosselt: int, laufzeit: float, heute: Date) -> str:
    z = ["## Wegwerf-Prüflauf Zahlentermine (yfinance `Ticker.calendar`)", ""]
    de = ergebnis.get("de")
    if de:
        k5, k50 = zaehle(de["titel"][:TOP_KARTE]), zaehle(de["titel"])
        anteil = k50["mit_termin"] / k50["gesamt"] if k50["gesamt"] else 0.0
        urteil = "ausreichend" if anteil >= FAUSTREGEL_ABDECKUNG and k5["mit_termin"] >= TOP_KARTE - 1 else "NICHT ausreichend"
        z.append(
            f"**DE-Abdeckung {urteil}:** {k5['mit_termin']} von {k5['gesamt']} Top-5 und "
            f"{k50['mit_termin']} von {k50['gesamt']} Top-50 haben einen künftigen Termin "
            f"(Faustregel des Skripts: Top-50 ≥ {FAUSTREGEL_ABDECKUNG:.0%} und Top-5 ≥ {TOP_KARTE - 1})."
        )
    quote = gedrosselt / abrufe if abrufe else 0.0
    z.append(
        f"**Drosselung {'tragbar' if quote <= FAUSTREGEL_DROSSELUNG else 'NICHT tragbar'}:** "
        f"{gedrosselt} von {abrufe} Abrufen gedrosselt "
        f"(Faustregel des Skripts: ≤ {FAUSTREGEL_DROSSELUNG:.0%})."
    )
    z += [
        "",
        f"Stand {heute.isoformat()} · Abrufe {abrufe} (Obergrenze {OBERGRENZE_ABRUFE}) · "
        f"Pause {PAUSE_SEKUNDEN} s · Laufzeit {laufzeit:.0f} s",
        "",
    ]
    for key in MAERKTE:
        m = ergebnis.get(key)
        if not m:
            z += [f"### {key.upper()}: kein eingefrorenes Ranking gefunden", ""]
            continue
        titel = m["titel"]
        z += [f"### {key.upper()} — Ranking {m['monat']}", ""]
        z += ["| Ticker | Rang | Termin(e) laut calendar | Art | Abstand (Tage) |", "|---|---|---|---|---|"]
        for t in titel[:TOP_KARTE]:
            termine = " – ".join(d.isoformat() for d in t.termine) or "—"
            art = t.art + (f" ({t.fehler})" if t.fehler else "")
            z.append(f"| {t.symbol} | {t.rang} | {termine} | {art} | {t.abstand_tage if t.abstand_tage is not None else '—'} |")
        z.append("")
        for name, teil in (("Top-5", titel[:TOP_KARTE]), (f"Top-{len(titel)}", titel)):
            k = zaehle(teil)
            ab = k["abstand"]
            z.append(
                f"- **{name}** ({k['gesamt']} Titel): mit künftigem Termin {k['mit_termin']} "
                f"(Einzeldatum {k['datum']}, Spanne {k['spanne']}); nur vergangene Termine {k['vergangen']}; "
                f"kein Termin {k['kein_termin']}; Abruf gescheitert {k['fehler']}"
                + (f" {k['fehlerarten']}" if k["fehlerarten"] else "")
                + (f"; nicht abgerufen (Obergrenze) {k['obergrenze']}" if k["obergrenze"] else "")
                + (f"; Abstand Tage min/Median/max {ab[0]}/{ab[1]:g}/{ab[2]}" if ab else "")
            )
        felder: dict[str, int] = {}
        for t in titel:
            for f in t.felder:
                felder[f] = felder.get(f, 0) + 1
        z.append(
            "- Feldnamen in `calendarEvents.earnings` (Anzahl Titel): "
            + (", ".join(f"`{f}` ({n})" for f, n in sorted(felder.items())) or "keine Rohantwort erhalten")
        )
        z.append("")
        z += [
            f"Gegenprobe und Zeitstempel, oberste {TOP_GEGENPROBE}:",
            "",
            "| Ticker | calendar (yfinance) | get_earnings_dates | Vergleich | Roh-Zeitstempel | UTC-Datum | Börsenzeit-Datum |",
            "|---|---|---|---|---|---|---|",
        ]
        tz = BOERSENZEIT[key]
        for t in titel[:TOP_GEGENPROBE]:
            roh = ", ".join(str(s) for s in t.roh) or "—"
            utc = ", ".join(_datum_in(s, _dt.timezone.utc) for s in t.roh) or "—"
            lokal = ", ".join(_datum_in(s, tz) for s in t.roh) or "—"
            z.append(
                f"| {t.symbol} | {', '.join(d.isoformat() for d in t.termine) or '—'} | "
                f"{t.gegen_termin.isoformat() if t.gegen_termin else '—'} | {t.gegenprobe or '—'} | "
                f"{roh} | {utc} | {lokal} |"
            )
        z.append("")
    z += [
        "### Kurzbewertung",
        "",
        "Die beiden fett gedruckten Sätze oben tragen die Entscheidung. Weichen "
        "UTC- und Börsenzeit-Datum in der Zeitstempel-Tabelle voneinander ab, "
        "verrutscht ein Termin je nach Zeitzone um einen Tag. Feldnamen, die nach "
        "„geschätzt/bestätigt“ klingen, zeigen, ob Yahoo dieses Merkmal liefert "
        "(yfinance selbst gibt es nicht weiter).",
        "",
    ]
    return "\n".join(z) + "\n"


def main(
    argv: list[str] | None = None,
    *,
    ticker_factory=None,
    mitschnitt: Mitschnitt | None = None,
    sleep=time.sleep,
    heute: Date | None = None,
    ranking_root: Path = RANKING_DIR,
) -> int:
    start = time.monotonic()
    heute = heute or _dt.datetime.now(_dt.timezone.utc).date()
    if ticker_factory is None:  # pragma: no cover - echter Netzpfad
        import yfinance as yf

        yf.set_tz_cache_location(tempfile.mkdtemp(prefix="yf-tz-", dir=os.environ.get("RUNNER_TEMP")))
        mitschnitt = Mitschnitt()
        installiere_mitschnitt(mitschnitt)
        ticker_factory = yf.Ticker
    mitschnitt = mitschnitt or Mitschnitt()

    abrufe = 0
    gedrosselt = 0
    ergebnis: dict = {}
    for key in MAERKTE:
        ranking = latest_ranking(key, ranking_root)
        if ranking is None:
            log(f"[{key}] kein eingefrorenes Ranking -- uebersprungen.")
            continue
        zeilen = sorted(ranking["rangliste"], key=lambda r: (r["rang"], r["ticker"]))[:TOP_BREIT]
        titel = [Titel(symbol=r["ticker"], rang=r["rang"]) for r in zeilen]
        for i, t in enumerate(titel):
            if abrufe >= OBERGRENZE_ABRUFE:
                t.art = "obergrenze"
                continue
            if abrufe:
                sleep(PAUSE_SEKUNDEN)
            ticker = ticker_factory(t.symbol)
            abrufe += 1
            pruefe_kalender(t, ticker, mitschnitt, heute)
            gedrosselt += t.fehler == "drosselung"
            if i < TOP_GEGENPROBE and abrufe < OBERGRENZE_ABRUFE:
                sleep(PAUSE_SEKUNDEN)
                abrufe += 1
                pruefe_gegenprobe(t, ticker, heute)
                gedrosselt += bool(t.gegenprobe and "drosselung" in t.gegenprobe)
            log(f"[{key}] {t.rang:>3} {t.symbol}: {t.art}{' ' + t.fehler if t.fehler else ''}")
        ergebnis[key] = {"monat": ranking["ranking_monat"], "titel": titel}

    text = bericht(ergebnis, abrufe, gedrosselt, time.monotonic() - start, heute)
    log(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

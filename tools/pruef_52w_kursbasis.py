"""WEGWERF-PRUEFLAUF "52W-Kursbasis" -- reine Diagnose, aendert keine Daten.

FRAGE (SESSION_HANDOVER.md §4 Punkt 20): Hou/Xue/Zhang 2020 (Anhang
A.1.11) rechnen die 52-Wochen-Naehe mit dem SPLIT-bereinigten Kurs, nicht
mit dem dividendenbereinigten. Das Tool rechnet mit Yahoos "Adj Close"
(dividenden- UND splitbereinigt). Wie viele DE-Top-5-Plaetze haetten sich an
den eingefrorenen Stichtagen mit "Close" (bei Yahoo mit auto_adjust=False
nur splitbereinigt) geaendert?

ABLAUF je eingefrorenem Stichtag (data/rankings/de_2026-07..11.json):
  a) KONTROLLE: 52W-Naehe mit Adj Close neu rechnen -- muss die
     gespeicherten Werte reproduzieren. Gelingt das nicht, ist der
     Vergleich fuer diesen Stichtag nur BEDINGT GUELTIG (wird zuerst und
     deutlich gemeldet).
  b) 52W-Naehe mit Close; Momentum-Perzentil und Handelbarkeit (= wer
     ueberhaupt in der Rangliste steht) UNVERAENDERT aus der Datei; Score
     und Rang mit den Gewichten aus `methode` der Datei.
  c) Top-5 alt gegen neu, Anzahl geaenderter Plaetze, groesste
     Rangverschiebungen, Kursabstand Adj Close/Close als grobe
     Dividenden-Spur.

KEINE ZWEIT-IMPLEMENTIERUNG: Kurse kommen ueber `data.download_prices`
(derselbe Weg wie im Lauf, auto_adjust=False liefert beide Reihen), die
Kennzahl ueber `scoring.high_52w_ratio`, Perzentil/Score ueber
`scoring.percentile_ranks`/`combined_score`, die Sortierung wie in
`ranking.build_ranking` (Score absteigend, dann Ticker). Nichts davon wird
hier geaendert, nur aufgerufen.

SCHREIBT NICHTS ins Repository. Ausgabe nur ins Log und -- falls gesetzt --
in die Datei aus GITHUB_STEP_SUMMARY (Job-Summary). Kein Push, kein ntfy.

DETERMINISMUS: Stichtage, Gewichte, Momentum-Perzentile und die
Rangliste kommen ausschliesslich aus den eingefrorenen Dateien; keine Uhr.
Einzige Fremdgroesse sind die von Yahoo HEUTE gelieferten historischen
Kurse -- genau deshalb gibt es Kontrolle a). Warum sie trotzdem gelingen
kann: Yahoo bereinigt Adj Close nachtraeglich auch um Dividenden NACH dem
Stichtag, aber mit EINEM Faktor fuer alle frueheren Tage -- das Verhaeltnis
Kurs/52-Wochen-Hoch bleibt davon unberuehrt. Der ausgegebene Kursabstand
Adj Close/Close enthaelt dagegen auch spaetere Dividenden und ist nur eine
grobe Spur.
"""

from __future__ import annotations

import datetime as _dt
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from momentum.config import HIGH_52W_WINDOW_DAYS, MARKETS_BY_KEY, TOP_N
from momentum.data import download_prices
from momentum.ranking import RANKING_DIR, ranking_path, read_ranking
from momentum.scoring import (
    InsufficientHistory,
    combined_score,
    high_52w_ratio,
    percentile_ranks,
)
from momentum.universe import UniverseNotReady, load_universe

Date = _dt.date
MARKT = "de"
MONATE = [(2026, m) for m in range(7, 12)]

# Die Datei speichert high_52w auf 8 Nachkommastellen gerundet
# (ranking.build_ranking) -- mehr Genauigkeit kann die Kontrolle nicht
# verlangen.
TOLERANZ_KONTROLLE = 1e-6


def log(text: str = "") -> None:
    print(text, flush=True)


@dataclass
class StichtagErgebnis:
    monat: str
    stichtag: Date
    gewichte: tuple[float, float]
    titel_gesamt: int
    kontrolle_abweichungen: list[tuple[str, float, float]] = field(default_factory=list)
    fehlt_bei_yahoo: list[str] = field(default_factory=list)
    ohne_stichtagskurs: list[str] = field(default_factory=list)
    close_luecke: list[str] = field(default_factory=list)
    top_alt: list[str] = field(default_factory=list)
    top_neu: list[str] = field(default_factory=list)
    verschiebungen: list[tuple[str, int, int]] = field(default_factory=list)
    kursabstand: dict[str, float] = field(default_factory=dict)

    @property
    def kontrolle_ok(self) -> bool:
        return not self.kontrolle_abweichungen and not self.fehlt_bei_yahoo and not self.ohne_stichtagskurs

    @property
    def geaenderte_plaetze(self) -> int:
        return sum(1 for alt, neu in zip(self.top_alt, self.top_neu) if alt != neu)

    @property
    def neu_in_top5(self) -> list[str]:
        return [t for t in self.top_neu if t not in self.top_alt]


def _fenster_tage(reihe: dict[Date, float], stichtag: Date) -> set[Date]:
    beginn = stichtag - _dt.timedelta(days=HIGH_52W_WINDOW_DAYS)
    return {d for d in reihe if beginn <= d <= stichtag}


def pruefe_stichtag(ranking: dict, adjusted: dict, close: dict) -> StichtagErgebnis:
    """Ein eingefrorenes Ranking gegen beide Kursreihen stellen. Rein: keine
    Netz-, Datei- oder Uhrzugriffe -- alles kommt als Argument."""
    stichtag = Date.fromisoformat(ranking["stichtag"])
    methode = ranking["methode"]
    w_mom, w_52w = methode["gewicht_momentum_12_1"], methode["gewicht_high_52w"]
    zeilen = ranking["rangliste"]
    erg = StichtagErgebnis(
        monat=ranking["ranking_monat"], stichtag=stichtag,
        gewichte=(w_mom, w_52w), titel_gesamt=len(zeilen),
    )

    neu_52w: dict[str, float] = {}
    for zeile in zeilen:
        t = zeile["ticker"]
        if t not in adjusted or t not in close:
            erg.fehlt_bei_yahoo.append(t)
            continue
        try:
            kontrolle = high_52w_ratio(adjusted[t], stichtag)
        except InsufficientHistory:
            erg.ohne_stichtagskurs.append(t)
            continue
        if abs(kontrolle - zeile["high_52w"]) > TOLERANZ_KONTROLLE:
            erg.kontrolle_abweichungen.append((t, zeile["high_52w"], kontrolle))
        # Mini-Stopp-Kriterium je Titel: hat die Close-Reihe im
        # 52-Wochen-Fenster weniger Tage als die Adj-Close-Reihe, waere der
        # Vergleich nicht Gleiches gegen Gleiches -- Titel faellt aus der
        # Neuberechnung, wird gezaehlt und gemeldet.
        if not _fenster_tage(adjusted[t], stichtag) <= _fenster_tage(close[t], stichtag):
            erg.close_luecke.append(t)
            continue
        neu_52w[t] = high_52w_ratio(close[t], stichtag)
        erg.kursabstand[t] = 1.0 - adjusted[t][stichtag] / close[t][stichtag]

    # Titel ohne neue 52W-Naehe behalten ihren gespeicherten Wert -- sonst
    # wuerde ihr Wegfall allein die Perzentile der anderen verschieben. Sie
    # stehen gezaehlt in fehlt_bei_yahoo/ohne_stichtagskurs/close_luecke.
    werte = {z["ticker"]: neu_52w.get(z["ticker"], z["high_52w"]) for z in zeilen}
    pct_52w = percentile_ranks(werte)
    neu = []
    for z in zeilen:
        score = combined_score(z["perzentil_momentum"], pct_52w[z["ticker"]], w_mom, w_52w)
        neu.append((round(score, 6), z["ticker"]))
    neu.sort(key=lambda st: (-st[0], st[1]))
    rang_neu = {t: i for i, (_, t) in enumerate(neu, start=1)}
    rang_alt = {z["ticker"]: z["rang"] for z in zeilen}

    erg.top_alt = list(ranking["top"][:TOP_N])
    erg.top_neu = [t for _, t in neu[:TOP_N]]
    erg.verschiebungen = sorted(
        ((t, rang_alt[t], rang_neu[t]) for t in rang_alt if rang_alt[t] != rang_neu[t]),
        key=lambda v: (-abs(v[1] - v[2]), v[0]),
    )
    return erg


def bericht(ergebnisse: list[StichtagErgebnis], survivorship: str) -> str:
    z = ["## Wegwerf-Prüflauf 52W-Kursbasis (DE, Close statt Adj Close)", ""]
    gueltig = all(e.kontrolle_ok for e in ergebnisse)
    z.append(
        "**Kontrolle a): Adj Close reproduziert die eingefrorenen Werte — "
        + ("JA, für alle Stichtage.**" if gueltig else "NEIN, siehe Markierungen — Vergleich dort nur BEDINGT GÜLTIG.**")
    )
    luecken = sum(len(e.close_luecke) for e in ergebnisse)
    if luecken:
        z.append(
            f"**MINI-STOPP: Close im 52-Wochen-Fenster unvollständig bei {luecken} "
            "Titel-Stichtagen** — diese Titel behalten ihren alten Wert, das Ergebnis "
            "ist dort nicht aussagekräftig."
        )
    z += ["", f"_{survivorship}_", ""]
    z.append("| Stichtag | Gewichte | Kontrolle | Top-5 alt | Top-5 neu | geänderte Plätze | neu in Top-5 |")
    z.append("|---|---|---|---|---|---|---|")
    for e in ergebnisse:
        z.append(
            f"| {e.stichtag} | {e.gewichte[0]:.1f}/{e.gewichte[1]:.1f} | "
            f"{'ok' if e.kontrolle_ok else '**BEDINGT**'} | {', '.join(e.top_alt)} | "
            f"{', '.join(e.top_neu)} | {e.geaenderte_plaetze} | {', '.join(e.neu_in_top5) or '—'} |"
        )
    z.append("")
    for e in ergebnisse:
        z.append(f"### {e.stichtag} ({e.titel_gesamt} Titel)")
        z.append(
            f"- Kontroll-Abweichungen: {len(e.kontrolle_abweichungen)}; fehlt bei Yahoo: "
            f"{len(e.fehlt_bei_yahoo)}; ohne Stichtagskurs: {len(e.ohne_stichtagskurs)}; "
            f"Close-Lücke im Fenster: {len(e.close_luecke)}"
        )
        for t, alt, neu in e.kontrolle_abweichungen[:10]:
            z.append(f"  - **{t}**: gespeichert {alt:.8f}, neu (Adj Close) {neu:.8f}")
        for name, liste in (
            ("fehlt bei Yahoo", e.fehlt_bei_yahoo),
            ("ohne Stichtagskurs", e.ohne_stichtagskurs),
            ("Close-Lücke", e.close_luecke),
        ):
            if liste:
                z.append(f"  - {name}: {', '.join(liste)}")
        groesste = e.verschiebungen[:5]
        z.append(
            "- Größte Rangverschiebungen: "
            + (", ".join(f"{t} {a}→{n}" for t, a, n in groesste) or "keine")
        )
        if e.kursabstand:
            spur = sorted(e.kursabstand.items(), key=lambda kv: -kv[1])[:5]
            z.append(
                "- Größter Abstand Adj Close zu Close am Stichtag (grobe Dividenden-Spur): "
                + ", ".join(f"{t} {a * 100:.1f} %" for t, a in spur)
            )
        z.append("")
    return "\n".join(z) + "\n"


def main(argv: list[str] | None = None, *, downloader=None, ranking_root: Path = RANKING_DIR) -> int:
    rankings = []
    for jahr, monat in MONATE:
        pfad = ranking_path(MARKT, jahr, monat, ranking_root)
        if not pfad.exists():
            log(f"FEHLT: {pfad} -- Stichtag uebersprungen und hier gemeldet.")
            continue
        rankings.append(read_ranking(pfad))
    if not rankings:
        log("Keine eingefrorene DE-Datei gefunden -- nichts zu pruefen.")
        return 1

    benoetigt = sorted({z["ticker"] for r in rankings for z in r["rangliste"]})
    try:
        heute = set(load_universe(MARKETS_BY_KEY[MARKT].universe_file).tickers)
        nicht_mehr = [t for t in benoetigt if t not in heute]
        survivorship = (
            f"Survivorship-Hinweis: {len(benoetigt) - len(nicht_mehr)} von {len(benoetigt)} "
            f"geprüften Titeln stehen noch im heutigen DE-Universum, {len(nicht_mehr)} nicht mehr"
            + (f" ({', '.join(nicht_mehr)})" if nicht_mehr else "")
            + ". Geprüft wird trotzdem jeder Titel der eingefrorenen Ranglisten, nicht das heutige Universum."
        )
    except (UniverseNotReady, OSError) as exc:
        survivorship = f"Survivorship-Hinweis: heutiges DE-Universum nicht lesbar ({exc})."

    stichtage = [Date.fromisoformat(r["stichtag"]) for r in rankings]
    start = min(stichtage) - _dt.timedelta(days=HIGH_52W_WINDOW_DAYS + 7)
    ende = max(stichtage)
    log(f"Lade {len(benoetigt)} Titel {start}..{ende} (auto_adjust=False, Adj Close + Close)")
    bundle = download_prices(benoetigt, start, ende, downloader=downloader)
    log(f"Geliefert: {bundle.stats.delivered} von {len(benoetigt)}; ohne Daten: {bundle.stats.empty_tickers}")

    ergebnisse = [pruefe_stichtag(r, bundle.adjusted, bundle.close) for r in rankings]
    text = bericht(ergebnisse, survivorship)
    log(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

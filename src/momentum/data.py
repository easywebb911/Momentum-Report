"""Datenbeschaffung ueber yfinance -- die einzige Stelle mit Netzzugriff.

Grundsatz: bereinigte Kurse (Dividenden UND Splits) fuer alles, was
gerechnet wird -- die Studien messen Gesamtrenditen (Beleg total_return).

Warum der Download mit auto_adjust=False laeuft, obwohl bereinigt gerechnet
wird: mit diesem Schalter liefert Yahoo zusaetzlich zur bereinigten Reihe
('Adj Close') auch den Schlusskurs wie gehandelt ('Close'). Gerechnet wird
ausschliesslich mit 'Adj Close' -- inhaltlich identisch zu auto_adjust=True.
Der unbereinigte 'Close' wird NUR fuer den Handelbarkeits-Filter gebraucht
(Umsatz = Kurs wie gehandelt x Stueck); mit bereinigten Kursen waere der
Umsatz vergangener Tage nach einer Dividende systematisch zu klein.
tests/network/test_adjustment_live.py haelt fest, dass 'Adj Close' hier
tatsaechlich die Gesamtrendite traegt.

Nicht-endliche Zeilen (NaN, inf) werden an der Quelle verworfen und
gezaehlt; die Zahl steht im Lauf-Status und auf der Seite.
"""

from __future__ import annotations

import datetime as _dt
import time
from dataclasses import dataclass, field

from .config import (
    DOWNLOAD_BACKOFF_SECONDS,
    DOWNLOAD_CHUNK_SIZE,
    DOWNLOAD_RETRIES,
)
from .scoring import is_finite

Date = _dt.date

# Wie viele der juengsten Tage der Beleg-Zaehler nach aussen meldet.
VERWORFEN_TAGE_MAX = 3


@dataclass
class FetchStats:
    """Zaehler fuer den Lauf-Status -- alles, was verworfen wurde, wird sichtbar."""

    requested: int = 0
    delivered: int = 0
    rows_total: int = 0
    rows_dropped_nonfinite: int = 0
    empty_tickers: list[str] = field(default_factory=list)
    failed_chunks: list[str] = field(default_factory=list)
    # BELEG-ZAEHLER (reine Beobachtung, aendert nichts daran, WELCHE Zeilen
    # verworfen werden): Von den wegen nicht-endlichem Adj Close verworfenen
    # Zeilen -- wie viele trugen trotzdem einen gueltigen Rohkurs (Close)?
    # Und an welchen Tagen? Zweck: belegen, ob Yahoo bei der naechtlichen
    # Verzoegerung die Tageszeile MIT Rohkurs liefert und nur Adj Close
    # fehlt (Annahme hinter Variante V3 der Stichtags-Pruefung, siehe
    # SESSION_HANDOVER.md §4 Punkt 16). Es gilt immer:
    #   rows_dropped_with_close + rows_dropped_without_close
    #       == rows_dropped_nonfinite
    rows_dropped_with_close: int = 0
    rows_dropped_without_close: int = 0
    # Tag -> Anzahl verworfener Zeilen (= Anzahl Titel, eine Zeile je Titel
    # und Tag). Vollstaendig im Speicher; nach aussen nur die juengsten
    # VERWORFEN_TAGE_MAX Tage, damit status.json klein bleibt.
    dropped_by_day: dict[Date, int] = field(default_factory=dict)

    def dropped_by_day_newest(self) -> dict[str, int]:
        """Die juengsten VERWORFEN_TAGE_MAX Tage, aufsteigend sortiert."""
        tage = sorted(self.dropped_by_day)[-VERWORFEN_TAGE_MAX:]
        return {tag.isoformat(): self.dropped_by_day[tag] for tag in tage}

    def as_dict(self) -> dict:
        return {
            "angefragt": self.requested,
            "geliefert": self.delivered,
            "zeilen_gesamt": self.rows_total,
            "zeilen_verworfen_nicht_endlich": self.rows_dropped_nonfinite,
            "ticker_ohne_daten": sorted(self.empty_tickers),
            "fehlgeschlagene_bloecke": self.failed_chunks,
            # Additiv (Beleg-Zaehler, siehe oben) -- kein bestehendes Feld
            # geaendert.
            "zeilen_verworfen_mit_rohkurs": self.rows_dropped_with_close,
            "zeilen_verworfen_ohne_rohkurs": self.rows_dropped_without_close,
            "verworfen_je_tag_juengste": self.dropped_by_day_newest(),
        }


@dataclass
class PriceBundle:
    """Alles, was der Rest des Programms an Kursen braucht."""

    # Ticker -> {Datum: bereinigter Schlusskurs}
    adjusted: dict[str, dict[Date, float]]
    # Ticker -> {Datum: Umsatz in Heimatwaehrung (Kurs wie gehandelt x Stueck)}
    turnover: dict[str, dict[Date, float]]
    stats: FetchStats
    # Ticker -> {Datum: Schlusskurs WIE GEHANDELT, unbereinigt}
    #
    # Geht in KEINE Rechnung ein -- weder Score noch Rang noch Anzeige. Er
    # existiert allein fuer den DE-Kursvergleich (siehe kursvergleich.py):
    # die Bewertungskurse der iShares-Bestandslisten sind nicht
    # dividendenbereinigt, und nur Gleiches darf gegen Gleiches gestellt
    # werden. Der bereinigte Kurs laege nach jeder Dividende systematisch
    # daneben und wuerde einen Bruch melden, wo keiner ist.
    close: dict[str, dict[Date, float]] = field(default_factory=dict)

    def tickers(self) -> list[str]:
        return sorted(self.adjusted)


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _extract(frame, ticker: str, single: bool):
    """Spalten eines Tickers aus dem yfinance-Ergebnis holen.

    yfinance liefert je nach Version und Anzahl der Ticker mal flache, mal
    zweistufige Spalten -- besonders beim EINZELNEN Ticker (die Indizes der
    Trend-Ampel!) ist das nicht verlaesslich. Deshalb wird hier die Form
    geprueft und nicht angenommen.
    """
    spalten = getattr(frame, "columns", None)
    if spalten is None:
        return None
    if getattr(spalten, "nlevels", 1) > 1:
        if ticker in spalten.get_level_values(0):
            return frame[ticker]
        # Manche Fassungen drehen die Ebenen (Feld, Ticker).
        if ticker in spalten.get_level_values(-1):
            return frame.xs(ticker, axis=1, level=-1)
        return None
    # Flache Spalten: nur beim Einzelabruf eindeutig diesem Ticker zuzuordnen.
    return frame if single else None


def download_prices(
    tickers: list[str],
    start: Date,
    end: Date,
    *,
    downloader=None,
    sleep=time.sleep,
) -> PriceBundle:
    """Kurse laden. `downloader` ist injizierbar, damit Tests ohne Netz laufen.

    end ist EINSCHLIESSLICH; yfinance bekommt intern den Folgetag.
    """
    if downloader is None:  # pragma: no cover - echter Netzpfad
        import yfinance as yf

        def downloader(batch, start_, end_):
            return yf.download(
                tickers=batch,
                start=start_.isoformat(),
                end=(end_ + _dt.timedelta(days=1)).isoformat(),
                auto_adjust=False,
                actions=False,
                progress=False,
                group_by="ticker",
                threads=False,
            )

    stats = FetchStats(requested=len(tickers))
    adjusted: dict[str, dict[Date, float]] = {}
    turnover: dict[str, dict[Date, float]] = {}
    roh: dict[str, dict[Date, float]] = {}

    for batch in _chunks(sorted(set(tickers)), DOWNLOAD_CHUNK_SIZE):
        frame = None
        last_error: Exception | None = None
        for attempt in range(DOWNLOAD_RETRIES):
            try:
                frame = downloader(batch, start, end)
                break
            except Exception as exc:  # noqa: BLE001 - jede Quelle darf zicken
                last_error = exc
                if attempt < DOWNLOAD_RETRIES - 1:
                    sleep(DOWNLOAD_BACKOFF_SECONDS * (attempt + 1))
        if frame is None or getattr(frame, "empty", True):
            stats.failed_chunks.append(
                f"{batch[0]}..{batch[-1]}: {type(last_error).__name__ if last_error else 'leer'}"
            )
            continue

        single = len(batch) == 1
        for ticker in batch:
            sub = _extract(frame, ticker, single)
            if sub is None or getattr(sub, "empty", True):
                stats.empty_tickers.append(ticker)
                continue
            series_adj: dict[Date, float] = {}
            series_turnover: dict[Date, float] = {}
            series_roh: dict[Date, float] = {}
            for stamp, row in sub.iterrows():
                stats.rows_total += 1
                day = stamp.date() if hasattr(stamp, "date") else stamp
                adj = row.get("Adj Close")
                close = row.get("Close")
                volume = row.get("Volume")
                # `close_valid` haengt bewusst NICHT von `adj` ab: series_roh
                # ist der score-unabhaengige Vergleichspfad (siehe
                # PriceBundle.close-Docstring), der laut Modulkopf von
                # kursvergleich.py "von Yahoo vollstaendig unabhaengig" sein
                # soll. Ein Tag mit gueltigem Close aber ungueltigem Adj
                # Close (z. B. eine spaete Nachbereinigung) darf ihm daher
                # nicht verlorengehen.
                close_valid = is_finite(close) and close > 0
                if close_valid:
                    series_roh[day] = float(close)
                if not is_finite(adj) or float(adj) <= 0:
                    stats.rows_dropped_nonfinite += 1
                    # Beleg-Zaehler: nur zaehlen, nichts anders entscheiden.
                    if close_valid:
                        stats.rows_dropped_with_close += 1
                    else:
                        stats.rows_dropped_without_close += 1
                    stats.dropped_by_day[day] = stats.dropped_by_day.get(day, 0) + 1
                    continue
                # Ab hier unveraendert: series_adj (Score-Pfad) und
                # series_turnover (Handelbarkeits-Filter, ebenfalls
                # score-relevant) bleiben an die adj-Pruefung gebunden.
                series_adj[day] = float(adj)
                if close_valid and is_finite(volume) and volume >= 0:
                    series_turnover[day] = float(close) * float(volume)
            if not series_adj:
                stats.empty_tickers.append(ticker)
                continue
            adjusted[ticker] = series_adj
            turnover[ticker] = series_turnover
            roh[ticker] = series_roh

    stats.delivered = len(adjusted)
    if stats.rows_dropped_nonfinite:
        # Eine Zeile im Job-Log je Abruf mit verworfenen Zeilen. Index und
        # Titel werden getrennt abgerufen (siehe run.py), erscheinen also
        # als getrennte Zeilen; erkennbar am ersten Ticker und der Anzahl.
        erster = sorted(set(tickers))[0] if tickers else "-"
        print(
            f"[daten] {len(set(tickers))} Titel (ab {erster}): "
            f"{stats.rows_dropped_nonfinite} Zeilen ohne gueltiges Adj Close "
            f"verworfen, davon mit Rohkurs {stats.rows_dropped_with_close}, "
            f"ohne Rohkurs {stats.rows_dropped_without_close}; juengste Tage "
            f"{stats.dropped_by_day_newest()}",
            flush=True,
        )
    return PriceBundle(adjusted=adjusted, turnover=turnover, stats=stats, close=roh)


# --------------------------------------------------------------------------
# Naechste Quartalszahlen je Top-5-Titel (reine Anzeige)
#
# Grundlage: Pruef-Lauf Zahlentermine 20.12.2026 (SESSION_HANDOVER.md §4
# Punkt 23): `Ticker.calendar` lieferte US 50/50, DE 49/50 einen kuenftigen
# Termin, 0 Drosselung, Datum in UTC und Boersenzeit gleich.
#
# Geht in KEINE Rechnung ein -- weder Score noch Rang noch Filter -- und
# wird NIRGENDS gespeichert (nicht im Ranking, nicht in top5.json, nicht in
# status.json). Nur die Karte zeigt ihn. Ob Yahoo den Termin als
# "geschaetzt" fuehrt, gibt `Ticker.calendar` nicht weiter; deshalb steht
# auf der Karte nur der allgemeine Hinweis "laut Yahoo, ohne Gewaehr".
#
# Fail-soft: JEDE Ausnahme fuehrt zu "kein Termin" und wird im Log
# gezaehlt -- dieser Abruf darf den Lauf nie abbrechen.
# --------------------------------------------------------------------------

# Feste Pause zwischen zwei Abrufen (Sekunden). Bei hoechstens 5 Titeln je
# Markt sind das wenige Sekunden je Lauf.
ZAHLENTERMIN_PAUSE_SEKUNDEN = 1.0


@dataclass(frozen=True)
class Zahlentermin:
    """Naechster Termin der Quartalszahlen laut Yahoo.

    von == bis: Einzeldatum. von < bis: Yahoo nennt nur eine Spanne.
    """

    von: Date
    bis: Date

    @property
    def ist_spanne(self) -> bool:
        return self.von != self.bis


def _calendar_yahoo(ticker: str):  # pragma: no cover - echter Netzpfad
    import yfinance as yf

    return yf.Ticker(ticker).calendar


def _termin_aus_calendar(kalender, heute: Date) -> tuple[Zahlentermin | None, str]:
    """(Termin oder None, Art). Art: datum | spanne | vergangen | leer | unerwartet.

    "unerwartet" heisst: die Antwort hat eine andere Form als im Pruef-Lauf
    (kein Dict, kein Feld "Earnings Date", kein reines Datum, mehr als zwei
    Eintraege). Dann wird NICHTS umgebogen -- die Karte zeigt keinen
    Termin, das Log nennt die Art.
    """
    if not kalender:
        return None, "leer"
    if not isinstance(kalender, dict):
        return None, "unerwartet"
    tage = kalender.get("Earnings Date")
    if tage is None:
        return None, "leer"
    if not isinstance(tage, (list, tuple)):
        return None, "unerwartet"
    if not tage:
        return None, "leer"
    # datetime ist eine Unterklasse von date -- ausdruecklich ausschliessen:
    # eine Uhrzeit war im Pruef-Lauf nicht vorgesehen und wird gemeldet,
    # nicht still auf einen Tag gekuerzt.
    if len(tage) > 2 or not all(
        isinstance(t, Date) and not isinstance(t, _dt.datetime) for t in tage
    ):
        return None, "unerwartet"
    von, bis = min(tage), max(tage)
    if bis < heute:
        return None, "vergangen"
    termin = Zahlentermin(von=von, bis=bis)
    return termin, ("spanne" if termin.ist_spanne else "datum")


def lade_zahlentermine(
    tickers: list[str],
    heute: Date,
    *,
    abrufer=None,
    sleep=time.sleep,
    log=print,
) -> dict[str, Zahlentermin]:
    """Je Ticker EIN Abruf `Ticker.calendar`, feste Pause dazwischen.

    Gibt nur Ticker MIT kuenftigem Termin zurueck; fehlt ein Ticker im
    Ergebnis, heisst das "kein Termin". `abrufer` ist die Test-Naht
    (ticker -> calendar-Dict); ohne ihn laeuft der echte Yahoo-Abruf.
    """
    if abrufer is None:  # pragma: no cover - echter Netzpfad
        abrufer = _calendar_yahoo
    ergebnis: dict[str, Zahlentermin] = {}
    arten: dict[str, int] = {}
    for i, ticker in enumerate(tickers):
        if i:
            sleep(ZAHLENTERMIN_PAUSE_SEKUNDEN)
        try:
            termin, art = _termin_aus_calendar(abrufer(ticker), heute)
        except Exception as exc:  # noqa: BLE001 - Anzeige darf den Lauf nie stoppen
            termin, art = None, f"fehler_{type(exc).__name__}"
        arten[art] = arten.get(art, 0) + 1
        if termin is not None:
            ergebnis[ticker] = termin
    log(
        f"[zahlen] {len(tickers)} Titel (ab {tickers[0] if tickers else '-'}), "
        f"{len(ergebnis)} mit Termin; Arten {dict(sorted(arten.items()))}"
    )
    return ergebnis

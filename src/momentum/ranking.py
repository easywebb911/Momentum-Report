"""Monats-Ranking bilden und einfrieren.

ZENTRALE MECHANIK (Literaturtreue): Ein Ranking entsteht EINMAL pro Monat,
zum letzten Handelstag. Danach ist es eingefroren -- werktaegliche Laeufe
aktualisieren nur noch Anzeige-Kurse. Ein Lauf mitten im Monat darf Score,
Rang und Top-5 NICHT veraendern, weil die Evidenz monatlich ist.

Technisch durchgesetzt: eine einmal geschriebene Ranking-Datei wird nie
wieder ueberschrieben (write_ranking weigert sich). Die Dateien enthalten
bewusst KEINEN Erzeugungs-Zeitstempel, damit "zweimal derselbe Stichtag auf
denselben Daten" byte-identische Dateien ergibt.
"""

from __future__ import annotations

import datetime as _dt
import json
from collections.abc import Iterable
from pathlib import Path

from .config import (
    LIQUIDITY_MIN_MEDIAN_TURNOVER,
    LIQUIDITY_WINDOW_MONTHS,
    MIN_UNIVERSE_COVERAGE,
    SCHEMA_VERSION,
    TOP_N,
    Market,
)
from .data import PriceBundle
from .kursvergleich import NICHT_VORGESEHEN, Vergleich
from .riskfree import QUELLE_FEHLT
from .scoring import (
    InsufficientHistory,
    combined_score,
    high_52w_ratio,
    index_12m_return,
    median,
    momentum_12_1,
    ordinal_ranks,
    percentile_ranks,
    shift_month,
)
from .universe import Universe

Date = _dt.date

# Erster Stichtag ueberhaupt: rueckwirkend der letzte Handelstag Juli 2026.
START_RANKING_MONTH = (2026, 7)

RANKING_DIR = Path("data/rankings")


class RankingNotPossible(Exception):
    """Ranking kann nicht literaturtreu gebildet werden -- lauter Abbruch."""


# --------------------------------------------------------------------------
# Stichtags-Mechanik
# --------------------------------------------------------------------------


def is_last_weekday_of_month(day: Date) -> bool:
    """True, wenn nach `day` kein Werktag mehr in diesem Monat folgt."""
    probe = day + _dt.timedelta(days=1)
    while probe.month == day.month:
        if probe.weekday() < 5:
            return False
        probe += _dt.timedelta(days=1)
    return True


def due_months(today: Date, start: tuple[int, int] = START_RANKING_MONTH) -> list[tuple[int, int]]:
    """Monate, fuer die bis heute ein Ranking vorliegen muss.

    Regel, bewusst feiertagsfest formuliert:
      (a) Jeder ABGESCHLOSSENE Monat ist faellig -- dadurch holt der erste
          Lauf eines Monats ein wegen Feiertag oder Stoerung ausgefallenes
          Ranking rueckwirkend und mit korrektem Stichtag nach.
      (b) Der laufende Monat ist zusaetzlich faellig, sobald der Lauf am
          letzten WERKTAG des Monats stattfindet -- so kommt das Ranking im
          Normalfall noch am Stichtag selbst.
    Der Stichtag ist in beiden Faellen der letzte Handelstag des Monats,
    wie ihn die Indexreihe ausweist (siehe resolve_asof).
    """
    last = (today.year, today.month)
    if not is_last_weekday_of_month(today):
        last = shift_month(today.year, today.month, -1)
    out: list[tuple[int, int]] = []
    cursor = start
    guard = 0
    while cursor <= last and guard < 600:
        out.append(cursor)
        cursor = shift_month(cursor[0], cursor[1], +1)
        guard += 1
    return out


def resolve_asof(index_series: dict[Date, float], year: int, month: int, today: Date) -> Date:
    """Letzter Handelstag des Monats laut Indexreihe, hoechstens heute.

    Der Marktindex dient als Handelskalender: er hat genau an Handelstagen
    einen Kurs. Damit braucht das Tool keine gepflegte Feiertagsliste.
    """
    days = [d for d in index_series if d.year == year and d.month == month and d <= today]
    if not days:
        raise RankingNotPossible(
            f"Kein Indexkurs im Monat {year}-{month:02d} -- Stichtag nicht bestimmbar."
        )
    return max(days)


def _letzter_kalender_werktag_des_monats(year: int, month: int) -> Date:
    """Letzter Werktag (Mo-Fr) DIESES Kalendermonats -- reine
    Kalenderarithmetik, bewusst OHNE Feiertagsliste (derselbe Grundsatz wie
    bei resolve_asof: der Index selbst ist der Handelskalender). Dient nur
    als VERGLEICHSWERT fuer zurueckhaltungsgrund() unten, nie als eigener
    Stichtag-Kandidat."""
    if month == 12:
        first_next = Date(year + 1, 1, 1)
    else:
        first_next = Date(year, month + 1, 1)
    tag = first_next - _dt.timedelta(days=1)
    while tag.weekday() >= 5:
        tag -= _dt.timedelta(days=1)
    return tag


def _werktage_seit(tag: Date, bis: Date) -> int:
    """Anzahl Werktage (Mo-Fr) streng NACH `tag`, bis einschliesslich `bis`.

    Reine Zaehlschleife, hoechstens ein paar Dutzend Tage (der Abstand
    zwischen einem Monatsende und dem naechsten Lauf) -- Performance ist
    hier nie das Thema."""
    anzahl = 0
    probe = tag + _dt.timedelta(days=1)
    while probe <= bis:
        if probe.weekday() < 5:
            anzahl += 1
        probe += _dt.timedelta(days=1)
    return anzahl


# Ab wie vielen Werktagen nach dem Monats-Stichtag ein zurueckgehaltener
# Monat als "Feiertag, keine Luecke" gilt (R1) bzw. als lauter Alarm gemeldet
# wird (R3). Getrennt benannt, auch wenn beide Zahlen zufaellig gleich
# anfangen koennten -- es sind zwei verschiedene Entscheidungen.
WERKTAGE_BIS_FEIERTAG_ANGENOMMEN = 2
WERKTAGE_BIS_ALARM = 3


def zurueckhaltungsgrund(
    universe_tickers: Iterable[str],
    bundle: PriceBundle,
    asof: Date,
    year: int,
    month: int,
    today: Date,
) -> str | None:
    """V2 der Stichtags-Pruefung (Entwurf SESSION_HANDOVER.md §4 Punkt 16,
    Diagnose 01.11.2026, Entscheidung Easy 05.11.2026): haelt einen von
    resolve_asof gefundenen Stichtag-KANDIDATEN zurueck, wenn er noch keine
    verlaessliche Grundlage hat -- ohne selbst je einen anderen Stichtag zu
    waehlen oder ein Einfrieren auszuloesen. `None` heisst: kein Grund,
    `asof` gilt.

    R1, Index-Luecke: Liegt der letzte KALENDER-Werktag (Mo-Fr) dieses
    Monats NACH `asof`, ist die Indexreihe selbst noch unvollstaendig --
    entweder der naechtliche Yahoo-Verzug (der juengste Handelstag fehlt
    noch) oder ein echter Boersen-Feiertag. Beides sieht in der Indexreihe
    GLEICH aus; unterschieden wird nur durch VERGANGENE ZEIT, nicht durch
    eine Feiertagsliste: unter WERKTAGE_BIS_FEIERTAG_ANGENOMMEN Werktage
    seit diesem Kalendertag -> zurueckhalten (koennte noch Verzug sein); ab
    der Schwelle -> `asof` (der naechste vorhandene Indextag) gilt als
    Feiertag, R1 haelt nicht mehr zurueck.

    R2, Titel-Luecke: Hat am (durch R1 bereits akzeptierten) `asof` weniger
    als die Haelfte der Titel, die ueberhaupt Kurse liefern ("delivered",
    identisch zu build_ranking()s eigener Definition), tatsaechlich einen
    Kurs genau an diesem Tag -> zurueckhalten. Beleg fuer die 50-%-Schwelle
    (Sparring-Diagnose 29.11.2026, aus echten Lauf-Logs gegengeprueft):
    die beiden bekannten Verzugs-Faelle (Lauf 94 US, Lauf 95 DE,
    31.10.2026, Actions-Runs 41153318736/41183266440) zeigten je 0 von N
    liquiden Titeln mit Kurs am Kandidaten-Stichtag (Yahoo liefert den
    juengsten Handelstag fuer ALLE Titel gleichzeitig verspaetet, nicht
    titelweise) -- ein NORMALER Stichtag dagegen hatte seither nie mehr als
    eine Handvoll fehlende Titel auf hunderte (z. B. Lauf 96, 31.10.2026
    nachgeholt: 496 von 503 US-Titeln, 81 von 81 DE-Titeln bewertet). Die
    50-%-Schwelle trennt diese beiden bekannten Faelle also mit sehr
    grossem Abstand (0 % gegen praktisch 100 %) -- eine echte TEILLUECKE
    (z. B. 30 % oder 70 % fehlend) ist dagegen in keinem bisherigen Lauf
    beobachtet worden und damit durch keinen echten Fall ueberprueft; die
    50 % sind an dieser Stelle eine grosszuegige, aber nicht aus einem
    Grenzfall belegte Wahl. Einzelne fehlende Titel bleiben wie bisher
    (fallen einzeln raus, siehe build_ranking()s ohne_stichtagskurs).
    """
    letzter_werktag = _letzter_kalender_werktag_des_monats(year, month)
    if letzter_werktag > asof:
        vergangen = _werktage_seit(letzter_werktag, today)
        if vergangen < WERKTAGE_BIS_FEIERTAG_ANGENOMMEN:
            return (
                f"Index-Luecke (R1): letzter Kalender-Werktag {letzter_werktag} "
                f"liegt nach dem Index-Stichtag {asof}, erst {vergangen} von "
                f"{WERKTAGE_BIS_FEIERTAG_ANGENOMMEN} Werktagen seither vergangen."
            )
        # Ab hier: R1 haelt nicht mehr zurueck -- `asof` gilt als Feiertag.

    delivered = [t for t in universe_tickers if t in bundle.adjusted]
    mit_stichtagskurs = sum(1 for t in delivered if asof in bundle.adjusted[t])
    if delivered and mit_stichtagskurs < len(delivered) / 2:
        return (
            f"Titel-Luecke (R2): nur {mit_stichtagskurs} von {len(delivered)} "
            f"Titeln mit Kursen haben am Stichtag {asof} einen bereinigten "
            f"Kurs (unter der Haelfte)."
        )
    return None


def _juengster_werktag(tag: Date) -> Date:
    """Juengster Tag <= `tag`, der selbst ein Werktag (Mo-Fr) ist.

    Reine Kalenderarithmetik, hoechstens zwei Rueckschritte (Sa/So). Dient
    ausschliesslich dazu, den tatsaechlichen HANDELSTAG zu finden, wenn
    `tag` (das Laufdatum) bereits auf das Wochenende nach dem eigentlichen
    Monats-Stichtag gerutscht ist -- siehe zu_frueh_fuer_stichtag().
    """
    while tag.weekday() >= 5:
        tag -= _dt.timedelta(days=1)
    return tag


def zu_frueh_fuer_stichtag(market: Market, today: Date, jetzt_utc: _dt.time) -> bool:
    """True, wenn ein JETZT laufender Stichtags-Lauf fuer DIESEN Markt noch
    keinen echten Tages-SCHLUSSkurs geliefert bekommen haben kann.

    Nur relevant am letzten Werktag des Monats -- nur dann wuerde ein
    "zu frueher" Lauf ueberhaupt einen Monats-Stichtag einfrieren (siehe
    Aufrufstelle in run.py: die Pruefung greift ausschliesslich fuer den
    LAUFENDEN Monat, nie fuer einen nachgeholten aelteren).

    Bewusst KEIN Handelskalender und keine Feiertagsliste (siehe
    resolve_asof) -- nur ein grober Vergleich gegen
    `Market.stichtag_lauf_nicht_vor_utc`. Ob heute ueberhaupt ein
    Handelstag war, entscheidet weiterhin ausschliesslich resolve_asof
    anhand der Indexreihe; diese Funktion verhindert nur, dass ein
    untertaegiger Zwischenkurs UEBERHAUPT ERST als Kandidat in Frage kommt.

    Realer Anlass: Lauf 48, 31.08.2026 08:46 UTC (manueller Dispatch) --
    der damals eingefrorene DE-Kurs war nachweislich untertaegig, nicht der
    Endkurs (siehe SESSION_HANDOVER.md).

    SEIT DIESER FASSUNG datumsbewusst (vorheriger Fund: diese Funktion
    verglich nur `jetzt_utc.time()` ohne jede Datumskomponente -- rutschte
    ein Lauf ueber Mitternacht UTC auf einen Tag, der noch im selben Monat
    liegt und fuer den is_last_weekday_of_month() True ist (realer Fall:
    nominell Fr 30.10.2026 21:45 UTC, Start Sa 31.10. 02:45 UTC), hielt die
    Funktion eine blosse Uhrzeit wie "02:45" IMMER fuer "vor 21:00/16:30",
    unabhaengig vom Kalendertag -- der Monats-Stichtag wurde dadurch bis
    zum naechsten Lauf (oft erst der folgende Werktag) still zurueckgehalten,
    obwohl der Handelstag laengst abgeschlossen war. Der Vergleich laeuft
    deshalb jetzt gegen den vollen Zeitpunkt (Datum + Uhrzeit) des
    TATSAECHLICHEN Handelstags -- bei `today` selbst ein Werktag (der
    PR-#53-Normalfall) ist das exakt derselbe Tag wie zuvor, die Haertung
    bleibt dort unveraendert scharf; liegt `today` bereits NACH dem
    Handelstag (Wochenend-Rutsch), ist jede Uhrzeit an diesem spaeteren
    Tag zwangslaeufig nach Schluss -- nie mehr "zu frueh".
    """
    handelstag = _juengster_werktag(today)
    grenze = _dt.datetime.combine(handelstag, market.stichtag_lauf_nicht_vor_utc)
    jetzt = _dt.datetime.combine(today, jetzt_utc)
    return jetzt < grenze


# --------------------------------------------------------------------------
# Handelbarkeits-Filter (KEIN Signal)
# --------------------------------------------------------------------------


def median_turnover(series: dict[Date, float], asof: Date) -> float | None:
    """Median-Tagesumsatz der letzten 3 Monate vor dem Stichtag."""
    start_year, start_month = shift_month(asof.year, asof.month, -LIQUIDITY_WINDOW_MONTHS)
    window_start = _dt.date(start_year, start_month, 1)
    values = [v for d, v in series.items() if window_start <= d <= asof and v > 0]
    if not values:
        return None
    return median(values)


# --------------------------------------------------------------------------
# Ranking
# --------------------------------------------------------------------------


def build_ranking(
    market: Market,
    universe: Universe,
    bundle: PriceBundle,
    index_series: dict[Date, float],
    asof: Date,
    *,
    riskfree: tuple[float | None, str] = (None, QUELLE_FEHLT),
    kursvergleich: Vergleich | None = None,
) -> dict:
    """Das vollstaendige, eingefrorene Monats-Ranking eines Marktes.

    `riskfree` ist (Satz oder None, Herkunftstext) und geht AUSSCHLIESSLICH
    in die Trend-Ampel. Score, Perzentile und Rangfolge sehen den Zins nie
    -- das haelt tests/unit/test_trend_ueberschuss.py fest.

    `kursvergleich` ist das Verdikt der zweiten Kursquelle und wird hier
    NUR mitgeschrieben. Es geht in keine Kennzahl ein -- weder in Score,
    Perzentil, Rang, Kurs noch Trend-Ampel. Ein bereits verweigerter
    Vergleich kommt hier gar nicht erst an: der Lauf bricht vorher ab.

    Reihenfolge der Schritte ist inhaltlich bedeutsam:
      1. Handelbarkeits-Filter (Liquiditaet) -- reduziert nur die Auswahl
      2. Kennzahlen je Titel (12-1, 52W-Naehe)
      3. Perzentil-Raenge NUR innerhalb dieses Marktes (Beleg within_market)
      4. Score = gewichtetes Mittel beider Perzentile; die Gewichte kommen
         aus dem Gewichts-Fahrplan des Marktes fuer den Monat des
         Stichtags `asof` (config.Market.gewichte_fuer) -- NIE aus dem
         Lauf-Datum. Sortierung mit deterministischem Gleichstandsbruch
    """
    # Gewichte dieses Ranking-Monats, rein aus asof (siehe config.py,
    # "Gewichts-Fahrplan"). Dieselben zwei Zahlen gehen in den Score UND
    # in "methode" -- die Datei traegt so die tatsaechlich verwendeten
    # Gewichte ihres Monats, nicht die eines anderen.
    w_momentum, w_high_52w = market.gewichte_fuer(asof.year, asof.month)
    universe_tickers = list(universe.tickers)
    delivered = [t for t in universe_tickers if t in bundle.adjusted]
    coverage = len(delivered) / len(universe_tickers)
    if coverage < MIN_UNIVERSE_COVERAGE:
        raise RankingNotPossible(
            f"{market.key}: nur {coverage:.1%} des Universums mit Kursen "
            f"({len(delivered)}/{len(universe_tickers)}), Mindestabdeckung "
            f"{MIN_UNIVERSE_COVERAGE:.0%}. Lieber kein Stichtag als ein "
            f"Stichtag auf Luecken."
        )

    liquid: list[str] = []
    illiquid = 0
    for ticker in delivered:
        turnover = median_turnover(bundle.turnover.get(ticker, {}), asof)
        if turnover is None or turnover < LIQUIDITY_MIN_MEDIAN_TURNOVER:
            illiquid += 1
            continue
        liquid.append(ticker)

    momentum: dict[str, float] = {}
    high52: dict[str, float] = {}
    closes: dict[str, float] = {}
    skipped_history: list[str] = []
    # NUR fuer die Abbruchmeldung unten gezaehlt (siehe dort) -- die
    # Klassifizierung selbst AENDERT NICHTS an Rechenweg, Reihenfolge oder
    # den gefangenen Ausnahmen oben; sie liest nur den bereits erzeugten
    # Ausnahmetext mit, NACHDEM der try-Block bereits gescheitert ist.
    ohne_stichtagskurs = 0
    ohne_monatsendkurs = 0
    ausscheidegrund_sonstige = 0
    for ticker in liquid:
        prices = bundle.adjusted[ticker]
        try:
            momentum[ticker] = momentum_12_1(prices, asof)
            high52[ticker] = high_52w_ratio(prices, asof)
            closes[ticker] = float(prices[asof])
        except (InsufficientHistory, KeyError) as exc:
            momentum.pop(ticker, None)
            high52.pop(ticker, None)
            skipped_history.append(ticker)
            text = str(exc)
            if "kein Kurs am Stichtag" in text:
                ohne_stichtagskurs += 1
            elif "kein Kurs in" in text:
                ohne_monatsendkurs += 1
            else:
                ausscheidegrund_sonstige += 1

    if not momentum:
        raise RankingNotPossible(
            f"{market.key}: kein Titel mit vollstaendiger Historie "
            f"(Universum {len(universe_tickers)}, mit Kursen {len(delivered)}, "
            f"liquide {len(liquid)}, ohne Stichtagskurs {ohne_stichtagskurs}, "
            f"ohne Monatsendkurs {ohne_monatsendkurs}, "
            f"sonstige {ausscheidegrund_sonstige})"
        )

    pct_mom = percentile_ranks(momentum)
    pct_high = percentile_ranks(high52)
    # Zusaetzlich die Platzziffern je Zutat. Sie gehen NICHT in die Rechnung
    # ein -- sie machen sichtbar, woher der Endscore kommt. Bei einer
    # Mischung (z. B. 50/50) ist genau das die interessante Information: ein Titel kann vorn stehen,
    # weil er in einer Zutat sehr stark und in der anderen mittelmaessig
    # ist. Das soll man sehen, statt es glauben zu muessen.
    rang_mom = ordinal_ranks(momentum)
    rang_high = ordinal_ranks(high52)

    rows = []
    for ticker in momentum:
        score = combined_score(pct_mom[ticker], pct_high[ticker], w_momentum, w_high_52w)
        rows.append(
            {
                "ticker": ticker,
                "name": universe.name_of(ticker),
                "score": round(score, 6),
                "momentum_12_1": round(momentum[ticker], 8),
                "high_52w": round(high52[ticker], 8),
                "perzentil_momentum": round(pct_mom[ticker], 8),
                "perzentil_high_52w": round(pct_high[ticker], 8),
                "rank_12_1": rang_mom[ticker],
                "rank_52w": rang_high[ticker],
                "kurs_stichtag": round(closes[ticker], 4),
            }
        )
    # Gleichstand deterministisch: hoeherer Score zuerst, dann Ticker A->Z.
    rows.sort(key=lambda r: (-r["score"], r["ticker"]))
    for position, row in enumerate(rows, start=1):
        row["rang"] = position

    index_return = index_12m_return(index_series, asof)
    # Ueberschuss statt Preisrendite (Beleg trend_filter): Fehlt der Zins,
    # wird NICHTS geschaetzt -- dann ist der Abzug null und die Anzeige sagt
    # das sichtbar. Der Ausfall wird nirgends still zu einem Zins von 0 %.
    riskfree_satz, riskfree_quelle = riskfree
    ueberschuss = index_return - (riskfree_satz if riskfree_satz is not None else 0.0)

    return {
        "schema": SCHEMA_VERSION,
        "markt": market.key,
        "markt_name": market.name,
        "waehrung": market.currency,
        "ranking_monat": f"{asof.year:04d}-{asof.month:02d}",
        "stichtag": asof.isoformat(),
        "universum": {
            "bezeichnung": universe.label,
            "herkunft": universe.origin,
            "stand": universe.as_of,
            "titel_gesamt": len(universe_tickers),
        },
        "methode": {
            "gewicht_momentum_12_1": w_momentum,
            "gewicht_high_52w": w_high_52w,
            "liquiditaets_schwelle": LIQUIDITY_MIN_MEDIAN_TURNOVER,
            "liquiditaets_fenster_monate": LIQUIDITY_WINDOW_MONTHS,
        },
        "trend_ampel": {
            "index_ticker": market.index_ticker,
            "index_name": market.index_name,
            # Beide Zahlen bleiben nachlesbar: die reine Preisrendite und
            # der Ueberschuss darueber hinaus. Gewarnt wird am Ueberschuss.
            "rendite_12m": round(index_return, 8),
            "riskfree_12m": None if riskfree_satz is None else round(riskfree_satz, 8),
            "riskfree_quelle": riskfree_quelle,
            "ueberschuss_12m": round(ueberschuss, 8),
            "warnung": ueberschuss < 0,
        },
        # Additiv: das Verdikt der zweiten, unabhaengigen Kursquelle. Rein
        # beschreibend -- keine Zahl darueber speist irgendetwas. Fehlt der
        # Vergleich (US), steht hier ein "entfallen" mit dem Grund, nie ein
        # stilles Nichts.
        "kursvergleich": (
            kursvergleich or Vergleich.entfaellt(NICHT_VORGESEHEN)
        ).als_report(),
        "abdeckung": {
            "universum": len(universe_tickers),
            "mit_kursen": len(delivered),
            "nach_handelbarkeit": len(liquid),
            "ohne_handelbarkeit": illiquid,
            "ohne_ausreichende_historie": sorted(skipped_history),
            "bewertet": len(rows),
        },
        "rangliste": rows,
        "top": [r["ticker"] for r in rows[:TOP_N]],
    }


# --------------------------------------------------------------------------
# Einfrieren / Persistenz
# --------------------------------------------------------------------------


def ranking_path(market_key: str, year: int, month: int, root: Path = RANKING_DIR) -> Path:
    return Path(root) / f"{market_key}_{year:04d}-{month:02d}.json"


def dump_ranking(ranking: dict) -> str:
    """Kanonische, stabile JSON-Form -- Grundlage der Byte-Identitaet."""
    return json.dumps(ranking, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_ranking(ranking: dict, root: Path = RANKING_DIR) -> Path:
    """Ranking schreiben -- und ein bestehendes NIE ueberschreiben."""
    year, month = (int(x) for x in ranking["ranking_monat"].split("-"))
    path = ranking_path(ranking["markt"], year, month, root)
    if path.exists():
        raise RankingNotPossible(
            f"{path} existiert bereits. Ein gebildetes Monats-Ranking ist "
            f"eingefroren und wird nicht neu geschrieben."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_ranking(ranking), encoding="utf-8")
    return path


def read_ranking(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def latest_ranking(market_key: str, root: Path = RANKING_DIR) -> dict | None:
    """Juengstes vorhandenes Ranking eines Marktes (oder None)."""
    root = Path(root)
    if not root.exists():
        return None
    files = sorted(root.glob(f"{market_key}_*.json"))
    if not files:
        return None
    return read_ranking(files[-1])


def existing_months(market_key: str, root: Path = RANKING_DIR) -> set[tuple[int, int]]:
    root = Path(root)
    if not root.exists():
        return set()
    months = set()
    for path in root.glob(f"{market_key}_*.json"):
        stem = path.stem.split("_", 1)[1]
        year, month = stem.split("-")
        months.add((int(year), int(month)))
    return months

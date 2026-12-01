"""Stichtags-Pruefung V2 (R1-R6) -- SESSION_HANDOVER.md §4 Punkt 16.

Entwurf aus der Diagnose vom 01.11.2026 (Yahoo-Verzug, "stiller falscher
Stichtag"), Entscheidung Easy vom 05.11.2026: V2 statt V3. Verhindert ein
Einfrieren, waehlt aber NIE selbst einen anderen Stichtag und loest keins
aus (siehe Modul-Docstring zu ranking.zurueckhaltungsgrund).

Zwei Ebenen:
  * Reine R1/R2-Logik direkt gegen zurueckhaltungsgrund() -- kein Netz,
    kein Lauf, keine Momentum-Historie noetig (Buchstabe a-d unten teils
    hier, teils per process_market()).
  * Round-trip ueber process_market()/main() -- belegt, dass ein
    zurueckgehaltener Monat weder abstuerzt (R5) noch den anderen Markt
    bremst (R3) noch je selbst einen Stichtag waehlt.
"""

from __future__ import annotations

import datetime as _dt
import json
from dataclasses import replace
from pathlib import Path

import pytest

from momentum import notify
from momentum import run as run_modul
from momentum.config import MARKETS_BY_KEY
from momentum.data import FetchStats, PriceBundle
from momentum.ranking import (
    WERKTAGE_BIS_ALARM,
    WERKTAGE_BIS_FEIERTAG_ANGENOMMEN,
    RANKING_DIR,
    START_RANKING_MONTH,
    _letzter_kalender_werktag_des_monats,
    _werktage_seit,
    due_months,
    latest_ranking,
    ranking_path,
    shift_month,
    write_ranking,
    zurueckhaltungsgrund,
)
from tests.conftest import make_downloader, write_universe

Date = _dt.date
TICKER = ["AAA", "BBB", "CCC", "DDD", "EEE"]


def _bundle(adjusted: dict[str, dict[Date, float]]) -> PriceBundle:
    return PriceBundle(adjusted=adjusted, turnover={}, stats=FetchStats(requested=len(adjusted)))


# --------------------------------------------------------------------------
# Kalender-Helfer selbst (reine Arithmetik)
# --------------------------------------------------------------------------


def test_letzter_kalender_werktag_ueberspringt_wochenende():
    # Januar 2027: der 31. ist ein Sonntag -> letzter Werktag der 29. (Fr).
    assert Date(2027, 1, 31).weekday() == 6
    assert _letzter_kalender_werktag_des_monats(2027, 1) == Date(2027, 1, 29)


def test_werktage_seit_zaehlt_nur_mo_bis_fr():
    # Fr 30.10.2026 -> Sa/So zaehlen nicht, Mo 02.11. ist der erste Werktag.
    freitag = Date(2026, 10, 30)
    assert _werktage_seit(freitag, Date(2026, 10, 31)) == 0  # Samstag
    assert _werktage_seit(freitag, Date(2026, 11, 1)) == 0  # Sonntag
    assert _werktage_seit(freitag, Date(2026, 11, 2)) == 1  # Montag
    assert _werktage_seit(freitag, Date(2026, 11, 3)) == 2  # Dienstag


# --------------------------------------------------------------------------
# R1 (Index-Luecke) direkt gegen zurueckhaltungsgrund()
# --------------------------------------------------------------------------


def test_r1_index_luecke_haelt_zurueck_unter_der_schwelle():
    """(b), erster Teil: Index ohne letzten Werktag, Titel MIT -> R1 haelt,
    obwohl R2 fuer sich allein keinen Grund gegeben haette."""
    jahr, monat = 2026, 9
    letzter = _letzter_kalender_werktag_des_monats(jahr, monat)
    asof = letzter - _dt.timedelta(days=1)  # der Index hat den letzten Tag noch nicht
    bundle = _bundle({t: {asof: 100.0} for t in TICKER})  # Titel haben asof vollstaendig
    grund = zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, today=letzter)
    assert grund is not None
    assert "R1" in grund


def test_r1_akzeptiert_nach_der_schwelle_als_feiertag():
    """(b), zweiter Teil: 2 Werktage spaeter, der Index hat den Tag immer
    noch nicht -> R1 haelt nicht mehr zurueck, asof gilt als Feiertag."""
    jahr, monat = 2026, 9
    letzter = _letzter_kalender_werktag_des_monats(jahr, monat)
    asof = letzter - _dt.timedelta(days=1)
    heute = letzter
    while _werktage_seit(letzter, heute) < WERKTAGE_BIS_FEIERTAG_ANGENOMMEN:
        heute += _dt.timedelta(days=1)
    bundle = _bundle({t: {asof: 100.0} for t in TICKER})
    grund = zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, today=heute)
    assert grund is None


@pytest.mark.parametrize(
    "jahr,monat,letzter_werktag_erwartet,erwarteter_stichtag",
    [
        # (c) DE: Mi 30.12. ist der letzte vorhandene Index-Tag, Xetra zu
        # am Do 31.12. (Silvester) -- nach 2 Werktagen (Fr 01.01., Mo
        # 04.01.) als Feiertag angenommen.
        (2026, 12, Date(2026, 12, 31), Date(2026, 12, 30)),
        # (d) US: Memorial Day Mo 31.05.2027 -> Stichtag 28.05. (Fr).
        (2027, 5, Date(2027, 5, 31), Date(2027, 5, 28)),
        # (d) Karfreitag am Monatsende, Fr 30.03.2029 (DE+US) -> 29.03.
        (2029, 3, Date(2029, 3, 30), Date(2029, 3, 29)),
    ],
)
def test_r1_feiertag_am_monatsende_nach_zwei_werktagen(
    jahr, monat, letzter_werktag_erwartet, erwarteter_stichtag
):
    letzter = _letzter_kalender_werktag_des_monats(jahr, monat)
    assert letzter == letzter_werktag_erwartet  # Beleg, dass das Kalenderdatum stimmt
    asof = erwarteter_stichtag
    bundle = _bundle({t: {asof: 100.0} for t in TICKER})

    # Vor der Schwelle: haelt zurueck.
    heute_frueh = letzter
    assert zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, heute_frueh) is not None

    # Ab der Schwelle: akzeptiert.
    heute = letzter
    while _werktage_seit(letzter, heute) < WERKTAGE_BIS_FEIERTAG_ANGENOMMEN:
        heute += _dt.timedelta(days=1)
    assert zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, heute) is None


# --------------------------------------------------------------------------
# R2 (Titel-Luecke) direkt gegen zurueckhaltungsgrund()
# --------------------------------------------------------------------------


def test_r2_haelt_zurueck_wenn_unter_der_haelfte_kurse_haben():
    jahr, monat = 2026, 11
    asof = Date(2026, 11, 30)
    # 2 von 5 Titeln haben den Stichtag -- unter der Haelfte.
    bundle = _bundle(
        {
            "AAA": {asof: 100.0},
            "BBB": {asof: 100.0},
            "CCC": {Date(2026, 11, 20): 100.0},
            "DDD": {Date(2026, 11, 20): 100.0},
            "EEE": {Date(2026, 11, 20): 100.0},
        }
    )
    grund = zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, today=asof)
    assert grund is not None
    assert "R2" in grund


def test_r2_haelt_nicht_zurueck_bei_einzelnen_fehlenden_titeln():
    """Einzelne fehlende Titel sind kein Verzug (Verhalten wie heute) --
    nur die MEHRHEIT ohne Kurs loest R2 aus."""
    jahr, monat = 2026, 11
    asof = Date(2026, 11, 30)
    bundle = _bundle(
        {
            "AAA": {asof: 100.0},
            "BBB": {asof: 100.0},
            "CCC": {asof: 100.0},
            "DDD": {asof: 100.0},
            "EEE": {Date(2026, 11, 20): 100.0},  # einzige Luecke
        }
    )
    grund = zurueckhaltungsgrund(TICKER, bundle, asof, jahr, monat, today=asof)
    assert grund is None


def test_r2_schwelle_belegt_an_den_beiden_bekannten_realfaellen():
    """Beleg fuer die Docstring-Aussage: Lauf 94/95 (0 von N) und ein
    normaler Lauf (praktisch 100 % von N) liegen weit auf beiden Seiten
    der 50-%-Schwelle -- unabhaengig von N."""
    jahr, monat = 2026, 10
    asof = Date(2026, 10, 30)
    n = 503
    verzug = _bundle({f"T{i}": {Date(2026, 10, 20): 1.0} for i in range(n)})  # keiner mit asof
    normal = _bundle(
        {f"T{i}": {asof: 1.0} for i in range(496)}
        | {f"T{i}": {Date(2026, 10, 20): 1.0} for i in range(496, n)}
    )
    ticker_namen = [f"T{i}" for i in range(n)]
    assert zurueckhaltungsgrund(ticker_namen, verzug, asof, jahr, monat, today=asof) is not None
    assert zurueckhaltungsgrund(ticker_namen, normal, asof, jahr, monat, today=asof) is None


def test_r2_keine_titel_ueberhaupt_ist_kein_r2_fall():
    """Fehlen ALLE Titel schon in `delivered` (kein einziger mit
    IRGENDWELCHEN Kursen), ist das die bestehende Universums-Abdeckungs-
    Pruefung in build_ranking() -- nicht R2. zurueckhaltungsgrund() greift
    hier bewusst NICHT ein (leere `delivered`-Liste), sonst wuerde ein
    Monat ohne jede Datenlieferung endlos zurueckgehalten statt ganz
    regulaer mit dem bestehenden RankingNotPossible abzubrechen."""
    bundle = _bundle({})
    grund = zurueckhaltungsgrund(TICKER, bundle, Date(2026, 11, 30), 2026, 11, Date(2026, 11, 30))
    assert grund is None


# --------------------------------------------------------------------------
# Round-trip ueber process_market() -- R3, R4, R5, R6
# --------------------------------------------------------------------------


def _anker_tage(jahr: int, monat: int) -> tuple[Date, Date]:
    """Ein Tag in Monat-1 und einer in Monat-12, je der 15. -- weit weg von
    jedem Tag, den ein Test am Monatsende eigens kontrolliert."""
    m1j, m1m = shift_month(jahr, monat, -1)
    m12j, m12m = shift_month(jahr, monat, -12)
    return Date(m1j, m1m, 15), Date(m12j, m12m, 15)


def _basisserien(jahr: int, monat: int, tickers: list[str] = TICKER) -> dict[str, dict]:
    m1_tag, m12_tag = _anker_tage(jahr, monat)
    return {t: {m12_tag: 100.0 + i, m1_tag: 110.0 + i} for i, t in enumerate(tickers)}


def _vorfrieren(
    ranking_root, evaluation_root, markt: str, bis_ausschliesslich: tuple[int, int],
    tickers: list[str] = TICKER,
):
    """Platzhalter-Ranking-Dateien fuer jeden Monat VOR dem Zielmonat --
    existing_months() liest nur den Dateinamen (siehe ranking.py), der
    Inhalt ist fuer diesen Zweck beliebig. Zusaetzlich EIN Evaluation-
    Platzhalter fuer den Monat davor, damit process_market() den
    Rueckblick-Zweig (der echte Kurse der damaligen Top-5 braucht)
    gar nicht erst betritt."""
    index_ticker = MARKETS_BY_KEY[markt].index_ticker
    jahr, monat = START_RANKING_MONTH
    while (jahr, monat) < bis_ausschliesslich:
        pfad = ranking_path(markt, jahr, monat, ranking_root)
        pfad.parent.mkdir(parents=True, exist_ok=True)
        letzter_tag = _letzter_kalender_werktag_des_monats(jahr, monat)
        # Voll genug fuer render_index() (liest u. a. "stichtag",
        # "trend_ampel", "abdeckung", "rangliste") -- existing_months()
        # selbst braucht nur den Dateinamen, aber ein zurueckgehaltener
        # Monat zeigt diese Datei ueber den Anzeige-Zweig echt an (R5).
        pfad.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "markt": markt,
                    "markt_name": MARKETS_BY_KEY[markt].name,
                    "waehrung": MARKETS_BY_KEY[markt].currency,
                    "ranking_monat": f"{jahr:04d}-{monat:02d}",
                    "stichtag": letzter_tag.isoformat(),
                    "universum": {
                        "bezeichnung": "Platzhalter", "herkunft": "Test",
                        "stand": letzter_tag.isoformat(), "titel_gesamt": len(tickers),
                    },
                    "methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
                    "trend_ampel": {
                        "index_ticker": index_ticker, "index_name": index_ticker,
                        "rendite_12m": 0.1, "riskfree_12m": None,
                        "riskfree_quelle": "nicht erreichbar", "ueberschuss_12m": 0.1,
                        "warnung": False,
                    },
                    "abdeckung": {
                        "universum": len(tickers), "mit_kursen": len(tickers),
                        "nach_handelbarkeit": len(tickers), "ohne_handelbarkeit": 0,
                        "ohne_ausreichende_historie": [], "bewertet": len(tickers),
                    },
                    "rangliste": [
                        {
                            "ticker": t, "name": t, "score": 100.0 - i,
                            "momentum_12_1": 0.1, "high_52w": 0.9,
                            "kurs_stichtag": 100.0, "rank_12_1": i + 1,
                            "rank_52w": i + 1, "rang": i + 1,
                        }
                        for i, t in enumerate(tickers)
                    ],
                    "top": list(tickers),
                }
            )
        )
        jahr, monat = shift_month(jahr, monat, 1)
    vj, vm = shift_month(bis_ausschliesslich[0], bis_ausschliesslich[1], -1)
    eval_pfad = evaluation_root / f"{markt}_{vj:04d}-{vm:02d}.json"
    eval_pfad.parent.mkdir(parents=True, exist_ok=True)
    # Minimal, aber VALIDE genug fuer render_evaluation() (liest u. a.
    # "ausgewerteter_monat" und "titel") -- eine leere Titelliste ist ein
    # regulaerer, anderswo schon geprueter Randfall, kein Sonderfall hier.
    eval_pfad.write_text(
        json.dumps(
            {
                "schema": 1,
                "markt": markt,
                "ausgewerteter_monat": f"{vj:04d}-{vm:02d}",
                "start_stichtag": f"{vj:04d}-{vm:02d}-01",
                "end_stichtag": f"{bis_ausschliesslich[0]:04d}-{bis_ausschliesslich[1]:02d}-01",
                "neutral_schwelle": 0.02,
                "titel": [],
            }
        )
    )


@pytest.fixture
def markt_umgebung(tmp_path):
    """Ein Markt (US), eigenes Universum, eigene Wegwerf-Verzeichnisse --
    unabhaengig vom gemeinsamen MONTH_ENDS-Kunst-Beispiel, das fuer diese
    Kalender-Szenarien zu grob waere."""
    universe_pfad = write_universe(tmp_path / "universe_us.txt", TICKER, label="Test US")
    markt = replace(MARKETS_BY_KEY["us"], universe_file=str(universe_pfad))
    return markt, tmp_path / "rankings", tmp_path / "data", tmp_path / "eval"


def test_a_nachtlauf_wie_lauf_94_r2_haelt_dann_folgelauf_friert_ein(markt_umgebung, monkeypatch):
    markt, ranking_root, data_root, eval_root = markt_umgebung
    jahr, monat = 2026, 11
    zieltag = Date(2026, 11, 30)  # Montag -- der Index HAT diesen Tag
    _vorfrieren(ranking_root, eval_root, markt.key, (jahr, monat))

    serien = _basisserien(jahr, monat)  # Titel bekommen den Zieltag (noch) NICHT
    serien[markt.index_ticker] = dict(_basisserien(jahr, monat, [markt.index_ticker])[markt.index_ticker])
    serien[markt.index_ticker][zieltag] = 5000.0  # der Index HAT ihn
    downloader = make_downloader(serien)

    view, new_ranking, status = run_modul.process_market(
        markt, Date(2026, 12, 1), downloader=downloader,
        ranking_root=ranking_root, data_root=data_root, evaluation_root=eval_root,
        kursvergleich_aktiv=False, jetzt_utc=_dt.time(1, 0),
    )
    assert new_ranking is None
    assert status["monat_zurueckgehalten"]["monat"] == "2026-11"
    assert "R2" in status["monat_zurueckgehalten"]["grund"]
    assert not ranking_path(markt.key, jahr, monat, ranking_root).exists()
    # R5, Rueckfall: kein Absturz -- der Anzeige-Zweig zeigt das letzte
    # (hier nur platzhalterhafte) bereits vorhandene Ranking weiter.
    assert view.ranking["ranking_monat"] == "2026-10"

    # Folgelauf: die Titel haben den Zieltag jetzt auch.
    for i, t in enumerate(TICKER):
        serien[t][zieltag] = 120.0 + i
    downloader2 = make_downloader(serien)
    view2, new_ranking2, status2 = run_modul.process_market(
        markt, Date(2026, 12, 2), downloader=downloader2,
        ranking_root=ranking_root, data_root=data_root, evaluation_root=eval_root,
        kursvergleich_aktiv=False, jetzt_utc=_dt.time(9, 0),
    )
    assert new_ranking2 is not None
    assert new_ranking2["stichtag"] == "2026-11-30"
    assert ranking_path(markt.key, jahr, monat, ranking_root).exists()
    assert "monat_zurueckgehalten" not in status2


# --------------------------------------------------------------------------
# Round-trip ueber main() mit BEIDEN Maerkten -- R3 (Alarm, anderer Markt
# trotzdem eingefroren), R5 (gemischt), R6 (manueller Lauf)
# --------------------------------------------------------------------------


# US und DE brauchen EIGENE Ticker-Namen: derselbe synthetische
# `downloader` bedient beide Maerkte aus EINEM gemeinsamen series_map
# (siehe tests/conftest.py), gleiche Namen wuerden die Kurse des einen
# Marktes in den des anderen hineinmischen.
TICKER_JE_MARKT = {"us": TICKER, "de": [f"{t}.DE" for t in TICKER]}


@pytest.fixture
def zwei_maerkte_welt(tmp_path, monkeypatch):
    """Beide Maerkte, eigene Universen, Nov 2026 als einziger faelliger
    Monat (Juli-Okt vorgefroren) -- Grundlage fuer main()-Szenarien."""
    (tmp_path / "docs").mkdir()
    for datei in ("style.css", "app.js"):
        (tmp_path / "docs" / datei).write_text("/* Platzhalter */", encoding="utf-8")
    (tmp_path / "universe").mkdir()

    maerkte = []
    for key in ("us", "de"):
        pfad = write_universe(
            tmp_path / "universe" / f"universe_{key}.txt",
            TICKER_JE_MARKT[key],
            label=f"Test {key.upper()}",
        )
        maerkte.append(replace(MARKETS_BY_KEY[key], universe_file=str(pfad)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_modul, "MARKETS", tuple(maerkte))

    jahr, monat = 2026, 11
    for m in maerkte:
        _vorfrieren(RANKING_DIR, run_modul.EVAL_DIR, m.key, (jahr, monat), TICKER_JE_MARKT[m.key])
    return maerkte, jahr, monat


def _serien_fuer(markt, jahr, monat, *, mit_zieltag: bool, zieltag: Date):
    tickers = TICKER_JE_MARKT[markt.key]
    serien = _basisserien(jahr, monat, tickers)
    serien[markt.index_ticker] = dict(_basisserien(jahr, monat, [markt.index_ticker])[markt.index_ticker])
    serien[markt.index_ticker][zieltag] = 5000.0
    if mit_zieltag:
        for i, t in enumerate(tickers):
            serien[t][zieltag] = 120.0 + i
    return serien


def test_e_dauerhaft_unvollstaendig_alarm_am_dritten_werktag_anderer_markt_friert_ein(
    zwei_maerkte_welt, monkeypatch
):
    maerkte, jahr, monat = zwei_maerkte_welt
    us = maerkte[0] if maerkte[0].key == "us" else maerkte[1]
    de = maerkte[0] if maerkte[0].key == "de" else maerkte[1]
    zieltag = Date(2026, 11, 30)

    serien = _serien_fuer(us, jahr, monat, mit_zieltag=False, zieltag=zieltag) | _serien_fuer(
        de, jahr, monat, mit_zieltag=True, zieltag=zieltag
    )
    downloader = make_downloader(serien)

    letzter = _letzter_kalender_werktag_des_monats(jahr, monat)
    heute = letzter
    while _werktage_seit(letzter, heute) < WERKTAGE_BIS_ALARM:
        heute += _dt.timedelta(days=1)

    verschickt = []
    monkeypatch.setattr(
        run_modul,
        "push_stichtag_zurueckgehalten",
        lambda markt_name, grund: verschickt.append((markt_name, grund)),
    )

    code = run_modul.main(
        ["--today", heute.isoformat(), "--jetzt-utc", "09:00", "--ohne-kursvergleich"],
        downloader=downloader,
    )
    assert code == 0  # R3: kein Abbruch -- der Alarm ist NUR ein Push.
    assert len(verschickt) == 1
    assert verschickt[0][0] == us.name
    assert "R2" in verschickt[0][1]
    # Der andere Markt (DE) ist trotzdem eingefroren worden.
    assert ranking_path("de", jahr, monat, RANKING_DIR).exists()
    assert not ranking_path("us", jahr, monat, RANKING_DIR).exists()


def test_f_gemischt_beide_richtungen_anzeige_laeuft_weiter(zwei_maerkte_welt, monkeypatch):
    """(f), zweite Haelfte: US friert ein, DE haelt -- die Rollen von Test
    e vertauscht, plus die Anzeige-Behauptung aus R5 explizit geprueft."""
    maerkte, jahr, monat = zwei_maerkte_welt
    us = maerkte[0] if maerkte[0].key == "us" else maerkte[1]
    de = maerkte[0] if maerkte[0].key == "de" else maerkte[1]
    zieltag = Date(2026, 11, 30)

    serien = _serien_fuer(us, jahr, monat, mit_zieltag=True, zieltag=zieltag) | _serien_fuer(
        de, jahr, monat, mit_zieltag=False, zieltag=zieltag
    )
    downloader = make_downloader(serien)

    code = run_modul.main(
        ["--today", zieltag.isoformat(), "--jetzt-utc", "23:59", "--ohne-kursvergleich", "--no-push"],
        downloader=downloader,
    )
    assert code == 0
    assert ranking_path("us", jahr, monat, RANKING_DIR).exists()
    assert not ranking_path("de", jahr, monat, RANKING_DIR).exists()
    # R5: die Anzeige laeuft trotzdem -- index.html wurde geschrieben, kein
    # Absturz, und sie enthaelt den DE-Markt weiterhin (mit dem letzten
    # bekannten, hier platzhalterhaften Ranking).
    index_html = (Path.cwd() / "docs" / "index.html").read_text(encoding="utf-8")
    assert "Deutschland" in index_html


def test_g_manueller_lauf_ueber_main_trifft_dieselbe_entscheidung(
    zwei_maerkte_welt, monkeypatch
):
    """R6: ein manueller Lauf (hier: main() mit explizitem --today, wie
    workflow_dispatch) durchlaeuft dieselbe Pruefung -- keine Sonderrolle."""
    maerkte, jahr, monat = zwei_maerkte_welt
    us = maerkte[0] if maerkte[0].key == "us" else maerkte[1]
    de = maerkte[0] if maerkte[0].key == "de" else maerkte[1]
    zieltag = Date(2026, 11, 30)

    serien = _serien_fuer(us, jahr, monat, mit_zieltag=False, zieltag=zieltag) | _serien_fuer(
        de, jahr, monat, mit_zieltag=True, zieltag=zieltag
    )
    downloader = make_downloader(serien)

    code = run_modul.main(
        ["--today", zieltag.isoformat(), "--jetzt-utc", "23:59", "--ohne-kursvergleich", "--no-push"],
        downloader=downloader,
    )
    assert code == 0
    assert not ranking_path("us", jahr, monat, RANKING_DIR).exists()
    assert ranking_path("de", jahr, monat, RANKING_DIR).exists()

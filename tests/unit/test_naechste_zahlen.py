"""Anzeige "Naechste Zahlen" je Top-5-Karte.

Reine Tatsachen-Anzeige: Termin laut Yahoo (`Ticker.calendar`), keine
Wertung, kein Score, kein Filter, nirgends gespeichert. Geprueft wird:
  * die Auswertung einer calendar-Antwort (Einzeldatum, Spanne, leer,
    vergangen, unerwartete Form, Ausnahme),
  * die Karte zeigt genau das Richtige -- oder gar nichts,
  * ein Abruf-Fehler bricht den Lauf nie ab, und ausser den Karten-Zeilen
    aendert sich keine Datei (Rankings, top5.json, status.json, Kurse,
    Evaluation byte-gleich).
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import replace

import pytest

from momentum import data as data_modul
from momentum import run as run_modul
from momentum.config import MARKETS_BY_KEY
from momentum.data import Zahlentermin, _termin_aus_calendar, lade_zahlentermine
from momentum.render import MarketView, render_index, zahlentermin_text
from tests.conftest import (
    MONTH_ENDS,
    index_series,
    make_downloader,
    sample_series,
    write_universe,
)

Date = _dt.date
HEUTE = Date(2026, 12, 20)


# ------------------------------------------------ Auswertung der Antwort


@pytest.mark.parametrize(
    "kalender,termin,art",
    [
        ({"Earnings Date": [Date(2027, 2, 2)]}, Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2)), "datum"),
        (
            {"Earnings Date": [Date(2027, 2, 2), Date(2027, 1, 28)]},
            Zahlentermin(Date(2027, 1, 28), Date(2027, 2, 2)),
            "spanne",
        ),
        ({"Earnings Date": [HEUTE]}, Zahlentermin(HEUTE, HEUTE), "datum"),
        ({"Earnings Date": [Date(2026, 11, 5)]}, None, "vergangen"),
        # Spanne, die schon begonnen hat: bleibt eine Spanne, nie nur ein Tag.
        (
            {"Earnings Date": [Date(2026, 12, 18), Date(2026, 12, 22)]},
            Zahlentermin(Date(2026, 12, 18), Date(2026, 12, 22)),
            "spanne",
        ),
        ({}, None, "leer"),
        (None, None, "leer"),
        ({"Earnings Date": []}, None, "leer"),
        ({"Ex-Dividend Date": Date(2027, 3, 1)}, None, "leer"),
        # Andere Form als im Pruef-Lauf: melden, nicht umbiegen.
        ({"Earnings Date": [_dt.datetime(2027, 2, 2, 13, 30)]}, None, "unerwartet"),
        ({"Earnings Date": ["2027-02-02"]}, None, "unerwartet"),
        ({"Earnings Date": Date(2027, 2, 2)}, None, "unerwartet"),
        ({"Earnings Date": [Date(2027, 2, 1), Date(2027, 2, 2), Date(2027, 2, 3)]}, None, "unerwartet"),
        ("kein dict", None, "unerwartet"),
    ],
)
def test_auswertung_der_calendar_antwort(kalender, termin, art):
    assert _termin_aus_calendar(kalender, HEUTE) == (termin, art)


def test_ausnahme_heisst_kein_termin_und_wird_gezaehlt():
    zeilen: list[str] = []

    def abrufer(ticker):
        if ticker == "BBB":
            raise RuntimeError("HTTP 429")
        return {"Earnings Date": [Date(2027, 2, 2)]}

    ergebnis = lade_zahlentermine(
        ["AAA", "BBB", "CCC"], HEUTE, abrufer=abrufer, sleep=lambda _s: None, log=zeilen.append
    )
    assert set(ergebnis) == {"AAA", "CCC"}
    assert len(zeilen) == 1
    assert "3 Titel" in zeilen[0] and "2 mit Termin" in zeilen[0]
    assert "'fehler_RuntimeError': 1" in zeilen[0]


def test_feste_pause_und_genau_ein_abruf_je_titel(monkeypatch):
    monkeypatch.setattr(data_modul, "ZAHLENTERMIN_PAUSE_SEKUNDEN", 1.0)
    abrufe: list[str] = []
    pausen: list[float] = []

    def abrufer(ticker):
        abrufe.append(ticker)
        return {}

    lade_zahlentermine(
        ["AAA", "BBB", "CCC"], HEUTE, abrufer=abrufer, sleep=pausen.append, log=lambda _m: None
    )
    assert abrufe == ["AAA", "BBB", "CCC"]
    assert pausen == [1.0, 1.0]


def test_ohne_abrufer_greift_im_test_die_netzsperre():
    """Default-Deny: der echte Yahoo-Pfad ist in Tests gesperrt -> kein Termin."""
    zeilen: list[str] = []
    assert lade_zahlentermine(["AAA"], HEUTE, log=zeilen.append) == {}
    assert "fehler_AssertionError" in zeilen[0]


# --------------------------------------------------------------- Karte


@pytest.mark.parametrize(
    "termin,text",
    [
        (Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2)), "Di 02.02.2027"),
        (Zahlentermin(Date(2027, 1, 28), Date(2027, 2, 2)), "ca. 28.01.–02.02.2027"),
        (Zahlentermin(Date(2026, 12, 28), Date(2027, 1, 5)), "ca. 28.12.2026–05.01.2027"),
    ],
)
def test_datumsformat_fest(termin, text):
    assert zahlentermin_text(termin) == text


def _ranking(tickers: list[str]) -> dict:
    return {
        "schema": 1,
        "markt": "us",
        "markt_name": "USA",
        "waehrung": "USD",
        "ranking_monat": "2026-11",
        "stichtag": "2026-11-30",
        "universum": {"bezeichnung": "S&P 500", "herkunft": "T", "stand": "2026-11-30",
                      "titel_gesamt": 500},
        "methode": {},
        "trend_ampel": {"index_ticker": "^SP500TR", "index_name": "S&P 500",
                        "rendite_12m": 0.152, "warnung": False},
        "abdeckung": {"universum": 500, "mit_kursen": 498, "nach_handelbarkeit": 470,
                      "ohne_handelbarkeit": 28, "ohne_ausreichende_historie": [],
                      "bewertet": 469},
        "rangliste": [
            {
                "ticker": t, "name": f"Firma {t}", "score": 90.0 - i,
                "momentum_12_1": 0.4, "high_52w": 0.97, "kurs_stichtag": 100.0 + i,
                "rank_12_1": i + 1, "rank_52w": i + 2, "rang": i + 1,
            }
            for i, t in enumerate(tickers)
        ],
        "top": list(tickers),
    }


def _view(naechste_zahlen=None) -> MarketView:
    tickers = ["AAA", "BBB", "CCC"]
    extra = {} if naechste_zahlen is None else {"naechste_zahlen": naechste_zahlen}
    return MarketView(
        market=MARKETS_BY_KEY["us"],
        ranking=_ranking(tickers),
        price_asof=Date(2026, 12, 18),
        prices={t: 110.0 for t in tickers},
        next_ranking_date=Date(2026, 12, 31),
        **extra,
    )


def _ohne_zahlen_zeilen(html: str) -> str:
    return re.sub(r'\n        <p class="card-ft card-ft--zahlen">[^\n]*</p>', "", html)


def test_karte_zeigt_einzeldatum_spanne_und_sonst_nichts():
    termine = {
        "AAA": Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2)),
        "BBB": Zahlentermin(Date(2027, 1, 28), Date(2027, 2, 2)),
        # CCC: kein Termin
    }
    html = render_index([_view(termine)], HEUTE)
    assert html.count("Nächste Zahlen:") == 2
    assert (
        '<p class="card-ft card-ft--zahlen">Nächste Zahlen: Di 02.02.2027 · '
        "laut Yahoo, ohne Gewähr</p>"
    ) in html
    assert "Nächste Zahlen: ca. 28.01.–02.02.2027 · laut Yahoo, ohne Gewähr" in html
    # Die Karte von CCC hat keine Zeile und keine Luecke.
    karte_ccc = html.split('<span class="ticker">CCC</span>')[1].split("</article>")[0]
    assert "Nächste Zahlen" not in karte_ccc
    assert "card-ft--zahlen" not in karte_ccc


def test_ohne_termine_ist_die_seite_byte_gleich_wie_bisher():
    bisher = render_index([_view()], HEUTE)
    assert render_index([_view({})], HEUTE) == bisher
    assert "Nächste Zahlen" not in bisher
    mit = render_index([_view({"AAA": Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2))})], HEUTE)
    assert mit != bisher
    assert _ohne_zahlen_zeilen(mit) == bisher


def test_keine_wertung_kein_countdown_keine_farbe():
    html = render_index(
        [_view({"AAA": Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2))})], HEUTE
    )
    zeile = re.search(r'<p class="card-ft card-ft--zahlen">([^<]*)</p>', html).group(1)
    assert zeile == "Nächste Zahlen: Di 02.02.2027 · laut Yahoo, ohne Gewähr"
    for wort in ("Tage", "noch", "bald", "Achtung", "Kauf", "Verkauf"):
        assert wort not in zeile


# ------------------------------------------------- Lauf: nie abbrechen


TICKER = ["AAA", "BBB", "CCC", "DDD", "EEE"]
STICHTAG = Date(2026, 7, 31)


@pytest.fixture
def welt(tmp_path, monkeypatch):
    (tmp_path / "universe").mkdir()
    (tmp_path / "docs").mkdir()
    for datei in ("style.css", "app.js"):
        (tmp_path / "docs" / datei).write_text("/* Platzhalter */", encoding="utf-8")
    maerkte = []
    for key in ("us", "de"):
        pfad = write_universe(
            tmp_path / "universe" / f"universe_{key}.txt", TICKER, label=f"Test {key.upper()}"
        )
        maerkte.append(replace(MARKETS_BY_KEY[key], universe_file=str(pfad)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_modul, "MARKETS", tuple(maerkte))
    monkeypatch.setattr(run_modul, "push_new_ranking", lambda *a, **k: True)
    serien = sample_series()
    serien["^SP500TR"] = index_series()
    serien["^IRX"] = {tag: 3.0 for tag in MONTH_ENDS}
    serien["^GDAXI"] = index_series([5000.0 - 30.0 * i for i in range(13)])
    return tmp_path, make_downloader(serien)


def _alle_dateien(root) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "universe" not in p.parts
    }


def _lauf(tmp_path, downloader) -> dict[str, bytes]:
    argv = ["--today", STICHTAG.isoformat(), "--jetzt-utc", "23:59", "--no-push"]
    assert run_modul.main(argv, downloader=downloader) == 0
    return _alle_dateien(tmp_path)


def test_abruf_fehler_bricht_den_lauf_nicht_ab_und_aendert_nur_karten(welt, monkeypatch, tmp_path_factory):
    tmp_path, downloader = welt
    # Lauf 1: Netzsperre aus conftest -> jeder Abruf scheitert -> keine Termine.
    ohne = _lauf(tmp_path, downloader)
    assert b"N\xc3\xa4chste Zahlen" not in ohne["docs/index.html"]

    # Frisches Verzeichnis fuer Lauf 2, sonst ist der Stichtag schon erledigt.
    for p in list(tmp_path.rglob("*")):
        if p.is_file() and "universe" not in p.parts and p.name not in ("style.css", "app.js"):
            p.unlink()

    abrufe: list[str] = []

    def fake(ticker):
        abrufe.append(ticker)
        if ticker == "AAA":
            raise RuntimeError("Yahoo antwortet nicht")
        if ticker == "BBB":
            return {"Earnings Date": [Date(2026, 8, 6), Date(2026, 8, 10)]}
        if ticker == "CCC":
            return {}
        if ticker == "EEE":
            return {"Earnings Date": [Date(2026, 7, 1)]}  # vergangen
        return {"Earnings Date": [Date(2026, 8, 4)]}

    monkeypatch.setattr(data_modul, "_calendar_yahoo", fake)
    mit = _lauf(tmp_path, downloader)

    # Hoechstens 5 Abrufe je Markt, je Titel genau einer.
    assert len(abrufe) == 10
    assert sorted(abrufe) == sorted(TICKER * 2)

    # Ausser index.html ist JEDE Datei byte-gleich (Rankings, top5.json,
    # status.json, Kurse, Evaluation, Methodik).
    assert set(mit) == set(ohne)
    unterschiede = sorted(k for k in mit if mit[k] != ohne[k])
    assert unterschiede == ["docs/index.html"]

    index = mit["docs/index.html"].decode("utf-8")
    # DDD: Einzeldatum, BBB: Spanne -- je Markt einmal; AAA (Fehler), CCC
    # (leer), EEE (vergangen): keine Zeile.
    assert index.count("Nächste Zahlen: Di 04.08.2026 · laut Yahoo, ohne Gewähr") == 2
    assert index.count("Nächste Zahlen: ca. 06.08.–10.08.2026 · laut Yahoo, ohne Gewähr") == 2
    assert index.count("Nächste Zahlen:") == 4
    # Ohne die neuen Zeilen ist die Seite exakt die alte.
    assert _ohne_zahlen_zeilen(index) == ohne["docs/index.html"].decode("utf-8")

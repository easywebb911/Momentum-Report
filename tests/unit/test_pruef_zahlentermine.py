"""Wegwerf-Pruefung Zahlentermine (tools/pruef_zahlentermine.py) -- ohne Netz.

Belegt mit erfundenen Antworten: Einzeldatum/Spanne/vergangen/kein Termin
werden richtig erkannt, Drosselung und verschluckte HTTP-Fehler werden
gezaehlt statt abzubrechen, die Gegenprobe vergleicht tagesgenau,
Feldnamen der Rohantwort und Zeitstempel landen in der Summary, die
Obergrenze greift, und main() schreibt nur die Summary.
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path("tools").resolve()))

import pruef_zahlentermine as p  # noqa: E402

Date = _dt.date
HEUTE = Date(2026, 12, 20)


def _ts(tag: Date, stunde: int = 0) -> int:
    return int(_dt.datetime(tag.year, tag.month, tag.day, stunde, tzinfo=_dt.timezone.utc).timestamp())


class YFRateLimitError(Exception):
    """Gleicher Name wie in yfinance -- erkannt wird am Klassennamen."""


class HttpFehler(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.response = type("R", (), {"status_code": code})()


class FakeTicker:
    """Verhaelt sich wie yf.Ticker: `.calendar` liefert die von yfinance
    geparste Form und fuellt (wie der echte Mitschnitt) die Rohantwort."""

    def __init__(self, symbol, plan, mitschnitt):
        self.symbol, self.plan, self.mitschnitt = symbol, plan, mitschnitt

    @property
    def calendar(self):
        art = self.plan.get(self.symbol, ("leer",))
        if art[0] == "drossel":
            raise YFRateLimitError()
        if art[0] == "http":
            self.mitschnitt.fehler = HttpFehler(art[1])
            return {}
        if art[0] == "leer":
            self.mitschnitt.antwort = {"quoteSummary": {"result": [{"calendarEvents": {}}]}}
            return {}
        stempel = [_ts(d) for d in art[1]]
        self.mitschnitt.antwort = {
            "quoteSummary": {"result": [{"calendarEvents": {"earnings": {
                "earningsDate": stempel, "isEarningsDateEstimate": art[0] == "spanne",
                "earningsAverage": 1.0}}}]}
        }
        return {"Earnings Date": list(art[1]), "Earnings Average": 1.0}

    def get_earnings_dates(self, limit=12):
        art = self.plan.get(self.symbol, ("leer",))
        if art[0] not in ("datum", "spanne"):
            return None
        tag = art[1][0] + _dt.timedelta(days=art[2] if len(art) > 2 else 0)
        idx = pd.DatetimeIndex([pd.Timestamp(tag).tz_localize("America/New_York")])
        return pd.DataFrame({"EPS Estimate": [1.0]}, index=idx)


def _ranking(markt, ticker):
    return {
        "markt": markt, "ranking_monat": "2026-11",
        "rangliste": [{"ticker": t, "rang": i + 1} for i, t in enumerate(ticker)],
        "top": ticker[:5],
    }


def _welt(tmp_path, plan, maerkte=("us", "de"), n=6):
    root = tmp_path / "rankings"
    root.mkdir()
    for m in maerkte:
        ticker = [f"{m.upper()}{i}" for i in range(n)]
        (root / f"{m}_2026-11.json").write_text(json.dumps(_ranking(m, ticker)), encoding="utf-8")
    mitschnitt = p.Mitschnitt()
    return root, mitschnitt, (lambda s: FakeTicker(s, plan, mitschnitt))


def test_arten_und_fehler_werden_erkannt_und_gezaehlt(tmp_path, monkeypatch):
    plan = {
        "US0": ("datum", [Date(2027, 1, 28)]),
        "US1": ("spanne", [Date(2027, 2, 3), Date(2027, 2, 7)]),
        "US2": ("datum", [Date(2026, 11, 2)]),       # vergangen
        "US3": ("leer",),
        "US4": ("drossel",),
        "US5": ("http", 404),
        "DE0": ("datum", [Date(2027, 3, 5)], 1),     # Gegenprobe +1 Tag
    }
    root, mitschnitt, factory = _welt(tmp_path, plan)
    summary = tmp_path / "s.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    pausen = []
    assert p.main(ticker_factory=factory, mitschnitt=mitschnitt, sleep=pausen.append,
                  heute=HEUTE, ranking_root=root) == 0
    text = summary.read_text(encoding="utf-8")

    assert "| US0 | 1 | 2027-01-28 | datum | 39 |" in text
    assert "| US1 | 2 | 2027-02-03 – 2027-02-07 | spanne | 45 |" in text
    assert "| US2 | 3 | 2026-11-02 | vergangen | — |" in text
    assert "| US3 | 4 | — | kein_termin | — |" in text
    assert "| US4 | 5 | — | fehler (drosselung) | — |" in text
    assert "{'http_404': 1}" in text or "http_404" in text
    assert "`isEarningsDateEstimate`" in text
    assert "±1 Tag" in text
    assert "gleicher Tag" in text
    # Entscheidungssaetze mit Rohzahlen zuerst
    assert text.index("DE-Abdeckung") < text.index("### US")
    assert "Drosselung" in text and "von" in text
    # feste Pause zwischen allen Abrufen
    assert pausen and set(pausen) == {p.PAUSE_SEKUNDEN}


def test_zeitstempel_utc_und_boersenzeit_werden_getrennt_gezeigt(tmp_path, monkeypatch):
    # 02:00 UTC = 21:00 New York am Vortag -> Tagesverschiebung sichtbar
    tag = Date(2027, 1, 28)
    plan = {"US0": ("datum", [tag])}
    root, mitschnitt, factory = _welt(tmp_path, plan, maerkte=("us",), n=1)
    original = FakeTicker.calendar.fget

    def mit_uhrzeit(self):
        erg = original(self)
        self.mitschnitt.antwort["quoteSummary"]["result"][0]["calendarEvents"]["earnings"]["earningsDate"] = [_ts(tag, 2)]
        return erg

    monkeypatch.setattr(FakeTicker, "calendar", property(mit_uhrzeit))
    summary = tmp_path / "s.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    p.main(ticker_factory=factory, mitschnitt=mitschnitt, sleep=lambda s: None, heute=HEUTE, ranking_root=root)
    text = summary.read_text(encoding="utf-8")
    assert "| 2027-01-28 | 2027-01-27 |" in text  # UTC-Datum vs. Boersenzeit-Datum


def test_obergrenze_bricht_nicht_ab(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "OBERGRENZE_ABRUFE", 3)
    root, mitschnitt, factory = _welt(tmp_path, {}, maerkte=("us",), n=6)
    summary = tmp_path / "s.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert p.main(ticker_factory=factory, mitschnitt=mitschnitt, sleep=lambda s: None,
                  heute=HEUTE, ranking_root=root) == 0
    assert "nicht abgerufen (Obergrenze)" in summary.read_text(encoding="utf-8")


def test_main_schreibt_nur_die_summary(tmp_path, monkeypatch):
    root, mitschnitt, factory = _welt(tmp_path, {"US0": ("datum", [Date(2027, 1, 5)])})
    vorher = sorted(x.name for x in tmp_path.rglob("*"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    p.main(ticker_factory=factory, mitschnitt=mitschnitt, sleep=lambda s: None, heute=HEUTE, ranking_root=root)
    assert sorted(x.name for x in tmp_path.rglob("*")) == sorted(vorher + ["s.md"])


def test_ohne_ranking_kein_absturz(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert p.main(ticker_factory=lambda s: None, mitschnitt=p.Mitschnitt(), sleep=lambda s: None,
                  heute=HEUTE, ranking_root=tmp_path) == 0


def test_feste_reihenfolge_nach_rang(tmp_path, monkeypatch):
    root = tmp_path / "r"
    root.mkdir()
    rl = [{"ticker": "B", "rang": 2}, {"ticker": "A", "rang": 1}, {"ticker": "C", "rang": 3}]
    (root / "us_2026-11.json").write_text(json.dumps({"ranking_monat": "2026-11", "rangliste": rl, "top": ["A"]}))
    gesehen = []
    m = p.Mitschnitt()

    def factory(s):
        gesehen.append(s)
        return FakeTicker(s, {}, m)

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    p.main(ticker_factory=factory, mitschnitt=m, sleep=lambda s: None, heute=HEUTE, ranking_root=root)
    assert gesehen == ["A", "B", "C"]

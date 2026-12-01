"""Wegwerf-Pruefung 52W-Kursbasis (tools/pruef_52w_kursbasis.py) -- ohne Netz.

Belegt mit synthetischen Reihen:
  * eine Dividende senkt die 52W-Naehe auf Close-Basis erwartbar, auf
    Adj-Close-Basis nicht;
  * Kontrolle a) erkennt, ob die gespeicherten Werte reproduziert werden;
  * Top-5-Wechsel, fehlende Titel und Close-Luecken werden gezaehlt;
  * main() schreibt nur in die Job-Summary, nichts sonst.
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path("tools").resolve()))

import pruef_52w_kursbasis as p  # noqa: E402
from momentum.scoring import high_52w_ratio  # noqa: E402
from tests.conftest import make_downloader  # noqa: E402

Date = _dt.date
STICHTAG = Date(2026, 7, 31)
EX_TAG = Date(2026, 3, 2)


def _tage(von: Date, bis: Date) -> list[Date]:
    out, d = [], von
    while d <= bis:
        if d.weekday() < 5:
            out.append(d)
        d += _dt.timedelta(days=1)
    return out


TAGE = _tage(STICHTAG - _dt.timedelta(days=400), STICHTAG)


def _dividenden_reihen(dividende: float, preis: float = 100.0):
    """Kurs wie gehandelt: vor dem Ex-Tag preis+dividende, danach preis.
    Adj Close: Vorgeschichte mit (preis/(preis+dividende)) herunterskaliert --
    die uebliche Dividendenbereinigung."""
    close = {d: (preis + dividende if d < EX_TAG else preis) for d in TAGE}
    faktor = preis / (preis + dividende)
    adj = {d: (v * faktor if d < EX_TAG else v) for d, v in close.items()}
    return adj, close


def test_dividende_senkt_52w_naehe_nur_auf_close_basis():
    adj, close = _dividenden_reihen(5.0)
    assert high_52w_ratio(adj, STICHTAG) == pytest.approx(1.0)
    assert high_52w_ratio(close, STICHTAG) == pytest.approx(100.0 / 105.0)


def _ranking(zeilen: list[dict], top: list[str]) -> dict:
    return {
        "ranking_monat": "2026-07",
        "stichtag": STICHTAG.isoformat(),
        "methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
        "rangliste": zeilen,
        "top": top,
    }


def _welt():
    """Sechs Titel: A und B zahlen eine hohe Dividende (auf Adj-Close-Basis
    am Hoch, auf Close-Basis deutlich darunter), C-F nicht. Momentum
    identisch verteilt, damit allein die 52W-Kursbasis die Reihenfolge
    bestimmt."""
    adjusted, close = {}, {}
    for t, div in (("A", 10.0), ("B", 8.0), ("C", 0.0), ("D", 0.0), ("E", 0.0), ("F", 0.0)):
        adj, cl = _dividenden_reihen(div)
        if t in ("C", "D", "E", "F"):
            # ohne Dividende, aber knapp unter dem Hoch -- auf Adj-Close-
            # Basis schlechter als A/B, auf Close-Basis besser.
            spitze = {"C": 101.0, "D": 102.0, "E": 103.0, "F": 104.0}[t]
            cl = {d: (spitze if d == EX_TAG else 100.0) for d in TAGE}
            adj = dict(cl)
        adjusted[t], close[t] = adj, cl
    zeilen = []
    for i, t in enumerate(["A", "B", "C", "D", "E", "F"]):
        zeilen.append(
            {
                "ticker": t,
                "high_52w": round(high_52w_ratio(adjusted[t], STICHTAG), 8),
                "perzentil_momentum": 0.5,
                "rang": i + 1,
            }
        )
    return adjusted, close, zeilen


def test_kontrolle_ok_und_top5_wechsel_durch_dividende():
    adjusted, close, zeilen = _welt()
    erg = p.pruefe_stichtag(_ranking(zeilen, ["A", "B", "C", "D", "E"]), adjusted, close)
    assert erg.kontrolle_ok
    assert erg.top_alt == ["A", "B", "C", "D", "E"]
    # Auf Close-Basis fallen die beiden Dividendenzahler nach hinten, F rueckt nach.
    assert "F" in erg.top_neu
    assert erg.neu_in_top5 == ["F"]
    assert erg.geaenderte_plaetze >= 1
    assert erg.kursabstand["A"] == pytest.approx(0.0)  # am Stichtag selbst kein Abstand


def test_kontrolle_meldet_abweichung_vom_gespeicherten_wert():
    adjusted, close, zeilen = _welt()
    zeilen[0]["high_52w"] = 0.5  # passt nicht zu den Adj-Close-Kursen
    erg = p.pruefe_stichtag(_ranking(zeilen, ["A", "B", "C", "D", "E"]), adjusted, close)
    assert not erg.kontrolle_ok
    assert erg.kontrolle_abweichungen[0][0] == "A"
    assert "BEDINGT" in p.bericht([erg], "x")


def test_fehlende_titel_und_close_luecken_werden_gezaehlt():
    adjusted, close, zeilen = _welt()
    del adjusted["E"], close["E"]
    close["F"] = {d: v for d, v in close["F"].items() if d != TAGE[-10]}  # Luecke im Fenster
    erg = p.pruefe_stichtag(_ranking(zeilen, ["A", "B", "C", "D", "E"]), adjusted, close)
    assert erg.fehlt_bei_yahoo == ["E"]
    assert erg.close_luecke == ["F"]
    text = p.bericht([erg], "x")
    assert "MINI-STOPP" in text
    assert "fehlt bei Yahoo: E" in text


def test_main_schreibt_nur_die_summary(tmp_path, monkeypatch):
    adjusted, close, zeilen = _welt()
    root = tmp_path / "rankings"
    root.mkdir()
    (root / "de_2026-07.json").write_text(
        json.dumps({**_ranking(zeilen, ["A", "B", "C", "D", "E"]), "markt": "de"}), encoding="utf-8"
    )
    vorher = sorted(p.name for p in tmp_path.rglob("*"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    downloader = make_downloader(adjusted, raw_close=close)

    assert p.main([], downloader=downloader, ranking_root=root) == 0

    nachher = sorted(p.name for p in tmp_path.rglob("*"))
    assert nachher == sorted(vorher + ["summary.md"])
    text = summary.read_text(encoding="utf-8")
    assert "Kontrolle a)" in text and "JA" in text
    assert "2026-07-31" in text


def test_ohne_eingefrorene_datei_kein_absturz(tmp_path):
    assert p.main([], downloader=make_downloader({}), ranking_root=tmp_path) == 1

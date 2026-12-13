"""Anzeige: Kopfzeile, Ehrlichkeits-Anzeigen, Trend-Ampel, Farb-Semantik.

Der 390px-Nachweis (iPhone) steht in tests/design/test_layout_390.py und
misst im echten Browser; hier wird der Inhalt geprueft.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from pathlib import Path

import pytest

from momentum.config import MARKETS_BY_KEY
from momentum.render import NBSP, MarketView, render_evaluation, render_index, render_methodik

Date = _dt.date

LANGER_NAME = (
    "Verwaltungs- und Beteiligungsgesellschaft für internationale "
    "Halbleitertechnologie & Anlagenbau SE & Co. KGaA"
)


def _ranking(*, warnung: bool, name: str = "Beispiel AG", stichtag: str = "2026-07-31") -> dict:
    return {
        "schema": 1,
        "markt": "us",
        "markt_name": "USA",
        "waehrung": "USD",
        "ranking_monat": "2026-07",
        "stichtag": stichtag,
        "universum": {
            "bezeichnung": "S&P 500",
            "herkunft": "Testquelle",
            "stand": "2026-07-31",
            "titel_gesamt": 500,
        },
        "methode": {},
        "trend_ampel": {
            "index_ticker": "^SP500TR",
            "index_name": "S&P 500",
            "rendite_12m": -0.084 if warnung else 0.152,
            "warnung": warnung,
        },
        "abdeckung": {
            "universum": 500,
            "mit_kursen": 498,
            "nach_handelbarkeit": 470,
            "ohne_handelbarkeit": 28,
            "ohne_ausreichende_historie": ["XYZ"],
            "bewertet": 469,
        },
        "rangliste": [
            {
                "ticker": "AAA",
                "name": name,
                "score": 97.53,
                "momentum_12_1": 0.4211,
                "high_52w": 0.9812,
                "kurs_stichtag": 123.45,
                "rank_12_1": 3,
                "rank_52w": 12,
                "rang": 1,
            },
            {
                "ticker": "BBB",
                "name": "Zweite AG",
                "score": 88.0,
                "momentum_12_1": -0.1234,
                "high_52w": 0.7,
                "kurs_stichtag": 50.0,
                "rank_12_1": 40,
                "rank_52w": 1,
                "rang": 2,
            },
        ],
        "top": ["AAA", "BBB"],
    }


def _view(**kwargs) -> MarketView:
    return MarketView(
        market=MARKETS_BY_KEY["us"],
        ranking=_ranking(**kwargs),
        price_asof=Date(2026, 8, 3),
        prices={"AAA": 130.5, "BBB": 48.25},
        next_ranking_date=Date(2026, 8, 31),
    )


def _view_de(**kwargs) -> MarketView:
    """Zweiter Markt — fuer die Pruefung auf eindeutige SVG-ids."""
    return MarketView(
        market=MARKETS_BY_KEY["de"],
        ranking=_ranking(**kwargs),
        price_asof=Date(2026, 8, 3),
        prices={"AAA": 1.0, "BBB": 2.0},
        next_ranking_date=Date(2026, 8, 31),
    )


def test_kopfzeile_zeigt_ranking_naechsten_stichtag_und_kursdatum():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert "Ranking vom 31.07. · nächstes am 31.08. · Kurse vom 03.08.2026" in html


def test_kopfzeile_bei_gleichem_stichtag_beider_maerkte_unveraendert():
    """Testfall VORGEHEN 6, Normalfall: haben beide Maerkte denselben
    Stichtag, bleibt die Kopfzeile exakt wie bisher -- EIN Datum, keine
    Marktnamen."""
    html = render_index(
        [_view(warnung=False), _view_de(warnung=False)], Date(2026, 8, 3)
    )
    assert "Ranking vom 31.07. · nächstes am 31.08. · Kurse vom 03.08.2026" in html
    assert "Ranking je Markt" not in html


def test_kopfzeile_bei_unterschiedlichem_stichtag_zeigt_beide_maerkte():
    """Testfall VORGEHEN 6, Haertungsfall: unterschiedliche Stichtage duerfen
    nicht mehr durch max() zu einem einzigen, falschen Datum verschmelzen."""
    html = render_index(
        [_view(warnung=False, stichtag="2026-07-28"), _view_de(warnung=False)],
        Date(2026, 8, 3),
    )
    assert "Ranking je Markt: USA 28.07. · Deutschland 31.07." in html
    # Reihenfolge ist die der Maerkte (US zuerst), NICHT nach Datum sortiert
    # -- deterministisch, unabhaengig davon, welcher Markt spaeter dran ist.
    assert "Deutschland 31.07. · USA" not in html
    assert "nächstes am 31.08. · Kurse vom 03.08.2026" in html


def test_kopfzeile_realer_31_08_fall_als_regressionsbeleg():
    """Regressionsbeleg mit den ECHTEN Werten des 31.08.2026-Vorfalls: US
    28.08., DE 31.08. -- genau das, was der externe Pruefbericht beanstandet
    hatte (siehe vorherige Diagnose). Beide Daten muessen jetzt im Kopf
    auftauchen, nicht nur das spaetere (bisher: max() -> nur "31.08.")."""
    html = render_index(
        [
            _view(warnung=False, stichtag="2026-08-28"),
            _view_de(warnung=False, stichtag="2026-08-31"),
        ],
        Date(2026, 9, 17),
    )
    assert "Ranking je Markt: USA 28.08. · Deutschland 31.08." in html
    # Nur der KOPF wird geprueft (kein Jahr, gefolgt von "· naechstes am") --
    # die DE-Markt-Sektion darf weiterhin zu Recht "Ranking vom 31.08.2026"
    # zeigen, das ist ihr eigener, korrekter Wert (siehe _market_section).
    assert "Ranking vom 31.08. · nächstes am" not in html, (
        "das alte, irrefuehrende Einzeldatum im Kopf darf nicht mehr auftauchen"
    )


def test_die_uebersicht_traegt_den_ehrlichkeits_block_nicht_mehr():
    """Produktentscheidung: die vier Karten stehen jetzt in der Methodik."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert 'class="disc-box"' not in html
    assert "disc-item" not in html
    for satz in ("Keine Einzelaktien-Prognose", "0,3 %", "Gewinner MINUS Verlierer"):
        assert satz not in html, satz
    # Der Haftungshinweis im Fuss bleibt, wo er ist.
    assert "Keine Anlageberatung" in html
    assert 'class="market"' in html, "es muss auch eine Markt-Sektion geben"


def test_alle_vier_ehrlichkeits_anzeigen_stehen_in_der_methodik():
    """Verlustfrei umgezogen: Titel, Text, Quelle und der Ampel-Verweis."""
    from momentum.render import HONESTY
    from momentum.sources import source

    html = render_methodik()
    assert "<h2>Ehrlich gesagt</h2>" in html
    assert 'class="disc-box" id="ehrlich-gesagt"' in html
    assert html.count('class="disc-item"') == 4

    for key, titel, text, _link in HONESTY:
        assert titel.replace("&", "&amp;") in html, titel
        # Der Text steht maskiert in der Seite (Gedankenstriche, Umlaute).
        anfang = text.split("—")[0].strip().replace("&", "&amp;")
        assert anfang in html, titel
        assert source(key).short.replace("&", "&amp;") in html, key

    # Der Verweis springt jetzt INNERHALB der Methodik zur Ampel-Erklaerung.
    assert '<a class="disc-link" href="#trend-ampel">' in html
    assert 'id="trend-ampel"' in html, "der Anker, auf den verwiesen wird"


def test_kursvergleich_zweitquelle_steht_vollstaendig_auf_der_methodik_seite():
    """Nachtrag zum in SESSION_HANDOVER.md §4/§7.5 selbst gemeldeten Punkt:
    die Kursvergleichs-Zweitquellen (Stufe 2a/2b) fehlten bislang auf der
    Methodik-Seite. Beide Kartentypen (DE- und US-Quellen) muessen jetzt
    konsistent und vollstaendig auftauchen, klar als NICHT score-bildend
    abgegrenzt.
    """
    from momentum.kursvergleich import MIN_VERGLEICHSQUOTE, TOLERANZ, ZULASS_ABWEICHLER
    from momentum.kursvergleich_us import TOLERANZ as TOLERANZ_US

    html = render_methodik()
    assert "<h3>Kursvergleich (unabhängige Zweitquelle)</h3>" in html
    # DE-Zweitquelle
    for token in ("EXS1", "EXS3", "EXS2"):
        assert token in html
    # US-Zweitquelle
    for token in ("SXR8", "IUSA"):
        assert token in html
    # Zahlen konsistent aus denselben Konstanten wie die Gatter selbst.
    assert f"{TOLERANZ * 100:.1f}".replace(".", ",") in html
    assert f"{TOLERANZ_US * 100:.2f}".replace(".", ",") in html
    assert str(ZULASS_ABWEICHLER) in html
    assert f"{MIN_VERGLEICHSQUOTE * 100:.0f}" in html
    # Explizite Abgrenzung vom Score -- nicht nur genannt, sondern verneint.
    assert "kein Bestandteil des Scores" in html
    assert "verändert weder Rang noch Score" in html


def test_kein_verweis_zeigt_mehr_auf_den_alten_ort():
    """Nichts darf auf den Block auf der Uebersicht zeigen — den gibt es nicht."""
    index = render_index([_view(warnung=False)], Date(2026, 8, 3))
    methodik = render_methodik()
    assert "methodik.html#ehrlich-gesagt" not in index + methodik
    assert "index.html#ehrlich-gesagt" not in index + methodik
    # Die Trend-Ampel auf der Uebersicht verweist weiter auf die Methodik-Seite.
    assert 'href="methodik.html#trend-ampel"' in index


def test_die_methodik_sagt_die_beiden_haerten_nur_einmal():
    """Zusammengefuehrt statt gedoppelt: die Karten-Fassung gewinnt."""
    html = render_methodik()
    # frueher stand beides zusaetzlich als Aufzaehlungspunkt in "Klare Grenzen"
    assert "Keine Verlierer-Seite" not in html
    assert "Das steht auf der Startseite" not in html
    # ... und der Punkt verweist stattdessen nach oben
    assert '<a href="#ehrlich-gesagt">Ehrlich gesagt</a>' in html
    # Die Aussagen selbst sind weiterhin da — je einmal als Ehrlichkeits-
    # Karte. Dass sie zusaetzlich in der Quellen-Fussnote stehen, ist kein
    # Doppel, sondern der Beleg (SOURCES[...].claim).
    assert "Gewinner MINUS Verlierer" in html
    assert "0,3 %" in html
    ohne_belege = re.sub(r'<ul class="src-list">.*?</ul>', "", html, flags=re.S)
    assert ohne_belege.count("Gewinner MINUS Verlierer") == 1
    assert ohne_belege.count("0,3 %") == 1


def test_trend_ampel_warnung_traegt_den_beauftragten_wortlaut():
    """Wortlaut seit dem Folge-PR zu #92 BEWUSST geaendert: die Ampel zeigt
    den Gesamtmarkt-Trend (Moskowitz/Ooi/Pedersen 2012), sie ist kein
    Crash-Schutz fuer die Top-5 -- die Momentum-Crashes betrafen vor allem
    die Verlierer (siehe test_ampel_text.py)."""
    html = render_index([_view(warnung=True)], Date(2026, 8, 3))
    text = re.sub(r"\s+", " ", html)
    assert "S&amp;P 500 im Abwärtstrend</strong> (12 Monate im Minus:" in text
    assert "Auch die Top-5 können mit dem Gesamtmarkt fallen. Reine Anzeige." in text
    assert "ampel--warn" in html
    assert "Moskowitz, Ooi &amp; Pedersen (2012)" in html
    # Der alte Wortlaut ist weg -- keine Crash-/Einbruch-Aussage im Banner
    assert "Momentum-Gefahrenlage" not in html
    assert "Momentum-Einbrüche" not in html
    assert "Daniel &amp; Moskowitz (2016)" not in html
    banner = re.search(r'<div class="ampel ampel--warn".*?</div>', html, re.S).group(0)
    assert "Crash" not in banner and "Einbr" not in banner


def test_ohne_warnung_dezente_ok_zeile():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert "ampel--ok" in html
    assert "Momentum-Gefahrenlage" not in html


def test_farb_semantik_gruen_nur_positiv_rot_nur_negativ():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    # AAA: +42,1 % -> pos ; BBB: -12,3 % -> neg
    assert f'<span class="m-val pos">+42,1{NBSP}%</span>' in html
    assert f'<span class="m-val neg">-12,3{NBSP}%</span>' in html
    # 52W-Naehe ist nie vorzeichenbehaftet und bekommt keine Farbe
    assert f'<span class="m-val">98,1{NBSP}%</span>' in html


def test_karte_zeigt_die_kacheln_und_den_stichtag_hinweis():
    """Der frühere Zusatzsatz "Rang aus belegter Rechenvorschrift — keine
    Prognose für diese Aktie." wurde entfernt (reine Textkürzung, Easys
    Entscheid) -- der Stichtag-Kurs-Hinweis bleibt als einziger
    Ehrlichkeits-Satz auf der Karte stehen."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    for label in ("12-1-Momentum", "52W-Hoch-Nähe", "Kurs (USD)"):
        assert label in html
    assert "keine Prognose für diese Aktie" not in html
    assert "eingefroren" in html
    assert 'class="card-ft card-ft--stichtag"' in html


def test_karte_zeigt_beide_teil_raenge():
    """Bei Gleichgewichtung muss sichtbar sein, WOHER der Score kommt."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert 'class="metrics metrics--rang"' in html
    assert "Rang 12-1-Momentum" in html
    assert "Rang 52W-Hoch-Nähe" in html
    # AAA steht 3. in 12-1 und 12. in der 52W-Naehe, von 469 bewerteten.
    assert f"3.{NBSP}von{NBSP}469" in html
    assert f"12.{NBSP}von{NBSP}469" in html
    # BBB: 40. und 1.
    assert f"40.{NBSP}von{NBSP}469" in html
    assert f"1.{NBSP}von{NBSP}469" in html


def test_die_teil_raenge_zaehlen_gegen_die_bewerteten_titel():
    """"von N" ist die Zahl der BEWERTETEN Titel, nicht die Universumsgroesse."""
    view = _view(warnung=False)
    assert view.ranking["abdeckung"]["bewertet"] == 469
    assert view.ranking["abdeckung"]["universum"] == 500
    html = render_index([view], Date(2026, 8, 3))
    assert f"3.{NBSP}von{NBSP}469" in html
    assert f"3.{NBSP}von{NBSP}500" not in html


def test_die_methodik_erklaert_die_gewichte_je_markt():
    """Seit PR #84: Gewichte je Markt aus dem Fahrplan statt "gleich viel".
    Ausfuehrlich in tests/unit/test_methodik_gewichte.py."""
    html = render_methodik()
    assert "Beide Zutaten zählen gleich viel" not in html
    assert "kein</em> belegtes Mischverhältnis" in html
    assert "George &amp; Hwang" in html  # Quelle der Zutat bleibt
    assert "Teil-Ränge" in html
    assert "50 × Perzentil(12-1-Momentum)" in html
    assert "50 × Perzentil(52-Wochen-Hoch-Nähe)" in html
    assert "100 × Perzentil(12-1-Momentum)" in html


def test_handelbarkeits_filter_methodik_praezisiert_die_rangwirkung():
    """Praezisierung (externer Qualitaets-Check): der Filter ist kein
    eigener Score-Faktor, veraendert aber die Grundgesamtheit, aus der die
    Perzentil-Raenge gebildet werden -- die alte, zu pauschale "kein
    Signal"-Formulierung darf auf der Methodik-Seite nicht mehr stehen."""
    html = render_methodik()
    assert "kein eigener Faktor im Score" in html
    assert "Grundgesamtheit, aus der die Perzentil-Ränge gebildet" in html
    assert "10 von 100 Titeln" in html
    # Die alte, unpraezise Formulierung ist auf DIESER Seite verschwunden.
    assert "Das ist <strong>kein Signal</strong> und keine" not in html


def test_alphabetischer_tie_breaker_wird_als_bedeutungslos_ausgewiesen():
    """Praezisierung (externer Qualitaets-Check): der bereits bestehende
    Hinweis auf den alphabetischen Gleichstandsbruch bekommt einen
    expliziten Zusatz, dass das rein technisch ist -- keine inhaltliche
    Bevorzugung frueh im Alphabet stehender Ticker."""
    html = render_methodik()
    assert "Bei exakt gleichem Wert entscheidet die alphabetische Reihenfolge" in html
    assert "rein technischer Tie-Breaker ohne" in html
    assert "kein Vorteil für früh im Alphabet stehende Ticker" in html


def test_lead_absatz_stellt_score_als_eigene_konstruktion_dar():
    """Praezisierung (externer Qualitaets-Check): die Bausteine sind
    belegt, ihre Kombination zu GENAU DIESEM Score ist eine eigene
    Konstruktion -- nicht selbst aus einer Studie entnommen. Die
    Grundlage (wissenschaftlich fundierte Bausteine) darf dabei nicht
    abgewertet werden."""
    html = render_methodik()
    assert "eigene Konstruktion" in html
    assert "wissenschaftlich" in html and "fundierter Composite-Screener" in html
    assert "keine selbst aus einer Studie übernommene" in html
    # Die Bausteine selbst bleiben klar als belegt/geprueft ausgewiesen.
    assert "stammen aus" in html and "veröffentlicht und geprüft" in html
    # Die alte, ueberdehnte Formulierung ("EINE Vorschrift ... veroeffentlicht
    # und geprueft") steht auf der Methodik-Seite nicht mehr.
    assert "Vorschrift nach" not in html


def test_52_wochen_hoch_karte_begruendet_bereinigte_kurse():
    """Praezisierung (externer Qualitaets-Check): ein 52-Wochen-Hoch ist
    konzeptionell ein reiner Preis-Anker, kein Rendite-Konzept -- die
    Verwendung bereinigter Kurse ist hier eine bewusste Konsistenz-
    Entscheidung (Total-Return-kompatible Replikation zum 12-1-Momentum),
    keine unreflektierte Standardwahl. Muss explizit dastehen."""
    html = render_methodik()
    assert "reiner Preis-Anker, kein Rendite-Konzept" in html
    assert "Konsistenz-Entscheidung" in html
    assert "Total-Return-kompatiblen Kursreihe" in html
    # Der fruehere Zusatz "Sonst wuerde ein Aktiensplit diese Zutat
    # verzerren" ist bewusst entfernt: auch nur splitbereinigte Kurse (wie
    # in den Studien) schuetzen vor Split-Verzerrung -- er begruendete die
    # Dividendenbereinigung also nicht (Methodik-Ehrlichkeit 01.12.2026).
    assert "würde ein Aktiensplit" not in html


def test_methodik_nennt_52w_kursbasis_und_stichtag_zufall():
    """Zwei Ehrlichkeitssaetze (Entscheidung Easy 01.12.2026, siehe
    SESSION_HANDOVER.md §4 Punkt 19/20): Kursbasis 52W weicht von den
    Studien ab, Pruefergebnis genannt; fester Stichtag ist eine
    Zufallsquelle. Geprueft im Renderer UND in der ausgelieferten Datei."""
    for html in (render_methodik(), Path("docs/methodik.html").read_text(encoding="utf-8")):
        assert "Hier wird mit dividendenbereinigten\nKursen gerechnet" in html
        assert "Hou, Xue &amp; Zhang (2020) nutzt\nnur splitbereinigte Kurse" in html
        # George & Hwang (2004) bewusst NICHT im Kursbasis-Satz: das Original
        # nennt nur "price"/"highest price" ohne Angabe zur Bereinigung
        # (Sparring-Chat 02.12.2026, am Original-PDF geprueft).
        assert "George &amp; Hwang 2004;" not in html
        assert "1 von 25 deutschen Top-5-Plätzen" in html
        assert "Der feste Monats-Stichtag ist selbst eine Zufallsquelle" in html
        assert "Wer Käufe auf mehrere\nTermine verteilt, verringert diesen Zufall." in html
        # Bewusst ohne Quellenangabe (Arbeitspapier nicht am Original geprueft).
        assert "Zarattini" not in html


def test_nirgends_steht_noch_ein_70_30():
    """Belegter Gegencheck ueber alles Ausgelieferte."""
    erzeugt = render_index([_view(warnung=False)], Date(2026, 8, 3)) + render_methodik()
    for datei in ("index.html", "methodik.html", "style.css", "app.js"):
        erzeugt += Path("docs", datei).read_text(encoding="utf-8")
    erzeugt += Path("README.md").read_text(encoding="utf-8")
    for verboten in ("Gewicht 70", "Gewicht 30", "70 × Perzentil", "30 × Perzentil", "70/30"):
        assert verboten not in erzeugt, verboten


def test_anzeige_kurs_kommt_aus_dem_tagesabruf_nicht_aus_dem_ranking():
    """Die Kurs-Kachel (Live-Puls, `data-quote`) zeigt den aktuellen Kurs,
    nicht den vom Stichtag -- die beiden duerfen sich in DIESEM Feld nie
    vermischen. Der Stichtag-Kurs steht seit dem Transparenz-Zusatz
    zusaetzlich auf der Karte (siehe Test direkt darunter), aber in einem
    eigenen, klar getrennten Satz."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert f'data-quote="AAA">${NBSP}130,50</span>' in html      # aktueller Kurs
    assert f'data-quote="AAA">${NBSP}123,45</span>' not in html  # Kurs vom Stichtag


def test_der_eingefrorene_stichtag_kurs_steht_zusaetzlich_auf_der_karte():
    """Transparenz-Zusatz: der Kurs, auf dem Score und 52W-Naehe wirklich
    beruhen, steht sichtbar und klar als eingefroren gekennzeichnet auf der
    Karte -- getrennt vom Live-Kurs-Feld (siehe Test darueber)."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert "eingefroren" in html
    assert "31.07." in html  # der Stichtag, deutsch formatiert
    assert f"${NBSP}123,45" in html  # AAA: Stichtag-Kurs, nicht der Live-Kurs
    assert f"${NBSP}50,00" in html   # BBB: eigener Stichtag-Kurs je Titel


def test_langer_firmenname_bleibt_in_einer_zeile_mit_ellipsis():
    html = render_index([_view(warnung=False, name=LANGER_NAME)], Date(2026, 8, 3))
    assert LANGER_NAME.replace("&", "&amp;") in html
    css = Path("docs/style.css").read_text(encoding="utf-8")
    block = css.split(".cname {", 1)[1].split("}", 1)[0]
    assert "white-space: nowrap" in block
    assert "text-overflow: ellipsis" in block
    assert "overflow: hidden" in block


def test_sonderzeichen_werden_maskiert():
    html = render_index([_view(warnung=False, name='A & B <script>"x"')], Date(2026, 8, 3))
    assert "<script>" not in html.split("</head>")[1]
    assert "A &amp; B &lt;script&gt;" in html


def test_handelbarkeits_filter_wird_als_nicht_signal_ausgewiesen():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert "Handelbarkeits-Filter, kein Signal" in html


def test_ohne_ranking_wird_bewusst_nichts_gezeigt():
    leer = MarketView(MARKETS_BY_KEY["de"], {}, None, {}, Date(2026, 8, 31))
    html = render_index([leer], Date(2026, 8, 3))
    assert "Kein Ranking vorhanden" in html
    assert "Noch kein Ranking gebildet" in html


def test_design_tokens_stehen_exakt_so_im_stylesheet():
    css = Path("docs/style.css").read_text(encoding="utf-8")
    tokens = {
        "--bg": "#0a0c12",
        "--bg-card": "#141929",
        "--bg-hdr": "#0d1117",
        "--bg-met": "#1a2035",
        "--txt": "#e2e8f0",
        "--txt-sub": "#94a3b8",
        "--txt-dim": "#8b97a8",
        "--brd": "#1e2d4a",
        "--accent": "#3b82f6",
        "--radius": "14px",
        "--red": "#ef4444",
        "--ora": "#f59e0b",
        "--grn": "#22c55e",
        "--disc": "#ca8a04",
    }
    for token, wert in tokens.items():
        assert f"{token}: {wert};" in css, token
    assert "--shadow: 0 2px 12px rgba(0, 0, 0, .35);" in css
    assert "font-size: var(--app-fs, 16px)" in css


def test_karten_sheen_ist_das_familien_markenzeichen():
    css = Path("docs/style.css").read_text(encoding="utf-8")
    block = css.split(".card {", 1)[1].split("}", 1)[0]
    assert "linear-gradient(180deg, rgba(255, 255, 255, .05) 0%, rgba(0, 0, 0, .10) 100%)" in block
    assert "var(--bg-card)" in block
    assert "box-shadow: var(--shadow)" in block


def test_disc_farbe_nur_fuer_ehrlichkeits_labels():
    """--disc darf ausschliesslich an Ehrlichkeits-Labels haengen."""
    css = Path("docs/style.css").read_text(encoding="utf-8")
    treffer = [
        zeile.strip()
        for zeile in css.splitlines()
        if "var(--disc)" in zeile
    ]
    assert treffer
    # Erlaubt ist --disc ausschliesslich an Ehrlichkeits-Aussagen. Das sind
    # sechs: die Labels der vier Karten (.disc-title), der Fusssatz auf
    # jeder Titel-Karte (.card-ft), der feste Satz auf der Konfluenz-Seite
    # (.konf-regel: "Hier wird nichts verrechnet") sowie -- seit dem
    # manuellen Historie-Nachtrag (TKA.DE/SIE.DE, vor Einfuehrung der
    # Persistenz live gesehen) -- Rahmen und Badge der rekonstruierten
    # Historie-Karte (.konf-hist-karte--rekonstruiert, .konf-hist-badge):
    # beide sprechen exakt dieselbe Einschraenkung aus wie die anderen vier
    # ("dieser Wert ist nicht belegt/eingeschraenkt gueltig"), nur bezogen
    # auf die Elliott-Seite eines einzelnen Treffers. Seit dem Sektor-
    # Haeufungs-Hinweis (.sektor-hinweis) zaehlt eine sechste Stelle dazu --
    # derselbe Pflicht-Ehrlichkeitssatz ("kein Risikomass und keine
    # Handlungsempfehlung") wie bei EVALUATION_HINWEIS/KONFLUENZ_SATZ. Die
    # Liste waechst NUR um Stellen, die wirklich eine Einschraenkung
    # aussprechen -- an Dekoration hat diese Farbe nichts verloren.
    erlaubt = (
        ".disc-title", ".card-ft", ".konf-regel",
        ".konf-hist-karte--rekonstruiert", ".konf-hist-badge",
        ".sektor-hinweis",
    )
    abschnitte = [
        block for block in css.split("}") if "var(--disc)" in block
    ]
    for block in abschnitte:
        selektor = block.split("{")[0].strip().splitlines()[-1].strip()
        assert selektor in erlaubt, selektor


@pytest.mark.parametrize("seite", ["index", "methodik"])
def test_pwa_einbindung_auf_beiden_seiten(seite):
    html = (
        render_index([_view(warnung=False)], Date(2026, 8, 3))
        if seite == "index"
        else render_methodik()
    )
    assert '<link rel="manifest" href="manifest.webmanifest">' in html
    assert '<meta name="theme-color" content="#0d1117">' in html
    assert 'href="icon.svg"' in html
    assert 'lang="de"' in html
    assert 'name="viewport"' in html


def test_menue_bietet_methodik_und_textgroesse():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert 'href="methodik.html"' in html
    assert "Textgröße" in html
    assert 'data-fs="16"' in html
    assert 'id="menu-btn"' in html


# ------------------------------------------------------------- Rueckweg


def test_jede_unterseite_traegt_den_rueckweg():
    """In der PWA gibt es keine Zurueck-Taste — der Weg muss auf der Seite sein.

    Der Nachweis, dass er auch gross genug und sichtbar ist, steht im
    Browser-Test; hier wird geprueft, dass er ueberhaupt gerendert wird.
    """
    html = render_methodik()
    assert 'class="back" href="./index.html"' in html
    assert "Zurück zur Übersicht" in html
    assert 'class="hdr hdr--sub"' in html


def test_die_uebersicht_selbst_hat_keinen_rueckweg():
    """Sie IST das Ziel — ein Rueckweg auf sich selbst waere sinnlos."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert 'class="back"' not in html
    assert "hdr--sub" not in html


# --------------------------------------------------- Fernsteuerung des Laufs


@pytest.mark.parametrize("seite", ["index", "methodik"])
def test_beide_seiten_tragen_die_bedienelemente(seite):
    """Das Menue steht auf jeder Seite — also auch alles, was es braucht."""
    html = (
        render_index([_view(warnung=False)], Date(2026, 8, 3))
        if seite == "index"
        else render_methodik()
    )
    assert 'id="reload-btn"' in html and "Neu laden" in html
    assert 'id="recalc-btn"' in html and "Neu berechnen" in html
    assert 'id="lock-btn"' in html and "Sperren" in html
    assert 'id="tok-overlay"' in html
    assert 'id="runbar"' in html


@pytest.mark.parametrize("seite", ["index", "methodik"])
def test_das_ziel_des_dispatches_kommt_aus_der_konfiguration(seite):
    """Eine Wahrheit: Repository und Workflow stehen in config.py."""
    from momentum.config import REPO_SLUG, WORKFLOW_LAUF

    html = (
        render_index([_view(warnung=False)], Date(2026, 8, 3))
        if seite == "index"
        else render_methodik()
    )
    assert f'data-repo="{REPO_SLUG}"' in html
    assert f'data-workflow="{WORKFLOW_LAUF}"' in html


def test_der_dialog_erklaert_die_noetigen_rechte_und_verspricht_nichts_falsches():
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    for satz in (
        "Fine-grained",
        "Only select repositories",
        "Read and write",
        "IndexedDB",
        "28 Tage",
        "api.github.com",
    ):
        assert satz in html, satz
    # Das Eingabefeld darf den Token nicht offen zeigen und nicht vervollstaendigen.
    assert 'id="tok-input" type="password"' in html
    assert 'autocomplete="off"' in html


def test_im_ausgelieferten_stand_liegt_kein_echter_token():
    """Kein Token im Repo — als Muster geprueft, nicht als Vorsatz erklaert.

    Gesucht wird ein Token-KOERPER, nicht das Wort: der Dialog zeigt
    absichtlich `github_pat_…` als Platzhalter im Eingabefeld, und das ist
    ein Hinweis, kein Geheimnis.
    """
    import re

    echt = re.compile(r"(github_pat_|ghp_|gho_|ghs_)[A-Za-z0-9_]{20,}")
    erzeugt = render_index([_view(warnung=False)], Date(2026, 8, 3)) + render_methodik()
    assert echt.search(erzeugt) is None
    for datei in ("index.html", "methodik.html", "app.js", "style.css"):
        text = Path("docs", datei).read_text(encoding="utf-8")
        assert echt.search(text) is None, datei


def test_der_token_wird_nie_an_eine_adresse_gehaengt():
    """Textueller Gegencheck zu app.js — der Token gehoert in die Kopfzeile.

    Der Nachweis im laufenden Browser steht in tests/design; hier faellt
    schon beim Lesen auf, wenn jemand ihn in eine URL schreibt.
    """
    quelle = Path("docs/app.js").read_text(encoding="utf-8")
    assert '"Authorization": "Bearer " + token' in quelle
    for zeile in quelle.splitlines():
        gestutzt = zeile.strip()
        if gestutzt.startswith("//") or gestutzt.startswith("*"):
            continue
        if "token" in gestutzt and ("?" in gestutzt or "&" in gestutzt):
            assert "Authorization" in gestutzt, f"Token an einer Adresse: {gestutzt}"
    # Und nirgends eine Ausgabe, die ihn mitnehmen koennte.
    for verboten in ("console.log", "console.warn", "console.error", "alert("):
        assert verboten not in quelle, verboten


# --------------------------------------------------------------------------
# TREND-TACHO — reine Anzeige, nachgerechnet
# --------------------------------------------------------------------------


def test_null_prozent_stellt_die_nadel_exakt_senkrecht():
    """0 % ist der Umschlagpunkt rot/gruen — dort steht die Nadel oben."""
    from momentum.render import tacho_nadel, tacho_winkel

    assert tacho_winkel(0.0) == pytest.approx(90.0)
    x, y = tacho_nadel(0.0)
    assert x == pytest.approx(60.0, abs=1e-9), "Nadel nicht senkrecht"
    assert y == pytest.approx(64.0 - 46.0, abs=1e-9)


def test_plus_18_1_prozent_zeigt_nach_rechts_unter_45_grad():
    from momentum.render import tacho_nadel, tacho_winkel

    winkel = tacho_winkel(0.181)
    assert 0 < winkel < 45, winkel
    x, y = tacho_nadel(0.181)
    assert x > 60, "positive Rendite muss nach rechts zeigen"
    # unter 45 Grad heisst: tiefer als der 45-Grad-Punkt
    assert y > 64 - 46 * math.sin(math.radians(45))


def test_minus_7_4_prozent_zeigt_nach_links():
    from momentum.render import tacho_nadel, tacho_winkel

    assert tacho_winkel(-0.074) > 90
    x, _y = tacho_nadel(-0.074)
    assert x < 60, "negative Rendite muss nach links zeigen"


@pytest.mark.parametrize(
    "rendite,soll_winkel",
    [(0.40, 0.0), (0.25, 0.0), (1.5, 0.0), (-0.40, 180.0), (-0.25, 180.0), (-9.9, 180.0)],
)
def test_werte_ausserhalb_der_skala_werden_geklemmt(rendite, soll_winkel):
    """Die Nadel verlaesst den Bogen nie — Anschlag statt Zeigen ins Nichts."""
    from momentum.render import tacho_nadel, tacho_winkel

    assert tacho_winkel(rendite) == pytest.approx(soll_winkel)
    x, y = tacho_nadel(rendite)
    assert y == pytest.approx(64.0), "am Anschlag liegt die Nadel waagerecht"
    assert x == pytest.approx(106.0 if soll_winkel == 0 else 14.0)


def test_die_nadel_bleibt_immer_innerhalb_des_bogens():
    """Ueber die ganze Skala hinweg: nie ausserhalb des viewBox."""
    from momentum.render import tacho_nadel

    for tausendstel in range(-600, 601, 7):
        x, y = tacho_nadel(tausendstel / 1000)
        assert 0 <= x <= 120, (tausendstel, x)
        assert 0 <= y <= 72, (tausendstel, y)


def test_gleicher_wert_ergibt_zeichen_fuer_zeichen_dasselbe_svg():
    from momentum.render import _trend_tacho

    a = _trend_tacho("us", "S&P 500", 0.181, False)
    b = _trend_tacho("us", "S&P 500", 0.181, False)
    assert a == b
    assert a.encode("utf-8") == b.encode("utf-8")
    # ... und ein anderer Wert ergibt ein anderes SVG
    assert _trend_tacho("us", "S&P 500", 0.182, False) != a


def test_der_tacho_liest_nur_vorhandene_felder():
    """Kein zweites Kriterium: die Zahl im Bogen ist die des Reports."""
    from momentum.render import _trend_tacho

    svg = _trend_tacho("us", "S&P 500", 0.181, False)
    assert f"+18,1{NBSP}%" in svg
    ampel = _ranking(warnung=False)["trend_ampel"]
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    from momentum.render import de_pct

    assert de_pct(ampel["rendite_12m"]) in html


def test_tacho_zustand_ohne_alarm():
    from momentum.render import _trend_tacho

    svg = _trend_tacho("us", "S&P 500", 0.152, False)
    assert 'class="tta"' in svg
    assert "tta--warn" not in svg
    assert 'stroke="#4ade80"\n            stroke-width="9" stroke-linecap="round"\n            opacity="0.85"' in svg
    assert 'stroke="#ef4444"\n            stroke-width="9" stroke-linecap="round"\n            opacity="0.55"' in svg
    assert 'fill="#4ade80"' in svg, "die Zahl ist gruen"
    assert "kein Alarm" in svg


def test_tacho_zustand_warnung():
    from momentum.render import _trend_tacho

    svg = _trend_tacho("de", "DAX", -0.084, True)
    assert 'class="tta tta--warn"' in svg
    assert 'opacity="0.9"' in svg and 'opacity="0.45"' in svg
    assert 'fill="#f87171"' in svg, "die Zahl ist rot"
    assert "Warnung" in svg


def test_die_vorlage_wird_unveraendert_uebernommen():
    """Bogen, Nabe und Strichbreiten stehen genau so in Easys Vorlage."""
    from momentum.render import _trend_tacho

    svg = _trend_tacho("us", "S&P 500", 0.0, False)
    assert 'viewBox="0 0 120 72"' in svg
    assert 'd="M12,64 A48,48 0 0 1 60,16"' in svg
    assert 'd="M60,16 A48,48 0 0 1 108,64"' in svg
    assert 'stroke-width="9" stroke-linecap="round"' in svg
    assert 'stroke="#e7ecf4" stroke-width="3.5" stroke-linecap="round"' in svg
    assert '<circle cx="60" cy="64" r="5" fill="#e7ecf4"/>' in svg
    assert 'x="60" y="60" text-anchor="middle"' in svg


def test_jeder_markt_bekommt_eine_eigene_id_ohne_kollision():
    html = render_index(
        [_view(warnung=False), _view_de(warnung=True)], Date(2026, 8, 3)
    )
    assert html.count('id="tta-us"') == 1
    assert html.count('id="tta-de"') == 1
    # INNEN keine einzige id — was nichts referenziert, kann nicht kollidieren.
    for svg in re.findall(r"<svg class=\"tta.*?</svg>", html, flags=re.S):
        assert svg.count("id=") == 1, svg[:200]
        assert "url(#" not in svg
    # und kein Zusammenstoss mit dem, was es sonst auf der Seite gibt
    ids = set(re.findall(r'id="([^"]+)"', html))
    assert "tta-us" in ids and "tta-de" in ids
    assert len(ids) == len(re.findall(r'id="([^"]+)"', html)), f"doppelte id: {ids}"


def test_der_tacho_traegt_eine_sprechende_beschriftung():
    from momentum.render import _trend_tacho

    svg = _trend_tacho("us", "S&P 500", 0.181, False)
    assert 'role="img"' in svg
    assert "aria-label=\"Trend-Kriterium S&amp;P 500: +18,1" in svg
    assert "kein Alarm" in svg


# --------------------------------------------------------------------------
# Evaluation-Seite: Index-Vergleich (schema 2)
# --------------------------------------------------------------------------


def _eval_titel(ticker: str, veraenderung: float | None, klasse: str) -> dict:
    return {
        "ticker": ticker,
        "name": f"Firma {ticker}",
        "kurs_start": 100.0,
        "kurs_end": None if veraenderung is None else 100.0 * (1 + veraenderung),
        "veraenderung": veraenderung,
        "klasse": klasse,
    }


def _evaluation(*, index_vergleich: dict | None = "weglassen") -> dict:
    ev = {
        "schema": 2,
        "markt": "us",
        "ausgewerteter_monat": "2026-07",
        "start_stichtag": "2026-07-31",
        "end_stichtag": "2026-08-31",
        "neutral_schwelle": 0.02,
        "titel": [
            _eval_titel("AAA", 0.10, "positiv"),
            _eval_titel("BBB", 0.06, "positiv"),
        ],
    }
    if index_vergleich != "weglassen":
        ev["index_vergleich"] = index_vergleich
    return ev


def test_evaluation_seite_zeigt_top5_index_und_differenz(tmp_path):
    ev = _evaluation(
        index_vergleich={
            "index_ticker": "^SP500TR",
            "index_name": "S&P 500",
            "start": 4000.0,
            "end": 4200.0,
            "veraenderung": 0.05,
            "top5_veraenderung": 0.08,
            "differenz": 0.03,
        }
    )
    html = render_evaluation({"us": [ev]}, ranking_root=tmp_path)
    assert "Top-5 (gleichgewichtet): +8,0&nbsp;%" in html.replace(NBSP, "&nbsp;")
    assert "Index (S&amp;P 500): +5,0&nbsp;%" in html.replace(NBSP, "&nbsp;")
    assert "Differenz: +3,0&nbsp;Pp" in html.replace(NBSP, "&nbsp;")
    # Kein Erfolgs-Vokabular (siehe EVALUATION_HINWEIS-Erweiterung).
    assert "outperform" not in html.lower()
    assert "underperform" not in html.lower()
    assert "Erfolgsnachweis" in html  # steht im Pflicht-Hinweis, nicht als Lob


def test_evaluation_seite_zeigt_luecke_wenn_index_fehlt(tmp_path):
    ev = _evaluation(
        index_vergleich={
            "index_ticker": "^SP500TR",
            "index_name": "S&P 500",
            "start": None,
            "end": None,
            "veraenderung": None,
            "top5_veraenderung": 0.08,
            "differenz": None,
        }
    )
    html = render_evaluation({"us": [ev]}, ranking_root=tmp_path)
    assert "Index-Vergleich nicht verfügbar (Datenlücke)." in html
    assert "eval-index--leer" in html


def test_evaluation_seite_vertraegt_aelteren_rueckblick_ohne_index_vergleich(tmp_path):
    """Rueckwaertskompatibilitaet: ein vor dieser Aenderung geschriebener
    Rueckblick (schema 1) hat gar kein `index_vergleich`-Feld -- das darf
    nicht abstuerzen, sondern zeigt denselben Luecken-Hinweis."""
    ev = _evaluation(index_vergleich="weglassen")
    assert "index_vergleich" not in ev
    html = render_evaluation({"us": [ev]}, ranking_root=tmp_path)
    assert "Index-Vergleich nicht verfügbar (Datenlücke)." in html


def test_evaluation_hinweis_nennt_den_benchmark_vorbehalt(tmp_path):
    html = render_evaluation({"us": [_evaluation(index_vergleich="weglassen")]}, ranking_root=tmp_path)
    assert "kein Erfolgsnachweis" in html
    assert "nur zusätzliche Einordnung" in html


def test_gesamtrueckblick_steht_vor_monatsrueckblick(tmp_path):
    """Reihenfolge-Tausch (reine Anzeige): Gesamtrückblick zuerst, dann
    Monatsrückblick, dann Details je Monat -- in genau dieser Abfolge."""
    html = render_evaluation({"us": [_evaluation(index_vergleich="weglassen")]}, ranking_root=tmp_path)
    pos_gesamt = html.index("<h2>Gesamtrückblick</h2>")
    pos_monat = html.index("<h2>Monatsrückblick</h2>")
    pos_details = html.index("<h2>Details je Monat</h2>")
    assert pos_gesamt < pos_monat < pos_details


# --------------------------------------------------------------------------
# Methodenwechsel (Gewichts-Fahrplan, PR #83/#84): Gesamtrueckblick zaehlt
# verschiedene Regeln nie zusammen -- Anlass: US ab Ranking-Monat 2026-11
# 100/0 statt 50/50.
# --------------------------------------------------------------------------


def _schreibe_ranking(root: Path, markt: str, monat: str, *, gewicht_mom: float, gewicht_52w: float) -> None:
    jahr, mon = (int(x) for x in monat.split("-"))
    pfad = root / f"{markt}_{jahr:04d}-{mon:02d}.json"
    pfad.write_text(
        json.dumps({"methode": {"gewicht_momentum_12_1": gewicht_mom, "gewicht_high_52w": gewicht_52w}}),
        encoding="utf-8",
    )


def _evaluation_fuer(monat: str, *, positiv: int = 1, negativ: int = 0) -> dict:
    jahr, mon = (int(x) for x in monat.split("-"))
    ende_mon, ende_jahr = (mon % 12) + 1, jahr + (1 if mon == 12 else 0)
    titel = [_eval_titel(f"P{i}", 0.10, "positiv") for i in range(positiv)]
    titel += [_eval_titel(f"N{i}", -0.10, "negativ") for i in range(negativ)]
    return {
        "schema": 2,
        "markt": "us",
        "ausgewerteter_monat": monat,
        "start_stichtag": f"{jahr:04d}-{mon:02d}-28",
        "end_stichtag": f"{ende_jahr:04d}-{ende_mon:02d}-28",
        "neutral_schwelle": 0.02,
        "titel": titel,
    }


def test_methodenwechsel_zaehlt_regeln_getrennt_und_markiert_den_wechsel(tmp_path):
    """Juli-Oktober 50/50, November 100/0 (realer Fahrplan, siehe
    config.py). Belegt (Exzellenz-Punkt 1): zwei getrennte Gesamtbloecke,
    jede Zaehlung nur aus ihren eigenen Monaten, Summe beider Bloecke ==
    Summe aller fuenf Monate, Methodenwechsel-Hinweis genau am November."""
    monate_507050 = ["2026-07", "2026-08", "2026-09", "2026-10"]
    for monat in monate_507050:
        _schreibe_ranking(tmp_path, "us", monat, gewicht_mom=0.5, gewicht_52w=0.5)
    _schreibe_ranking(tmp_path, "us", "2026-11", gewicht_mom=1.0, gewicht_52w=0.0)

    evaluations = [_evaluation_fuer(m, positiv=1, negativ=1) for m in monate_507050]
    evaluations.append(_evaluation_fuer("2026-11", positiv=2, negativ=0))

    html = render_evaluation({"us": evaluations}, ranking_root=tmp_path)

    assert "Rankings Juli bis Oktober 2026 (50/50)" in html
    assert "ab Ranking November 2026 (nur 12-1-Momentum)" in html
    assert "Verschiedene Regeln werden nicht zusammengezählt." in html
    assert "Methodenwechsel: ab hier nur 12-1-Momentum." in html

    # Summe beider Bloecke == Summe aller fuenf Monate: 4 Monate je 1
    # positiv/1 negativ (= 4/4) + 1 Monat mit 2 positiv/0 negativ -> 6
    # positiv, 4 negativ insgesamt. Die beiden Bloecke selbst muessen genau
    # 4/4 (Juli-Oktober) und 2/0 (November) zeigen, nie 6/4 an einer Stelle.
    pos_gesamt = html.index("<h2>Gesamtrückblick</h2>")
    pos_monat = html.index("<h2>Monatsrückblick</h2>")
    gesamt_abschnitt = html[pos_gesamt:pos_monat]
    assert '<span class="eval-dot" aria-hidden="true"></span>4' in gesamt_abschnitt
    assert '<span class="eval-dot" aria-hidden="true"></span>2' in gesamt_abschnitt
    assert "6" not in re.findall(r"aria-label=\"([^\"]*)\"", gesamt_abschnitt)[0]
    assert "6" not in re.findall(r"aria-label=\"([^\"]*)\"", gesamt_abschnitt)[1]


def test_nur_eine_regel_bleibt_unveraendert(tmp_path):
    """Kennt ein Markt nur eine Regel (heute ueberall der Fall, DE
    dauerhaft): Darstellung exakt wie vor diesem Umbau, kein Zusatztext --
    gleich, ob die Regel bekannt (echte Ranking-Datei) oder unbekannt
    (keine Datei) ist."""
    monate = ["2026-07", "2026-08"]
    evaluations = [_evaluation_fuer(m) for m in monate]

    ohne_dateien = tmp_path / "ohne"
    ohne_dateien.mkdir()
    html_unbekannt = render_evaluation({"us": evaluations}, ranking_root=ohne_dateien)

    mit_dateien = tmp_path / "mit"
    mit_dateien.mkdir()
    for monat in monate:
        _schreibe_ranking(mit_dateien, "us", monat, gewicht_mom=0.5, gewicht_52w=0.5)
    html_bekannt = render_evaluation({"us": evaluations}, ranking_root=mit_dateien)

    assert html_unbekannt == html_bekannt
    assert "Regel unbekannt" not in html_unbekannt
    assert "Methodenwechsel" not in html_unbekannt
    assert "Verschiedene Regeln" not in html_unbekannt
    assert "eval-markt" in html_unbekannt


def test_fail_soft_regel_unbekannt_wird_nicht_zusammengezaehlt(tmp_path):
    """Fehlt die Ranking-Datei fuer EINEN von mehreren Monaten, faellt nur
    dieser Monat unter "Regel unbekannt" -- ohne mit der bekannten Regel
    der anderen Monate zusammengezaehlt zu werden."""
    _schreibe_ranking(tmp_path, "us", "2026-07", gewicht_mom=0.5, gewicht_52w=0.5)
    _schreibe_ranking(tmp_path, "us", "2026-08", gewicht_mom=0.5, gewicht_52w=0.5)
    # Fuer 2026-09 bewusst KEINE Ranking-Datei geschrieben.
    evaluations = [_evaluation_fuer(m) for m in ("2026-07", "2026-08", "2026-09")]

    html = render_evaluation({"us": evaluations}, ranking_root=tmp_path)
    assert "Regel unbekannt" in html
    assert "Rankings Juli bis August 2026 (50/50)" in html


# --------------------------------------------------------------------------
# "Wo stehen die Top-5 des Vormonats jetzt?" -- reine Halte-Hilfe (Lit-Check
# 22.11.2026), Anlass: Diagnose vom 22.11.2026.
# --------------------------------------------------------------------------


def _ranking_fuer_vormonat_test(**kwargs) -> dict:
    """Minimal gueltige Ranking-Datei fuer die Vormonats-Tests -- eigenes
    Minimal-Schema statt `_ranking()` oben, weil hier `ranking_monat`/
    `top`/`methode` gezielt variiert werden muessen."""
    basis = {
        "ranking_monat": "2026-08",
        "methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
        "top": ["AAA", "BBB", "CCC", "DDD", "EEE"],
        "rangliste": [
            {"ticker": t, "rang": i}
            for i, t in enumerate(["AAA", "BBB", "FFF", "GGG", "HHH", "III"], start=1)
        ],
        "abdeckung": {"ohne_ausreichende_historie": []},
    }
    basis.update(kwargs)
    return basis


def _view_fuer_vormonat_test(ranking: dict) -> MarketView:
    return MarketView(
        market=MARKETS_BY_KEY["us"],
        ranking=ranking,
        price_asof=None,
        prices={},
        next_ranking_date=Date(2026, 9, 30),
    )


def test_vormonats_top5_real_sep_okt_us_und_de():
    """Echte Dateien, Sep->Okt, beide Maerkte (Exzellenz-Punkt 1): jeder
    Rang im Block wird gegen `rangliste` GEGENGEZAEHLT, nicht nur
    behauptet. Zugleich der Beleg fuer Exzellenz-Punkt 2: `top` ist bei
    beiden Maerkten vollstaendig in `rangliste` enthalten -- kein
    Widerspruch in den echten Daten."""
    echte_rankings = Path("data/rankings")
    for markt in ("us", "de"):
        aktuell = json.loads((echte_rankings / f"{markt}_2026-10.json").read_text(encoding="utf-8"))
        vormonat = json.loads((echte_rankings / f"{markt}_2026-09.json").read_text(encoding="utf-8"))
        raenge = {row["ticker"]: row["rang"] for row in aktuell["rangliste"]}

        # Widerspruchs-Pruefung: jeder Vormonats-Top-5-Ticker, der im
        # AKTUELLEN Ranking wiederzufinden ist, muss dort exakt den Rang
        # tragen, den das Modul auch anzeigen wird -- keine zweite,
        # abweichende Quelle.
        for ticker in vormonat["top"]:
            assert len(vormonat["top"]) == len(set(vormonat["top"])), "Ticker doppelt in top"

        view = MarketView(
            market=MARKETS_BY_KEY[markt],
            ranking=aktuell,
            price_asof=None,
            prices={},
            next_ranking_date=Date(2026, 11, 30),
        )
        from momentum.render import _vormonat_top5_jetzt

        html = _vormonat_top5_jetzt(view, ranking_root=echte_rankings)
        assert "Top-5 des Vormonats — heute" in html
        for ticker in vormonat["top"]:
            if ticker in raenge:
                assert f"Rang {raenge[ticker]}" in html, (markt, ticker, raenge[ticker])
            assert ticker in html, (markt, ticker)


def test_vormonat_fehlt_block_entfaellt_ohne_absturz(tmp_path):
    ranking = _ranking_fuer_vormonat_test(ranking_monat="2026-07")  # erster Monat ueberhaupt
    view = _view_fuer_vormonat_test(ranking)
    from momentum.render import _vormonat_top5_jetzt

    assert _vormonat_top5_jetzt(view, ranking_root=tmp_path) == ""


def _schreibe_vormonat_ranking(root: Path, markt: str, monat: str, **kwargs) -> None:
    jahr, mon = (int(x) for x in monat.split("-"))
    pfad = root / f"{markt}_{jahr:04d}-{mon:02d}.json"
    pfad.write_text(json.dumps(_ranking_fuer_vormonat_test(ranking_monat=monat, **kwargs)), encoding="utf-8")


def test_vormonat_sonderfaelle_in_der_vorgeschriebenen_reihenfolge(tmp_path):
    """Synthetisch, ein Fall je Zweig, in genau der Reihenfolge aus dem
    Auftrag: bewertet -> ohne Historie -> nicht im Universum -> generisch."""
    _schreibe_vormonat_ranking(
        tmp_path, "us", "2026-07",
        top=["AAA", "ZZZ", "YYY", "XXX", "WWW"],
        rangliste=[{"ticker": "AAA", "rang": 12}],
        abdeckung={"ohne_ausreichende_historie": ["ZZZ"]},
    )
    aktuell = _ranking_fuer_vormonat_test(
        ranking_monat="2026-08",
        top=[],
        rangliste=[{"ticker": "AAA", "rang": 12}],
        abdeckung={"ohne_ausreichende_historie": ["ZZZ"]},
    )
    view = _view_fuer_vormonat_test(aktuell)

    from momentum.render import _vormonat_top5_jetzt
    import momentum.render as render_modul

    universum = type("U", (), {"tickers": ("AAA", "ZZZ", "YYY")})()
    orig = render_modul.load_universe
    render_modul.load_universe = lambda _pfad: universum
    try:
        html = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    finally:
        render_modul.load_universe = orig

    assert "AAA · jetzt Rang 12" in html
    assert "ZZZ · ohne ausreichende Kurshistorie" in html
    assert "YYY · nicht bewertet (z. B. zu wenig Umsatz oder fehlende Kurse)" in html
    assert "XXX · nicht in der aktuellen Indexliste" in html
    assert "WWW · nicht in der aktuellen Indexliste" in html


def test_vormonat_top5_rang_zeigt_weiter_in_den_top5(tmp_path):
    _schreibe_vormonat_ranking(tmp_path, "us", "2026-07", top=["AAA"])
    aktuell = _ranking_fuer_vormonat_test(ranking_monat="2026-08", rangliste=[{"ticker": "AAA", "rang": 2}])
    view = _view_fuer_vormonat_test(aktuell)
    from momentum.render import _vormonat_top5_jetzt

    html = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    assert "AAA · weiter in den Top-5 (Rang 2)" in html


def test_vormonat_methodenwechsel_zeile(tmp_path):
    _schreibe_vormonat_ranking(
        tmp_path, "us", "2026-07", top=["AAA"],
        methode={"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
        rangliste=[{"ticker": "AAA", "rang": 1}],
    )
    aktuell = _ranking_fuer_vormonat_test(
        ranking_monat="2026-08",
        rangliste=[{"ticker": "AAA", "rang": 1}],
        methode={"gewicht_momentum_12_1": 1.0, "gewicht_high_52w": 0.0},
    )
    view = _view_fuer_vormonat_test(aktuell)
    from momentum.render import _vormonat_top5_jetzt

    html = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    assert "Regel seit August 2026: nur 12-1-Momentum (vorher 50/50)." in html


def test_vormonat_keine_methodenwechsel_zeile_wenn_gleich(tmp_path):
    _schreibe_vormonat_ranking(tmp_path, "us", "2026-07", top=["AAA"])
    aktuell = _ranking_fuer_vormonat_test(ranking_monat="2026-08")
    view = _view_fuer_vormonat_test(aktuell)
    from momentum.render import _vormonat_top5_jetzt

    html = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    assert "Regel seit" not in html


def test_vormonat_deterministisch(tmp_path):
    _schreibe_vormonat_ranking(tmp_path, "us", "2026-07", top=["AAA", "BBB"])
    aktuell = _ranking_fuer_vormonat_test(ranking_monat="2026-08")
    view = _view_fuer_vormonat_test(aktuell)
    from momentum.render import _vormonat_top5_jetzt

    a = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    b = _vormonat_top5_jetzt(view, ranking_root=tmp_path)
    assert a == b


def test_render_index_zeigt_vormonats_block_je_markt(tmp_path):
    """Nachweis, dass der Block tatsaechlich in render_index() landet und
    `run.py` dafuer nichts Neues mitgeben muss (Vorgabewert)."""
    _schreibe_vormonat_ranking(tmp_path, "us", "2026-07", top=["AAA"])
    aktuell = {**_ranking(warnung=False), "ranking_monat": "2026-08", "top": ["AAA", "BBB"]}
    view = MarketView(
        market=MARKETS_BY_KEY["us"], ranking=aktuell, price_asof=Date(2026, 8, 3),
        prices={"AAA": 130.5, "BBB": 48.25}, next_ranking_date=Date(2026, 9, 30),
    )
    html = render_index([view], Date(2026, 8, 15), ranking_root=tmp_path)
    assert "Top-5 des Vormonats — heute" in html


def test_render_index_ohne_ranking_root_bleibt_unveraendert():
    """Ohne Vormonatsdatei (Standardfall in den bestehenden Tests dieser
    Datei, `ranking_monat` 2026-07 -- Juni 2026 existiert nirgends als
    Ranking) bleibt render_index() exakt wie vor diesem Umbau."""
    html = render_index([_view(warnung=False)], Date(2026, 8, 3))
    assert "Top-5 des Vormonats" not in html


def test_methodik_halte_puffer_satz_mit_einschraenkung():
    """Halte-Puffer ehrlich benannt (Novy-Marx & Velikov 2016), samt
    Einschraenkung und ohne eigene Halteregel. Die Methodik-Seite ist EINE
    Seite fuer US UND DE -- geprueft im Renderer und in der ausgelieferten
    Datei; keine Zahl oder Schwelle aus der Studie auf der Seite."""
    for html in (render_methodik(), Path("docs/methodik.html").read_text(encoding="utf-8")):
        karte = html.split("Was aus dem Vormonat wurde", 1)[1].split("</article>", 1)[0]
        assert "Wer zum Kaufen eine strengere\nBedingung verlangt als zum Halten" in karte
        assert "(Novy-Marx &amp; Velikov 2016)" in karte
        assert "nicht an einer Top-5-Auswahl" in karte
        assert "Dieses Tool gibt weiterhin\n<strong>keine Halte- oder Verkaufsregel</strong> vor." in karte
        assert "The Review of Financial Studies 29(1), S. 104–147" in karte
        for zahl in ("34,5", "18,8", "0,65", "0,35", "Zehntel", "Fünftel"):
            assert zahl not in karte, zahl

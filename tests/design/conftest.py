"""Gemeinsames Geruest der Browser-Tests: Browser, gerenderte Seite, Server.

Drei Testdateien teilen sich das:
  * test_layout_390.py    — Masse und Layout, geoeffnet ueber file://
  * test_lauf_steuerung.py — Bedienung (Neu laden, Lauf anstossen, Token).
    Die braucht einen echten HTTP-Ursprung: unter file:// sind fetch und
    IndexedDB in Chromium gesperrt, und genau die werden dort geprueft.
  * test_konfluenz.py     — der Abgleich zweier Werkzeuge. Braucht ebenfalls
    HTTP (die Seite laedt zwei JSON-Dateien) und den eingespielten
    Elliott-Bericht aus `ELLIOTT`.
"""

from __future__ import annotations

import datetime as _dt
import functools
import http.server
import json
import os
import shutil
import threading
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from momentum.config import MARKETS_BY_KEY
from momentum.data import Zahlentermin
from momentum.render import (
    MarketView,
    render_evaluation,
    render_index,
    render_konfluenz,
    render_methodik,
)

Date = _dt.date
BREITE = 390

# --------------------------------------------------------------------------
# DEFAULT-DENY fuer jeden Netzzugriff der Browser-Tests.
#
# Vorher wurden nur zwei BEKANNTE Hosts geblockt (Kurs-Worker, Elliott-
# Quelle) -- alles andere durfte durch. Eine neue externe Abhaengigkeit
# haette denselben blinden Fleck erzeugt wie bei #12: sie faellt nur auf,
# wenn jemand daran denkt, sie zu blocken. Jetzt gilt das Muster, das im
# Projekt schon zweimal getragen hat (Universums-Gatter, Status-/Datums-
# Gatter): eine kleine, begruendete ALLOWLIST, alles andere faellt durch.
#
# Erlaubt sind zwei Kategorien, keine dritte:
#   1. file:// -- die Seite und ihre eigenen Ressourcen unter
#      test_layout_390.py oeffnen so; das ist kein Netzzugriff.
#   2. 127.0.0.1 -- der lokale Test-Server aus der `server`-Fixture
#      (dynamischer Port, deshalb nur der Host geprueft, nicht der Port).
# Kurs-Worker und Elliott-Quelle stehen NICHT auf der Allowlist: sie
# werden von den beiden spezifischen Routen weiter unten abgefangen
# (Abbruch bzw. eingespielte Antwort). Das Default-Deny erkennt sie nur
# als "hier bereits behandelt" und reicht sie per `route.fallback()`
# weiter -- verhielten sie sich dort nicht mehr wie erwartet, faellt das
# genauso auf wie jeder andere unerwartete Host.
#
# Absichtlich URL-PRAEFIXE und nicht nur Hostnamen: sonst waere jeder
# beliebige Pfad unter easywebb911.github.io "erlaubt" (das Domain gehoert
# auch Easys anderen Projekten), obwohl nur GENAU der Elliott-Report-Pfad
# von der eigenen Route abgefangen wird -- alles andere unter demselben
# Host wuerde sonst durchrutschen, statt am Default-Deny zu scheitern.
ERLAUBTE_URL_PRAEFIXE = {
    "https://quote-proxy.easywebb.workers.dev/":
        "Kurs-Worker -- wird von einer eigenen Route abgefangen (Abbruch)",
    "https://easywebb911.github.io/Elliott-Report/":
        "Elliott-Quelle -- wird von einer eigenen Route abgefangen (Abbruch oder Einspielung)",
}


def pruefe_host(url: str) -> tuple[bool, str]:
    """(erlaubt?, Begruendung) fuer eine Request-URL. Reine Funktion, ohne
    Playwright -- deshalb schnell und deterministisch unit-testbar."""
    teile = urlsplit(url)
    if teile.scheme == "file":
        return True, "file:// -- kein Netzzugriff"
    for praefix, grund in ERLAUBTE_URL_PRAEFIXE.items():
        if url.startswith(praefix):
            return True, grund
    if teile.hostname == "127.0.0.1":
        return True, "lokaler Test-Server (server-Fixture)"
    return False, f"{teile.hostname or url!r} steht auf keiner Allowlist"
HOEHE = 844  # iPhone-Format

LANGER_NAME = (
    "Verwaltungs- und Beteiligungsgesellschaft für internationale "
    "Halbleitertechnologie & Anlagenbau SE & Co. KGaA"
)


def ranking(name: str, warnung: bool, gewichte: tuple[float, float] = (0.5, 0.5)) -> dict:
    return {
        "markt": "us",
        "markt_name": "USA",
        "waehrung": "USD",
        "ranking_monat": "2026-07",
        "stichtag": "2026-07-31",
        "universum": {
            "bezeichnung": "S&P 500",
            "herkunft": "Test",
            "stand": "2026-07-31",
            "titel_gesamt": 500,
        },
        # Gewichte des Rankings (methode.gewicht_*): die US-Testseite traegt
        # 100/0 -- damit steht der Karten-Hinweis "nur Info, zaehlt nicht im
        # Score" auf jeder US-Karte und wird von ALLEN 390-px-Tests mit
        # gemessen; DE bleibt 50/50 (Karte ohne Hinweis).
        "methode": {
            "gewicht_momentum_12_1": gewichte[0],
            "gewicht_high_52w": gewichte[1],
        },
        # Beide Zustaende des Zins-Abzugs stehen auf der Testseite: der
        # Warnmarkt rechnet MIT Geldmarktsatz (laengster Satz), der ruhige
        # ohne -- dort muss der Ausfall-Hinweis sichtbar sein. So messen die
        # 390-px-Tests beide Textlaengen, ohne eine zweite Seite zu bauen.
        "trend_ampel": {
            "index_ticker": "^SP500TR",
            "index_name": "S&P 500",
            "rendite_12m": -0.084 if warnung else 0.152,
            "riskfree_12m": 0.037 if warnung else None,
            "riskfree_quelle": (
                "^IRX (13-Wochen-T-Bill), Tagesmittel über 12 Monate"
                if warnung
                else "nicht erreichbar"
            ),
            "ueberschuss_12m": -0.121 if warnung else 0.152,
            "warnung": warnung,
        },
        "abdeckung": {
            "universum": 500,
            "mit_kursen": 498,
            "nach_handelbarkeit": 470,
            "ohne_handelbarkeit": 28,
            # TICK6 steht nirgends im Ranking -- der Vormonats-Block (#86)
            # muss ihn ueber diese Liste als "ohne ausreichende
            # Kurshistorie" erkennen, nicht als generischen Rest.
            "ohne_ausreichende_historie": ["TICK6"],
            "bewertet": 470,
        },
        "rangliste": [
            {
                "ticker": "BRK-B" if i == 0 else f"TICK{i}",
                "name": name if i == 0 else f"Beispielgesellschaft {i} AG",
                "score": 100.0 - i * 3.7,
                "momentum_12_1": 1.2345 if i % 2 == 0 else -0.4321,
                "high_52w": 0.9876,
                "kurs_stichtag": 1234.56,
                "rank_12_1": i + 1,
                "rank_52w": 470 - i,
                "rang": i + 1,
            }
            # TICK5 (Rang 6) liegt bewusst AUSSERHALB der Top-5 (die bleibt
            # bei 5 Eintraegen, s. "top" unten) -- nur so kann der
            # Vormonats-Block (#86) einen "jetzt Rang 6"-Fall zeigen, der
            # nicht in "weiter in den Top-5" faellt.
            for i in range(6)
        ],
        "top": ["BRK-B", "TICK1", "TICK2", "TICK3", "TICK4"],
    }


# Beschreibende Angaben, wie sie der Bootstrap schreibt. TICK4 fehlt in der
# DE-Fassung mit Absicht — der Gedankenstrich-Fall gehoert auf die Testseite.
META = {
    # Der lange Name bleibt beim ersten Titel — der Ellipsis-Fall soll auf
    # der Testseite stehen bleiben, auch wenn der Name jetzt aus der
    # Meta-Datei kommt statt aus dem Ranking.
    "BRK-B": {"name": LANGER_NAME, "sektor": "Financials"},
    "TICK1": {"name": "Arthur J. Gallagher & Co.", "sektor": "Informationstechnologie"},
    "TICK2": {"name": "Beispielgesellschaft 2 AG", "sektor": "Health Care"},
    "TICK3": {"name": "Beispielgesellschaft 3 AG", "sektor": "Industrials"},
    "TICK4": {"name": "Beispielgesellschaft 4 AG", "sektor": "Consumer Staples"},
}


# Der additive Export, wie ihn der Lauf schreibt. Dieselben Ticker wie oben --
# so laesst sich der Abgleich gegen echte Kunstdaten pruefen.
TOP5 = {
    "schema": 1,
    "maerkte": {
        "us": {
            "name": "USA",
            "stichtag": "2026-07-31",
            "top5": [
                {"ticker": t, "rang": i + 1, "score": 100.0 - i * 3.7,
                 "stichtag": "2026-07-31"}
                for i, t in enumerate(["BRK-B", "TICK1", "TICK2", "TICK3", "TICK4"])
            ],
        },
        "de": {
            "name": "Deutschland",
            "stichtag": "2026-07-31",
            "top5": [
                {"ticker": t, "rang": i + 1, "score": 90.0 - i * 2.5,
                 "stichtag": "2026-07-31"}
                for i, t in enumerate(["SAP.DE", "SIE.DE", "ALV.DE", "BAS.DE", "BMW.DE"])
            ],
        },
    },
}

# Der fremde Bericht -- Schema wie extern geprueft, NICHT aus dem fremden Repo
# gelesen. US enthaelt einen Treffer (TICK1), einen Short auf einem Titel, der
# in den Top-5 steht (TICK2 -- zaehlt NICHT) und einen Long ausserhalb der
# Top-5. DE enthaelt nur Titel ausserhalb der Top-5: der leere Zustand, also
# der Regelfall, steht damit auf derselben Testseite wie der Treffer.
#
# Der Score heisst im echten Bericht `score_heuristic`. Genau so steht er
# hier. NVDA traegt bewusst das alte `score` (die Rueckfallebene), BAYN.DE
# traegt keins von beidem -- daraus muss ein Gedankenstrich werden.
ELLIOTT = {
    "generated_at": "2026-08-02T22:10:00Z",
    "markets": {
        "US": {
            "candidates": [
                {"ticker": "TICK1", "direction": "long", "company_name":
                 "Arthur J. Gallagher & Co.", "close": 12.5,
                 "score_heuristic": 76.4},
                {"ticker": "TICK2", "direction": "short", "company_name":
                 "Beispielgesellschaft 2 AG", "close": 1234.56,
                 "score_heuristic": 88.9},
                {"ticker": "NVDA", "direction": "long", "company_name":
                 "NVIDIA Corporation", "close": 180.0, "score": 61.2},
            ]
        },
        "DE": {
            "candidates": [
                {"ticker": "DTE.DE", "direction": "long", "company_name":
                 "Deutsche Telekom AG", "close": 30.1,
                 "score_heuristic": 76.95},
                {"ticker": "BAYN.DE", "direction": "long", "company_name":
                 "Bayer AG", "close": 24.0},
            ]
        },
    },
}


# Historie-Karten mit allen Kanten: ein langer Firmenname (muss frei
# umbrechen, siehe .konf-hist-karte in style.css), ein automatisch erfasster
# Eintrag ohne Elliott-Kurs (Fail-soft-Text statt erfundener Zahl) und ein
# manuell nachgetragener Eintrag (quelle == "manuell_rekonstruiert") -- muss
# sich am Rahmen UND am Badge sichtbar von den automatischen unterscheiden,
# nie stillschweigend vermischt werden (Easys Vorgabe).
KONFLUENZ_HISTORIE = [
    {
        "markt": "us", "markt_name": "USA", "ticker": "BRK-B",
        "name": LANGER_NAME, "momentum_rang": 1, "momentum_score": 96.8,
        "momentum_stichtag": "2026-06-30", "elliott_score": 82.1,
        "elliott_close": 987654.32, "quelle": "automatisch",
    },
    {
        "markt": "de", "markt_name": "Deutschland", "ticker": "SAP.DE",
        "name": "SAP SE", "momentum_rang": 3, "momentum_score": 88.4,
        "momentum_stichtag": "2026-08-31", "elliott_score": None,
        "elliott_close": None, "quelle": "automatisch",
    },
    {
        "markt": "de", "markt_name": "Deutschland", "ticker": "TKA.DE",
        "name": "THYSSENKRUPP AG", "momentum_rang": 4, "momentum_score": 82.738095,
        "momentum_stichtag": "2026-07-31", "elliott_score": None,
        "elliott_close": None, "quelle": "manuell_rekonstruiert",
        "sichtungsdaten": ["2026-08-17", "2026-08-24"],
    },
]


NAECHSTE_ZAHLEN = {
    "BRK-B": Zahlentermin(Date(2027, 2, 2), Date(2027, 2, 2)),
    "TICK1": Zahlentermin(Date(2026, 12, 28), Date(2027, 1, 5)),
}


@pytest.fixture(scope="session")
def seite(tmp_path_factory):
    """Vollstaendige Seite mit allen Kanten: langer Name, Warnlage, grosse Zahlen."""
    ziel = tmp_path_factory.mktemp("site")
    for datei in ("style.css", "app.js", "manifest.webmanifest", "icon.svg", "icon-maskable.svg"):
        shutil.copy(Path("docs") / datei, ziel / datei)
    views = [
        MarketView(
            MARKETS_BY_KEY["us"],
            ranking(LANGER_NAME, warnung=True, gewichte=(1.0, 0.0)),
            Date(2026, 8, 3),
            {"BRK-B": 987654.32, "TICK1": 12.5, "TICK2": 1234.56, "TICK3": 9.99, "TICK4": 100.0},
            Date(2026, 8, 31),
            META,
            # "Naechste Zahlen": alle drei Faelle auf EINER Seite --
            # Einzeldatum (BRK-B, Karte mit langem Namen), Spanne ueber den
            # Jahreswechsel (TICK1, laengster Text), kein Termin (Rest).
            NAECHSTE_ZAHLEN,
        ),
        MarketView(
            MARKETS_BY_KEY["de"],
            ranking("Kurz AG", warnung=False),
            Date(2026, 8, 3),
            {"BRK-B": 1.0, "TICK1": 2.0, "TICK2": 3.0, "TICK3": 4.0, "TICK4": 5.0},
            Date(2026, 8, 31),
            # TICK4 fehlt ABSICHTLICH: die Karte muss dann "—" zeigen.
            {t: e for t, e in META.items() if t != "TICK4"},
        ),
    ]
    # Vormonats-Ranking fuer den "Top-5 des Vormonats -- heute"-Block (#86):
    # beide Maerkte teilen sich dieselben vier Vormonats-Top-Ticker, damit
    # auf EINER Testseite alle vier Sonderfaelle in der vorgeschriebenen
    # Reihenfolge stehen -- Rang in den Top-5 (TICK1), Rang ausserhalb
    # (TICK5), fehlende Kurshistorie (TICK6) und ein Ticker, der in keiner
    # echten Indexliste steht (GONE1). US trug im Vormonat noch 50/50 --
    # zusammen mit der aktuellen US-Gewichtung 100/0 (s. oben) zeigt das
    # auch die Methodenwechsel-Zeile; DE bleibt bei 50/50 ohne Hinweis.
    index_ranking_root = ziel / "index-rankings"
    index_ranking_root.mkdir(exist_ok=True)
    _vormonat_top = ["TICK1", "TICK5", "TICK6", "GONE1"]
    (index_ranking_root / "us_2026-06.json").write_text(
        json.dumps({
            "methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
            "top": _vormonat_top,
        }),
        encoding="utf-8",
    )
    (index_ranking_root / "de_2026-06.json").write_text(
        json.dumps({
            "methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5},
            "top": _vormonat_top,
        }),
        encoding="utf-8",
    )
    (ziel / "index.html").write_text(
        render_index(views, Date(2026, 8, 3), ranking_root=index_ranking_root),
        encoding="utf-8",
    )
    (ziel / "methodik.html").write_text(render_methodik(), encoding="utf-8")
    (ziel / "konfluenz.html").write_text(
        render_konfluenz(KONFLUENZ_HISTORIE), encoding="utf-8"
    )
    # Synthetischer Rueckblick mit allen Kanten: langer Name, alle vier
    # Klassen (auch "unbekannt" -- Titel ohne Endkurs), zwei Monate fuer den
    # Gesamtrueckblick.
    _eval_titel = [
        {"ticker": "AAA", "name": LANGER_NAME, "kurs_start": 100.0, "kurs_end": 130.0,
         "veraenderung": 0.30, "klasse": "positiv"},
        {"ticker": "BBB", "name": "Firma BBB", "kurs_start": 50.0, "kurs_end": 50.5,
         "veraenderung": 0.01, "klasse": "neutral"},
        {"ticker": "CCC", "name": "Firma CCC", "kurs_start": 80.0, "kurs_end": 60.0,
         "veraenderung": -0.25, "klasse": "negativ"},
        {"ticker": "DDD", "name": "Firma DDD", "kurs_start": 20.0, "kurs_end": None,
         "veraenderung": None, "klasse": "unbekannt"},
        {"ticker": "EEE", "name": "Firma EEE", "kurs_start": 10.0, "kurs_end": 10.05,
         "veraenderung": 0.005, "klasse": "neutral"},
    ]
    evaluations = {
        "us": [
            {"schema": 1, "markt": "us", "ausgewerteter_monat": "2026-06",
             "start_stichtag": "2026-06-30", "end_stichtag": "2026-07-31",
             "neutral_schwelle": 0.02, "titel": _eval_titel},
            {"schema": 1, "markt": "us", "ausgewerteter_monat": "2026-07",
             "start_stichtag": "2026-07-31", "end_stichtag": "2026-08-31",
             "neutral_schwelle": 0.02, "titel": _eval_titel},
        ],
        "de": [],
    }
    # Methodenwechsel (Gewichts-Fahrplan, PR #83/#84/#85): die US-Testseite
    # traegt fuer 2026-06 noch 50/50, fuer 2026-07 bereits 100/0 -- damit
    # messen ALLE 390-px-Tests fuer evaluation.html automatisch auch den
    # zweiten Gesamtrueckblick-Block und den Methodenwechsel-Hinweis mit,
    # ohne eine zweite Seite zu bauen (dasselbe Prinzip wie oben bei der
    # US-Karte auf index.html).
    eval_ranking_root = ziel / "eval-rankings"
    eval_ranking_root.mkdir(exist_ok=True)
    (eval_ranking_root / "us_2026-06.json").write_text(
        json.dumps({"methode": {"gewicht_momentum_12_1": 0.5, "gewicht_high_52w": 0.5}}),
        encoding="utf-8",
    )
    (eval_ranking_root / "us_2026-07.json").write_text(
        json.dumps({"methode": {"gewicht_momentum_12_1": 1.0, "gewicht_high_52w": 0.0}}),
        encoding="utf-8",
    )
    (ziel / "evaluation.html").write_text(
        render_evaluation(evaluations, ranking_root=eval_ranking_root), encoding="utf-8"
    )
    (ziel / "data").mkdir(exist_ok=True)
    (ziel / "data" / "top5.json").write_text(
        json.dumps(TOP5, ensure_ascii=False), encoding="utf-8"
    )
    return ziel


def _chromium_pfad() -> str | None:
    """Vorinstalliertes Chromium finden, ohne etwas nachzuladen."""
    wurzel = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers"))
    for muster in ("chromium-*/chrome-linux/chrome", "chromium_headless_shell-*/chrome-linux/headless_shell"):
        treffer = sorted(wurzel.glob(muster))
        if treffer:
            return str(treffer[-1])
    return None


@pytest.fixture(scope="session")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        pfad = _chromium_pfad()
        try:
            b = pw.chromium.launch(executable_path=pfad) if pfad else pw.chromium.launch()
        except Exception as exc:  # pragma: no cover - kein Browser installiert
            pytest.skip(f"kein Chromium verfuegbar: {exc}")
        yield b
        b.close()


@pytest.fixture(scope="session")
def server(seite):
    """Die gerenderte Seite ueber HTTP anbieten.

    Ohne echten Ursprung kein fetch und kein IndexedDB — beides sperrt
    Chromium unter file:// ab. Port 0 laesst das Betriebssystem einen
    freien waehlen, damit parallele Laeufe sich nicht ins Gehege kommen.
    """
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(seite)
    )
    dienst = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    faden = threading.Thread(target=dienst.serve_forever, daemon=True)
    faden.start()
    try:
        yield f"http://127.0.0.1:{dienst.server_address[1]}"
    finally:
        dienst.shutdown()
        dienst.server_close()


@pytest.fixture
def oeffne(browser, seite):
    """Seite oeffnen und danach sicher wieder zumachen.

    `erwarte_blockiert` ist die Test-Naht fuer das Default-Deny selbst:
    eine Menge von Hostnamen, deren Blockierung EIN Test bewusst ausloest
    und nachweisen will (siehe test_default_deny.py). Jeder ANDERE
    blockierte Host laesst den Test beim Schliessen des Kontexts laut und
    mit Namen scheitern -- keine stille Verlangsamung, kein "irgendein
    Assert lief ins Leere". Und ein erwarteter Host, der NICHT blockiert
    wurde, scheitert ebenso: sonst koennte eine Erwartung im Code stehen,
    die nie wirklich geprueft wird.
    """
    offen = []

    def _oeffne(datei, schriftgroesse=None, basis=None, bewegung=None, elliott=None,
                erwarte_blockiert=()):
        # bewegung="reduce" schaltet prefers-reduced-motion ein -- so laesst
        # sich pruefen, dass die Seite das wirklich respektiert.
        kontext = browser.new_context(
            viewport={"width": BREITE, "height": HOEHE},
            device_scale_factor=3,
            reduced_motion=bewegung,
        )
        geblockt: list[str] = []
        offen.append((kontext, geblockt, set(erwarte_blockiert)))
        # KEIN Test geht nach draussen. Die Seite startet ihre Live-Abfrage
        # beim Aufbau von selbst -- ohne diese Sperre wuerde jeder
        # Browser-Test den echten Kurs-Dienst anrufen, und das Ergebnis
        # haenge davon ab, ob der Rechner gerade Netz hat. Genau daran ist
        # der erste CI-Lauf gescheitert.
        kontext.route("**/quote-proxy.easywebb.workers.dev/**", lambda route: route.abort())
        # Dasselbe fuer die Elliott-Quelle: die Konfluenz-Seite ruft sie beim
        # Aufbau von selbst. Ohne Einspielung wird abgebrochen -- das ist der
        # Fail-soft-Zustand und zugleich die Garantie, dass kein Test nach
        # draussen telefoniert. Mit elliott=<dict> antwortet die Sperre selbst.
        kontext.route(
            "**/easywebb911.github.io/Elliott-Report/**",
            (lambda route: route.abort())
            if elliott is None
            else (
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=elliott if isinstance(elliott, str)
                    else json.dumps(elliott, ensure_ascii=False),
                )
            ),
        )

        def default_deny(route):
            erlaubt, _grund = pruefe_host(route.request.url)
            if erlaubt:
                # Reicht weiter an die naechste (frueher registrierte)
                # passende Route -- fuer die beiden Hosts oben also an
                # deren eigene Abbruch-/Einspiel-Logik, fuer 127.0.0.1 und
                # file:// ans echte Netz bzw. Dateisystem.
                route.fallback()
                return
            geblockt.append(urlsplit(route.request.url).hostname or route.request.url)
            route.abort()

        # ZULETZT registriert: Playwright prueft Routen in umgekehrter
        # Registrierungsreihenfolge, das Default-Deny sieht also JEDE
        # Anfrage zuerst -- genau das macht es zum Default-Deny statt zu
        # einer dritten Ausnahme neben den beiden obigen.
        kontext.route("**/*", default_deny)

        page = kontext.new_page()
        page.goto(f"{basis}/{datei}" if basis else (seite / datei).as_uri())
        if schriftgroesse:
            page.evaluate(
                "px => document.documentElement.style.setProperty('--app-fs', px + 'px')",
                schriftgroesse,
            )
        return page

    yield _oeffne
    fehler = []
    for kontext, geblockt, erwartet in offen:
        kontext.close()
        unerwartet = sorted(set(geblockt) - erwartet)
        nicht_eingetreten = sorted(erwartet - set(geblockt))
        if unerwartet:
            fehler.append(
                f"Default-Deny hat unerwartet blockiert: {', '.join(unerwartet)} "
                f"-- entweder ist das ein echter blinder Fleck (Host gehoert auf "
                f"die Allowlist in ERLAUBTE_HOSTS mit Begruendung) oder eine "
                f"stillschweigende externe Abhaengigkeit dieses Tests."
            )
        if nicht_eingetreten:
            fehler.append(
                f"erwartete Blockierung ist NICHT eingetreten: {', '.join(nicht_eingetreten)} "
                f"-- die Erwartung im Test ist ungeprueft."
            )
    assert not fehler, "; ".join(fehler)

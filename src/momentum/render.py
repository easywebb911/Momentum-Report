"""HTML-Erzeugung fuer docs/ (GitHub Pages).

Die Methodik-Seite wird aus sources.SOURCES erzeugt -- damit KANN sie nicht
von den Belegen im Code abweichen; der 1:1-Abgleich ist strukturell und
wird zusaetzlich in tests/unit/test_sources.py festgehalten.
"""

from __future__ import annotations

import datetime as _dt
import html
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .config import (
    LIQUIDITY_MIN_MEDIAN_TURNOVER,
    LIQUIDITY_WINDOW_MONTHS,
    MARKETS,
    MARKETS_BY_KEY,
    REPO_SLUG,
    TOP_N,
    WORKFLOW_LAUF,
    Market,
)
from .data import Zahlentermin
from .konfluenz import ELLIOTT_SEITE
from .kursvergleich import MIN_VERGLEICHSQUOTE as KV_MIN_VERGLEICHSQUOTE
from .kursvergleich import TOLERANZ as KV_DE_TOLERANZ
from .kursvergleich import ZULASS_ABWEICHLER as KV_DE_ZULASS
from .kursvergleich_us import TOLERANZ as KV_US_TOLERANZ
from .kursvergleich_us import ZULASS_ABWEICHLER as KV_US_ZULASS
from .ranking import RANKING_DIR, ranking_path, read_ranking
from .scoring import shift_month
from .sources import SCORE_COMPONENT_SOURCES, SOURCES, WEIGHTING_SOURCES, source
from .universe import UniverseNotReady, load_universe

Date = _dt.date

# Die vier Ehrlichkeits-Anzeigen. Reihenfolge und Wortlaut sind Teil des
# Produkts, nicht Dekoration -- jede haengt an einem Beleg.
#
# Sie stehen seit dem 02.08.2026 auf der METHODIK-Seite, nicht mehr auf der
# Uebersicht (Produktentscheidung). Deshalb ist der Verweis auf die
# Trend-Ampel jetzt ein Sprung INNERHALB derselben Seite.
HONESTY = (
    (
        "portfolio_statistic",
        "Staerkstes Momentum nach belegter Methode",
        "Keine Einzelaktien-Prognose — die Evidenz ist Portfolio-Statistik.",
        None,
    ),
    (
        "momentum_crash",
        "Momentum kann abrupt einbrechen",
        "Die schweren Einbrueche trafen vor allem die schwaechsten Aktien, "
        "die sich nach fallenden Maerkten ploetzlich stark erholten -- fuer "
        "die Gewinner allein ist ein solcher Crash nicht belegt. Was die "
        "Trend-Ampel auf der Uebersicht je Markt zeigt:",
        "#trend-ampel",
    ),
    (
        "decay",
        "Der Effekt ist geschrumpft",
        "US-Effekt nach 2000 im Schnitt nur noch rund 0,3 % pro Monat.",
        None,
    ),
    (
        "long_only",
        "Hier fehlt die halbe Studie",
        "Die Studien messen Gewinner MINUS Verlierer; hier steht nur die "
        "Long-Seite — Studien-Renditen sind nicht uebertragbar.",
        None,
    ),
)

# Pflicht-Hinweis auf der Evaluations-Seite. Wortlaut ist Teil des Produkts
# (siehe HONESTY oben) -- bewusst NUR Zaehler und Kurse, kein Prozentwert,
# keine "Erfolgsrate", kein Track-Record-Vokabular. Bei 5 Werten je Markt
# und Monat ist jede einzelne Monats-Aufteilung statistisch reines
# Rauschen; das sagt dieser Satz, nicht mehr und nicht weniger.
#
# Um den Index-Vergleich erweitert (siehe evaluation.py, index_vergleich):
# derselbe Vorbehalt gilt fuer ihn genauso -- bei n=5 ist auch "besser/
# schlechter als der Index" statistisch nicht belastbar, nur eine weitere
# Zahl zur Einordnung. Bewusst KEIN "outperformed"/"underperformed" oder
# aehnliches Erfolgs-Vokabular; die Anzeige (siehe _eval_monat_liste) nennt
# nur die Differenz, wertet sie nicht.
EVALUATION_HINWEIS = (
    "Nur 5 Werte pro Markt und Monat — einzelne Monate sagen nichts über "
    "die Methode aus, dient nur der eigenen Nachvollziehbarkeit. Das gilt "
    "auch für den Index-Vergleich unten: kein Erfolgsnachweis, nur "
    "zusätzliche Einordnung."
)


@dataclass
class MarketView:
    market: Market
    ranking: dict
    price_asof: Date | None
    prices: dict[str, float]
    next_ranking_date: Date
    # Firmenname und Sektor je Ticker, rein beschreibend (siehe meta.py).
    # Mit Vorgabewert, damit jeder bestehende Aufruf unveraendert bleibt --
    # ohne die Datei sieht die Karte aus wie vorher.
    meta: dict[str, dict[str, str]] = field(default_factory=dict)
    # Naechste Quartalszahlen je Ticker laut Yahoo (siehe
    # data.lade_zahlentermine). Vorgabe leer = "kein Termin" -- jeder
    # bestehende Aufruf bleibt unveraendert, die Karte zeigt dann keine Zeile.
    naechste_zahlen: dict[str, Zahlentermin] = field(default_factory=dict)


def de_date(day: Date) -> str:
    return f"{day.day:02d}.{day.month:02d}.{day.year}"


def de_daymonth(day: Date) -> str:
    return f"{day.day:02d}.{day.month:02d}."


_WOCHENTAGE_KURZ = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def zahlentermin_text(termin: Zahlentermin) -> str:
    """Einzeldatum "Di 03.02.2027"; Spanne IMMER als Spanne
    ("ca. 28.01.–02.02.2027", ueber den Jahreswechsel mit beiden Jahren).
    """
    if not termin.ist_spanne:
        return f"{_WOCHENTAGE_KURZ[termin.von.weekday()]} {de_date(termin.von)}"
    anfang = de_daymonth(termin.von) if termin.von.year == termin.bis.year else de_date(termin.von)
    return f"ca. {anfang}–{de_date(termin.bis)}"


_MONATSNAMEN = (
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
)


def de_monat(jahr_monat: str) -> str:
    """"2026-07" -> "Juli 2026"."""
    year, month = (int(x) for x in jahr_monat.split("-"))
    return f"{_MONATSNAMEN[month - 1]} {year}"


# Deutsche Zahlentypografie, bewusst gesetzt (nicht zufaellig eingefangen):
# schmales Leerzeichen als Tausendertrennung, geschuetztes Leerzeichen vor
# Einheiten -- damit "12 345" und "42,1 %" nie ueber zwei Zeilen brechen.
THIN_SPACE = "\u2009"
NBSP = "\u00a0"


def de_num(value: float, digits: int = 2) -> str:
    text = f"{value:,.{digits}f}"
    return text.replace(",", THIN_SPACE).replace(".", ",")


def de_pct(value: float, digits: int = 1, signed: bool = True) -> str:
    sign = "+" if signed and value > 0 else ""
    return f"{sign}{de_num(value * 100, digits)}{NBSP}%"


def de_pp(value: float, digits: int = 1) -> str:
    """Differenz zweier Prozentwerte, als Prozent-PUNKTE -- bewusst NICHT
    "%" als Einheit (evaluation.index_vergleich["differenz"]): "%" waere
    hier mehrdeutig (Differenz von Prozentwerten ist selbst kein Prozentsatz
    einer Grundgesamtheit)."""
    sign = "+" if value > 0 else ""
    return f"{sign}{de_num(value * 100, digits)}{NBSP}Pp"


def e(text: object) -> str:
    return html.escape(str(text), quote=True)


def last_weekday_of_month(year: int, month: int) -> Date:
    if month == 12:
        first_next = Date(year + 1, 1, 1)
    else:
        first_next = Date(year, month + 1, 1)
    day = first_next - _dt.timedelta(days=1)
    while day.weekday() >= 5:
        day -= _dt.timedelta(days=1)
    return day


# --------------------------------------------------------------------------
# Bausteine
# --------------------------------------------------------------------------


# Textgroesse vor dem ersten Malen setzen, damit beim Laden nichts springt.
_FS_BOOTSTRAP = (
    'try{var f=localStorage.getItem("momentum-report:fs");'
    'if(f){document.documentElement.style.setProperty("--app-fs",f+"px");}}'
    "catch(e){}"
)


def _head(title: str, description: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0d1117">
<meta name="description" content="{e(description)}">
<title>{e(title)}</title>
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="icon.svg">
<link rel="stylesheet" href="style.css">
<script>{_FS_BOOTSTRAP}</script>
</head>
<body data-repo="{e(REPO_SLUG)}" data-workflow="{e(WORKFLOW_LAUF)}">"""


def _header(subline: str, *, zurueck: bool = False) -> str:
    """Seitenkopf. `zurueck` setzt den Rueckweg fuer Unterseiten.

    WARUM DER RUECKWEG SEIN MUSS: Als installierte PWA laeuft die Seite im
    Standalone-Modus — ohne Adresszeile und ohne Zurueck-Taste des Browsers.
    Eine Unterseite ohne sichtbaren Rueckweg ist dort eine Sackgasse: man
    kaeme nur ueber das Schliessen und Neustarten der App wieder heraus.
    Der Kopf ist ohnehin sticky, der Weg zurueck also immer in Reichweite.
    """
    zurueck_html = (
        """  <a class="back" href="./index.html">
    <span class="back-arrow" aria-hidden="true">←</span>Zurück zur Übersicht
  </a>
"""
        if zurueck
        else ""
    )
    return f"""<header class="hdr{" hdr--sub" if zurueck else ""}">
{zurueck_html}  <div class="hdr-row">
    <div class="hdr-main">
      <h1>Momentum-Report</h1>
      <p class="stand">{subline}</p>
    </div>
    <button class="menu-btn" id="menu-btn" aria-label="Menü öffnen" aria-expanded="false">☰</button>
  </div>
</header>
<div class="overlay" id="overlay" hidden>
  <div class="overlay-backdrop" data-close></div>
  <nav class="sheet" aria-label="Menü">
    <a class="sheet-item" href="methodik.html">
      <span class="sheet-icon" aria-hidden="true">▤</span>
      <span><span class="sheet-title">Methodik</span><span class="sheet-sub">Jede Zutat mit Quelle</span></span>
    </a>
    <a class="sheet-item" href="konfluenz.html">
      <span class="sheet-icon" aria-hidden="true">∩</span>
      <span><span class="sheet-title">Konfluenz</span><span class="sheet-sub">Wo Momentum und Elliott sich treffen</span></span>
    </a>
    <a class="sheet-item" href="evaluation.html">
      <span class="sheet-icon" aria-hidden="true">▭</span>
      <span><span class="sheet-title">Evaluation</span><span class="sheet-sub">Was aus den Top-5 tatsächlich wurde</span></span>
    </a>
    <button type="button" class="sheet-item sheet-item--btn" id="reload-btn">
      <span class="sheet-icon" aria-hidden="true">⟳</span>
      <span><span class="sheet-title">Neu laden</span><span class="sheet-sub">Daten frisch holen, ohne die Seite neu zu öffnen</span></span>
    </button>
    <button type="button" class="sheet-item sheet-item--btn" id="recalc-btn">
      <span class="sheet-icon" aria-hidden="true">Σ</span>
      <span><span class="sheet-title">Neu berechnen</span><span class="sheet-sub">Stößt den Momentum-Lauf bei GitHub an</span></span>
    </button>
    <button type="button" class="sheet-item sheet-item--btn" id="lock-btn" disabled>
      <span class="sheet-icon" aria-hidden="true">⌧</span>
      <span><span class="sheet-title">Sperren</span><span class="sheet-sub" id="lock-sub">Kein Token gespeichert</span></span>
    </button>
    <div class="sheet-item sheet-item--static">
      <span class="sheet-icon" aria-hidden="true">A</span>
      <span class="sheet-grow"><span class="sheet-title">Textgröße</span>
        <span class="fs-row" role="group" aria-label="Textgröße">
          <button type="button" class="fs-btn" data-fs="15">Klein</button>
          <button type="button" class="fs-btn" data-fs="16">Normal</button>
          <button type="button" class="fs-btn" data-fs="18">Groß</button>
          <button type="button" class="fs-btn" data-fs="20">Sehr groß</button>
        </span>
      </span>
    </div>
    <button type="button" class="sheet-close" data-close>Schließen</button>
  </nav>
</div>
{_TOKEN_DIALOG}
{_RUNBAR}"""


# --------------------------------------------------------------------------
# Fernsteuerung: Token-Dialog und Lauf-Banner
#
# Beide stehen auf JEDER Seite, weil das Menue auf jeder Seite steht. Ohne
# gespeicherten Token passiert nichts Stilles: der Knopf oeffnet diesen
# Dialog, mehr nicht.
# --------------------------------------------------------------------------

_TOKEN_DIALOG = """<div class="overlay" id="tok-overlay" hidden>
  <div class="overlay-backdrop" data-tok-close></div>
  <div class="sheet tok-dlg" role="dialog" aria-modal="true" aria-labelledby="tok-title">
    <h2 class="tok-title" id="tok-title">Zugriffs-Token nötig</h2>
    <p class="tok-text">Die Neuberechnung startet den Lauf bei GitHub. Dafür braucht
      diese Seite einen <strong>Fine-grained Personal Access Token</strong>, der nur
      für dieses eine Repository gilt.</p>
    <ol class="tok-steps">
      <li>Auf GitHub: <strong>Settings → Developer settings → Personal access tokens
        → Fine-grained tokens → Generate new token</strong>.
        <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer">Direkt dorthin →</a></li>
      <li><em>Repository access</em>: <strong>Only select repositories</strong> →
        <code>Momentum-Report</code>. Kein anderes.</li>
      <li><em>Repository permissions</em>: <strong>Actions</strong> auf
        <em>Read and write</em>, <strong>Contents</strong> auf <em>Read and write</em>.
        Alles andere auf <em>No access</em> lassen.</li>
      <li>Token erzeugen, kopieren, hier einsetzen.</li>
    </ol>
    <label class="tok-label" for="tok-input">Token</label>
    <input class="tok-input" id="tok-input" type="password" autocomplete="off"
           autocapitalize="off" spellcheck="false" placeholder="github_pat_…">
    <p class="tok-note">Der Token bleibt <strong>auf diesem Gerät</strong> (IndexedDB),
      28 Tage lang, danach wird erneut gefragt. Er geht ausschließlich an
      <code>api.github.com</code>, steht in keiner Adresszeile und in keinem
      Protokoll. Über <em>Sperren</em> im Menü ist er sofort wieder weg.</p>
    <p class="tok-error" id="tok-error" role="alert" hidden></p>
    <div class="tok-row">
      <button type="button" class="tok-btn tok-btn--main" id="tok-save">Speichern und starten</button>
      <button type="button" class="tok-btn" data-tok-close>Abbrechen</button>
    </div>
  </div>
</div>"""

_RUNBAR = """<div class="runbar" id="runbar" hidden role="status" aria-live="polite">
  <span class="runbar-dot" id="runbar-dot" aria-hidden="true"></span>
  <span class="runbar-text" id="runbar-text"></span>
  <a class="runbar-link" id="runbar-link" target="_blank" rel="noopener noreferrer" hidden>Protokoll →</a>
  <button type="button" class="runbar-close" id="runbar-close" aria-label="Meldung schließen">✕</button>
</div>"""


# --------------------------------------------------------------------------
# Kopf-Banner — REIN DEKORATIV.
#
# Von Easy freigegebenes SVG, unveraendert uebernommen (nur eingerueckt).
# Inline und ohne jeden Nachladevorgang: kein Bild, kein Fetch, keine
# Schriftdatei. aria-hidden, weil es nichts aussagt, was nicht daneben in
# Worten steht -- der Bildschirmleser ueberspringt es.
#
# Die ids tragen alle das Praefix "mmb-". Im ganzen Projekt gibt es sonst
# nur zwei SVG-defs, "bar" und "barm", und die stehen in eigenen Dateien
# (docs/icon.svg, docs/icon-maskable.svg), also ohnehin in einem anderen
# Dokument. Eine Kollision ist damit doppelt ausgeschlossen -- auch wenn
# spaeter Sparklines inline dazukommen, ist das Praefix frei.
#
# Breite/Hoehe stehen bewusst NICHT im SVG: die Skalierung macht das
# viewBox-Verhaeltnis zusammen mit `.banner > svg` in style.css.
_BANNER_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1170 190" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient id="mmb-bg" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#0d1524"/>
        <stop offset="1" stop-color="#0a0f1a"/>
      </linearGradient>
      <linearGradient id="mmb-curve" x1="0" y1="0" x2="1" y2="0">
        <stop offset="0" stop-color="#fb923c"/>
        <stop offset="0.5" stop-color="#38bdf8"/>
        <stop offset="1" stop-color="#4ade80"/>
      </linearGradient>
      <linearGradient id="mmb-fill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#22c55e" stop-opacity="0.26"/>
        <stop offset="1" stop-color="#22c55e" stop-opacity="0"/>
      </linearGradient>
      <filter id="mmb-glow" x="-20%" y="-60%" width="140%" height="220%">
        <feGaussianBlur stdDeviation="5" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
      <radialGradient id="mmb-burst" cx="0.5" cy="0.5" r="0.5">
        <stop offset="0" stop-color="#a7f3d0" stop-opacity="0.9"/>
        <stop offset="0.4" stop-color="#4ade80" stop-opacity="0.35"/>
        <stop offset="1" stop-color="#4ade80" stop-opacity="0"/>
      </radialGradient>
      <linearGradient id="mmb-fadeL" x1="0" y1="0" x2="1" y2="0">
        <stop offset="0" stop-color="#0a0f1a"/>
        <stop offset="1" stop-color="#0a0f1a" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="mmb-fadeR" x1="1" y1="0" x2="0" y2="0">
        <stop offset="0" stop-color="#0a0f1a"/>
        <stop offset="1" stop-color="#0a0f1a" stop-opacity="0"/>
      </linearGradient>
    </defs>
    <rect width="1170" height="190" rx="16" fill="url(#mmb-bg)"/>
    <g stroke="#1e2a3f" stroke-width="1" opacity="0.55">
      <line x1="0" y1="48" x2="1170" y2="48"/>
      <line x1="0" y1="95" x2="1170" y2="95"/>
      <line x1="0" y1="143" x2="1170" y2="143"/>
      <line x1="66" y1="0" x2="66" y2="190"/><line x1="153" y1="0" x2="153" y2="190"/>
      <line x1="240" y1="0" x2="240" y2="190"/><line x1="327" y1="0" x2="327" y2="190"/>
      <line x1="414" y1="0" x2="414" y2="190"/><line x1="501" y1="0" x2="501" y2="190"/>
      <line x1="588" y1="0" x2="588" y2="190"/><line x1="675" y1="0" x2="675" y2="190"/>
      <line x1="762" y1="0" x2="762" y2="190"/><line x1="849" y1="0" x2="849" y2="190"/>
      <line x1="936" y1="0" x2="936" y2="190"/><line x1="1023" y1="0" x2="1023" y2="190"/>
    </g>
    <g>
      <rect x="1023" y="0" width="87" height="190" fill="#38bdf8" opacity="0.05"/>
      <line x1="1023" y1="0" x2="1023" y2="190" stroke="#38bdf8" stroke-width="1.5" stroke-dasharray="4 5" opacity="0.5"/>
      <text x="1066" y="176" font-family="Helvetica, Arial, sans-serif" font-size="16" font-weight="700" fill="#7dd3fc" text-anchor="middle" opacity="0.9">Skip</text>
    </g>
    <line x1="0" y1="58" x2="1170" y2="58" stroke="#60a5fa" stroke-width="1.5" stroke-dasharray="8 7" opacity="0.55"/>
    <text x="74" y="50" font-family="Helvetica, Arial, sans-serif" font-size="15" font-weight="700" fill="#7dd3fc" opacity="0.85">52W-Hoch</text>
    <path d="M60,170 C320,162 620,140 830,96 C920,76 985,52 1030,32"
          fill="none" stroke="#fb923c" stroke-width="2.5" opacity="0.14"
          transform="translate(-26,14)" stroke-linecap="round"/>
    <path d="M60,170 C320,162 620,140 830,96 C920,76 985,52 1030,32"
          fill="none" stroke="#fb923c" stroke-width="2" opacity="0.07"
          transform="translate(-52,28)" stroke-linecap="round"/>
    <path d="M60,170 C320,162 620,140 830,96 C920,76 985,52 1030,32 L1030,190 L60,190 Z"
          fill="url(#mmb-fill)"/>
    <path d="M60,170 C320,162 620,140 830,96 C920,76 985,52 1030,32"
          fill="none" stroke="url(#mmb-curve)" stroke-width="4.5"
          stroke-linecap="round" filter="url(#mmb-glow)"/>
    <circle cx="967" cy="58" r="26" fill="url(#mmb-burst)"/>
    <circle cx="967" cy="58" r="6" fill="#0a0f1a" stroke="#4ade80" stroke-width="2.5"/>
    <path d="M1030,32 L1013,33 M1030,32 L1021,47" stroke="#4ade80" stroke-width="4.5"
          stroke-linecap="round" filter="url(#mmb-glow)"/>
    <path d="M1030,32 C1060,20 1090,14 1118,12" fill="none" stroke="#4ade80"
          stroke-width="3.5" stroke-dasharray="6 7" stroke-linecap="round" opacity="0.45"/>
    <text x="78" y="126" font-family="Helvetica, Arial, sans-serif" font-size="47"
          font-weight="800" font-style="italic" letter-spacing="1.5"
          fill="url(#mmb-curve)" filter="url(#mmb-glow)">Momentum</text>
    <rect x="0" y="0" width="46" height="190" fill="url(#mmb-fadeL)"/>
    <rect x="1124" y="0" width="46" height="190" fill="url(#mmb-fadeR)"/>
  </svg>"""


def _banner() -> str:
    """Das Banner in seinem Traeger.

    Der Traeger-<div> existiert, damit das SVG selbst unangetastet bleibt:
    die Layout-Regeln haengen an `.banner`, nicht am SVG-Element.
    """
    return f'<div class="banner">\n  {_BANNER_SVG}\n</div>'


def _honesty_block() -> str:
    items = []
    for key, title, text, link in HONESTY:
        src = source(key)
        link_html = (
            f' <a class="disc-link" href="{link}">Trend-Ampel erklärt →</a>'
            if link
            else ""
        )
        items.append(
            f"""    <li class="disc-item">
      <span class="disc-title">{e(title)}</span>
      <span class="disc-text">{e(text)}{link_html}</span>
      <span class="disc-src">{e(src.short)}</span>
    </li>"""
        )
    return (
        '<section class="disc-box" id="ehrlich-gesagt" '
        'aria-label="Was dieses Werkzeug nicht kann">\n'
        '  <ul class="disc-list">\n' + "\n".join(items) + "\n  </ul>\n</section>"
    )


# --------------------------------------------------------------------------
# TREND-TACHO — reine Anzeige der vorhandenen Felder.
#
# Gelesen werden ausschliesslich `rendite_12m` und `warnung` aus dem
# eingefrorenen Ranking. Hier wird NICHTS gerechnet, was nicht schon im
# Report steht -- der Tacho ist ein Bild derselben Zahl, die daneben in
# Worten steht, kein zweites Kriterium.
#
# Geometrie nach Easys Vorlage: viewBox 0 0 120 72, Halbbogen aus zwei
# Segmenten um den Drehpunkt (60, 64) mit Radius 48.
# --------------------------------------------------------------------------

TACHO_MITTE_X = 60.0
TACHO_MITTE_Y = 64.0
TACHO_NADEL_LAENGE = 46.0

# Skalenende: -25 % links, +25 % rechts. 0 % liegt exakt oben -- und damit
# genau auf dem Umschlagpunkt zwischen rotem und gruenem Segment. Das ist
# kein Zufall, sondern die Aussage: das Trendkriterium fragt nur, ob der
# Index ueber zwoelf Monate im Minus steht.
TACHO_SKALA = 0.25


def tacho_winkel(rendite: float) -> float:
    """Grad auf dem Halbbogen: 180 bei -25 %, 90 bei 0 %, 0 bei +25 %.

    Werte ausserhalb der Skala werden an die Enden GEKLEMMT -- die Nadel
    verlaesst den Bogen nie. Ein Anschlag ist ehrlicher als eine Nadel, die
    ins Nichts zeigt; die genaue Zahl steht ohnehin als Text daneben.
    """
    anteil = max(-1.0, min(1.0, rendite / TACHO_SKALA))
    return 90.0 - anteil * 90.0


def tacho_nadel(rendite: float, laenge: float = TACHO_NADEL_LAENGE) -> tuple[float, float]:
    """Endpunkt der Nadel im viewBox-Koordinatensystem.

    x = 60 + L·cos(θ), y = 64 − L·sin(θ) — y zeigt im SVG nach unten,
    deshalb das Minus. Auf zwei Nachkommastellen gerundet, damit bei
    gleicher Eingabe Zeichen fuer Zeichen dasselbe SVG entsteht.
    """
    bogen = math.radians(tacho_winkel(rendite))
    x = TACHO_MITTE_X + laenge * math.cos(bogen)
    y = TACHO_MITTE_Y - laenge * math.sin(bogen)
    return round(x, 2), round(y, 2)


def _trend_tacho(
    markt_key: str,
    index_name: str,
    rendite: float,
    warnung: bool,
    *,
    mit_zins: bool = False,
) -> str:
    """Der Tacho als eigenstaendiges SVG — inline, ohne Nachladen.

    Die id am Wurzelelement traegt den Markt (tta-us / tta-de). INNEN gibt
    es bewusst keine einzige id: was nichts referenziert, kann auch nicht
    kollidieren, wenn dieselbe Grafik zweimal auf der Seite steht.

    `mit_zins` steuert NUR den Vorlesetext. Er muss zur danebenstehenden
    Satz-Box passen: sagt die Box "ohne Zins-Abzug", darf die Grafik nicht
    "unter Geldmarkt" vorlesen -- sonst behaupten Bild und Text
    Verschiedenes.
    """
    nadel_x, nadel_y = tacho_nadel(rendite)
    zahl = de_pct(rendite)
    if warnung:
        lage = (
            "Warnung: Markt unter dem Geldmarkt"
            if mit_zins
            else "Warnung: Markt im 12-Monats-Minus"
        )
    else:
        lage = "kein Alarm"
    return f"""    <svg class="tta{" tta--warn" if warnung else ""}" id="tta-{e(markt_key)}"
         viewBox="0 0 120 72" role="img"
         aria-label="Trend-Kriterium {e(index_name)}: {zahl}, {lage}">
      <path d="M12,64 A48,48 0 0 1 60,16" fill="none" stroke="#ef4444"
            stroke-width="9" stroke-linecap="round"
            opacity="{"0.9" if warnung else "0.55"}"/>
      <path d="M60,16 A48,48 0 0 1 108,64" fill="none" stroke="#4ade80"
            stroke-width="9" stroke-linecap="round"
            opacity="{"0.45" if warnung else "0.85"}"/>
      <line class="tta-nadel" x1="60" y1="64" x2="{nadel_x}" y2="{nadel_y}"
            stroke="#e7ecf4" stroke-width="3.5" stroke-linecap="round"/>
      <circle cx="60" cy="64" r="5" fill="#e7ecf4"/>
      <text class="tta-zahl" x="60" y="60" text-anchor="middle"
            fill="{"#f87171" if warnung else "#4ade80"}">{zahl}</text>
    </svg>"""


# Zwei verschiedene Gruende, warum kein Zins abgezogen wurde -- und zwei
# verschiedene Saetze dafuer. Sie zusammenzuwerfen waere bequem und falsch:
# ein Ranking, das vor der Umstellung eingefroren wurde, hat KEINE
# unerreichbare Quelle gesehen; es hat nie eine gesucht. Beide Texte stehen
# je genau einmal hier.
ZINS_FEHLT_HINWEIS = "ohne Zins-Abzug — Zinsquelle nicht erreichbar"
ZINS_ALT_HINWEIS = "ohne Zins-Abzug — dieses Ranking entstand vor der Umstellung"


def zins_hinweis(ampel: dict) -> str | None:
    """Der passende Hinweis, oder None wenn der Abzug wirklich drinsteckt."""
    if ampel.get("riskfree_12m") is not None:
        return None
    return ZINS_FEHLT_HINWEIS if "riskfree_quelle" in ampel else ZINS_ALT_HINWEIS


def ampel_wert(ampel: dict) -> tuple[float, bool]:
    """Angezeigte Zahl und ob der Zins-Abzug wirklich drinsteckt.

    Aeltere, bereits eingefrorene Rankings kennen die neuen Felder nicht --
    sie tragen ausschliesslich die Preisrendite. Dann wird genau die
    gezeigt, samt sichtbarem Hinweis. Eine alte Zahl stillschweigend als
    Ueberschussrendite auszugeben, waere die Art Beschoenigung, die dieses
    Werkzeug nirgends duldet.
    """
    mit_zins = ampel.get("riskfree_12m") is not None
    wert = ampel["ueberschuss_12m"] if mit_zins else ampel["rendite_12m"]
    return float(wert), mit_zins


def _trend_banner(view: MarketView) -> str:
    ampel = view.ranking["trend_ampel"]
    wert, mit_zins = ampel_wert(ampel)
    # Hauptbeleg der Warnung ist der Gesamtmarkt-Trend (trend_filter,
    # Moskowitz/Ooi/Pedersen 2012). Daniel & Moskowitz (momentum_crash)
    # traegt KEINE Top-5-Aussage: die Crashes betrafen vor allem die
    # Verlierer (siehe Methodik-Karte "Die Trend-Ampel", PR #92).
    src = source("trend_filter")
    tacho = _trend_tacho(
        view.market.key, ampel["index_name"], wert, ampel["warnung"], mit_zins=mit_zins
    )
    ueber = " über Geldmarkt" if mit_zins else ""
    text = zins_hinweis(ampel)
    hinweis = "" if text is None else f'\n    <span class="ampel-hinweis">{e(text)}</span>'
    if ampel["warnung"]:
        lage = (
            "12 Monate unter Geldmarktzins" if mit_zins else "12 Monate im Minus"
        )
        return f"""  <div class="ampel ampel--warn" role="status">
{tacho}
    <span class="ampel-body"><strong>{e(ampel["index_name"])} im Abwärtstrend</strong>
    ({lage}: {de_pct(wert)}{ueber}). Auch die Top-5 können mit dem
    Gesamtmarkt fallen. Reine Anzeige. <a href="methodik.html#trend-ampel">Was das heißt →</a>
    <span class="ampel-src">{e(src.short)}</span>{hinweis}</span>
  </div>"""
    return f"""  <div class="ampel ampel--ok" role="status">
{tacho}
    <span class="ampel-body">{e(ampel["index_name"])} auf 12 Monate {de_pct(wert)}{ueber} — das
    Trendkriterium schlägt derzeit nicht an.
    <a href="methodik.html#trend-ampel">Erklärung →</a>{hinweis}</span>
  </div>"""


CHART_BASIS = "https://stockanalysis.com"


def chart_url(ticker: str) -> str:
    """Adresse der Chart-Seite bei stockanalysis.com.

    BEST-GUESS-MUSTER, ausdruecklich benannt: Es findet keine Pruefung
    statt, ob die Seite existiert. Trifft das Muster daneben, landet man
    dort auf einer Suchseite -- unschoen, aber harmlos. Eine Pruefung waere
    ein Netzabruf je Titel bei jedem Seitenaufbau, und das waere der
    schlechtere Handel.

    Deutsche Titel tragen bei uns das Yahoo-Suffix ".DE"; stockanalysis
    fuehrt sie unter der Xetra-Kennung ohne Suffix (etr/SAP). Genau diese
    Endung wird abgeschnitten -- weitere Boersen kommen hier nicht vor,
    weil das Universum nur Xetra-Titel enthaelt.
    """
    if ticker.endswith(".DE"):
        return f"{CHART_BASIS}/quote/etr/{ticker[:-3]}"
    return f"{CHART_BASIS}/stocks/{ticker}/"


def _card(row: dict, view: MarketView) -> str:
    market = view.market
    price = view.prices.get(row["ticker"])
    price_text = (
        f"{market.currency_symbol}{NBSP}{de_num(price, 2)}"
        if price is not None
        else "—"
    )
    mom = row["momentum_12_1"]
    mom_class = "pos" if mom > 0 else ("neg" if mom < 0 else "")
    # Die beiden Teil-Raenge. Sie stehen hier, damit die Mischung SICHTBAR
    # ist: bei einer Mischung (z. B. 50/50) kann ein Titel vorn liegen, weil
    # er in einer Zutat sehr stark und in der anderen nur mittelmaessig ist.
    # Das gehoert auf die Karte, nicht in eine Fussnote.
    bewertet = view.ranking["abdeckung"]["bewertet"]
    # Die Gewichte kommen aus der RANKING-DATEI (methode.gewicht_*), nie aus
    # config.py: die Karte zeigt so die Regel, mit der GENAU dieses Ranking
    # gerechnet wurde -- das Oktober-Ranking im November bleibt 50/50, auch
    # wenn der Fahrplan fuer November schon 100/0 sagt. Zaehlt die
    # 52W-Naehe nicht (Gewicht 0), bleiben Wert und Rang sichtbar, mit
    # Hinweis. Fehlt das Feld (aeltere oder Test-Datei), fail-soft: kein
    # Hinweis, Karte wie bisher.
    gewicht_52w = (view.ranking.get("methode") or {}).get("gewicht_high_52w")
    hinweis_52w = (
        '\n        <p class="card-ft card-ft--nur-info">52W-Hoch-Nähe: nur Info, '
        "zählt nicht im Score.</p>"
        if gewicht_52w == 0
        else ""
    )
    # Beschreibung aus der Meta-Datei. Fehlt sie oder der Eintrag, steht
    # ein Gedankenstrich -- der Lauf scheitert daran NIE (siehe meta.py).
    beschreibung = view.meta.get(row["ticker"], {})
    firma = beschreibung.get("name") or row["name"] or "—"
    sektor = beschreibung.get("sektor") or "—"
    # Der Stichtag-Kurs ist die Zahl, auf der Score und 52W-Naehe wirklich
    # beruhen -- eingefroren am Monats-Stichtag, unveraenderlich seit dem
    # Bau des Rankings. Er steht bereits in jeder Zeile (row["kurs_stichtag"],
    # siehe ranking.py); hier wird nichts Neues berechnet, nur zusaetzlich
    # gezeigt. Bewusst als eigener Ehrlichkeits-Satz (--disc, wie card-ft
    # oben) und NICHT im "Kurs (...)"-Kaestchen: der Live-Puls dort zeigt
    # den JETZIGEN Kurs, und beide in derselben Farbe/Zeile zu vermengen
    # wuerde genau die Verwechslung nahelegen, die dieser Zusatz vermeiden
    # soll.
    stichtag = Date.fromisoformat(view.ranking["stichtag"])
    stichtag_kurs_text = f"{market.currency_symbol}{NBSP}{de_num(row['kurs_stichtag'], 2)}"
    # Naechste Quartalszahlen laut Yahoo: reine Tatsache, keine Wertung,
    # kein Countdown, keine Farbe. Kein Termin -> die Zeile fehlt ganz.
    termin = view.naechste_zahlen.get(row["ticker"])
    zahlen_zeile = (
        '\n        <p class="card-ft card-ft--zahlen">Nächste Zahlen: '
        f"{e(zahlentermin_text(termin))} · laut Yahoo, ohne Gewähr</p>"
        if termin is not None
        else ""
    )
    return f"""      <article class="card card--{e(market.key)}">
        <div class="card-hd">
          <div class="card-id">
            <span class="rank">{row["rang"]}</span>
            <span class="id-text">
              <span class="ticker-zeile">
                <span class="ticker">{e(row["ticker"])}</span>
                <a class="chart-badge" href="{e(chart_url(row["ticker"]))}"
                   target="_blank" rel="noopener noreferrer"
                   aria-label="Chart für {e(row["ticker"])} bei stockanalysis.com (neuer Tab)"
                   >CHART<span class="chart-icon" aria-hidden="true">↗</span></a>
              </span>
              <span class="cname">{e(firma)}</span>
              <span class="csektor">{e(sektor)}</span>
            </span>
          </div>
          <div class="card-score">
            <span class="score-val">{de_num(row["score"], 1)}</span>
            <span class="score-lbl">Score</span>
          </div>
        </div>
        <div class="metrics">
          <div class="metric-box">
            <span class="m-val {mom_class}">{de_pct(mom)}</span>
            <span class="m-lbl">12-1-Momentum</span>
          </div>
          <div class="metric-box">
            <span class="m-val">{de_pct(row["high_52w"], 1, signed=False)}</span>
            <span class="m-lbl">52W-Hoch-Nähe</span>
          </div>
          <div class="metric-box">
            <span class="m-val" data-quote="{e(row["ticker"])}">{price_text}</span>
            <span class="m-chg" data-quote-change="{e(row["ticker"])}"></span>
            <span class="m-lbl">Kurs ({e(market.currency)})</span>
            <span class="live live--karte" data-live-markt="{e(market.key)}"
                  data-live-ticker="{e(row["ticker"])}"
               ><span class="live-dot" aria-hidden="true"></span
               ><span class="live-txt">Live · —</span></span>
          </div>
        </div>
        <div class="metrics metrics--rang">
          <div class="metric-box">
            <span class="m-val">{row["rank_12_1"]}.{NBSP}von{NBSP}{bewertet}</span>
            <span class="m-lbl">Rang 12-1-Momentum</span>
          </div>
          <div class="metric-box">
            <span class="m-val">{row["rank_52w"]}.{NBSP}von{NBSP}{bewertet}</span>
            <span class="m-lbl">Rang 52W-Hoch-Nähe</span>
          </div>
        </div>{hinweis_52w}
        <p class="card-ft card-ft--stichtag">Kurs vom {de_daymonth(stichtag)}, <strong>eingefroren</strong>
           — Basis für dieses Ranking: <strong>{stichtag_kurs_text}</strong>.</p>{zahlen_zeile}
      </article>"""


# Ab wie vielen der TOP_N Top-Werte im selben Sektor ein Hinweis erscheint.
# Hergeleitet aus einer Diagnose der bisherigen drei Stichtage (Juli bis
# September 2026): US lag bei 3/5 (Juli, Health Care), 3/5 (August,
# Energy) und 5/5 (September, Information Technology) -- bei 5 Titeln
# kann rechnerisch hoechstens EIN Sektor diese Schwelle erreichen
# (3 + 3 > 5). DE lag in keinem der drei Monate über 2/5. Je Markt
# GETRENNT geprueft (siehe SEKTOR_HINWEIS_TEXT) -- NIE über US und DE
# aggregiert: nicht belegt, dass Wikipedias GICS-Sektoren (US) und die
# iShares-eigene Sektor-Spalte (DE) dieselbe Taxonomie verwenden.
SEKTOR_KONZENTRATION_SCHWELLE = 3

# Der feste Satz (Easys Vorgabe, woertlich uebernommen) -- Pflicht-
# Ehrlichkeitssatz, wie KONFLUENZ_SATZ/EVALUATION_HINWEIS: eine Beobachtung
# über das Ranking, kein Risikomaß, keine Handlungsempfehlung.
SEKTOR_HINWEIS_VORLAGE = (
    "Sektor-Häufung: {anzahl} von {gesamt} Top-{gesamt}-Werten liegen im "
    "Sektor {sektor}. Titel im selben Sektor können sich ähnlich bewegen. "
    "Das ist eine Beobachtung über das Ranking, kein Risikomaß und keine "
    "Handlungsempfehlung."
)


def _sektor_konzentration(rows: list[dict], meta: dict) -> tuple[int, str] | None:
    """(Anzahl, Sektor) des haeufigsten Sektors unter den Top-Werten, oder
    None, wenn kein Hinweis angezeigt werden soll.

    Reine Render-Zeit-Berechnung aus bereits geladenen Daten -- kein neuer
    Abruf, kein neues Feld, keine Persistenz. Fail-soft wie meta.py selbst:
    fehlt der Sektor (oder der Meta-Eintrag ueberhaupt) fuer AUCH NUR EINEN
    der Top-Werte, gilt die Menge als nicht vollstaendig beurteilbar und es
    gibt KEINEN Hinweis -- lieber schweigen als eine Quote aus einer
    unvollstaendigen Teilmenge zu behaupten.
    """
    if len(rows) < TOP_N:
        return None
    sektoren: list[str] = []
    for row in rows:
        sektor = (meta.get(row["ticker"], {}) or {}).get("sektor") or ""
        if not sektor:
            return None
        sektoren.append(sektor)

    zaehlung: dict[str, int] = {}
    for s in sektoren:
        zaehlung[s] = zaehlung.get(s, 0) + 1
    # Deterministisch: hoechste Anzahl zuerst, bei Gleichstand alphabetisch
    # nach Sektorname -- bei TOP_N == 5 und Schwelle 3 kann das Gleichstand-
    # Kriterium die Schwelle selbst nie betreffen (siehe Modul-Kommentar
    # oben), haelt die Funktion aber auch bei einem kuenftig anderen TOP_N
    # korrekt.
    bester_sektor, beste_anzahl = min(zaehlung.items(), key=lambda kv: (-kv[1], kv[0]))
    if beste_anzahl < SEKTOR_KONZENTRATION_SCHWELLE:
        return None
    return beste_anzahl, bester_sektor


def _sektor_hinweis(view: MarketView) -> str:
    rows = view.ranking["rangliste"][:TOP_N]
    fund = _sektor_konzentration(rows, view.meta)
    if fund is None:
        return ""
    anzahl, sektor = fund
    text = SEKTOR_HINWEIS_VORLAGE.format(anzahl=anzahl, gesamt=TOP_N, sektor=e(sektor))
    return f'\n  <p class="sektor-hinweis">{text}</p>'


# --------------------------------------------------------------------------
# "Wo stehen die Top-5 des Vormonats jetzt?" -- reine Halte-Hilfe
# (Lit-Check 22.11.2026, Hintergrund Arnott/Li/Linnainmaa 2024: bei
# Momentum lohnt Halten bis zu deutlichem Abrutschen; die Schwelle dafuer
# setzt NICHT dieses Werkzeug -- siehe Methodik-Seite). KEINE neue Regel,
# KEIN Puffer, KEINE neue Kennzahl: nur der bereits vorhandene `rang` aus
# dem aktuellen Ranking, nachgeschlagen fuer die Titel, die letzten Monat
# in den Top-5 standen.
# --------------------------------------------------------------------------


def _vormonat_top5_zeile(ticker: str, ranking: dict, universum_tickers: set[str] | None) -> str:
    """Eine Zeile fuer EINEN Vormonats-Top-5-Titel -- Reihenfolge der
    Pruefungen wie im Auftrag festgelegt, nicht geraten:
    1. im aktuellen Ranking bewertet -> Rang zeigen.
    2. sonst: in `abdeckung.ohne_ausreichende_historie` -> Kurshistorie.
    3. sonst: nicht mehr in der AKTUELLEN Universums-Datei -> Indexliste.
    4. sonst (durch Ausschluss, nicht weiter unterscheidbar aus der
       Ranking-Datei allein -- siehe Diagnose vom 22.11.2026): generische,
       bewusst vage Meldung."""
    for row in ranking["rangliste"]:
        if row["ticker"] == ticker:
            rang = row["rang"]
            if rang <= TOP_N:
                return f"{e(ticker)} · weiter in den Top-5 (Rang {rang})"
            return f"{e(ticker)} · jetzt Rang {rang}"
    if ticker in ranking["abdeckung"]["ohne_ausreichende_historie"]:
        return f"{e(ticker)} · ohne ausreichende Kurshistorie"
    if universum_tickers is not None and ticker not in universum_tickers:
        return f"{e(ticker)} · nicht in der aktuellen Indexliste"
    return f"{e(ticker)} · nicht bewertet (z. B. zu wenig Umsatz oder fehlende Kurse)"


def _vormonat_top5_jetzt(view: MarketView, *, ranking_root: Path = RANKING_DIR) -> str:
    """HTML-Block oder "" (kein Vormonat -- normal beim ersten Monat
    ueberhaupt, oder die Vormonatsdatei ist aus irgendeinem Grund nicht
    lesbar: fail-soft, niemals ein Abbruch -- siehe Modul-Docstring oben
    und PR-Text, Mini-Stopp-Punkt).

    `ranking_root` ist injizierbar wie bei `render_evaluation` (PR #85) --
    ohne eigenen Wert liest diese Funktion aus dem echten `data/rankings/`.
    """
    ranking = view.ranking
    jahr, monat = (int(x) for x in ranking["ranking_monat"].split("-"))
    prev_jahr, prev_monat = shift_month(jahr, monat, -1)
    pfad = ranking_path(view.market.key, prev_jahr, prev_monat, ranking_root)
    if not pfad.exists():
        return ""
    try:
        prev = read_ranking(pfad)
    except (OSError, json.JSONDecodeError):
        return ""
    prev_top = prev.get("top")
    if not prev_top:
        return ""

    # Universums-Abgleich ist eine NAEHERUNG (Diagnose 22.11.2026): die
    # Universums-Datei ist ein aktueller Snapshot, kein historisch
    # eingefrorener Stand -- "nicht mehr im Index" heisst hier "aktuell
    # nicht mehr", nicht zwingend "schon am Stichtag nicht mehr". Fail-soft:
    # ist die Datei nicht lesbar, faellt dieser EINE Pruefschritt aus,
    # der Block selbst bleibt stehen (Sonderfaelle landen dann in der
    # letzten, generischen Kategorie statt in "nicht im Index").
    try:
        universum_tickers = set(load_universe(view.market.universe_file).tickers)
    except (UniverseNotReady, OSError):
        universum_tickers = None

    zeilen = "\n".join(
        f"    <p class=\"cov\">{_vormonat_top5_zeile(ticker, ranking, universum_tickers)}</p>"
        for ticker in prev_top
    )

    # Methodenwechsel zwischen Vormonat und aktuellem Ranking (Fahrplan,
    # PR #83/#84/#85): die Gewichte kommen aus BEIDEN Ranking-Dateien
    # selbst, nie aus config.py -- dieselbe Regel wie bei der Karte/dem
    # Gesamtrueckblick. Fehlt das Feld (aeltere Datei), fail-soft: keine
    # Zeile, kein Vergleich geraten.
    wechsel_zeile = ""
    alte_methode = prev.get("methode") or {}
    neue_methode = ranking.get("methode") or {}
    alt = (alte_methode.get("gewicht_momentum_12_1"), alte_methode.get("gewicht_high_52w"))
    neu = (neue_methode.get("gewicht_momentum_12_1"), neue_methode.get("gewicht_high_52w"))
    if None not in alt and None not in neu and alt != neu:
        monat_text = de_monat(ranking["ranking_monat"])
        wechsel_zeile = (
            f'\n    <p class="cov">Regel seit {e(monat_text)}: '
            f"{e(_eval_regel_text(neu))} (vorher {e(_eval_regel_text(alt))}).</p>"
        )

    return f"""
  <div>
    <p class="market-meta">Top-5 des Vormonats — heute</p>
{zeilen}{wechsel_zeile}
  </div>"""


def _market_section(view: MarketView, *, ranking_root: Path = RANKING_DIR) -> str:
    market = view.market
    ranking = view.ranking
    rows = ranking["rangliste"][:TOP_N]
    cov = ranking["abdeckung"]
    stichtag = Date.fromisoformat(ranking["stichtag"])
    price_line = (
        f"Kurse vom {de_date(view.price_asof)}"
        if view.price_asof
        else "Kurse: keine aktuelleren als zum Stichtag"
    )
    return f"""<section class="market">
  <h2><span class="flag" aria-hidden="true">{market.flag}</span>{e(market.name)}</h2>
  <p class="market-meta">Ranking vom {de_date(stichtag)} · {price_line} ·
     {cov["bewertet"]} von {cov["universum"]} Titeln bewertet</p>
{_trend_banner(view)}{_sektor_hinweis(view)}
  <div class="cards">
{chr(10).join(_card(row, view) for row in rows)}
  </div>{_vormonat_top5_jetzt(view, ranking_root=ranking_root)}
  <p class="cov">
    Handelbarkeits-Filter, kein Signal: {cov["ohne_handelbarkeit"]} Titel unter
    {de_num(LIQUIDITY_MIN_MEDIAN_TURNOVER / 1_000_000, 0)}{NBSP}Mio.{NBSP}{e(market.currency)}
    Median-Tagesumsatz ({LIQUIDITY_WINDOW_MONTHS} Monate) — aussortiert, bevor
    irgendetwas gerechnet wurde. {len(cov["ohne_ausreichende_historie"])} Titel ohne
    ausreichende Historie. Universum: {e(ranking["universum"]["bezeichnung"])},
    Stand {e(ranking["universum"]["stand"])}.
  </p>
</section>"""


def _foot(extra: str = "") -> str:
    return f"""{extra}
<footer class="foot">
  <p>Momentum-Report — Anwendungs-Werkzeug auf belegter Wissenschaft.
     Keine Anlageberatung, keine Kauf- oder Verkaufsempfehlung.</p>
  <p class="foot-dim">Kurse: Yahoo Finance, dividenden- und splitbereinigt.
     Ohne Gewähr auf Richtigkeit oder Vollständigkeit.</p>
</footer>
<script src="app.js"></script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# Seiten
# --------------------------------------------------------------------------


def render_index(
    views: list[MarketView], run_date: Date, *, ranking_root: Path = RANKING_DIR
) -> str:
    ranked = [v for v in views if v.ranking]
    if ranked:
        # Reihenfolge bewusst die von `ranked` (== MARKETS, siehe run.py) --
        # NIE nach Datum sortiert. Sonst haenge die Reihenfolge im Text vom
        # Zufall ab, welcher Markt gerade den spaeteren Stichtag hat
        # (Determinismus, siehe zu_frueh_fuer_stichtag-PR #53).
        stichtage = [(v.market.name, Date.fromisoformat(v.ranking["stichtag"])) for v in ranked]
        if len({tag for _, tag in stichtage}) == 1:
            ranking_teil = f"Ranking vom {de_daymonth(stichtage[0][1])}"
        else:
            # Die Maerkte haben in diesem Monat TATSAECHLICH verschiedene
            # Stichtage (realer Fall: US 28.08./DE 31.08.2026, siehe
            # SESSION_HANDOVER -- ein zu frueh ausgeloester Lauf fror den
            # DE-Kurs vor US-Marktschluss ein; PR #53 haertet dagegen, ein
            # bereits eingefrorener Monat bleibt aber so stehen). Ein
            # gemeinsames Datum (bisher `max()` beider Werte) waere hier
            # keine Vereinfachung, sondern eine falsche Behauptung -- es
            # gibt keinen gemeinsamen Stichtag. Die Markt-Sektionen zeigen
            # ihren jeweils eigenen Stichtag ohnehin schon korrekt (siehe
            # _market_section); der Kopf tut es hier ab jetzt auch.
            ranking_teil = "Ranking je Markt: " + " · ".join(
                f"{name} {de_daymonth(tag)}" for name, tag in stichtage
            )
        nxt = min(v.next_ranking_date for v in ranked)
        price_days = [v.price_asof for v in ranked if v.price_asof]
        price_txt = de_date(max(price_days)) if price_days else "—"
        subline = (
            f"{ranking_teil} · nächstes am "
            f"{de_daymonth(nxt)} · Kurse vom {price_txt}"
        )
    else:
        subline = f"Noch kein Ranking gebildet · Stand {de_date(run_date)}"

    body = [
        _head(
            "Momentum-Report",
            "Staerkstes Momentum in USA und Deutschland nach belegter Methode.",
        ),
        _header(subline),
        "<main>",
        # Das Banner steht als ERSTES im Inhalt, direkt unter der Ueberschrift
        # -- Easys ausdrueckliche Platzierung.
        #
        # Bewusst NICHT in den <header>: der ist sticky. Dort wuerde das Band
        # beim Scrollen kleben und dauerhaft Bildschirmplatz kosten. Als
        # erstes Element in <main> scrollt es weg wie jeder andere Inhalt und
        # nimmt zugleich Innenabstand und Maximalbreite des Inhalts mit.
        #
        # Die vier Ehrlichkeits-Anzeigen standen frueher hier. Sie stehen
        # jetzt auf der Methodik-Seite unter „Ehrlich gesagt" -- ebenfalls
        # Produktentscheidung. Der Haftungshinweis im Fuss bleibt, wo er ist.
        _banner(),
    ]
    for view in views:
        if view.ranking:
            body.append(_market_section(view, ranking_root=ranking_root))
        else:
            body.append(
                f'<section class="market"><h2><span class="flag" aria-hidden="true">'
                f"{view.market.flag}</span>{e(view.market.name)}</h2>"
                f'<div class="ampel ampel--warn"><span class="ampel-body">Kein Ranking '
                f"vorhanden. Es wird bewusst keines gezeigt, solange die Datengrundlage "
                f"nicht vollständig ist.</span></div></section>"
            )
    body.append("</main>")
    body.append(_foot())
    return "\n".join(body)


def _kv_zulass_text() -> str:
    """Zulass-Abweichler-Zahl fuer den Kursvergleich, DE und US.

    Beide stehen aktuell zufaellig auf demselben Wert -- dieser Text bleibt
    korrekt, sollten sie kuenftig auseinanderlaufen (siehe kursvergleich.py
    bzw. kursvergleich_us.py, ZULASS_ABWEICHLER).
    """
    if KV_DE_ZULASS == KV_US_ZULASS:
        return f"{KV_DE_ZULASS}"
    return f"{KV_DE_ZULASS} (Deutschland) bzw. {KV_US_ZULASS} (USA)"


def _method_card(title: str, keys: tuple[str, ...], body_html: str, anchor: str = "") -> str:
    footnotes = "".join(
        f'<li>{e(SOURCES[k].authors)} ({SOURCES[k].year}): '
        f"„{e(SOURCES[k].title)}“, <em>{e(SOURCES[k].journal)}</em>. "
        f"{e(SOURCES[k].claim)}</li>"
        for k in keys
    )
    anchor_attr = f' id="{anchor}"' if anchor else ""
    return f"""<article class="card mcard"{anchor_attr}>
  <h3>{e(title)}</h3>
  {body_html}
  <ul class="src-list">{footnotes}</ul>
</article>"""


# --------------------------------------------------------------------------
# KONFLUENZ-SEITE
#
# Zwei Werkzeuge, zwei Blickwinkel — mehr behauptet diese Seite nie. Es gibt
# hier KEINEN gemeinsamen Score, KEINE verrechnete Wahrscheinlichkeit und
# KEINE Rangfolge der Treffer. Ein Mischwert waere eine Zahl, die niemand
# belegt hat, und genau das duldet dieses Projekt nirgends.
#
# Die Seite ist ein leeres Geruest; gefuellt wird sie im Browser aus zwei
# JSON-Dateien (siehe app.js). So bleibt sie unabhaengig davon, wann das
# jeweils andere Werkzeug zuletzt gelaufen ist.
# --------------------------------------------------------------------------

# Der feste Satz. Er steht auf der Seite und in einem Test -- damit er nicht
# im Laufe der Zeit weichgespuelt wird.
KONFLUENZ_SATZ = (
    "Hier wird nichts verrechnet. Beide Werkzeuge messen Verschiedenes und "
    "stehen unabhängig nebeneinander: Momentum misst vergangene relative "
    "Stärke, Elliott beschreibt Kursmuster. Eine Überschneidung ist ein "
    "Zufall zweier Verfahren, kein doppelter Beleg und keine höhere "
    "Trefferwahrscheinlichkeit."
)

KONFLUENZ_LEER = (
    "Keine Überschneidung — das ist der Regelfall. Beide Werkzeuge messen "
    "Verschiedenes; ein gemeinsamer Treffer ist selten."
)

KONFLUENZ_HISTORIE_SATZ = (
    "Jede Zeile ist der erste Monat, in dem ein Titel gleichzeitig im "
    "Momentum-Top-5 und bei Elliott als Long-Kandidat stand — nicht "
    "verrechnet, nur festgehalten. Ein fortbestehender Treffer erscheint "
    "hier kein zweites Mal; taucht er nach einer Pause erneut auf, zählt "
    "das als neuer Eintrag."
)

KONFLUENZ_HISTORIE_LEER = (
    "Noch keine Historie — das ist der Regelfall zu Beginn. Sobald ein "
    "Titel je gleichzeitig in beiden Listen stand, bleibt er hier "
    "dauerhaft verzeichnet."
)

# Nur fuer Eintraege mit quelle == "manuell_rekonstruiert": Treffer, die vor
# der Einfuehrung dieses Moduls (05./06.09.2026) live auf der Seite gesehen,
# aber nie gespeichert wurden. Die Elliott-Seite (Score/Kurs) laesst sich fuer
# sie GRUNDSAETZLICH nicht mehr belegen -- nur die Momentum-Seite kommt aus
# Repo-Daten. Wortlaut mit Easy abgestimmt (siehe AskUserQuestion), niemals
# mit einem automatisch erfassten Treffer verwechselbar.
KONFLUENZ_HISTORIE_REKONSTRUIERT_LABEL = "Rekonstruiert"
KONFLUENZ_HISTORIE_REKONSTRUIERT_TEXT = (
    "Elliott-Werte nicht belegt — nur die Momentum-Seite stammt aus "
    "Repo-Daten."
)


def _konfluenz_historie_sichtungen(eintrag: dict) -> str:
    daten = eintrag.get("sichtungsdaten") or []
    if not daten:
        return ""
    de_daten = [de_date(_dt.date.fromisoformat(d)) for d in daten]
    return f"Live gesehen: {', '.join(de_daten)}"


def _konfluenz_historie_karte(eintrag: dict) -> str:
    """Eine Karte, kein <table> (siehe _eval_monat_liste oben — derselbe
    Grund: lange Firmennamen und grosse Schriftgroessen muessen umbrechen
    koennen, nicht seitwaerts scrollen)."""
    rekonstruiert = eintrag.get("quelle", "automatisch") == "manuell_rekonstruiert"
    markt = MARKETS_BY_KEY.get(eintrag.get("markt"))
    flag = markt.flag if markt else ""
    monat = eintrag.get("momentum_stichtag")
    monat_text = de_monat(monat[:7]) if monat else "Monat unbekannt"
    momentum_score = eintrag.get("momentum_score")
    momentum_zeile = f"Momentum Rang {eintrag.get('momentum_rang', '—')}" + (
        f" · Score {de_num(momentum_score, 1)}" if momentum_score is not None else ""
    )
    elliott_score = eintrag.get("elliott_score")
    elliott_close = eintrag.get("elliott_close")
    symbol = markt.currency_symbol if markt else ""
    kurs_text = (
        f"Kurs {symbol}{NBSP}{de_num(elliott_close, 2)}"
        if elliott_close is not None
        else "Kurs unbekannt"
    )
    elliott_zeile = (
        (f"Elliott-Score {de_num(elliott_score, 1)} · " if elliott_score is not None else "")
        + kurs_text
    )
    css_klasse = "konf-hist-karte" + (
        " konf-hist-karte--rekonstruiert" if rekonstruiert else ""
    )
    # Das Label steht ZUERST, noch vor Ticker/Monat -- wer nur die Kopfzeile
    # liest, darf eine rekonstruierte Karte nie mit einem automatisch
    # erfassten Treffer verwechseln (Easys Vorgabe: keine stillschweigende
    # Vermischung).
    badge = (
        f"""<div class="konf-hist-badge">{e(KONFLUENZ_HISTORIE_REKONSTRUIERT_LABEL)}</div>
      <p class="konf-hist-badge-text">{e(KONFLUENZ_HISTORIE_REKONSTRUIERT_TEXT)}</p>"""
        if rekonstruiert
        else ""
    )
    sichtung = _konfluenz_historie_sichtungen(eintrag)
    sichtung_zeile = (
        f'\n      <span class="konf-hist-werte">{e(sichtung)}</span>' if sichtung else ""
    )
    return f"""    <li class="{css_klasse}">
      {badge}<div class="konf-hist-kopf">
        <span class="flag" aria-hidden="true">{e(flag)}</span>
        <span class="konf-hist-ticker">{e(eintrag["ticker"])}</span>
        <span class="konf-hist-monat">{e(monat_text)}</span>
      </div>
      <span class="konf-hist-name">{e(eintrag.get("name", ""))}</span>
      <span class="konf-hist-werte">{e(momentum_zeile)}</span>
      <span class="konf-hist-werte">{e(elliott_zeile)}</span>{sichtung_zeile}
      <a class="konf-hist-link" href="{e(ELLIOTT_SEITE)}" target="_blank"
        rel="noopener">Elliott-Report ansehen ↗</a>
    </li>"""


def _konfluenz_historie_sektion(historie: list[dict] | None) -> str:
    if not historie:
        return f"""<h2>Historie</h2>
<p class="lead">{e(KONFLUENZ_HISTORIE_SATZ)}</p>
<p class="konf-hist-leer">{e(KONFLUENZ_HISTORIE_LEER)}</p>"""
    # Neuester Eintrag zuerst; geschrieben wird aufsteigend sortiert (siehe
    # konfluenz.historie_anhaengen), hier nur fuer die Anzeige umgedreht --
    # dieselbe Reihenfolge bei gleichem Datenstand, jedes Mal.
    zeilen = [_konfluenz_historie_karte(t) for t in reversed(historie)]
    return f"""<h2>Historie</h2>
<p class="lead">{e(KONFLUENZ_HISTORIE_SATZ)}</p>
<ul class="konf-hist-liste">
{chr(10).join(zeilen)}
</ul>"""


def render_konfluenz(historie: list[dict] | None = None) -> str:
    body = [
        _head(
            "Konfluenz — Momentum-Report",
            "Wo Momentum-Top-5 und Elliott-Long-Kandidaten sich treffen.",
        ),
        _header("Zwei Blickwinkel nebeneinander", zurueck=True),
        "<main>",
        f"""<p class="lead">Diese Seite stellt zwei getrennte Werkzeuge
nebeneinander: die eingefrorenen <strong>Top-5 dieses Momentum-Reports</strong>
und die <strong>Long-Kandidaten des Elliott-Reports</strong>. Steht ein Titel
in beiden, wird er hervorgehoben.</p>
<p class="konf-regel">{e(KONFLUENZ_SATZ)}</p>""",
        # Der Stand BEIDER Quellen. Die Werkzeuge laufen zu verschiedenen
        # Zeiten -- wer das nicht sieht, vergleicht womoeglich Aepfel mit
        # Birnen von gestern.
        """<div class="konf-stand" id="konf-stand">
  <span class="konf-quelle"><span class="konf-quelle-name">Momentum</span>
    <span class="konf-quelle-stand" id="stand-momentum">wird geladen …</span></span>
  <span class="konf-quelle"><span class="konf-quelle-name">Elliott</span>
    <span class="konf-quelle-stand" id="stand-elliott">wird geladen …</span></span>
</div>""",
        '<div class="konf-hinweis" id="konf-hinweis" role="status" hidden></div>',
        '<div id="konf-inhalt"></div>',
        _konfluenz_historie_sektion(historie),
        "</main>",
    ]
    return "\n".join(body) + _foot()


# --------------------------------------------------------------------------
# Evaluation — reiner Rueckblick, kein Wirksamkeitsnachweis
#
# Alle Zahlen kommen fertig klassifiziert aus data/evaluation/*.json
# (siehe evaluation.py); hier wird nur noch gezaehlt und dargestellt, NICHT
# neu bewertet. Absichtlich: keine Prozent-Trefferquote, kein Wort wie
# "Erfolgsrate" oder "Trefferquote" -- nur Zaehler (Anzahl je Klasse) und
# Kurse, wie ein Kontoauszug (siehe EVALUATION_HINWEIS oben).
# --------------------------------------------------------------------------

_EVAL_KLASSEN = ("positiv", "neutral", "negativ", "unbekannt")


def _eval_counts(titel_liste: list[dict]) -> dict[str, int]:
    counts = {k: 0 for k in _EVAL_KLASSEN}
    for t in titel_liste:
        counts[t["klasse"]] = counts.get(t["klasse"], 0) + 1
    return counts


def _eval_bar(counts: dict[str, int]) -> str:
    """Farbbalken + Zahlen-Legende. Leere Klassen bleiben schlicht weg --
    weder Balken-Segment noch Legenden-Zeile fuer eine Klasse mit 0."""
    vorhanden = [(k, n) for k in _EVAL_KLASSEN if (n := counts.get(k, 0)) > 0]
    if not vorhanden:
        return '<p class="eval-none">Keine Titel auswertbar.</p>'
    segs = "".join(
        f'<span class="eval-seg eval-seg--{k}" style="flex-grow:{n}"></span>'
        for k, n in vorhanden
    )
    aria = ", ".join(f"{n} {k}" for k, n in vorhanden)
    legend = "".join(
        f'<li class="eval-legend-item eval-legend-item--{k}">'
        f'<span class="eval-dot" aria-hidden="true"></span>{n}{NBSP}{k}</li>'
        for k, n in vorhanden
    )
    return (
        f'<div class="eval-bar" role="img" aria-label="{e(aria)}">{segs}</div>\n'
        f'<ul class="eval-legend">{legend}</ul>'
    )


def _eval_index_vergleich(evaluation: dict) -> str:
    """Zusatz-Zeile: Top-5 (gleichgewichtet) vs. Marktindex im selben
    Fenster (siehe evaluation.py, index_vergleich). Fail-soft sichtbar wie
    beim Trend-Kriterium: fehlt der Index-Endwert -- oder handelt es sich
    um einen aelteren Rueckblick ohne dieses Feld (schema 1, vor dieser
    Aenderung) -- steht das ausdruecklich da, statt zu raten oder still
    wegzulassen. Bewusst kein "outperformed"/"underperformed"-Vokabular
    (siehe EVALUATION_HINWEIS): nur die drei Zahlen, keine Bewertung."""
    iv = evaluation.get("index_vergleich") or {}
    if iv.get("veraenderung") is None:
        return (
            '<p class="eval-index eval-index--leer">Index-Vergleich nicht '
            "verfügbar (Datenlücke).</p>"
        )
    top5 = (
        de_pct(iv["top5_veraenderung"], 1)
        if iv.get("top5_veraenderung") is not None
        else "—"
    )
    differenz = de_pp(iv["differenz"]) if iv.get("differenz") is not None else "—"
    return (
        f'<p class="eval-index">Top-5 (gleichgewichtet): {top5} · '
        f'Index ({e(iv["index_name"])}): {de_pct(iv["veraenderung"], 1)} · '
        f"Differenz: {differenz}</p>"
    )


# --------------------------------------------------------------------------
# Methodenwechsel (Gewichts-Fahrplan, PR #83/#84): verschiedene Regeln
# werden im Gesamtrueckblick NIE zusammengezaehlt -- siehe render_evaluation.
# --------------------------------------------------------------------------


def _eval_regel(
    market_key: str, ausgewerteter_monat: str, *, ranking_root: Path = RANKING_DIR
) -> tuple[float, float] | None:
    """Die tatsaechlich verwendeten Gewichte des Rankings, dessen Top-5
    hier ausgewertet werden -- NICHT aus config.py (dasselbe Prinzip wie
    die Karte, siehe _card in PR #84). `ausgewerteter_monat` ist wortgleich
    der Ranking-Monat: evaluation.build_evaluation() setzt es direkt aus
    `prev_ranking["ranking_monat"]`, und ranking_path()/evaluation_path()
    teilen denselben Dateinamen (`{markt}_{jahr}-{monat}.json`) -- die
    Zuordnung Evaluation -> Ranking ist damit code-belegt, nicht geraten.

    Fail-soft (Bau-Punkt 1 des Auftrags): fehlt die Datei, das Feld, oder
    ist die Datei nicht lesbar, liefert diese Funktion None. Der Aufrufer
    behandelt das als eigene, mit keiner anderen Gruppe zusammengezaehlte
    Gruppe ("Regel unbekannt") -- nie als Abbruch, nie als 50/50 geraten.
    """
    jahr, monat = (int(x) for x in ausgewerteter_monat.split("-"))
    pfad = ranking_path(market_key, jahr, monat, ranking_root)
    if not pfad.exists():
        return None
    try:
        ranking = read_ranking(pfad)
    except (OSError, json.JSONDecodeError):
        return None
    methode = ranking.get("methode") or {}
    gewicht_mom = methode.get("gewicht_momentum_12_1")
    gewicht_52w = methode.get("gewicht_high_52w")
    if gewicht_mom is None or gewicht_52w is None:
        return None
    return (float(gewicht_mom), float(gewicht_52w))


def _eval_regel_text(regel: tuple[float, float] | None) -> str:
    if regel is None:
        return "Regel unbekannt"
    gewicht_mom, gewicht_52w = regel
    if gewicht_52w == 0 and gewicht_mom == 1:
        return "nur 12-1-Momentum"
    if gewicht_mom == 0 and gewicht_52w == 1:
        return "nur 52-Wochen-Hoch"
    return f"{round(gewicht_mom * 100)}/{round(gewicht_52w * 100)}"


def _eval_gruppen(
    liste: list[dict], market_key: str, *, ranking_root: Path = RANKING_DIR
) -> list[tuple[tuple[float, float] | None, list[dict]]]:
    """`liste` chronologisch aufsteigend (siehe render_evaluation). Gruppiert
    nach der REGEL des jeweils ausgewerteten Rankings, nicht nach Datum oder
    Uhrzeit (Kriterium 7: rein aus Dateiinhalten) -- "je Regel ein Block"
    wird hier als "je tatsaechlichem Gewichtspaar ein Block" gelesen, nicht
    nur als "je zusammenhaengendem Lauf": kehrte eine Regel je spaeter
    zurueck, wuerde sie wieder in ihre urspruengliche Gruppe fallen, statt
    eine dritte, identische Gruppe zu bilden. Die Reihenfolge der Gruppen
    ist die Reihenfolge des ERSTEN Auftretens jeder Regel -- bei der
    tatsaechlich chronologischen Eingabe automatisch "aelteste Regel
    zuerst", ohne dass hier irgendetwas sortiert werden muesste."""
    reihenfolge: list[tuple[float, float] | None] = []
    eimer: dict[tuple[float, float] | None, list[dict]] = {}
    for ev in liste:
        regel = _eval_regel(market_key, ev["ausgewerteter_monat"], ranking_root=ranking_root)
        if regel not in eimer:
            eimer[regel] = []
            reihenfolge.append(regel)
        eimer[regel].append(ev)
    return [(regel, eimer[regel]) for regel in reihenfolge]


def _eval_monatsspanne(gruppe: list[dict], *, offen: bool) -> str:
    """Nichts fest geschrieben (Bau-Punkt 2 des Auftrags): die Monatsspanne
    kommt ausschliesslich aus den `ausgewerteter_monat`-Werten der Gruppe
    selbst. `offen` heisst: das ist die zuletzt eingefuehrte Regel -- ob
    weitere Monate darunter noch folgen, ist noch offen, deshalb "ab
    Ranking ...", nie eine feste Spanne."""
    erster = gruppe[0]["ausgewerteter_monat"]
    letzter = gruppe[-1]["ausgewerteter_monat"]
    if offen:
        return f"ab Ranking {de_monat(erster)}"
    if erster == letzter:
        return f"Ranking {de_monat(erster)}"
    jahr_von, monat_von = (int(x) for x in erster.split("-"))
    jahr_bis, _monat_bis = (int(x) for x in letzter.split("-"))
    if jahr_von == jahr_bis:
        monat_bis = int(letzter.split("-")[1])
        return f"Rankings {_MONATSNAMEN[monat_von - 1]} bis {_MONATSNAMEN[monat_bis - 1]} {jahr_bis}"
    return f"Rankings {de_monat(erster)} bis {de_monat(letzter)}"


def _eval_markierungen(
    gruppen: list[tuple[tuple[float, float] | None, list[dict]]],
) -> dict[int, tuple[str, str]]:
    """`id(Auswertung)` -> (Zusatz fuer die Monats-Ueberschrift, fertiger
    Methodenwechsel-Hinweis als <p>-Element oder beides leer). Liefert ein
    LEERES dict, wenn der Markt nur eine Regel kennt -- dann bleibt jede
    Ausgabestelle, die dieses dict befragt, exakt wie vor diesem Umbau
    (Byte-Identitaet, solange real nur eine Regel vorkommt, siehe PR-Text).
    """
    if len(gruppen) <= 1:
        return {}
    markierungen: dict[int, tuple[str, str]] = {}
    for index, (regel, gruppe) in enumerate(gruppen):
        text = _eval_regel_text(regel)
        zusatz = f" · {text}"
        for position, ev in enumerate(gruppe):
            hinweis = (
                f'<p class="card-ft">Methodenwechsel: ab hier {e(text)}.</p>'
                if index > 0 and position == 0
                else ""
            )
            markierungen[id(ev)] = (zusatz, hinweis)
    return markierungen


def _eval_monat_liste(
    evaluation: dict, market: Market, *, regel_zusatz: str = "", methodenwechsel_hinweis: str = ""
) -> str:
    """Kein <table>: bei sehr langen Firmennamen oder grosser Textgroesse
    (siehe tests/design, 390px/20px) muss jede Zeile umbrechen koennen,
    statt die Seite seitwaerts scrollen zu lassen -- eine Tabelle mit
    festen Spalten kann das nicht."""
    zeilen = []
    for t in evaluation["titel"]:
        kurs_end = (
            f"{market.currency_symbol}{NBSP}{de_num(t['kurs_end'], 2)}"
            if t["kurs_end"] is not None
            else "kein Kurs verfügbar"
        )
        veraenderung = (
            de_pct(t["veraenderung"], 1) if t["veraenderung"] is not None else "—"
        )
        zeilen.append(
            f"""    <li class="eval-titelzeile eval-titelzeile--{t["klasse"]}">
      <div class="eval-titelzeile-kopf">
        <span class="eval-ticker">{e(t["ticker"])}</span>
        <span class="eval-veraenderung">{veraenderung}</span>
      </div>
      <span class="eval-name">{e(t["name"])}</span>
      <span class="eval-kurse">{market.currency_symbol}{NBSP}{de_num(t["kurs_start"], 2)}
        → {kurs_end}</span>
    </li>"""
        )
    hinweis_zeile = f"  {methodenwechsel_hinweis}\n" if methodenwechsel_hinweis else ""
    return f"""<div class="eval-monat">
  <h4><span class="flag" aria-hidden="true">{e(market.flag)}</span>
    {e(market.name)} — {e(de_monat(evaluation["ausgewerteter_monat"]))}{regel_zusatz}</h4>
{hinweis_zeile}  {_eval_index_vergleich(evaluation)}
  <ul class="eval-titelliste">
{chr(10).join(zeilen)}
  </ul>
</div>"""


def render_evaluation(
    evaluations: dict[str, list[dict]], *, ranking_root: Path = RANKING_DIR
) -> str:
    """`evaluations` bildet market.key auf seine Rueckblicke ab,
    chronologisch AUFSTEIGEND (aeltester Monat zuerst) — siehe
    evaluation.all_evaluations(). Leere oder fehlende Listen sind normal
    (noch kein Monat abgeschlossen) und ergeben den Leerzustand.

    `ranking_root` ist injizierbar (Test-Naht, wie bei ranking_path() /
    evaluation_path() selbst) -- OHNE eigenen Wert liest diese Funktion
    aus dem echten `data/rankings/` (RANKING_DIR), genau wie run.py es
    beim echten Lauf braucht. Tests geben IMMER ein eigenes, leeres
    Verzeichnis mit, damit kein Test je die echten Ranking-Dateien dieses
    Repos mitliest (siehe tests/unit/test_render.py)."""
    body = [
        _head(
            "Evaluation — Momentum-Report",
            "Monats-Rückblick: was aus den eingefrorenen Top-5 tatsächlich wurde.",
        ),
        _header("Reiner Rückblick, kein Wirksamkeitsnachweis", zurueck=True),
        "<main>",
        f"""<p class="lead">Diese Seite zeigt, wie sich die eingefrorenen
<strong>Top-5-Titel</strong> je Markt seit ihrem Stichtag bis zum
nächsten Stichtag tatsächlich entwickelt haben — wie ein Kontoauszug,
keine Bewertung der Methode. Die zugrunde liegende Literatur ist bereits
belegt (siehe <a href="methodik.html">Methodik</a>); diese Seite weist
davon nichts nach und validiert nichts.</p>
<div class="disc-box"><ul class="disc-list"><li class="disc-item">
  <span class="disc-title">Kleine Stichprobe</span>
  <span class="disc-text">{e(EVALUATION_HINWEIS)}</span>
</li></ul></div>""",
    ]

    markets_with_data = [m for m in MARKETS if evaluations.get(m.key)]
    if not markets_with_data:
        body.append(
            """<div class="eval-empty">
  <p>Noch keine Daten. Der erste Rückblick entsteht automatisch, sobald das
  nächste Monats-Ranking gebildet wird — für den ersten abgeschlossenen
  Monat also erst mit dessen Folge-Stichtag.</p>
</div>"""
        )
        body.append("</main>")
        return "\n".join(body) + _foot()

    gruppen_je_markt = {
        market.key: _eval_gruppen(evaluations[market.key], market.key, ranking_root=ranking_root)
        for market in markets_with_data
    }
    mehrere_regeln_irgendwo = any(len(g) > 1 for g in gruppen_je_markt.values())

    body.append("<h2>Gesamtrückblick</h2>")
    gesamt_sub = "Kumuliert über alle bisher abgeschlossenen Monate."
    if mehrere_regeln_irgendwo:
        gesamt_sub += " Verschiedene Regeln werden nicht zusammengezählt."
    body.append(f'<p class="eval-sub">{gesamt_sub}</p>')
    for market in markets_with_data:
        gruppen = gruppen_je_markt[market.key]
        if len(gruppen) == 1:
            # Unveraendert gegenueber vor diesem Umbau -- Byte-Identitaet,
            # solange real nur eine Regel vorkommt (siehe PR-Text).
            liste = evaluations[market.key]
            gesamt = {k: 0 for k in _EVAL_KLASSEN}
            for ev in liste:
                for k, n in _eval_counts(ev["titel"]).items():
                    gesamt[k] += n
            monate_wort = "Monat" if len(liste) == 1 else "Monate"
            body.append(
                f"""<div class="eval-markt">
  <h3><span class="flag" aria-hidden="true">{e(market.flag)}</span>
    {e(market.name)} — {len(liste)}{NBSP}{monate_wort}</h3>
  {_eval_bar(gesamt)}
</div>"""
            )
            continue
        for index, (regel, gruppe) in enumerate(gruppen):
            offen = index == len(gruppen) - 1
            spanne = _eval_monatsspanne(gruppe, offen=offen)
            regel_text = _eval_regel_text(regel)
            gesamt = {k: 0 for k in _EVAL_KLASSEN}
            for ev in gruppe:
                for k, n in _eval_counts(ev["titel"]).items():
                    gesamt[k] += n
            body.append(
                f"""<div class="eval-markt">
  <h3><span class="flag" aria-hidden="true">{e(market.flag)}</span>
    {e(market.name)} — {e(spanne)} ({e(regel_text)})</h3>
  {_eval_bar(gesamt)}
</div>"""
            )

    body.append("<h2>Monatsrückblick</h2>")
    body.append(
        '<p class="eval-sub">Der zuletzt abgeschlossene Monat je Markt.</p>'
    )
    for market in markets_with_data:
        letzter = evaluations[market.key][-1]
        zusatz, hinweis = _eval_markierungen(gruppen_je_markt[market.key]).get(
            id(letzter), ("", "")
        )
        hinweis_zeile = f"\n  {hinweis}" if hinweis else ""
        body.append(
            f"""<div class="eval-markt">
  <h3><span class="flag" aria-hidden="true">{e(market.flag)}</span>
    {e(market.name)} — {e(de_monat(letzter["ausgewerteter_monat"]))}{zusatz}</h3>{hinweis_zeile}
  {_eval_bar(_eval_counts(letzter["titel"]))}
</div>"""
        )

    body.append("<h2>Details je Monat</h2>")
    for market in markets_with_data:
        markierungen = _eval_markierungen(gruppen_je_markt[market.key])
        for ev in reversed(evaluations[market.key]):
            zusatz, hinweis = markierungen.get(id(ev), ("", ""))
            body.append(
                _eval_monat_liste(ev, market, regel_zusatz=zusatz, methodenwechsel_hinweis=hinweis)
            )

    body.append("</main>")
    return "\n".join(body) + _foot()


# --------------------------------------------------------------------------
# GEWICHTE JE MARKT -- erzeugt aus config.Market.gewichts_fahrplan.
#
# Die Methodik-Seite wird bei JEDEM Tageslauf neu geschrieben. Deshalb
# beschreibt sie nicht "die heute gueltige" Regel, sondern den ganzen
# Fahrplan mit Monatsangaben -- so stimmt der Text an jedem Tag, vor und
# nach einem Wechsel. Nur der Fahrplan geht ein, nie Datum oder Uhr.
# --------------------------------------------------------------------------


def _prozent(gewicht: float) -> int:
    return int(round(gewicht * 100))


def _fahrplan_abschnitte(market: Market) -> list[tuple[str, float, float]]:
    """[(Zeitraum, Gewicht 12-1, Gewicht 52W)] je Fahrplan-Eintrag.

    Zeitraum ist "" bei nur einem Eintrag (die Regel gilt immer), sonst
    "bis Ranking <Monat Jahr>" fuer den ersten und "ab Ranking <Monat Jahr>"
    fuer jeden weiteren Eintrag.
    """
    plan = market.gewichts_fahrplan
    if len(plan) == 1:
        return [("", plan[0].momentum_12_1, plan[0].high_52w)]
    out = []
    for i, eintrag in enumerate(plan):
        if i == 0:
            jahr, monat = plan[1].ab
            monat -= 1
            if monat == 0:
                jahr, monat = jahr - 1, 12
            zeitraum = f"bis Ranking {_MONATSNAMEN[monat - 1]} {jahr}"
        else:
            jahr, monat = eintrag.ab
            zeitraum = f"ab Ranking {_MONATSNAMEN[monat - 1]} {jahr}"
        out.append((zeitraum, eintrag.momentum_12_1, eintrag.high_52w))
    return out


def gewichte_je_markt_text(market: Market) -> str:
    """"USA: bis Ranking Oktober 2026 50/50, ab Ranking November 2026 100/0"."""
    teile = [
        f"{zeitraum + ' ' if zeitraum else ''}{_prozent(m)}/{_prozent(h)}"
        for zeitraum, m, h in _fahrplan_abschnitte(market)
    ]
    return f"{market.name}: " + ", ".join(teile)


def _gewicht_einer_zutat_html(index: int) -> str:
    """Gewicht EINER Zutat je Markt (index 1 = 12-1, 2 = 52W-Naehe)."""
    zeilen = []
    for market in MARKETS:
        teile = []
        for zeitraum, m, h in _fahrplan_abschnitte(market):
            gewicht = m if index == 1 else h
            if gewicht == 0:
                text = (
                    f"zählt {zeitraum} nicht mehr im Score, wird nur noch angezeigt"
                    if zeitraum.startswith("ab ")
                    else f"{zeitraum + ': ' if zeitraum else ''}zählt nicht im Score, "
                    "wird nur angezeigt"
                )
            else:
                text = f"{zeitraum + ' ' if zeitraum else ''}{_prozent(gewicht)}{NBSP}%"
            teile.append(text)
        zeilen.append(f"<li><strong>{e(market.name)}:</strong> {e(', '.join(teile))}</li>")
    return '<ul class="nolist gewichte">' + "".join(zeilen) + "</ul>"


def _score_formeln_html() -> str:
    """Die Score-Formel je Markt und Zeitraum, aus dem Fahrplan."""
    zeilen = []
    for market in MARKETS:
        for zeitraum, m, h in _fahrplan_abschnitte(market):
            terme = []
            if m:
                terme.append(f"{_prozent(m)} × Perzentil(12-1-Momentum)")
            if h:
                terme.append(f"{_prozent(h)} × Perzentil(52-Wochen-Hoch-Nähe)")
            wann = f" {zeitraum}" if zeitraum else ""
            zeilen.append(
                f'<p class="formula">{e(market.name)}{e(wann)}: Score = '
                + "<br>+ ".join(e(t) for t in terme)
                + "</p>"
            )
    return "\n".join(zeilen)


def render_methodik() -> str:
    us_wechsel = _fahrplan_abschnitte(MARKETS_BY_KEY["us"])[-1][0]
    body = [
        _head("Methodik — Momentum-Report", "Jede Zutat mit Primaerquelle."),
        _header("Wie gerechnet wird — und was bewusst fehlt", zurueck=True),
        "<main>",
        """<p class="lead">Dieses Werkzeug erfindet nichts. Die beiden
Zutaten — 12-1-Momentum und Nähe zum 52-Wochen-Hoch — stammen aus
wissenschaftlichen Aufsätzen, veröffentlicht und geprüft. Ihre Kombination
zu diesem Score ist dagegen eine eigene Konstruktion: ein wissenschaftlich
fundierter Composite-Screener, keine selbst aus einer Studie übernommene
Formel. Unten steht jede einzelne Zutat: was gerechnet wird, in einfacher
Sprache, und woher sie stammt. Was hier keine Quelle hat, steht nicht im
Score.</p>""",
        # Zuerst die Grenzen, dann die Rechnung: Wer wissen will, wie das
        # Werkzeug rechnet, soll vorher wissen, was es NICHT behauptet.
        "<h2>Ehrlich gesagt</h2>",
        """<p class="lead">Vier Dinge, die man wissen muss, bevor man eine
Zahl auf der Übersicht ernst nimmt. Jede hat eine Quelle.</p>""",
        _honesty_block(),
        "<h2>Die zwei Zutaten des Scores</h2>",
        f"""<p class="lead">Wie viel jede Zutat zählt, ist je Markt festgelegt
und gilt jeweils ab einem bestimmten Ranking-Monat:</p>
<ul class="nolist gewichte">{"".join(
            f"<li>{e(gewichte_je_markt_text(m))}</li>" for m in MARKETS
        )}</ul>""",
        _method_card(
            "1. 12-1-Momentum",
            SCORE_COMPONENT_SOURCES["momentum_12_1"],
            "<p>Gewicht im Score:</p>" + _gewicht_einer_zutat_html(1)
            + """<p>Wir schauen, wie stark eine Aktie in einem Fenster von rund einem
Jahr gestiegen ist — und lassen dabei den <strong>jüngsten Monat bewusst
weg</strong>.</p>
<p class="formula">Kurs am letzten Handelstag des <em>vorletzten</em> Monats
÷ Kurs am letzten Handelstag des Monats vor zwölf Monaten − 1</p>
<p>Beispiel für den Stichtag 31.07.: gerechnet wird vom 31.07. des Vorjahres
bis zum 30.06. — der Juli fällt heraus. Dieser übersprungene Monat ist kein
Versehen und keine Einstellung: einzelne Monate neigen zur Gegenbewegung,
deshalb gehört das Auslassen zur belegten Rezeptur.</p>
<p>Gerechnet wird mit <strong>bereinigten Kursen</strong> — Dividenden und
Aktiensplits sind eingerechnet, weil die Studien Gesamtrenditen messen.</p>""",
        ),
        _method_card(
            "2. Nähe zum 52-Wochen-Hoch",
            SCORE_COMPONENT_SOURCES["high_52w"],
            "<p>Gewicht im Score:</p>" + _gewicht_einer_zutat_html(2)
            + """<p>Wie nah notiert die Aktie heute an ihrem höchsten Stand des
letzten Jahres?</p>
<p class="formula">Kurs am Stichtag ÷ höchster Tages-Schlusskurs der letzten
52 Wochen</p>
<p>Das Ergebnis liegt zwischen 0 und 1; 100 % heißt: die Aktie steht genau
auf ihrem Jahreshoch. Das Hoch wird aus <strong>Tages-Schlusskursen</strong>
gebildet, nicht aus Intraday-Hochs — das ist die übliche Konvention beim
Nachbilden dieser Arbeit.</p>
<p>Auch hier wird mit <strong>bereinigten Kursen</strong> gerechnet — wie
beim 12-1-Momentum. Zwingend ist das nicht: ein 52-Wochen-Hoch ist für sich
genommen ein reiner Preis-Anker, kein Rendite-Konzept. Es ist eine bewusste
Konsistenz-Entscheidung: beide Bausteine sollen auf derselben,
Total-Return-kompatiblen Kursreihe rechnen.</p>
<p><strong>Abweichung von den Studien:</strong> Hier wird mit dividendenbereinigten
Kursen gerechnet; die Nachrechnung von Hou, Xue &amp; Zhang (2020) nutzt
nur splitbereinigte Kurse. Ein Prüflauf
über die Stichtage 2026 von Juli bis November ergab: 1 von 25 deutschen Top-5-Plätzen wäre mit
einem anderen Titel besetzt gewesen; die Reihenfolge innerhalb der Top-5
hätte sich öfter verschoben.</p>""",
        ),
        _method_card(
            "So entsteht der Score von 0 bis 100",
            ("within_market",) + WEIGHTING_SOURCES,
            f"""<p>Beide Zutaten werden je Markt in eine Rangreihe gebracht. Der
schwächste Titel bekommt 0, der stärkste 1, alle anderen liegen gleichmäßig
dazwischen (Perzentil-Rang). Daraus entsteht der Score — je Markt mit
seinen eigenen Gewichten:</p>
{_score_formeln_html()}
<p><strong>Warum die Gewichte je Markt verschieden sind.</strong> Die
Forschung liefert <em>kein</em> belegtes Mischverhältnis für diese beiden
Größen. Sie untersucht sie als zwei getrennte Verfahren — und je nach Markt
und Größe der Unternehmen fällt der Vergleich verschieden aus.</p>
<p><strong>USA, {e(us_wechsel)}: nur noch 12-1-Momentum.</strong> Hou, Xue
&amp; Zhang (2020) haben sehr viele bekannte Börsen-Effekte nachgerechnet,
und zwar so, dass große Unternehmen das Ergebnis bestimmen — so wie im
S&amp;P&nbsp;500 hier. Dort blieb von der Nähe zum
52-Wochen-Hoch nichts Belastbares übrig: 0,13&nbsp;% pro Monat, mit einem
t-Wert von 0,38 (der t-Wert misst, wie deutlich ein Ergebnis über dem
Zufall liegt; ab etwa 2 gilt es als belastbar). Das Momentum über elf
Monate kam auf
1,16&nbsp;% pro Monat bei einem t-Wert von 3,99. Das ist ein Durchschnitt
über Jahrzehnte — seit 2000 ist der Effekt deutlich kleiner, siehe
<a href="#ehrlich-gesagt">Ehrlich gesagt</a>. In dieselbe Richtung weist ein
noch nicht begutachtetes Arbeitspapier von Barroso &amp; Wang: Außer bei
kleinen Werten ist das Momentum der stärkere Effekt, und im Durchschnitt
schließt es den 52-Wochen-Hoch-Effekt mit ein. Wo das 52-Wochen-Hoch
stärker ist, liegt das also an kleinen Werten — und solche kommen im
S&amp;P&nbsp;500 kaum vor.</p>
<p><strong>Die Gegenzahl gehört dazu.</strong> Eine Studie eines
Vermögensverwalters (IMC, 2026, nicht begutachtet, Eigeninteresse möglich)
fand für große US-Werte über 1988–2025 die Mischung aus beiden Zutaten
leicht <em>besser</em> als reines Momentum: eine IR von 0,24 gegen 0,20
(IR = Mehrertrag je Einheit Abweichungsrisiko). Im Teilzeitraum 2006–2025
war es umgekehrt: 0,07 gegen 0,11. Gemessen wurde mit sechs Monaten
Haltedauer, und ob die Unterschiede Zufall sein können, wurde nicht
geprüft. Die Lage ist also nicht eindeutig — die begutachtete Nachrechnung
findet bei großen US-Werten aber keinen belastbaren 52-Wochen-Hoch-Effekt.</p>
<p><strong>Deutschland: weiter 50/50 — weil nichts Besseres belegt ist,
nicht weil 50/50 als richtig belegt wäre.</strong> Für Deutschland zeigt die
Forschung eher in die andere Richtung: Burghof &amp; Prothmann fanden für
alle in Deutschland gehandelten Aktien (1980–2008), dass die Nähe zum
52-Wochen-Hoch die künftige Entwicklung besser vorhersagte als das
Momentum. Ein Mischverhältnis liefert auch diese Arbeit nicht; die Mischung
zu gleichen Teilen behauptet keins. Ein ehrlicher Vorbehalt für den
deutschen Markt insgesamt: Franz &amp; Regele fanden für 1988–2015 eine
Momentum-Prämie nur im SDAX, nicht in DAX und MDAX — aus diesen beiden
Indizes kommt der größte Teil des Universums hier.</p>
<p><strong>Zwischenwerte wie 60/40 sind bewusst verworfen.</strong> Ein
solches Verhältnis wäre eine Zahl, die man so lange dreht, bis die
Vergangenheit gut aussieht (Parametersuche) — belegt wäre sie nicht.</p>
<p>Damit man sieht, woher der Score kommt, zeigt jede Karte
<strong>zusätzlich beide Teil-Ränge</strong> („3. von 470"). So erkennt man
sofort, ob ein Titel in beiden Zutaten stark ist oder nur in einer. Zählt
eine Zutat in einem Markt nicht mit, bleibt sie auf der Karte sichtbar und
ist als „nur Info" gekennzeichnet.</p>
<p>Wichtig: Die Ränge werden <strong>immer nur innerhalb eines Marktes</strong>
gebildet — US-Titel gegen US-Titel, deutsche gegen deutsche. Nie gemischt.
Bei exakt gleichem Wert entscheidet die alphabetische Reihenfolge des Tickers;
dadurch ist die Rangliste bei jedem Lauf identisch reproduzierbar. Bei einer
Mischung zu gleichen Teilen kommt das häufiger vor — zwei Titel mit
spiegelbildlichen Teil-Rängen landen exakt gleichauf. Auch dann entscheidet
allein das Alphabet, nie der Zufall — ein rein technischer Tie-Breaker ohne
inhaltliche Bedeutung, kein Vorteil für früh im Alphabet stehende Ticker.</p>""",
        ),
        _method_card(
            "Warum nur fünf Titel — und was das kostet",
            ("portfolio_statistic", "long_only"),
            """<p>Die Untersuchungen teilen den Markt in zehn gleich große
Gruppen und messen die stärkste davon. Bei rund 105 Titeln wären das etwa
zehn bis elf Aktien.</p>
<p>Hier stehen <strong>fünf</strong> — also nur die halbe Gruppe. Diese
Auswahl ist enger als das, was gemessen wurde: Je weniger Titel, desto
stärker schlägt das Schicksal eines einzelnen Unternehmens durch. Dieses
zusätzliche Risiko ist in den Durchschnittszahlen der Aufsätze
<strong>nicht</strong> enthalten.</p>
<p>Fünf Titel sind eine Entscheidung für Lesbarkeit auf dem Telefon, keine
Aussage der Wissenschaft. Wer sich an der Studienlage orientieren will,
sollte das im Kopf behalten.</p>""",
        ),
        "<h2>Der monatliche Stichtag</h2>",
        _method_card(
            "Einmal im Monat — und dann eingefroren",
            ("momentum_12_1",),
            """<p>Die Rangliste entsteht <strong>einmal pro Monat</strong>, am letzten
Handelstag. Bis zum nächsten Stichtag ändern sich Score, Rang und Top-5
<strong>nicht mehr</strong>. Werktags werden nur die angezeigten Kurse
aktualisiert.</p>
<p>Grund: Die Evidenz in den Aufsätzen ist monatlich gemessen. Eine
Rangliste, die sich täglich dreht, wäre eine andere — ungeprüfte — Methode.
Deshalb kann ein Lauf mitten im Monat die Rangfolge technisch gar nicht
verändern.</p>
<p>Fällt der letzte Werktag auf einen Feiertag, ist der Stichtag der letzte
Tag mit Handel; das angezeigte Datum sagt immer, welcher Tag es wirklich
war.</p>
<p>Der feste Monats-Stichtag ist selbst eine Zufallsquelle: Ein anderer
Umschichtungstag hätte teils andere Titel ergeben. Wer Käufe auf mehrere
Termine verteilt, verringert diesen Zufall.</p>""",
        ),
        "<h2>Vormonats-Ränge als Halte-Hilfe</h2>",
        _method_card(
            "Was aus dem Vormonat wurde",
            ("holding_buffer",),
            """<p>Unter den aktuellen Top-5 zeigt die Übersicht zusätzlich, welchen
Rang die Titel des <strong>Vormonats</strong> jetzt haben — oder ob sie
nicht mehr bewertbar sind (z. B. nicht mehr handelbar oder nicht mehr im
Index). Das ist reine Information zum eigenen Nachvollziehen, <strong>keine
Halte- oder Verkaufsregel</strong> und keine neue Kennzahl: Rang und
Gewichte stammen unverändert aus dem jeweils eingefrorenen Monats-Ranking.</p>
<p>Eine Untersuchung zu Handelskosten zeigt: Wer zum Kaufen eine strengere
Bedingung verlangt als zum Halten, handelt seltener und spart Kosten
(Novy-Marx &amp; Velikov 2016). Gemessen wurde das an US-Aktien mit Kauf- und
Leerverkaufsseite, nicht an einer Top-5-Auswahl. Dieses Tool gibt weiterhin
<strong>keine Halte- oder Verkaufsregel</strong> vor.</p>
<p>Ändert sich zwischen Vormonat und aktuellem Monat die Gewichtung (siehe
oben, „Die zwei Zutaten des Scores"), steht das als Hinweis dabei — damit
ein Rang-Sprung nicht fälschlich als Erfolg oder Rückgang der Methode
gelesen wird, wenn er tatsächlich an der geänderten Regel liegt.</p>""",
        ),
        "<h2>Die Trend-Ampel</h2>",
        _method_card(
            "Warnanzeige je Markt",
            ("trend_filter", "momentum_crash", "momentum_states_intl"),
            """<p>Bringt der Marktindex über die letzten zwölf Monate
<strong>weniger als der Geldmarkt</strong>, erscheint eine deutliche
Warnung. Die Ampel zeigt damit, ob der <strong>Gesamtmarkt</strong> in
einem Abwärtstrend ist (Moskowitz, Ooi &amp; Pedersen 2012). Das betrifft
auch die Top-5: Auch sie können in einem fallenden Gesamtmarkt
mitfallen.</p>
<p><strong>Was die Ampel nicht sagt:</strong> Die bekannten
Momentum-Crashes – abrupte Einbrüche nach fallenden Märkten – trafen vor
allem die <em>schwächsten</em> Aktien, die sich dann plötzlich stark
erholten (Daniel &amp; Moskowitz 2016; Goyal, Jegadeesh &amp; Subrahmanyam
2025). Für die Gewinner allein, also für eine Liste wie die Top-5, ist ein
solcher Crash-Effekt nicht belegt. Die Warnung ist deshalb kein
Crash-Schutz für die Top-5, sondern ein Hinweis auf die Lage des
Gesamtmarkts.</p>
<p><strong>Warum der Zins abgezogen wird:</strong> Die zugrunde liegende
Arbeit misst nicht den Kursgewinn, sondern das, was <em>über</em> dem
Geldmarkt übrig blieb. Ein Markt, der zwölf Monate lang 2&nbsp;% zulegt,
während Tagesgeld 3&nbsp;% brachte, hat nichts verdient — vorher galt er
hier als unauffällig, jetzt schlägt das Kriterium an. Das ist die einzige
Änderung: gerechnet wird <em>Indexrendite minus Geldmarktsatz</em>.</p>
<p><strong>Die Mittelung ist eine Näherung</strong>, und das soll so
dastehen: Aus der täglichen, aufs Jahr gerechneten Rate wird der
Durchschnitt über die zwölf Monate gebildet und einmal abgezogen. Das ist
nicht dasselbe wie die exakt aufgezinste Geldmarkt-Rendite desselben
Zeitraums; der Unterschied liegt im Bereich von Zehntel-Prozentpunkten.
Quellen: für den Dollar der 13-Wochen-Satz auf US-Staatsanleihen (^IRX),
für den Euro der €STR aus dem Datenportal der Europäischen Zentralbank.
Ist eine dieser Quellen nicht erreichbar, rechnet das Kriterium wie
zuvor ohne Abzug — und die Anzeige sagt genau das dazu.</p>
<p>Beide Indizes rechnen Dividenden ein (Performance-Indizes): der DAX von
Haus aus, für die USA wird der S&amp;P&nbsp;500 Total Return herangezogen.
Ein Kursindex gegen einen Performance-Index zu stellen, wäre ein Vergleich
zweier verschiedener Dinge.</p>
<p>Die Ampel ist <strong>reine Anzeige</strong>. Sie greift nicht in die
Rangliste ein, filtert nichts heraus und verändert keinen Score.</p>""",
            anchor="trend-ampel",
        ),
        "<h2>Das Universum und der Handelbarkeits-Filter</h2>",
        _method_card(
            "Wer überhaupt in die Wertung kommt",
            ("within_market",),
            f"""<p>USA: die Mitglieder des S&amp;P 500. Deutschland: der HDAX
(rund 100 Titel aus DAX, MDAX und TecDAX). Beide Listen liegen als feste
Dateien im Projekt, mit Herkunft und Stand-Datum — sie werden nur durch
einen bewusst angestoßenen Vorgang geändert, nie automatisch im Hintergrund.</p>
<p>Einziger Vorfilter: <strong>Handelbarkeit</strong>. Ein Titel muss in den
letzten {LIQUIDITY_WINDOW_MONTHS} Monaten einen Median-Tagesumsatz von
mindestens {int(LIQUIDITY_MIN_MEDIAN_TURNOVER / 1_000_000)} Mio. in
Heimatwährung erreicht haben — das sorgt nur dafür, dass die Liste keine
praktisch kaum handelbaren Titel zeigt.</p>
<p>Der Filter ist <strong>kein eigener Faktor im Score</strong> und keine
Qualitätsaussage über einen Titel — er fließt in keine Kennzahl ein. Er
verändert aber die Grundgesamtheit, aus der die Perzentil-Ränge gebildet
werden: Fallen zum Beispiel 10 von 100 Titeln heraus, werden die Perzentile
aus 90 statt 100 gebildet, und die relativen Ränge der übrigen verschieben
sich — auch ohne dass sich an deren eigenen Werten etwas ändert.</p>""",
        ),
        "<h2>Was dieses Werkzeug bewusst NICHT tut</h2>",
        # „Keine Verlierer-Seite" und „der Effekt ist geschrumpft" standen
        # hier frueher als eigene Punkte. Beides sagt oben schon „Ehrlich
        # gesagt" — mit denselben Belegen. Doppelt gesagt wirkt nicht
        # doppelt, sondern beliebig, deshalb steht es nur noch dort.
        _method_card(
            "Klare Grenzen",
            ("portfolio_statistic",),
            """<ul class="nolist">
<li>Keine Rückrechnung (Backtest), keine Trefferquote, keine Erfolgsbilanz —
das wäre eine eigene Wissenschaft und würde hier nur Sicherheit vortäuschen.</li>
<li>Keine Kursziele, keine Kauf- oder Verkaufssignale, keine Ausstiegsregeln.</li>
<li>Keine Zutat ohne Quelle. Nichts wird „weil es plausibel klingt“ ergänzt.</li>
<li>Keine risikogesteuerten Varianten in dieser Fassung — dokumentiert, aber
nicht gebaut.</li>
<li>Die beiden härtesten Einschränkungen — nur die Gewinner-Seite, und ein
seit 2000 geschrumpfter Effekt — stehen oben unter
<a href="#ehrlich-gesagt">Ehrlich gesagt</a>.</li>
</ul>""",
        ),
        "<h2>Warum Japan, Taiwan und Südkorea fehlen</h2>",
        _method_card(
            "Eine dokumentierte Ausnahme",
            ("asia_exception", "asia_culture", "asia_international"),
            """<p>Momentum ist in sehr vielen Märkten gefunden worden — aber in
Ostasien nicht verlässlich. In Japan ließ sich der Effekt nicht belastbar
nachweisen, und in internationalen Vergleichen war er in ostasiatischen
Märkten am schwächsten.</p>
<p>Ein Werkzeug, das sich auf Belege stützt, darf dort nicht so tun, als
gälte dieselbe Regel. Deshalb: keine Abdeckung von Japan, Taiwan und
Südkorea — lieber eine Lücke als eine unbelegte Aussage.</p>""",
        ),
        "<h2>Datenherkunft</h2>",
        _method_card(
            "Kurse",
            ("total_return",),
            """<p>Tages-Schlusskurse von Yahoo Finance, dividenden- und
splitbereinigt. Zeilen ohne belastbare Zahl werden verworfen und gezählt;
die Zahl steht im Lauf-Protokoll. Liefert die Quelle zu wenige Titel, wird
bewusst <strong>kein</strong> Ranking gebildet, statt eines auf Lückenbasis.</p>""",
        ),
        _method_card(
            "Kursvergleich (unabhängige Zweitquelle)",
            (),
            f"""<p>Zusätzlich zu den Yahoo-Kursen liest das Werkzeug dieselben
iShares-Bestandslisten, die auch das Universum bilden — diesmal deren
<strong>Kurs-Spalte</strong> (physisch replizierende ETFs): für Deutschland
EXS1 (DAX), EXS3 (MDAX) und EXS2 (TecDAX); für die USA SXR8 primär mit
IUSA als dokumentiertem Ausweich, beide S&amp;P-500-UCITS-Fonds. Verglichen
wird je Titel gegen den eigenen Yahoo-Kurs — ein von Yahoo <strong>vollständig
unabhängiger</strong> Kontrollmaßstab.</p>
<p>Weicht ein Titel um mehr als {de_pct(KV_DE_TOLERANZ, 1, signed=False)}
(Deutschland) bzw. {de_pct(KV_US_TOLERANZ, 2, signed=False)} (USA) ab, zählt
das als Abweichler; mehr als {_kv_zulass_text()} Abweichler verweigern den
Stichtag. Sind weniger als {de_pct(KV_MIN_VERGLEICHSQUOTE, 0, signed=False)}
der Titel überhaupt vergleichbar, gilt der Vergleich als
<strong>„entfällt"</strong> — kein Bruch, nur zu wenig Grundlage für eine
Aussage.</p>
<p><strong>Das ist reine Kontrolle, kein Bestandteil des Scores:</strong> der
Kursvergleich verändert weder Rang noch Score noch den
Handelbarkeits-Filter. Er kann ausschließlich den Lauf anhalten (ein rotes
Signal im Vertragstest), nie ihn im Hintergrund verändern.</p>""",
        ),
        _method_card(
            "Nächste Zahlen",
            (),
            """<p>Auf jeder Top-5-Karte steht, wann das Unternehmen laut Yahoo
Finance seine nächsten Quartalszahlen vorlegt. Der Termin stammt allein von
Yahoo und kann sich verschieben. Ob er schon bestätigt oder nur geschätzt
ist, erfährt das Werkzeug nicht — deshalb steht dort „laut Yahoo, ohne
Gewähr". Nennt Yahoo nur einen Zeitraum, steht der ganze Zeitraum da
(„ca. …"). Kennt Yahoo keinen künftigen Termin, fehlt die Zeile.</p>
<p><strong>Reine Information zum Planen, keine Regel:</strong> der Termin
geht weder in den Score noch in den Rang noch in einen Filter ein und wird
nicht gespeichert.</p>""",
        ),
        "</main>",
    ]
    return "\n".join(body) + _foot()

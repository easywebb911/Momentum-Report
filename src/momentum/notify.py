"""Push ueber ntfy.

Drei Ereignisse, von Tag 1 an ehrlich getrennt (die Trennung selbst
passiert im Workflow, hier stehen nur die Formulierungen):

  1. NEUES MONATS-RANKING  -- der eigentliche Zweck des Werkzeugs
  2. LAUF-FEHLSCHLAG       -- und zwar unterschieden in:
       a) "Daten-Push-Konflikt — Analyse lief fehlerfrei"
          nur der Commit-Schritt ist rot, Prioritaet default, keine Sirene
       b) "Lauf fehlgeschlagen"
          die Analyse selbst ist rot, Prioritaet high, mit Sirene

  3. VERDRAHTUNGSPROBE     -- "Momentum: Push-Verdrahtung ok", leise.
       Kommt AUSSCHLIESSLICH auf ausdrueckliche Anforderung ueber das
       Feld "testpush" des Workflows.

Kein Herzschlag-Push in dieser Fassung: es gibt keinen Zeitplan und
keine Bedingung, unter der von selbst ein "alles ok" kaeme. Die Probe
oben ist keine Ausnahme davon -- sie kommt nur, wenn jemand sie anfordert.

ALLE DREI gehen durch dasselbe push(). Einen zweiten Sendeweg gibt es
nicht, und das ist der Punkt: eine Probe, die ihren eigenen Weg nimmt,
prueft nicht den Weg, auf den es ankommt.

Fehlt NTFY_TOPIC, wird NICHT still zurueckgefallen: die fehlende
Einstellung erscheint als deutliche Zeile im Lauf-Log und als
GitHub-Warnung im Schritt-Protokoll.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request

NTFY_BASE = os.environ.get("NTFY_BASE", "https://ntfy.sh")
TIMEOUT_SECONDS = 20

# Was ntfy als Thema akzeptiert. Alles andere lehnt die JSON-Schnittstelle
# mit HTTP 400 "topic invalid" ab -- und zwar BEVOR irgendetwas zugestellt
# wird. Genau das ist am 02.08.2026 passiert: im Secret steckte ein
# unsichtbarer Rest vom Kopieren.
#
# \A und \Z statt ^ und $, und das ist hier KEINE Kosmetik: Pythons $ passt
# auch VOR einem abschliessenden Zeilenumbruch. Mit ^...$ haette
# "thema\n" als gueltig gegolten -- ausgerechnet der Fall, um den es geht.
TOPIC_MUSTER = re.compile(r"\A[-_A-Za-z0-9]{1,64}\Z")
TOPIC_MAX = 64

# Wie viel vom Antwortkoerper des Servers ins Protokoll darf.
FEHLERTEXT_MAX = 500

# Ab wann der variable Block-Teil einer Nachricht gekuerzt wird (siehe
# begrenze_bloecke() unten). Beleg statt Vermutung: am 25./28./29./30.09.2026
# ist push_vertrag_gebrochen() viermal identisch mit "HTTP 500 -- internal
# server error (code 50001)" gescheitert, und zwar GENAU dann, wenn alle
# fuenf iShares-Quellen gleichzeitig gebrochen waren (~4.840 Zeichen
# Nachrichtenlaenge). Im selben Zeitraum kamen kurze Pushes (Waechter,
# neues Ranking) ueber dasselbe Topic zuverlässig durch -- das Problem lag
# an der Laenge, nicht am Topic oder an ntfy.sh selbst. Der genaue
# ntfy-seitige Schwellenwert ist nicht dokumentiert nachschlagbar
# (docs.ntfy.sh in der Diagnose-Sitzung nicht erreichbar); 2000 ist
# bewusst konservativ deutlich unter den beobachteten ~4.840, von Easy
# nach Vorlage bestaetigt, kein geratener Wert.
NACHRICHT_BLOCK_GRENZE = 2000

# DER verankerte Fehlertext, wortgleich in beiden Druckstellen in push()
# unten verwendet (nicht nur behauptet -- siehe
# test_der_fehlschlag_ankertext_ist_festgenagelt) UND von
# push_zustellung_waechter.py importiert, um genau danach in den
# Actions-Logs der letzten Laeufe zu suchen. EIN Vorkommen dieser
# Zeichenkette, nicht zwei unabhaengig formulierte -- sonst koennte der
# Wortlaut hier und der Suchbegriff dort auseinanderlaufen, ohne dass es
# auffaellt, bis der Waechter schon ins Leere sucht.
FEHLSCHLAG_ANKERTEXT = "ntfy hat den Push abgelehnt:"

# ntfy-Prioritaeten: 1 = min, 2 = low, 3 = normal, 4 = hoch (loest auf dem
# iPhone die auffaellige Zustellung aus) -- die vier Stufen, die ntfys
# eigene fuenfstufige Skala (min/low/default/high/max) deckt, OHNE "max"
# (5): dieses Projekt kennt bislang keinen Anlass lauter als "high".
#
# "low" kam erst mit ntfy_relay.py (Auftrag 4 der Automatisierung vom
# 24.10.2026) dazu -- WIDERSPRUCH GEMELDET statt still uebergangen
# (Kriterium 2): der Auftrag verlangte die Wahl "min/low/default/high"
# als Workflow-Eingabe, aber diese Tabelle kannte "low" bisher nicht
# (push() haette mit KeyError abgebrochen). Rein additiv nachgetragen,
# an derselben Stelle in der ntfy-eigenen Skala (zwischen min und
# default) -- kein bestehender Aufrufer uebergibt "low", also aendert
# sich an keinem vorhandenen Push etwas.
#
# "min" ist seit Easys Produktentscheid vom 10.08.2026 die TRAGENDE
# Trennlinie dieses Moduls: Nachrichten, die sagen "alles in Ordnung",
# gehen ausschliesslich ueber diese Stufe raus. ntfy stellt sie ohne Ton
# und ohne Banner zu -- sie erscheinen nur in der Liste der App. Damit
# behaelt der klingelnde Kanal genau eine Bedeutung: es ist etwas kaputt.
PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4}

MISSING_TOPIC_BANNER = (
    "PUSH NICHT VERSCHICKT: Das Repository-Secret NTFY_TOPIC ist nicht "
    "gesetzt. Die Analyse ist davon unberuehrt gelaufen. Ohne dieses Secret "
    "gibt es KEINE Benachrichtigungen — weder fuer ein neues Monats-Ranking "
    "noch fuer einen Fehlschlag."
)


def _loud(message: str, *, titel: str = "NTFY_TOPIC fehlt", art: str = "warning") -> None:
    """Immer sichtbar: im Log UND als GitHub-Annotation."""
    bar = "=" * 72
    print(f"\n{bar}\n{message}\n{bar}\n", file=sys.stderr, flush=True)
    if os.environ.get("GITHUB_ACTIONS"):
        einzeilig = " ".join(message.split())
        print(f"::{art} title={titel}::{einzeilig}", flush=True)


# Unsichtbare Zeichen beim Namen nennen -- das sind die Faelle, die man
# sonst stundenlang sucht, weil man sie im Secret-Feld schlicht nicht sieht.
_UNSICHTBAR = {
    " ": "ein Leerzeichen",
    "\n": "ein Zeilenumbruch",
    "\r": "ein Wagenruecklauf",
    "\t": "ein Tabulator",
    "\v": "ein Vertikaltabulator",
    "\f": "ein Seitenvorschub",
    " ": "ein geschuetztes Leerzeichen (U+00A0)",
    "​": "ein Zeichen ohne Breite (U+200B)",
    "‌": "ein Zeichen ohne Breite (U+200C)",
    "‍": "ein Zeichen ohne Breite (U+200D)",
    "﻿": "eine Byte-Order-Mark (U+FEFF)",
}

_KATEGORIEN = {
    "Z": "ein Leerraum-Zeichen",
    "C": "ein unsichtbares Steuerzeichen",
    "P": "ein Satzzeichen",
    "S": "ein Symbol",
    "L": "ein Buchstabe ausserhalb A-Z",
    "N": "eine Ziffer ausserhalb 0-9",
    "M": "ein kombinierendes Zeichen",
}


def _zeichen_beschreiben(zeichen: str) -> str:
    """Ein verbotenes Zeichen benennen, OHNE es auszugeben.

    Unsichtbare Zeichen bekommen ihren Codepunkt genannt -- sie sind der
    haeufige Fall und tragen nichts vom Geheimnis. Sichtbare Zeichen werden
    nur ihrer Art nach beschrieben: der Hinweis reicht zum Finden, und das
    Thema selbst bleibt vollstaendig im Dunkeln.
    """
    if zeichen in _UNSICHTBAR:
        return _UNSICHTBAR[zeichen]
    kategorie = unicodedata.category(zeichen)
    if kategorie[0] in ("Z", "C"):
        return f"{_KATEGORIEN[kategorie[0]]} (U+{ord(zeichen):04X})"
    return _KATEGORIEN.get(kategorie[0], "ein unerlaubtes Zeichen")


def pruefe_topic(topic: str) -> str | None:
    """Das Thema pruefen. None = in Ordnung, sonst die Diagnose im Klartext.

    Die Diagnose enthaelt NIE das Thema selbst -- nur seine Laenge und
    Position und Art des ersten unerlaubten Zeichens. Ein Secret gehoert
    nicht ins Lauf-Protokoll, auch nicht bruchstueckweise.
    """
    if TOPIC_MUSTER.match(topic):
        return None
    for stelle, zeichen in enumerate(topic, start=1):
        if not re.match(r"[-_A-Za-z0-9]", zeichen):
            return (
                f"NTFY_TOPIC ungueltig: Zeichen an Position {stelle} ist "
                f"{_zeichen_beschreiben(zeichen)}. Laenge des Wertes: "
                f"{len(topic)} Zeichen. Erlaubt sind nur Buchstaben A-Z/a-z, "
                f"Ziffern, Bindestrich und Unterstrich (1 bis {TOPIC_MAX} "
                f"Zeichen). Haeufigste Ursache: ein Rest vom Kopieren am Ende "
                f"des Secrets. Abhilfe: Settings -> Secrets and variables -> "
                f"Actions -> NTFY_TOPIC neu setzen, ohne Leerzeichen und ohne "
                f"Zeilenumbruch."
            )
    # Alle Zeichen erlaubt -- dann kann es nur an der Laenge liegen.
    return (
        f"NTFY_TOPIC ungueltig: Der Wert ist {len(topic)} Zeichen lang, "
        f"erlaubt sind 1 bis {TOPIC_MAX}. Es wurde NICHTS verschickt."
    )


def _lies(antwort) -> bytes:
    """Den Koerper einer Antwort holen, ohne daran zu scheitern."""
    try:
        return antwort.read() or b""
    except Exception:  # noqa: BLE001 - ein unlesbarer Koerper darf nichts kippen
        return b""


def _antworttext(rohdaten: bytes, topic: str) -> str:
    """Den Antwortkoerper lesbar machen -- und das Thema darin schwaerzen.

    ntfy antwortet auf Fehler mit JSON wie
    {"code":40009,"http":400,"error":"invalid request: topic invalid"}.
    Der Grund steht also im Koerper; nur "HTTP 400" war zu stumm.
    """
    text = rohdaten.decode("utf-8", "replace").strip()
    try:
        daten = json.loads(text)
    except (ValueError, TypeError):
        daten = None
    if isinstance(daten, dict) and daten.get("error"):
        text = f"{daten['error']} (code {daten.get('code', '?')})"
    if topic:
        text = text.replace(topic, "<topic>")
    if len(text) > FEHLERTEXT_MAX:
        text = text[:FEHLERTEXT_MAX] + " …"
    return text or "(leere Antwort)"


def push(
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "",
    topic: str | None = None,
    opener=urllib.request.urlopen,
) -> bool:
    """Eine Nachricht schicken. True nur bei tatsaechlich verschicktem Push.

    Jeder abgelehnte Versandversuch (HTTPError ODER nicht-2xx-Status) wird
    mit FEHLSCHLAG_ANKERTEXT woertlich ins Log geschrieben (stderr) -- das
    ist die einzige Spur, die ein Fehlschlag hinterlaesst. Es gibt keine
    eigene Protokoll-Datei mehr: push_zustellung_waechter.py liest diese
    Zeile direkt aus den Actions-Logs der betroffenen Workflows, statt
    sich auf einen zusaetzlichen Schreibvorgang zu verlassen, der (siehe
    PR-Beschreibung) fuer die meisten Aufrufer ohnehin nie persistiert
    haette.
    """
    # .strip() auf BEIDEN Wegen: ein Secret-Feld nimmt beim Einfuegen gern
    # einen Zeilenumbruch mit, und der ist im Formular nicht zu sehen.
    roh = topic if topic is not None else os.environ.get("NTFY_TOPIC", "")
    topic = roh.strip()
    if not topic:
        _loud(MISSING_TOPIC_BANNER)
        return False

    # Erst pruefen, dann senden. Ein ungueltiges Thema wuerde ntfy ohnehin
    # mit HTTP 400 ablehnen -- dann aber erst nach dem Absenden und mit
    # einer Meldung, die nicht sagt, WAS am Thema falsch ist.
    diagnose = pruefe_topic(topic)
    if diagnose is not None:
        _loud(diagnose, titel="NTFY_TOPIC ungueltig", art="error")
        return False

    # Bewusst die JSON-Schnittstelle statt der Header-Schnittstelle:
    # HTTP-Kopfzeilen sind auf Latin-1 begrenzt, und die Titel enthalten
    # Gedankenstriche und Umlaute. Ueber JSON bleibt alles sauber UTF-8.
    payload = {
        "topic": topic,
        "title": title,
        "message": body,
        "priority": PRIORITIES[priority],
    }
    if tags:
        payload["tags"] = [t for t in tags.split(",") if t]
    request = urllib.request.Request(
        NTFY_BASE.rstrip("/"),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            status = getattr(response, "status", 200)
            ok = 200 <= status < 300
            koerper = b"" if ok else _lies(response)
    except urllib.error.HTTPError as exc:
        # DER Fall, der zaehlt: urlopen wirft bei 4xx/5xx. Der Grund steht
        # im Koerper der Antwort -- ohne ihn stand frueher nur "HTTP 400"
        # im Protokoll, und das half niemandem weiter.
        print(
            f"{FEHLSCHLAG_ANKERTEXT} HTTP {exc.code} — "
            f"{_antworttext(_lies(exc), topic)}",
            file=sys.stderr,
            flush=True,
        )
        return False
    except (urllib.error.URLError, OSError) as exc:
        print(f"ntfy nicht erreichbar: {exc}", file=sys.stderr, flush=True)
        return False
    if not ok:
        print(
            f"{FEHLSCHLAG_ANKERTEXT} HTTP {status} — "
            f"{_antworttext(koerper, topic)}",
            file=sys.stderr,
            flush=True,
        )
    return ok


def begrenze_bloecke(
    eintraege: list[tuple[str, str]], *, grenze: int = NACHRICHT_BLOCK_GRENZE,
) -> str:
    """Bloecke zu einem Text zusammenfuegen, dabei bei `grenze` Zeichen
    kappen -- NIE mitten in einem Block, sondern erst zwischen zwei
    Bloecken. Passt alles, ist das Ergebnis unveraendert (keine Kuerzung
    bei kurzen Nachrichten).

    `eintraege`: (Name, vollstaendiger Block-Text) je Element, Bloecke
    OHNE abschliessenden Zeilenumbruch. Was nicht mehr hineinpasst,
    verschwindet nicht spurlos: sein NAME steht -- nie nur die Anzahl --
    im abschliessenden Hinweis, auch wenn seine Details wegfallen. Passt
    nicht einmal der erste Block, bleibt die Liste der vollen Bloecke
    leer; alle Namen stehen dann vollstaendig im Hinweis.

    Deterministisch: dieselbe Liste in derselben Reihenfolge liefert
    immer denselben Schnitt -- keine Zufaelligkeit, kein Zeitstempel.
    Gemeinsame Stelle fuer alle drei Aufrufer (push_vertrag_gebrochen
    ueber tools/vertragstest.py:bericht(), push_konfluenz_treffer,
    push_agent_datumsformat_unklar) statt einer Kuerzung je Stelle --
    sonst haette jede ihre eigene, womoeglich abweichende Grenze.
    """
    bloecke: list[str] = []
    laenge = 0
    ausgelassen: list[str] = []
    for name, block in eintraege:
        if not ausgelassen and laenge + len(block) <= grenze:
            bloecke.append(block)
            laenge += len(block) + 2  # Leerzeile zwischen Bloecken mitgerechnet
        else:
            ausgelassen.append(name)
    if ausgelassen:
        bloecke.append(
            f"… und {len(ausgelassen)} weitere betroffen: "
            f"{', '.join(ausgelassen)}. Details im Actions-Log."
        )
    return "\n\n".join(bloecke)


def push_new_ranking(entries: list[dict], *, hinweise: list[str] | None = None, **kwargs) -> bool:
    """Push (1): neues Monats-Ranking, mit Top-Titel je Markt.

    entries: [{"markt": "USA", "stichtag": "2026-07-31", "top": "NVDA",
               "top_name": "NVIDIA", "score": 100.0}, ...]

    `hinweise` sind Einschraenkungen zu genau DIESEM Ranking -- heute: ein
    entfallener oder nur knapp bestandener Kursvergleich. Sie stehen
    bewusst in DIESER Nachricht und nicht in einer zweiten: die gute
    Nachricht ohne ihre Einschraenkung zu verschicken hiesse, die
    Einschraenkung zu verstecken.
    """
    if not entries:
        return False
    stichtag = entries[0]["stichtag"]
    lines = [f"Neues Monats-Ranking, Stichtag {stichtag}.", ""]
    for entry in entries:
        lines.append(
            f"{entry['markt']}: {entry['top']} — {entry['top_name']} "
            f"(Score {entry['score']:.1f})"
        )
    if hinweise:
        lines.append("")
        lines.extend(hinweise)
    lines += [
        "",
        "Rangfolge bleibt bis zum naechsten Stichtag eingefroren.",
        "Keine Einzelaktien-Prognose — Portfolio-Statistik.",
    ]
    return push(
        "Momentum-Report: neues Monats-Ranking",
        "\n".join(lines),
        priority="default",
        tags="chart_with_upwards_trend",
        **kwargs,
    )


def push_data_conflict(detail: str, **kwargs) -> bool:
    """Push (2a): nur der Commit-Schritt ist rot. Ohne Sirene."""
    return push(
        "Daten-Push-Konflikt — Analyse lief fehlerfrei",
        (
            "Die Analyse ist vollstaendig und fehlerfrei durchgelaufen. "
            "Nur das Zurueckschreiben der Ergebnisse ins Repository hat nicht "
            "geklappt.\n\n"
            f"{detail}\n\n"
            "Die Seite zeigt weiterhin den letzten erfolgreich "
            "geschriebenen Stand. Der naechste Lauf schreibt erneut."
        ),
        priority="default",
        tags="arrows_counterclockwise",
        **kwargs,
    )


def push_run_failed(detail: str, **kwargs) -> bool:
    """Push (2b): die Analyse selbst ist rot. Mit Sirene, hohe Prioritaet."""
    return push(
        "Lauf fehlgeschlagen",
        (
            "Der Momentum-Lauf ist NICHT durchgelaufen. Es wurde bewusst "
            "nichts veroeffentlicht — lieber kein Stand als ein falscher.\n\n"
            f"{detail}"
        ),
        priority="high",
        tags="rotating_light",
        **kwargs,
    )


def push_lauf_ueberfaellig(grund: str, **kwargs) -> bool:
    """Push (4): der Totmannschalter hat angeschlagen (siehe waechter.py).

    Das ist die EINE Nachricht, die kein Lauf je selbst schicken kann:
    sie sagt, dass der Lauf gar nicht mehr stattfindet. Deshalb kommt sie
    aus einem eigenen, unabhaengigen Workflow -- und deshalb mit Sirene:
    ohne diesen Push wuerde der Stillstand erst auffallen, wenn jemand
    zufaellig auf die Seite schaut.
    """
    return push(
        "Momentum-Lauf ueberfaellig",
        (
            "Der werktaegliche Momentum-Lauf hat laenger nicht geschrieben "
            "als jede normale Luecke erklaert.\n\n"
            f"{grund}\n\n"
            "Die Seite friert derweil auf dem letzten guten Stand ein. "
            "Nachsehen: Actions -> Momentum-Lauf (laeuft der Zeitplan "
            "noch? Ist der Workflow deaktiviert?)."
        ),
        priority="high",
        tags="rotating_light",
        **kwargs,
    )


def push_waechter_ok(stand: str, **kwargs) -> bool:
    """Push (6): der Waechter hat nachgesehen, und es ist alles in Ordnung.

    LAUTLOS, und das ist der ganze Entwurf: Prioritaet "min" heisst bei
    ntfy ohne Ton und ohne Banner -- die Nachricht erscheint nur in der
    Liste der App. Wer wissen will, ob gestern jemand nachgesehen hat,
    scrollt und sieht es. Wer nicht hinschaut, wird nicht gestoert.

    WARUM DAS KEIN HERZSCHLAG IM SINNE DES BANNS IST (Easys
    Produktentscheid vom 10.08.2026): Der Bann richtet sich gegen
    Nachrichten, die den ALARMKANAL abstumpfen -- gegen das woechentliche
    "alles ok" mit Ton, das man nach vier Wochen wegwischt, ohne
    hinzusehen, und das am Tag des echten Alarms genauso weggewischt wird.
    Diese Nachricht kann das nicht: sie klingelt nie. Die Trennung laeuft
    ab jetzt ueber die PRIORITAETSSTUFE, nicht mehr ueber das Schweigen.

    Der Alarm-Pfad bleibt davon unberuehrt -- gleiche Prioritaet, gleicher
    Ton, gleicher Text wie bisher (siehe push_lauf_ueberfaellig).
    """
    return push(
        "✅ Wächter: alles ok",
        (
            f"{stand}\n\n"
            "Diese Nachricht kommt lautlos und sagt nur, dass nachgesehen "
            "wurde. Klingelt es, ist etwas kaputt — dann kommt eine andere "
            "Nachricht."
        ),
        priority="min",
        **kwargs,
    )


def push_handover_pflege_faellig(text: str, **kwargs) -> bool:
    """Push (9): der Doku-Waechter (siehe handover_waechter.py) hat gesehen,
    dass SESSION_HANDOVER.md gegenueber dem PR-Stand zu weit zurueckliegt --
    oder konnte das nicht ermitteln.

    LAUTLOS wie push_waechter_ok, und aus demselben Grund: das ist eine
    Erinnerung, kein Alarm. Die eigentliche Pflege bleibt ein bewusst
    angestossener, geprüfter PR (siehe SESSION_HANDOVER.md selbst, §2/§10)
    -- dieser Push ersetzt nur das Erinnern daran, nicht die Pruefung.
    Ein klingelnder Push wuerde eine Dokumentations-Rueckstands-Meldung auf
    dieselbe Stufe wie "der Lauf schreibt nicht mehr" stellen, und das ist
    sie nicht.
    """
    return push(
        "📋 Handover-Wächter",
        (
            f"{text}\n\n"
            "Diese Nachricht kommt lautlos. Die eigentliche Pflege ist ein "
            "eigener, geprüfter PR -- dieser Push ersetzt nur das Erinnern "
            "daran."
        ),
        priority="min",
        **kwargs,
    )


def push_wiedervorlage_faellig(text: str, **kwargs) -> bool:
    """Push (15): der Wiedervorlagen-Wächter (siehe
    wiedervorlagen_waechter.py) hat mindestens eine Zeile aus §3
    ("Wiedervorlagen") von SESSION_HANDOVER.md gesehen, die heute faellig
    oder zur woechentlichen Erinnerung ueberfaellig ist -- oder konnte
    das nicht ermitteln.

    LAUTLOS wie push_pr_verwaist/push_handover_pflege_faellig, aus
    demselben Grund: eine Erinnerung an einen selbst gesetzten Termin,
    kein Alarm. Das eigentliche Nachsehen/Erledigen bleibt Easys
    Entscheidung -- dieser Push ersetzt nur das Erinnern daran.
    """
    return push(
        "📅 Wiedervorlagen-Wächter",
        (
            f"{text}\n\n"
            "Diese Nachricht kommt lautlos. Das eigentliche Nachsehen/"
            "Erledigen bleibt Easys Entscheidung -- dieser Push ersetzt "
            "nur das Erinnern daran."
        ),
        priority="min",
        **kwargs,
    )


def push_pr_verwaist(text: str, **kwargs) -> bool:
    """Push (10): der PR-Verwaisungs-Waechter (siehe
    pr_verwaisung_waechter.py) hat einen oder mehrere offene PRs gesehen,
    die laenger als die Schwelle unangetastet liegen -- oder konnte das
    nicht ermitteln.

    LAUTLOS wie push_waechter_ok/push_handover_pflege_faellig, aus
    demselben Grund: eine Erinnerung, kein Alarm. Das eigentliche Mergen/
    Kommentieren bleibt Easys bewusste Entscheidung -- dieser Push
    ersetzt nur das Erinnern daran.
    """
    return push(
        "🕸️ PR-Verwaisungs-Wächter",
        (
            f"{text}\n\n"
            "Diese Nachricht kommt lautlos. Das eigentliche Nachsehen/"
            "Mergen bleibt Easys Entscheidung -- dieser Push ersetzt nur "
            "das Erinnern daran."
        ),
        priority="min",
        **kwargs,
    )


def push_vertrag_gebrochen(bericht: str, **kwargs) -> bool:
    """Push (5): mindestens eine Fremdquelle haelt ihre Form nicht mehr.

    EIN Push mit allen Bruechen als Liste, nicht einer je Bruch: verhagelt
    ein Anbieter mehrere Dateien gleichzeitig, ist das EIN Ereignis. Ein
    Push-Gewitter wuerde nur dazu erziehen, sie wegzuwischen.

    Prioritaet bewusst "default", nicht "high": Es ist noch nichts kaputt.
    Es ist eine Ankuendigung mit Vorlauf -- genau dafuer laeuft der Test
    im Fenster vor dem Stichtag und nicht an ihm.
    """
    return push(
        "Vertragstest: Fremdquelle haelt ihre Form nicht mehr",
        bericht,
        priority="default",
        tags="warning",
        **kwargs,
    )


def push_test(**kwargs) -> bool:
    """Push (3): Verdrahtungsprobe. Leise, ohne jede Aussage ueber Kurse.

    Sie geht durch DENSELBEN push() wie jeder echte Push -- gleiche
    Schnittstelle, gleiche Thema-Pruefung, gleiche Fehlerbehandlung. Ein
    eigener Sendeweg waere wertlos: er wuerde beweisen, dass der EIGENE
    Sendeweg funktioniert, und genau das ist nicht die Frage.

    Ausgeloest wird sie ausschliesslich von Hand ueber das Eingabefeld
    "testpush" des Workflows. Es gibt keinen Zeitplan und keine Bedingung,
    unter der sie von selbst kaeme -- ein Herzschlag-Push ist das also
    ausdruecklich nicht.
    """
    return push(
        "Momentum: Push-Verdrahtung ok",
        (
            "Diese Nachricht ist eine Probe. Sie wurde von Hand ueber das "
            "Feld 'testpush' des Momentum-Laufs ausgeloest und sagt NICHTS "
            "ueber Kurse, Ranking oder Marktlage.\n\n"
            "Kommt sie an, ist die Kette Lauf -> ntfy -> Geraet in Ordnung."
        ),
        priority="default",
        tags="white_check_mark",
        **kwargs,
    )


def push_konfluenz_treffer(treffer: list[dict], **kwargs) -> bool:
    """Push (7): mindestens ein NEUER Konfluenz-Treffer (siehe konfluenz.py).

    Ein Titel steht jetzt GLEICHZEITIG im Momentum-Top-5 und bei Elliott
    als Long-Kandidat, war das aber beim letzten Lauf noch nicht. EIN Push
    mit allen neuen Treffern als Liste, nicht einer je Treffer -- treten
    mehrere gleichzeitig auf, ist das EIN Ereignis (siehe
    push_vertrag_gebrochen).

    Ein bereits bekannter, weiterhin bestehender Treffer erzeugt NIE
    erneut einen Push -- das entscheidet konfluenz.neue_konfluenz_treffer,
    nicht diese Funktion. Ohne diese Trennung gaebe es bei jedem Lauf
    denselben Alarm erneut (Ermuedungseffekt, Easys ausdrueckliche
    Vorgabe).

    Prioritaet "default": eine Beobachtung, kein Fehlschlag -- keine
    Sirene.

    Die Zeilen je Treffer laufen durch begrenze_bloecke() -- bei vielen
    gleichzeitigen Treffern sonst dasselbe Laengenrisiko wie bei
    push_vertrag_gebrochen (siehe NACHRICHT_BLOCK_GRENZE).
    """
    if not treffer:
        return False
    eintraege = []
    for t in treffer:
        momentum = (
            f"{t['momentum_score']:.1f}" if t.get("momentum_score") is not None else "—"
        )
        elliott = (
            f"{t['elliott_score']:.1f}" if t.get("elliott_score") is not None else "—"
        )
        eintraege.append((
            f"{t['markt_name']}: {t['ticker']}",
            f"{t['markt_name']}: {t['ticker']} — Momentum Rang "
            f"{t['momentum_rang']} (Score {momentum}), Elliott-Score {elliott}",
        ))
    lines = [
        f"{len(treffer)} neue{'r' if len(treffer) == 1 else ''} "
        f"Konfluenz-Treffer{'' if len(treffer) == 1 else ''}:",
        "",
        begrenze_bloecke(eintraege),
    ]
    lines += [
        "",
        "Momentum und Elliott messen Verschiedenes — eine Ueberschneidung "
        "ist ein Zufall zweier Verfahren, kein doppelter Beleg.",
    ]
    return push(
        "Momentum-Report: neuer Konfluenz-Treffer",
        "\n".join(lines),
        priority="default",
        tags="link",
        **kwargs,
    )


def push_agent_datumsformat_unklar(befunde: list[dict], **kwargs) -> bool:
    """Push (8): der Reparatur-Agent (Stufe 3) hat einen Datumsformat-Bruch
    gesehen, konnte die Vorspann-Zeile(n) aber NICHT zweifelsfrei einem
    Tag/Monat/Jahr zuordnen (siehe tools/agent_datumsformat.py).

    Das ist die "bei jeder Unsicherheit melden statt oeffnen"-Vorgabe aus
    dem Auftrag: KEIN PR entsteht, nur diese Meldung, mit der rohen
    Zeile(n) woertlich -- Easy soll selbst nachsehen, nicht dem Agenten
    eine geratene Uebersetzung abnehmen.

    Prioritaet "default": derselbe rote Vertragstest-Lauf hat den Bruch
    bereits per push_vertrag_gebrochen gemeldet, das hier ist eine
    Ergaenzung ("und der Agent konnte auch nicht helfen"), keine zweite
    Sirene fuer dasselbe Ereignis.

    Die Bloecke je Quelle laufen durch begrenze_bloecke() -- bei vielen
    gleichzeitig unklaren Quellen sonst dasselbe Laengenrisiko wie bei
    push_vertrag_gebrochen (siehe NACHRICHT_BLOCK_GRENZE).
    """
    if not befunde:
        return False
    eintraege = []
    for b in befunde:
        block_zeilen = [f"* {b['quelle']}"]
        for zeile in b["rohzeilen"]:
            block_zeilen.append(f"    {zeile!r}")
        eintraege.append((b["quelle"], "\n".join(block_zeilen)))
    lines = [
        f"Reparatur-Agent (Datumsformat): {len(befunde)} Quelle(n) "
        f"unklar, kein PR-Vorschlag.",
        "",
        begrenze_bloecke(eintraege),
    ]
    lines += [
        "",
        "Keine Zeile liess sich zweifelsfrei einem Tag/Monat/Jahr "
        "zuordnen — lieber nichts vorschlagen als geraten.",
    ]
    return push(
        "Momentum-Report: Datumsformat unklar, kein Agent-Vorschlag",
        "\n".join(lines),
        priority="default",
        tags="question",
        **kwargs,
    )


def push_ntfy_fehlschlaege_woche(text: str, **kwargs) -> bool:
    """Push (11): push_zustellung_waechter.py hat FEHLSCHLAG_ANKERTEXT in
    den Actions-Logs der letzten Laeufe mindestens eines ueberwachten
    Workflows gefunden (letzte FENSTER_TAGE_PRUEFUNG Tage, siehe dort).

    Nimmt wie push_pr_verwaist/push_handover_pflege_faellig einen bereits
    fertig formatierten Text entgegen -- das Zaehlen und Formatieren
    (je PUSH-TYP, nicht je Fehlschlag) ist Sache des Aufrufers
    (push_zustellung_waechter.stand_text()), nicht dieser Huelle.

    BEWUSST KURZ (Auftrag: "damit er nicht selbst am gerade erst
    behobenen Laengenproblem scheitern kann"): der Aufrufer zaehlt je
    PUSH-TYP ("Typ A (×2)"), nicht je Einzel-Fehlschlag -- bei N
    Fehlschlaegen desselben Typs waechst die Nachricht NICHT mit N,
    sondern bleibt bei einer Zeile pro Typ. Damit braucht es keine
    begrenze_bloecke()-Haertung: die Nachricht kann durch die Bauart gar
    nicht in die Groessenordnung wachsen, die am 25.-30.09.2026 schon
    bei FUENF Elementen scheiterte.

    Prioritaet "default" (ein tatsaechlich schon eingetretener
    Fehlschlag, keine blosse Beobachtung wie push_zeitversatz_beobachtet)
    -- aber keine Sirene, dieselbe Abstufung wie push_vertrag_gebrochen.

    SELBSTBEZUEGLICHE GRENZE, ehrlich benannt (wie bei allen Waechtern
    dieses Projekts): meldet ausgerechnet DIESER Push ntfy-Zustellungs-
    probleme per ntfy, kann er am selben Problem scheitern wie die
    Pushes, die er meldet. Dagegen gibt es hier keine Abhilfe -- derselbe
    blinde Fleck wie beim Totmannschalter gegenueber einem Ausfall von
    GitHub Actions selbst (siehe waechter.py).
    """
    return push(
        "Momentum-Report: ntfy-Zustellung fehlgeschlagen",
        text,
        priority="default",
        tags="warning",
        **kwargs,
    )


def push_zeitversatz_beobachtet(text: str, **kwargs) -> bool:
    """Push (12): lauf_zeitversatz_waechter.py hat unter den letzten
    ANZAHL_LETZTE_LAEUFE Stichtag-Laeufen mindestens einen gefunden, der
    mehr als SCHWELLE_STUNDEN Stunden nach dem nominellen Cron-Zeitpunkt
    (21:45 UTC) gestartet ist.

    Nimmt wie push_waechter_ok einen bereits fertig formatierten Text
    entgegen. LAUTLOS (Prioritaet "min", wie push_waechter_ok): reine
    Beobachtung ohne Handlungsaufforderung (siehe
    lauf_zeitversatz_waechter.py) -- noch ist nichts kaputt, nur spaeter
    als nominell.
    """
    return push("Momentum-Report: Scheduler-Verzoegerung beobachtet", text, priority="min", **kwargs)


def push_datenabdeckung_warnung(text: str, **kwargs) -> bool:
    """Push (14): datenabdeckung_waechter.py hat mindestens eines seiner
    vier Signale (Kursabruf/Kursvergleich je Markt, Universum-Alter,
    Sektor-Abdeckung) im UEBERGANG gesund->Warnung gefunden ODER eine
    woechentliche Erinnerung bei anhaltender Warnung ist faellig -- oder
    konnte die Datenlage selbst nicht ermitteln.

    Nimmt wie push_waechter_ok/push_pr_verwaist einen bereits fertig
    formatierten, ueber begrenze_bloecke() gebuendelten Text entgegen.

    Prioritaet "default", Tag "warning" (wie push_vertrag_gebrochen/
    push_split_verdacht): eine echte Daten-Luecke, aber noch keine
    Sirene -- anders als push_waechter_ok/push_zeitversatz_beobachtet
    (Prioritaet min) kommt diese Nachricht NICHT bei jedem Lauf, sondern
    ausschliesslich bei Warnung (siehe Modul-Docstring, "ZUSTANDSLOSE
    UEBERGANGSERKENNUNG") -- sie darf deshalb auffallen.
    """
    return push(
        "Momentum-Report: Daten-Abdeckung",
        text,
        priority="default",
        tags="warning",
        **kwargs,
    )


def push_waechter_agent_stumm(text: str, **kwargs) -> bool:
    """Push (16): agenten_kontrolle.py hat in den letzten FENSTER_STUNDEN
    (48) keinen erfolgreichen ntfy_relay.yml-Lauf gefunden, dessen Titel
    mit "ntfy: Momentum-Waechter" beginnt -- der geplante Waechter-Agent
    (Auftrag 5 der Automatisierung vom 24.10.2026) hat sich damit laenger
    nicht gemeldet, als seine eigene taegliche Kadenz erklaert.

    Wie push_run_failed/push_lauf_ueberfaellig MIT Sirene (Prioritaet
    "high", Tag "rotating_light"): das ist kein woechentlicher
    Lebenszeichen-Push wie push_waechter_ok, sondern genau das Gegenteil
    -- sie meldet sich AUSSCHLIESSLICH, wenn das Lebenszeichen AUSBLEIBT,
    nie bei jedem Lauf der Agenten-Kontrolle (siehe deren Modul-
    Docstring, FAIL-SOFT fuer den technischen Fehlerfall, der bewusst
    GAR KEINEN Push ausloest).
    """
    return push(
        "Momentum-Report: Wächter-Agent stumm",
        text,
        priority="high",
        tags="rotating_light",
        **kwargs,
    )


def push_split_verdacht(eintraege: list[tuple[str, str]], **kwargs) -> bool:
    """Push (13): split_waechter.py hat mindestens einen Titel gefunden, dessen
    Tages-Kursreihe (dieselbe, mit der momentum_12_1/high_52w_ratio rechnen)
    eine Naht mit einem split-verdaechtigen Kurssprung traegt -- vermutlich
    eine noch nicht nachbereinigte Vorgeschichte nach einem Aktiensplit
    (siehe split_waechter.py, Vorfall MNST US 2026-08).

    EIN Push mit allen Funden als Liste, nicht einer je Fund -- derselbe
    Grund wie bei push_vertrag_gebrochen/push_konfluenz_treffer: treten
    mehrere Titel gleichzeitig auf, ist das EIN Ereignis.

    Prioritaet bewusst "default", nicht "high": nichts ist kaputt, es ist
    ein Verdacht zum Nachsehen, keine Sirene.

    `eintraege` sind bereits fertige (Ticker, Block-Text)-Paare von
    split_waechter._ntfy_block() -- diese Huelle formatiert nur noch den
    Rahmen und ruft begrenze_bloecke() (siehe NACHRICHT_BLOCK_GRENZE).
    """
    if not eintraege:
        return False
    lines = [
        f"{len(eintraege)} Titel mit split-verdaechtigem Kurssprung in der "
        f"Tagesreihe:",
        "",
        begrenze_bloecke(eintraege),
    ]
    return push(
        "Momentum-Report: Split-Verdacht in Kursreihe",
        "\n".join(lines),
        priority="default",
        tags="warning",
        **kwargs,
    )


def push_stichtag_zurueckgehalten(markt_name: str, grund: str, **kwargs) -> bool:
    """Push (17): R3 der Stichtags-Pruefung V2 (ranking.zurueckhaltungsgrund,
    SESSION_HANDOVER.md §4 Punkt 16) -- ein Monat ist am dritten Werktag
    nach seinem Kalender-Monatsende immer noch zurueckgehalten (Index- oder
    Titel-Luecke, laenger als jeder bekannte Yahoo-Verzug je gedauert hat).

    BEWUSST NICHT push_run_failed: dessen fester Text ("Es wurde bewusst
    nichts veroeffentlicht") waere hier FALSCH -- der andere Markt kann im
    selben Lauf ganz normal eingefroren worden sein, und genau das soll
    dieser Push nicht verschleiern (siehe Mini-Stopp-Erwaegung im PR-Text:
    der bestehende Fehler-Push passt wortlich nicht, nur Prioritaet/Tag
    werden von ihm uebernommen). Mit Sirene wie push_run_failed/
    push_lauf_ueberfaellig: eine seit drei Werktagen offene Luecke ist kein
    stiller Fall mehr.
    """
    return push(
        "Momentum-Report: Stichtag zurueckgehalten",
        (
            f"{markt_name}: der Monats-Stichtag ist seit mindestens drei "
            "Werktagen nach Monatsende weiterhin zurueckgehalten -- laenger "
            "als jeder bisher beobachtete Verzug.\n\n"
            f"{grund}\n\n"
            "Ein anderer Markt im selben Lauf ist davon unberuehrt und "
            "normal weitergelaufen."
        ),
        priority="high",
        tags="rotating_light",
        **kwargs,
    )

"""Hygiene der vier Workflow-Dateien -- gemessen, nicht behauptet.

Drei Eigenschaften, die beim Bauen leicht verrutschen und die niemandem
auffallen, solange alles gutgeht:

  1. Jeder Job hat einen Zeit-Deckel. Ohne ihn laeuft ein haengender Abruf
     bis zum GitHub-Standard von sechs Stunden weiter.
  2. Die Test-Werkzeuge sind festgenagelt -- aus demselben Grund wie die
     Datenbibliotheken. Ein unbemerkter playwright-Sprung wuerde still
     aendern, was "passt auf 390 px" ueberhaupt misst.
  3. Die Frischepruefung deckt ALLE Seiten ab, die `build_pages` erzeugt.
     Als die Konfluenz-Seite dazukam (#14), tat sie das nicht -- eine
     Aenderung an `render_konfluenz()` mit veralteter Seite waere
     durchgerutscht.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOW_ORDNER = Path(".github/workflows")
ALLE = sorted(WORKFLOW_ORDNER.glob("*.yml"))
TESTS_YML = WORKFLOW_ORDNER / "tests.yml"
DEV_ANFORDERUNGEN = Path("requirements-dev.txt")


def test_es_gibt_die_erwarteten_workflows():
    assert {p.name for p in ALLE} == {
        "lauf.yml", "universum.yml", "tests.yml", "datenquelle.yml",
        # Der Totmannschalter (siehe waechter.py) -- er meldet das
        # Ausbleiben des Laufs, das kein Lauf selbst melden kann.
        "waechter.yml",
        # Der Vertragstest (siehe tools/vertragstest.py) -- er fragt im
        # Fenster vor dem Stichtag, ob die Fremdquellen noch ihre Form
        # halten.
        "vertrag.yml",
        # Der Doku-Waechter (siehe handover_waechter.py) -- er meldet,
        # wenn SESSION_HANDOVER.md gegenueber dem PR-Stand zu weit
        # zurueckliegt, das kein Commit auf die Datei selbst melden kann.
        "handover_waechter.yml",
        # Der PR-Verwaisungs-Waechter (siehe pr_verwaisung_waechter.py) --
        # er meldet offene PRs, die laenger als die Schwelle unangetastet
        # liegen, das kein PR selbst melden kann.
        "pr_verwaisung_waechter.yml",
        # Der Push-Zustellungs-Waechter (siehe push_zustellung_waechter.py)
        # -- er durchsucht die Actions-Logs mehrerer Workflows nach
        # fehlgeschlagenen ntfy-Versandversuchen, die sich sonst nie von
        # selbst zeigen.
        "push_zustellung_waechter.yml",
        # Der Lauf-Zeitversatz-Waechter (siehe lauf_zeitversatz_waechter.py)
        # -- er meldet, wenn juengste lauf.yml-Laeufe deutlich spaeter als
        # der nominelle Cron-Zeitpunkt (21:45 UTC) gestartet sind (PR #53).
        "lauf_zeitversatz_waechter.yml",
        # Der Daten-Abdeckungs-Waechter (siehe datenabdeckung_waechter.py)
        # -- er meldet, wenn eine Fremdquelle (Kursabruf, iShares-
        # Kursvergleich) ohne Fehler, aber leer antwortet, oder wenn die
        # Universum-Dateien zu weit veralten/Sektoren fehlen, das kein
        # gewoehnlicher Lauf selbst melden kann.
        "datenabdeckung_waechter.yml",
        # ntfy-Relay (siehe ntfy_relay.py) -- leitet Text an die
        # bestehende notify.push() weiter, nur per Hand ausgeloest, damit
        # spaetere geplante Agenten (Auftrag 5) melden koennen, ohne das
        # ntfy-Topic selbst zu kennen (Auftrag 4 der Automatisierung vom
        # 24.10.2026).
        "ntfy_relay.yml",
        # Der Wiedervorlagen-Waechter (siehe wiedervorlagen_waechter.py)
        # -- er liest §3 von SESSION_HANDOVER.md und meldet faellige/
        # ueberfaellige Wiedervorlagen, das keine Zeile selbst melden
        # kann (Auftrag 2 der Automatisierung vom 24.10.2026).
        "wiedervorlagen_waechter.yml",
        # Die Schutz-Sperre (siehe schutz_sperre.py) -- ein PR-Check, der
        # rot wird, wenn ein PR eine geschuetzte Zone (Score/Ranking/
        # Stichtag/Konfluenz-Entscheidung/geschuetzte Daten/Golden-Tests/
        # Selbstschutz) ohne gueltige Freigabe beruehrt (Auftrag 3 der
        # Automatisierung vom 24.10.2026). Baut NUR den Check, keinen
        # Merge-Workflow.
        "schutz_sperre.yml",
        # Die Agenten-Kontrolle (siehe agenten_kontrolle.py) -- sie
        # meldet, wenn sich der geplante Waechter-Agent (Auftrag 5) seit
        # ueber 48 Std. nicht mehr per ntfy_relay.yml gemeldet hat, das
        # kein einzelner Agenten-Lauf selbst melden kann.
        "agenten_kontrolle.yml",
        # Wegwerf-Pruefung 52W-Kursbasis (tools/pruef_52w_kursbasis.py) --
        # nur per Hand, schreibt nichts; wird nach dem einen Lauf per
        # Rueckbau-PR samt Skript wieder entfernt (SESSION_HANDOVER.md §4
        # Punkt 20).
        "pruef_52w_kursbasis.yml",
    }


@pytest.mark.parametrize("pfad", ALLE, ids=lambda p: p.name)
def test_jeder_job_hat_einen_zeitdeckel(pfad):
    daten = yaml.safe_load(pfad.read_text(encoding="utf-8"))
    for name, job in daten["jobs"].items():
        deckel = job.get("timeout-minutes")
        assert deckel is not None, f"{pfad.name}/{name} ohne timeout-minutes"
        # Ein Deckel, der groesser ist als der GitHub-Standard, waere keiner.
        assert 1 <= deckel <= 60, f"{pfad.name}/{name}: {deckel} min ist kein Deckel"


def test_die_test_werkzeuge_sind_festgenagelt():
    zeilen = [
        z.strip()
        for z in DEV_ANFORDERUNGEN.read_text(encoding="utf-8").splitlines()
        if z.strip() and not z.strip().startswith("#")
    ]
    assert zeilen, "requirements-dev.txt ist leer"
    for zeile in zeilen:
        assert "==" in zeile, f"nicht festgenagelt: {zeile}"
    namen = {re.split(r"[=<>!\[]", z, 1)[0].lower() for z in zeilen}
    # Genau die drei, die die Tests brauchen -- pytest, das YAML-Lesen der
    # Workflow-Tests und der Browser der 390-px-Messung.
    assert namen == {"pytest", "pyyaml", "playwright"}


def test_die_ci_installiert_nichts_ungepinntes():
    text = TESTS_YML.read_text(encoding="utf-8")
    assert "-r requirements-dev.txt" in text
    # Jede pip-install-Zeile muss aus einer Anforderungsdatei speisen; ein
    # nackter Paketname waere wieder eine unversionierte Quelle.
    for zeile in text.splitlines():
        blank = zeile.strip()
        if blank.startswith("pip install") and "--upgrade pip" not in blank:
            assert "-r " in blank, f"ungepinnte Installation: {blank}"


def test_die_frischepruefung_deckt_alle_erzeugten_seiten_ab():
    """Was `build_pages` schreibt, muss die CI auch pruefen."""
    quelle = Path("src/momentum/build_pages.py").read_text(encoding="utf-8")
    erzeugt = set(re.findall(r'DOCS_DIR / "([\w.-]+\.html)"', quelle))
    assert erzeugt, "keine erzeugten Seiten gefunden -- Muster passt nicht mehr"

    text = TESTS_YML.read_text(encoding="utf-8")
    for seite in erzeugt:
        if seite in ("index.html", "evaluation.html", "konfluenz.html"):
            # Alle drei tragen echte Lauf-Daten (Ranking, Monats-
            # Rueckblicke bzw. seit der Historie-Sektion die Konfluenz-
            # Treffer aus data/konfluenz_historie.json) und werden von
            # build_pages nur angelegt, wenn es sie noch nicht gibt. Sie
            # duerfen und koennen hier nicht auf Frische geprueft werden.
            continue
        assert f"docs/{seite}" in text, f"docs/{seite} fehlt in der Frischepruefung"

"""Push-Verhalten — inklusive der ehrlichen Trennung der Fehlerfaelle.

Der springende Punkt: ein fehlendes NTFY_TOPIC ist NIE ein stiller
Rueckfall. Es steht als deutliche Zeile im Lauf-Log.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from momentum import notify


def _payload(request) -> dict:
    """Der Nutzinhalt geht als UTF-8-JSON raus, nicht als HTTP-Kopfzeile."""
    return json.loads(request.data.decode("utf-8"))


class _Antwort:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _sammler(gesammelt):
    def opener(request, timeout=None):
        gesammelt.append(request)
        return _Antwort()

    return opener


def test_fehlendes_secret_wird_laut_gemeldet_und_nicht_verschluckt(monkeypatch, capsys):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    ergebnis = notify.push("Titel", "Text")
    ausgabe = capsys.readouterr()
    assert ergebnis is False
    assert "NTFY_TOPIC" in ausgabe.err
    assert "PUSH NICHT VERSCHICKT" in ausgabe.err
    assert "=" * 72 in ausgabe.err


def test_fehlendes_secret_erzeugt_eine_github_warnung(monkeypatch, capsys):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    notify.push("Titel", "Text")
    ausgabe = capsys.readouterr()
    assert "::warning title=NTFY_TOPIC fehlt::" in ausgabe.out


def test_neues_ranking_nennt_top_titel_je_markt():
    gesammelt = []
    ok = notify.push_new_ranking(
        [
            {
                "markt": "USA",
                "stichtag": "2026-07-31",
                "top": "NVDA",
                "top_name": "NVIDIA Corp.",
                "score": 100.0,
            },
            {
                "markt": "Deutschland",
                "stichtag": "2026-07-31",
                "top": "SAP.DE",
                "top_name": "SAP SE",
                "score": 98.4,
            },
        ],
        topic="test-topic",
        opener=_sammler(gesammelt),
    )
    assert ok is True
    nachricht = _payload(gesammelt[0])
    body = nachricht["message"]
    assert "Stichtag 2026-07-31" in body
    assert "USA: NVDA — NVIDIA Corp. (Score 100.0)" in body
    assert "Deutschland: SAP.DE — SAP SE (Score 98.4)" in body
    assert "eingefroren" in body
    assert nachricht["priority"] == 3
    assert nachricht["title"] == "Momentum-Report: neues Monats-Ranking"


def test_datenpush_konflikt_ohne_sirene_und_ohne_hohe_prioritaet():
    gesammelt = []
    notify.push_data_conflict(
        "git push abgelehnt (non-fast-forward)", topic="t", opener=_sammler(gesammelt)
    )
    nachricht = _payload(gesammelt[0])
    assert nachricht["title"] == "Daten-Push-Konflikt — Analyse lief fehlerfrei"
    assert nachricht["priority"] == 3
    assert "rotating_light" not in nachricht["tags"]
    assert "fehlerfrei durchgelaufen" in nachricht["message"]


def test_lauf_fehlgeschlagen_mit_sirene_und_hoher_prioritaet():
    gesammelt = []
    notify.push_run_failed("Kursquelle nicht erreichbar", topic="t", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert nachricht["title"] == "Lauf fehlgeschlagen"
    assert nachricht["priority"] == 4
    assert nachricht["tags"] == ["rotating_light"]
    assert "bewusst nichts veroeffentlicht" in nachricht["message"]


def test_die_beiden_fehlerfaelle_sind_klar_unterscheidbar():
    gesammelt = []
    notify.push_data_conflict("x", topic="t", opener=_sammler(gesammelt))
    notify.push_run_failed("y", topic="t", opener=_sammler(gesammelt))
    nachrichten = [_payload(r) for r in gesammelt]
    assert nachrichten[0]["title"] != nachrichten[1]["title"]
    assert [n["priority"] for n in nachrichten] == [3, 4]
    assert "Analyse lief fehlerfrei" in nachrichten[0]["title"]
    assert nachrichten[1]["title"] == "Lauf fehlgeschlagen"


def test_konfluenz_treffer_ohne_liste_verschickt_nichts():
    gesammelt = []
    ergebnis = notify.push_konfluenz_treffer([], topic="t", opener=_sammler(gesammelt))
    assert ergebnis is False
    assert gesammelt == []


def test_konfluenz_treffer_nennt_ticker_markt_und_beide_scores():
    treffer = [{
        "ticker": "NVDA", "markt": "us", "markt_name": "USA",
        "momentum_rang": 2, "momentum_score": 96.3, "elliott_score": 61.2,
    }]
    gesammelt = []
    notify.push_konfluenz_treffer(treffer, topic="t", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert nachricht["title"] == "Momentum-Report: neuer Konfluenz-Treffer"
    assert "NVDA" in nachricht["message"]
    assert "USA" in nachricht["message"]
    assert "2" in nachricht["message"]
    assert "96.3" in nachricht["message"]
    assert "61.2" in nachricht["message"]
    assert nachricht["priority"] == 3, "kein Fehlschlag -- keine Sirene"


def test_agent_datumsformat_unklar_ohne_befunde_verschickt_nichts():
    gesammelt = []
    ergebnis = notify.push_agent_datumsformat_unklar(
        [], topic="t", opener=_sammler(gesammelt)
    )
    assert ergebnis is False
    assert gesammelt == []


def test_agent_datumsformat_unklar_zitiert_die_rohen_zeilen():
    befunde = [{"quelle": "iShares EXS3 (MDAX)", "rohzeilen": ["Jan Feb 2026", "-"]}]
    gesammelt = []
    notify.push_agent_datumsformat_unklar(befunde, topic="t", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert "unklar" in nachricht["title"].lower()
    assert "iShares EXS3 (MDAX)" in nachricht["message"]
    assert "Jan Feb 2026" in nachricht["message"]
    assert nachricht["priority"] == 3, "keine zweite Sirene neben dem roten Vertragstest"


def test_konfluenz_treffer_ohne_elliott_score_zeigt_gedankenstrich():
    treffer = [{
        "ticker": "AAA", "markt": "de", "markt_name": "Deutschland",
        "momentum_rang": 1, "momentum_score": 80.0, "elliott_score": None,
    }]
    gesammelt = []
    notify.push_konfluenz_treffer(treffer, topic="t", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert "—" in nachricht["message"]


def test_mehrere_neue_treffer_kommen_in_einem_einzigen_push():
    """Wie push_vertrag_gebrochen: EIN Push mit allen neuen Treffern,
    nicht einer je Treffer."""
    treffer = [
        {"ticker": "AAA", "markt": "us", "markt_name": "USA",
         "momentum_rang": 1, "momentum_score": 90.0, "elliott_score": 50.0},
        {"ticker": "BBB", "markt": "de", "markt_name": "Deutschland",
         "momentum_rang": 3, "momentum_score": 70.0, "elliott_score": 40.0},
    ]
    gesammelt = []
    notify.push_konfluenz_treffer(treffer, topic="t", opener=_sammler(gesammelt))
    assert len(gesammelt) == 1
    nachricht = _payload(gesammelt[0])
    assert "AAA" in nachricht["message"] and "BBB" in nachricht["message"]


def test_titel_mit_umlauten_und_gedankenstrich_bleiben_heil():
    """Ueber JSON statt HTTP-Kopfzeile — sonst wuerde "—" zu Zeichensalat."""
    gesammelt = []
    notify.push("Prüfung — Härtetest", "ähnlich", topic="t", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert nachricht["title"] == "Prüfung — Härtetest"
    assert nachricht["message"] == "ähnlich"


def test_kein_herzschlag_push_vorhanden():
    """Kein Push, der den ALARMKANAL abstumpft.

    So ist der Bann gemeint, und so wurde er am 10.08.2026 praezisiert:
    Er richtet sich nicht gegen jede unbestellte Nachricht, sondern gegen
    die eine Sorte, die Schaden anrichtet -- das regelmaessige "alles ok"
    MIT TON. Was man vier Wochen lang wegwischt, wischt man am Tag des
    echten Alarms auch weg.

    push_test ist keiner: sie hat keinen Zeitplan und keine Bedingung, sie
    kommt ausschliesslich auf ausdrueckliche Anforderung ueber das
    Workflow-Feld "testpush".
    """
    funktionen = [name for name in dir(notify) if name.startswith("push_")]
    # push_lauf_ueberfaellig ist ebenfalls KEIN Herzschlag: sie kommt zwar
    # aus einem Zeitplan (waechter.yml), aber ausschliesslich im ALARMFALL.
    assert sorted(funktionen) == [
        # Ebenfalls kein Herzschlag: der Reparatur-Agent (Stufe 3) laeuft
        # zwar im selben Vertragstest-Zeitplan mit, meldet sich aber
        # ausschliesslich, wenn er einen Datumsformat-Bruch gesehen UND
        # nicht zweifelsfrei uebersetzen konnte -- das setzt bereits einen
        # roten Vertragstest-Lauf voraus (der ohnehin schon per
        # push_vertrag_gebrochen meldet), kommt also nie bei "alles ok".
        "push_agent_datumsformat_unklar",
        "push_data_conflict",
        # Kein Herzschlag: datenabdeckung_waechter.py meldet sich
        # ausschliesslich bei Warnung (Uebergang gesund->Warnung oder
        # faellige woechentliche Erinnerung) oder bei technischem
        # Fehlschlag der Ermittlung -- ein gesunder Lauf bleibt stumm,
        # dieselbe Form wie push_vertrag_gebrochen/push_split_verdacht.
        "push_datenabdeckung_warnung",
        # Kein Herzschlag, aus demselben Grund wie push_waechter_ok
        # weiter unten (Prioritaet min, siehe dort) -- UND zusaetzlich
        # noch enger: sie kommt anders als push_waechter_ok nicht bei
        # JEDEM woechentlichen Lauf des Doku-Waechters (handover_
        # waechter.py), sondern ausschliesslich ab der Schwelle
        # ungepflegter PRs oder bei einem technischen Fehlschlag der
        # Ermittlung. Unter der Schwelle bleibt der Lauf komplett stumm.
        "push_handover_pflege_faellig",
        # Auch kein Herzschlag: sie laeuft zwar bei JEDEM werktaeglichen
        # Lauf mit (siehe konfluenz.py), meldet sich aber ausschliesslich,
        # wenn sich die Konfluenz-Menge gegenueber dem letzten bekannten
        # Stand tatsaechlich VERAENDERT hat -- ein unveraenderter, weiterhin
        # bestehender Treffer loest laut tests/unit/test_konfluenz_python.py
        # nie erneut einen Push aus.
        "push_konfluenz_treffer",
        "push_lauf_ueberfaellig",
        "push_new_ranking",
        # Auch kein Herzschlag: push_zustellung_waechter.py laeuft zwar
        # woechentlich mit, meldet sich aber ausschliesslich, wenn die
        # Actions-Logs der ueberwachten Workflows mindestens einen
        # Fehlschlag im Fenster zeigen -- unter der Schwelle (null
        # Fehlschlaege) bleibt der Lauf stumm, dieselbe Form wie
        # push_pr_verwaist/push_handover_pflege_faellig.
        "push_ntfy_fehlschlaege_woche",
        # Kein Herzschlag, aus demselben Grund wie push_handover_pflege_
        # faellig direkt oben: Prioritaet min, UND kommt nur ab der
        # Schwelle verwaister PRs oder bei technischem Fehlschlag, nie
        # unbedingt bei jedem woechentlichen Lauf.
        "push_pr_verwaist",
        "push_run_failed",
        # Auch kein Herzschlag: split_waechter.py laeuft zwar bei jedem
        # Stichtags-Lauf mit, meldet sich aber ausschliesslich, wenn die
        # Erkennung mindestens einen split-verdaechtigen Kurssprung in
        # einer Tagesreihe findet -- ohne Fund bleibt der Lauf stumm
        # (siehe tests/unit/test_split_waechter.py).
        "push_split_verdacht",
        # Kein Herzschlag: ranking.zurueckhaltungsgrund (Stichtags-Pruefung
        # V2, SESSION_HANDOVER.md §4 Punkt 16) meldet sich ausschliesslich,
        # wenn ein Monat am dritten Werktag nach Monatsende IMMER NOCH
        # zurueckgehalten ist (R3) -- ein normaler Verzug von ein, zwei
        # Werktagen bleibt stumm (siehe tests/unit/test_stichtag_pruefung.py).
        "push_stichtag_zurueckgehalten",
        "push_test",
        # Auch kein Herzschlag: der Vertragstest laeuft zwar nach
        # Zeitplan, meldet sich aber ausschliesslich, wenn ein Vertrag
        # gebrochen ist (tests/unit/test_vertragstest.py haelt fest, dass
        # er im Normalfall schweigt).
        "push_vertrag_gebrochen",
        # DIE EINE, BEGRUENDETE ERWEITERUNG DIESER LISTE.
        #
        # Easys Produktentscheid 10.08.: lautloser Status-Push (prio min)
        # ist kein Herzschlag im Sinne des Banns, weil er den Alarmkanal
        # nicht abstumpft; die Trennung laeuft ueber die Prioritaetsstufe.
        #
        # Sie kommt zwar nach Zeitplan und auch dann, wenn alles gut ist --
        # aber sie klingelt nie: ntfy stellt Prioritaet 1 ohne Ton und
        # ohne Banner zu. Der Test unten nagelt genau das fest; ohne die
        # Prioritaet waere diese Zeile hier nicht zu rechtfertigen.
        # Kein Herzschlag, aus dem GEGENTEILIGEN Grund wie push_waechter_ok
        # direkt unten: agenten_kontrolle.py meldet sich ausschliesslich,
        # wenn das taegliche Lebenszeichen des Waechter-Agenten AUSBLEIBT
        # (kein erfolgreicher ntfy_relay.yml-Lauf mit passendem Titel in
        # FENSTER_STUNDEN) -- bleibt es aus, bleibt der Lauf der
        # Agenten-Kontrolle selbst komplett stumm, siehe
        # tests/unit/test_agenten_kontrolle.py.
        "push_waechter_agent_stumm",
        "push_waechter_ok",
        # Kein Herzschlag: der Wiedervorlagen-Waechter meldet sich
        # ausschliesslich, wenn §3 (SESSION_HANDOVER.md) eine heute
        # faellige oder zur woechentlichen Erinnerung ueberfaellige Zeile
        # zeigt -- "offen"-Zeilen und noch nicht faellige Termine bleiben
        # stumm (siehe tests/unit/test_wiedervorlagen_waechter.py).
        "push_wiedervorlage_faellig",
        # Ebenfalls kein Herzschlag, aus BEIDEN Gruenden zugleich:
        # Prioritaet min (wie push_waechter_ok direkt oben) UND kommt aus
        # lauf_zeitversatz_waechter.py nur, wenn mindestens einer der
        # juengsten Laeufe SCHWELLE_STUNDEN tatsaechlich gerissen hat --
        # unterhalb der Schwelle bleibt der woechentliche Lauf stumm.
        "push_zeitversatz_beobachtet",
    ]
    quelle = Path("src/momentum/notify.py").read_text(encoding="utf-8")
    assert "schedule" not in quelle and "cron" not in quelle
    lauf = Path("src/momentum/run.py").read_text(encoding="utf-8")
    assert "args.testpush" in lauf, "die Probe haengt an einem ausdruecklichen Schalter"


def test_der_status_push_geht_lautlos_raus():
    """Prioritaet 1 (min) — die Zusage, auf der die ganze Bann-Ausnahme
    ruht. Geprueft wird das JSON-Feld, nicht der Name der Stufe."""
    gesammelt = []
    notify.push_waechter_ok(
        "Letzter Lauf-Stand: 2026-08-07", topic="probe", opener=_sammler(gesammelt)
    )
    nachricht = _payload(gesammelt[0])
    assert nachricht["priority"] == 1
    assert nachricht["title"] == "✅ Wächter: alles ok"
    assert "2026-08-07" in nachricht["message"]


def test_der_alarm_klingelt_weiterhin():
    """REGRESSION: Der Status-Push darf den Alarm-Pfad nicht anfassen.
    Prioritaet 4 loest auf dem iPhone die auffaellige Zustellung aus."""
    gesammelt = []
    notify.push_lauf_ueberfaellig("Grund", topic="probe", opener=_sammler(gesammelt))
    nachricht = _payload(gesammelt[0])
    assert nachricht["priority"] == 4
    assert nachricht["tags"] == ["rotating_light"]
    assert nachricht["title"] == "Momentum-Lauf ueberfaellig"


def test_status_und_alarm_liegen_auf_verschiedenen_stufen():
    """Die Trennung selbst, in einer Zeile: der leise Kanal ist wirklich
    leiser als der laute. Wer beide auf dieselbe Stufe zoege, hoebe genau
    die Begruendung der Bann-Ausnahme auf."""
    assert notify.PRIORITIES["min"] < notify.PRIORITIES["high"]
    assert notify.PRIORITIES["min"] == 1


def test_unerreichbares_ntfy_wird_nicht_zum_absturz(monkeypatch, capsys):
    def kaputt(request, timeout=None):
        raise OSError("keine Verbindung")

    assert notify.push("T", "B", topic="t", opener=kaputt) is False
    assert "ntfy nicht erreichbar" in capsys.readouterr().err


@pytest.mark.parametrize("leer", ["", "   "])
def test_leeres_secret_zaehlt_als_fehlend(monkeypatch, leer):
    monkeypatch.setenv("NTFY_TOPIC", leer)
    assert notify.push("T", "B") is False


# --------------------------------------------------------------------------
# NTFY_TOPIC haerten
#
# Am 02.08.2026 scheiterte der Push mit HTTP 400 "topic invalid": im Secret
# steckte ein unsichtbarer Rest vom Kopieren. Der Lauf sagte nur "HTTP 400"
# -- zu stumm, um daraus etwas zu lernen.
# --------------------------------------------------------------------------

GUELTIG = ["momentum-report", "abc", "A_b-9", "x" * 64, "0"]
UNGUELTIG_UNSICHTBAR = {
    "momentum-report ": ("Position 16", "Leerzeichen"),
    "momentum-report\n": ("Position 16", "Zeilenumbruch"),
    "momentum-report\r\n": ("Position 16", "Wagenruecklauf"),
    "momentum-report\t": ("Position 16", "Tabulator"),
    "momen tum": ("Position 6", "Leerzeichen"),
}


@pytest.mark.parametrize("topic", GUELTIG)
def test_gueltige_themen_kommen_durch(topic):
    assert notify.pruefe_topic(topic) is None
    gesammelt = []
    assert notify.push("T", "B", topic=topic, opener=_sammler(gesammelt)) is True
    assert _payload(gesammelt[0])["topic"] == topic


@pytest.mark.parametrize("topic,erwartet", sorted(UNGUELTIG_UNSICHTBAR.items()))
def test_unsichtbare_reste_werden_benannt(topic, erwartet):
    """Das Zeichen wird nach Position UND Art genannt -- sonst sucht man ewig."""
    stelle, art = erwartet
    diagnose = notify.pruefe_topic(topic)
    assert diagnose is not None
    assert stelle in diagnose, diagnose
    assert art in diagnose, diagnose


def test_anhaengsel_am_ende_werden_vorher_abgeschnitten(monkeypatch):
    """Leerzeichen und Zeilenumbruch AM RAND kosten keinen Push.

    Genau das ist der haeufige Paste-Rest. Er wird geputzt, nicht bemaengelt
    -- der Push geht raus, und zwar an das saubere Thema.
    """
    for roh in ("momentum-report ", " momentum-report", "momentum-report\n", "\tmomentum-report\r\n"):
        monkeypatch.setenv("NTFY_TOPIC", roh)
        gesammelt = []
        assert notify.push("T", "B", opener=_sammler(gesammelt)) is True, roh
        assert _payload(gesammelt[0])["topic"] == "momentum-report"


def test_ein_rest_MITTEN_drin_bricht_ab_und_schickt_nichts(monkeypatch, capsys):
    """Was .strip() nicht wegbekommt, muss VOR dem Senden auffallen."""
    monkeypatch.setenv("NTFY_TOPIC", "momen tum-report")
    gesammelt = []
    assert notify.push("T", "B", opener=_sammler(gesammelt)) is False
    assert gesammelt == [], "es wurde trotz ungueltigem Thema gesendet"
    fehler = capsys.readouterr().err
    assert "NTFY_TOPIC ungueltig" in fehler
    assert "Position 6" in fehler
    assert "Leerzeichen" in fehler


@pytest.mark.parametrize(
    "topic,art",
    [
        ("momentum report", "geschuetztes Leerzeichen"),
        ("momentum​report", "ohne Breite"),
        ("﻿momentum", "Byte-Order-Mark"),
        ("momentum.report", "Satzzeichen"),
        ("momentum/report", "Satzzeichen"),
        ("momentum+report", "Symbol"),
        ("momentüm", "Buchstabe ausserhalb A-Z"),
    ],
)
def test_auch_die_hinterhaeltigen_zeichen_werden_erkannt(topic, art):
    """U+00A0 und U+200B ueberleben .strip() teilweise bzw. ganz."""
    diagnose = notify.pruefe_topic(topic)
    assert diagnose is not None, topic
    assert art in diagnose, (topic, diagnose)


def test_zu_langes_thema_wird_an_der_laenge_erkannt():
    diagnose = notify.pruefe_topic("x" * 65)
    assert diagnose is not None
    assert "65 Zeichen" in diagnose
    assert "1 bis 64" in diagnose


def test_leeres_thema_gilt_weiter_als_fehlend(monkeypatch, capsys):
    monkeypatch.setenv("NTFY_TOPIC", "   \n")
    assert notify.push("T", "B") is False
    assert "PUSH NICHT VERSCHICKT" in capsys.readouterr().err


@pytest.mark.parametrize(
    "topic",
    ["geheim-thema ", "geheim-thema\n", "gehe im-thema", "geheim.thema", "geheim​thema"],
)
def test_die_diagnose_verraet_das_thema_NICHT(topic, monkeypatch, capsys):
    """Ein Secret gehoert nicht ins Protokoll -- auch nicht bruchstueckweise."""
    monkeypatch.setenv("NTFY_TOPIC", topic)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    notify.push("T", "B")
    ausgabe = capsys.readouterr()
    gesamt = ausgabe.out + ausgabe.err
    geputzt = topic.strip()
    assert geputzt not in gesamt, "das Thema steht im Klartext im Protokoll"
    # auch kein laengeres Bruchstueck
    assert "geheim" not in gesamt, gesamt
    assert "thema" not in gesamt, gesamt


def test_ungueltiges_thema_erzeugt_eine_fehler_annotation(monkeypatch, capsys):
    monkeypatch.setenv("NTFY_TOPIC", "mit leerzeichen")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    notify.push("T", "B")
    ausgabe = capsys.readouterr().out
    assert "::error title=NTFY_TOPIC ungueltig::" in ausgabe
    # Die Annotation muss einzeilig sein, sonst zeigt GitHub sie nicht an.
    zeile = [z for z in ausgabe.splitlines() if z.startswith("::error")][0]
    assert "Position 4" in zeile and "Leerzeichen" in zeile


# ------------------------------------------------------- Antwort des Servers


class _Fehlerantwort:
    def __init__(self, status, koerper):
        self.status = status
        self._koerper = koerper

    def read(self):
        return self._koerper

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_der_grund_des_servers_steht_im_protokoll(capsys):
    """"HTTP 400" allein war zu stumm — der Koerper nennt den Grund."""
    koerper = b'{"code":40009,"http":400,"error":"invalid request: topic invalid"}'

    def opener(request, timeout=None):
        return _Fehlerantwort(400, koerper)

    assert notify.push("T", "B", topic="gueltig", opener=opener) is False
    fehler = capsys.readouterr().err
    assert "HTTP 400" in fehler
    assert "invalid request: topic invalid" in fehler
    assert "40009" in fehler


def test_auch_die_geworfene_http_ausnahme_wird_ausgelesen(capsys):
    """urlopen wirft bei 4xx — der echte Weg. Auch da muss der Grund raus."""
    import io
    import urllib.error

    def opener(request, timeout=None):
        raise urllib.error.HTTPError(
            "https://ntfy.sh",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"code":40009,"http":400,"error":"topic invalid"}'),
        )

    assert notify.push("T", "B", topic="gueltig", opener=opener) is False
    fehler = capsys.readouterr().err
    assert "HTTP 400" in fehler
    assert "topic invalid" in fehler


def test_der_antworttext_schwaerzt_das_thema(capsys):
    """Falls ein Server das Thema zurueckspiegelt: nicht ins Protokoll."""

    def opener(request, timeout=None):
        return _Fehlerantwort(400, b'{"error":"topic geheimnis unbekannt"}')

    notify.push("T", "B", topic="geheimnis", opener=opener)
    fehler = capsys.readouterr().err
    assert "geheimnis" not in fehler
    assert "<topic>" in fehler


def test_unlesbare_antwort_kippt_nichts(capsys):
    class Kaputt(_Fehlerantwort):
        def read(self):
            raise OSError("Verbindung weg")

    def opener(request, timeout=None):
        return Kaputt(503, b"")

    assert notify.push("T", "B", topic="gueltig", opener=opener) is False
    assert "HTTP 503" in capsys.readouterr().err


# --------------------------------------------------------------------------
# VERDRAHTUNGSPROBE
#
# Die Frage, die sie beantwortet: kommt ueberhaupt etwas an? Deshalb muss
# sie denselben Weg nehmen wie ein echter Push. Eine Probe mit eigenem
# Sendeweg wuerde beweisen, dass der eigene Sendeweg geht -- und sonst
# nichts.
# --------------------------------------------------------------------------


def test_die_probe_nimmt_denselben_weg_wie_ein_echter_push(monkeypatch):
    """Kein zweiter Sende-Code: push_test ruft push() auf, sonst nichts."""
    gerufen = []

    def statt_push(*args, **kwargs):
        gerufen.append((args, kwargs))
        return True

    monkeypatch.setattr(notify, "push", statt_push)
    assert notify.push_test() is True
    assert len(gerufen) == 1, "push() wurde nicht genau einmal gerufen"


def test_die_probe_geht_ueber_die_gleiche_schnittstelle():
    """Gleiches Ziel, gleiches Format, gleiche Thema-Pruefung."""
    gesammelt = []
    assert notify.push_test(topic="t", opener=_sammler(gesammelt)) is True
    assert len(gesammelt) == 1
    nachricht = _payload(gesammelt[0])
    assert nachricht["topic"] == "t"
    assert nachricht["title"] == "Momentum: Push-Verdrahtung ok"
    # leise
    assert nachricht["priority"] == notify.PRIORITIES["default"]
    # und ohne jede Aussage ueber Kurse
    for verboten in ("Score", "Ranking vom", "Top", "Rendite"):
        assert verboten not in nachricht["message"], verboten
    assert "sagt NICHTS" in nachricht["message"]


def test_die_probe_faellt_unter_dieselbe_thema_pruefung(monkeypatch, capsys):
    monkeypatch.setenv("NTFY_TOPIC", "mit leerzeichen")
    assert notify.push_test() is False
    assert "NTFY_TOPIC ungueltig" in capsys.readouterr().err


def test_die_probe_ohne_secret_ist_ebenso_laut(monkeypatch, capsys):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    assert notify.push_test() is False
    assert "PUSH NICHT VERSCHICKT" in capsys.readouterr().err


# --------------------------------------------------------------------------
# begrenze_bloecke() -- die Haertung gegen die vier Fehlschlaege vom
# 25./28./29./30.09.2026 ("HTTP 500 -- internal server error (code 50001)",
# jeweils bei ~4.840 Zeichen Nachrichtenlaenge, waehrend kurze Pushes im
# selben Zeitraum ueber dasselbe Topic zuverlaessig durchkamen).
# --------------------------------------------------------------------------


def test_kurze_liste_bleibt_unveraendert():
    """Passt alles unter die Grenze, wird NICHT gekuerzt -- der Normalfall
    (ein einzelner Bruch) darf sich nicht aendern."""
    eintraege = [("Quelle A", "* Quelle A\n  Vertrag: Datei abrufbar\n  ok")]
    text = notify.begrenze_bloecke(eintraege, grenze=2000)
    assert text == eintraege[0][1]
    assert "weitere betroffen" not in text


def test_viele_elemente_werden_gekuerzt_namen_bleiben_alle_sichtbar():
    """Zehn kuenstliche Elemente, jedes 300 Zeichen -- bei grenze=1000
    passen nur die ersten drei vollstaendig hinein."""
    eintraege = [(f"Quelle {i}", f"* Quelle {i}\n  " + "x" * 280) for i in range(10)]
    text = notify.begrenze_bloecke(eintraege, grenze=1000)
    for i in range(3):
        assert f"Quelle {i}" in text and "x" * 280 in text.split("\n\n")[i]
    # Alle zehn Namen muessen auftauchen -- die ersten drei als volle
    # Bloecke, der Rest NUR im Namen, nie nur als Anzahl.
    for i in range(10):
        assert f"Quelle {i}" in text
    assert "weitere betroffen" in text
    assert "Quelle 9" in text.rsplit("weitere betroffen", 1)[1]


def test_kuerzung_ist_deterministisch():
    eintraege = [(f"Q{i}", f"* Q{i}\n  " + "y" * 280) for i in range(10)]
    a = notify.begrenze_bloecke(eintraege, grenze=1000)
    b = notify.begrenze_bloecke(eintraege, grenze=1000)
    assert a == b


def test_passt_nicht_einmal_der_erste_block_bleiben_nur_namen():
    """Ein einzelner, bereits zu grosser Block wird nie angeschnitten --
    lieber ganz aussen vor als mitten im Satz gekappt."""
    riesig = "* Quelle A\n  " + "z" * 5000
    eintraege = [("Quelle A", riesig), ("Quelle B", "* Quelle B\n  kurz")]
    text = notify.begrenze_bloecke(eintraege, grenze=1000)
    assert "z" * 5000 not in text
    assert "Quelle A" in text and "Quelle B" in text
    assert "weitere betroffen" in text


# Der byte-genaue Regressionsbeleg fuer den realen 25.09.-Fall (fuenf
# gleichzeitig gebrochene iShares-Quellen, ~4.840 Zeichen) steht in
# tests/unit/test_vertragstest.py, dort ueber den echten `bericht()`- und
# `handreichung()`-Code -- nicht hier noch einmal von Hand nachgebaut
# (das wuerde nur zwei Abschriften desselben Textes auseinanderlaufen
# lassen, sobald sich WAS_TUN in vertragstest.py aendert).


# --------------------------------------------------------------------------
# FEHLSCHLAG_ANKERTEXT -- der woertliche Text, nach dem
# push_zustellung_waechter.py in den Actions-Logs sucht. Dieser Test nagelt
# ihn fest: aendert jemand den Wortlaut in push() ohne die Konstante (und
# damit ohne den Waechter) anzupassen, faellt dieser Test, nicht erst der
# Waechter still ins Leere.
# --------------------------------------------------------------------------


def test_der_fehlschlag_ankertext_ist_festgenagelt():
    """Wortlaut UND tatsaechliche Verwendung, nicht nur eine Behauptung.

    `>= 3`: einmal die Definition der Konstante selbst, mindestens zweimal
    ihre Verwendung in den beiden Fehlschlag-Zweigen von push() (HTTPError
    und nicht-2xx-Status). Das zweite assert stellt sicher, dass der
    woertliche Text NUR an der Konstanten-Definition selbst als
    String-Literal steht -- also push() wirklich ueber die Konstante
    druckt und nicht ueber eine eigene, unabhaengig formulierte Kopie, die
    unbemerkt vom Wortlaut der Konstante abweichen koennte.
    """
    assert notify.FEHLSCHLAG_ANKERTEXT == "ntfy hat den Push abgelehnt:"
    quelle = Path("src/momentum/notify.py").read_text(encoding="utf-8")
    assert quelle.count("FEHLSCHLAG_ANKERTEXT") >= 3
    assert quelle.count('"ntfy hat den Push abgelehnt:') == 1


def test_der_fehlschlag_ankertext_erscheint_im_log_bei_http_error(capsys):
    import io
    import urllib.error

    def opener(request, timeout=None):
        raise urllib.error.HTTPError(
            "https://ntfy.sh", 500, "Internal Server Error", {}, io.BytesIO(b"{}"),
        )

    assert notify.push("T", "B", topic="gueltig", opener=opener) is False
    ausgabe = capsys.readouterr()
    assert notify.FEHLSCHLAG_ANKERTEXT in ausgabe.err


def test_der_fehlschlag_ankertext_erscheint_im_log_bei_nicht_2xx_status(monkeypatch, capsys):
    def opener(request, timeout=None):
        return _Fehlerantwort(500, b'{"code":50001,"http":500,"error":"internal server error"}')

    assert notify.push("T", "B", topic="gueltig", opener=opener) is False
    ausgabe = capsys.readouterr()
    assert notify.FEHLSCHLAG_ANKERTEXT in ausgabe.err

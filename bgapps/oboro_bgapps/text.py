"""The window's words, in English and German.

The language is the session's, as gettext would pick it: LANGUAGE first,
then LC_ALL, LC_MESSAGES and LANG.
"""
from __future__ import annotations

import os

GERMAN = {
    "Background Apps": "Hintergrundprogramme",
    "Everything you started that is still running, also programs whose window is closed. "
    "Right-click a program to quit it completely, with every process it started.":
        "Alles, was du gestartet hast und noch läuft – auch Programme, deren Fenster "
        "geschlossen ist. Rechtsklick auf ein Programm beendet es komplett, mit allen "
        "Prozessen, die es gestartet hat.",
    "In Background": "Im Hintergrund",
    "Quit Completely": "Komplett beenden",
    "Force Quit": "Sofort erzwingen",
    "Options": "Optionen",
    "Quitting …": "Wird beendet …",
    "Memory in use": "Belegter Arbeitsspeicher",
    "Nothing Is Running": "Nichts läuft",
    "Programs you start appear here, also when they keep running without a window.":
        "Programme, die du startest, erscheinen hier – auch wenn sie ohne Fenster weiterlaufen.",
    "Programs Cannot Be Listed": "Programme können nicht angezeigt werden",
    "This session has no systemd user instance that keeps its programs apart.":
        "Diese Sitzung hat keine systemd-Benutzerinstanz, die ihre Programme trennt.",
    "{name} was quit": "„{name}“ wurde beendet",
    "{name} did not respond and was forced to quit": "„{name}“ reagierte nicht und wurde erzwungen beendet",
    "{name} was forced to quit": "„{name}“ wurde sofort beendet",
    "{name} is still running": "„{name}“ läuft noch",
    "CPU {percent} %": "CPU {percent} %",
}

GERMAN_PLURAL = {
    ("{n} process", "{n} processes"): ("{n} Prozess", "{n} Prozesse"),
    ("{n} program", "{n} programs"): ("{n} Programm", "{n} Programme"),
}


def language(environ=os.environ) -> str:
    for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = environ.get(variable, "")
        if value:
            first = value.split(":")[0]
            return first.split(".")[0].split("_")[0].split("@")[0].lower() or "en"
    return "en"


GERMAN_ON = language() == "de"


def _(text: str) -> str:
    return GERMAN.get(text, text) if GERMAN_ON else text


def n_(singular: str, plural: str, n: int) -> str:
    if GERMAN_ON:
        singular, plural = GERMAN_PLURAL.get((singular, plural), (singular, plural))
    return (singular if n == 1 else plural).format(n=n)

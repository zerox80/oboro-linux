import ast
from pathlib import Path

import pytest

from oboro_bgapps import text
from oboro_bgapps.text import GERMAN, GERMAN_PLURAL, language

GUI = Path(__file__).resolve().parent.parent / "gui/oboro_bgapps_gui.py"


@pytest.mark.parametrize("environ, found", [
    ({"LANGUAGE": "de_DE:en", "LANG": "en_US.UTF-8"}, "de"),
    ({"LC_ALL": "de_AT.UTF-8", "LANG": "en_US.UTF-8"}, "de"),
    ({"LANG": "de_DE.UTF-8"}, "de"),
    ({"LANG": "en_GB.UTF-8"}, "en"),
    ({"LANG": "C.UTF-8"}, "c"),
    ({}, "en"),
])
def test_the_language_is_the_sessions(environ, found):
    assert language(environ) == found


def test_german_or_english(monkeypatch):
    monkeypatch.setattr(text, "GERMAN_ON", True)
    assert text._("Quit Completely") == "Komplett beenden"
    assert text.n_("{n} process", "{n} processes", 1) == "1 Prozess"
    assert text.n_("{n} process", "{n} processes", 12) == "12 Prozesse"
    monkeypatch.setattr(text, "GERMAN_ON", False)
    assert text._("Quit Completely") == "Quit Completely"
    assert text.n_("{n} process", "{n} processes", 12) == "12 processes"


def used_texts():
    """Every text the window passes to _() and n_(), as written there."""
    tree = ast.parse(GUI.read_text())
    constants = {target.id: node.value.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                 for target in node.targets
                 if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant)}
    singles, plurals = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "n_"):
            values = [arg.value if isinstance(arg, ast.Constant) else constants[arg.id]
                      for arg in node.args if isinstance(arg, (ast.Constant, ast.Name))]
            if node.func.id == "_":
                singles.add(values[0])
            else:
                plurals.add(tuple(values[:2]))
    return singles, plurals


def test_every_text_of_the_window_has_a_german_one():
    singles, plurals = used_texts()
    assert singles and plurals
    assert singles - set(GERMAN) == set()
    assert plurals - set(GERMAN_PLURAL) == set()


def test_a_name_goes_into_each_german_text_where_it_does_in_english():
    for english, german in GERMAN.items():
        assert ("{name}" in english) == ("{name}" in german)
        assert ("{percent}" in english) == ("{percent}" in german)

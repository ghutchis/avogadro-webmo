"""What pyproject.toml tells Avogadro about the plugin."""

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def manifest():
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def test_no_command_asks_for_the_molecule():
    commands = manifest()["tool"]["avogadro"]["menu-commands"]
    assert [command["input-format"] for command in commands] == ["None", "None"]

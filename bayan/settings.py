"""Settings kept on this computer in data/settings.json."""

import json

from . import DATA

PATH = DATA / "settings.json"


def load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}


def save(values: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(values), encoding="utf-8")

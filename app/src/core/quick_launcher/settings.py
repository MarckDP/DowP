"""Los ajustes del lanzador, en su propio archivo: así DowP (Ajustes > Atajos de teclado) y el lanzador
pueden cambiarlos sin pisarse config.json, que DowP tiene cargado en memoria."""
import json
import os

from core.quick_launcher import hotkeys
from core.utils.paths import get_app_data_dir


def path() -> str:
    return os.path.join(get_app_data_dir(), "launcher.json")


def load() -> dict:
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(key, value):
    """None borra el ajuste."""
    data = {**load(), key: value}
    if value is None:
        del data[key]
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    with open(path() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(path() + ".tmp", path())


def load_hotkey() -> dict:
    spec = load().get("atajo")
    return spec if hotkeys.is_valid(spec) else hotkeys.DEFAULT

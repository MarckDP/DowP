"""Instala DowP Presets, el panel UXP con el que DowP Quick aplica presets en Premiere (desde la 25.6). Va con DowP
Importer: se pone, se pone al día y se quita con él. Los de Adobe se instalan con Creative Cloud, pero basta con copiar
la carpeta y apuntarla en la lista de Premiere, que la lee al arrancar. No pide administrador."""
import json
import os
import platform
import re
import shutil

from core.logger.logger_manager import logger
from core.quick_launcher.presets_log import note
from core.setup.editor_detection import detect_adobe_path
from core.utils.config_manager import get_config
from core.utils.paths import get_bundled_importer_dir, get_bundled_presets_dir

PLUGIN_ID, NAME = "com.dowp.presets", "DowP Presets"
FIRST_YEAR = 2025  # la carpeta de Premiere lleva el año


def _root():
    system = platform.system()
    if system == "Windows":
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/AppData/Roaming"), "Adobe", "UXP")
    return os.path.expanduser("~/Library/Application Support/Adobe/UXP") if system == "Darwin" else ""


def _plugins():
    return os.path.join(_root(), "Plugins", "External")


def _list_path():
    return os.path.join(_root(), "PluginsInfo", "v1", "premierepro.json")


def _version() -> str:
    """La del manifiesto, no la de DowP: cambiarla obliga a reiniciar Premiere."""
    with open(os.path.join(get_bundled_presets_dir(), "manifest.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def _folder() -> str:
    return f"{PLUGIN_ID}_{_version()}"


def _files() -> dict:
    """{nombre: contenido} de lo que debe haber instalado."""
    source, files = get_bundled_presets_dir(), {}
    for name in ("manifest.json", "index.html", "main.js"):
        with open(os.path.join(source, name), "rb") as f:
            files[name] = f.read()
    with open(os.path.join(get_bundled_importer_dir(), "js", "socket.io.js"), "rb") as f:  # la misma del Importer
        files["socket.io.js"] = f.read()
    return files


def _entry() -> dict:
    return {"hostMinVersion": "25.6.0", "name": NAME, "path": "$localPlugins" + os.sep + "External" + os.sep + _folder(),
            "pluginId": PLUGIN_ID, "status": "enabled", "type": "uxp", "versionString": _version()}


def _read_list() -> dict:
    """La lista de Premiere. Falla si no se entiende: mejor no tocarla, que tiene los paneles de otros."""
    try:
        with open(_list_path(), encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"plugins": []}
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), list):
        raise ValueError("lista de paneles con otro formato")
    return data


def _write_list(data):
    os.makedirs(os.path.dirname(_list_path()), exist_ok=True)
    with open(_list_path() + ".dowp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(_list_path() + ".dowp", _list_path())


def _is_mine(plugin) -> bool:
    return isinstance(plugin, dict) and plugin.get("pluginId") == PLUGIN_ID


def has_premiere() -> bool:
    """Si hay un Premiere con el que funcione."""
    for path in (get_config().get("integrations", {}).get("premiere_path"), detect_adobe_path("premiere")):
        year = re.search(r"Premiere Pro (?:\(Beta\) ?)?(20\d\d)", path or "")
        if year and int(year[1]) >= FIRST_YEAR:
            return True
    return False


def is_current() -> bool:
    try:
        if [plugin for plugin in _read_list()["plugins"] if _is_mine(plugin)] != [_entry()]:
            return False
        for name, content in _files().items():
            with open(os.path.join(_plugins(), _folder(), name), "rb") as f:
                if f.read() != content:
                    return False
        return True
    except (OSError, ValueError):
        return False


def sync() -> str:
    """Lo deja puesto y al día: "updated", "failed" o "" si no había nada que hacer."""
    if not _root() or not has_premiere() or is_current():
        return ""
    try:
        data, files, target = _read_list(), _files(), os.path.join(_plugins(), _folder())
        os.makedirs(target, exist_ok=True)
        for name, content in files.items():
            with open(os.path.join(target, name + ".new"), "wb") as f:
                f.write(content)
            os.replace(os.path.join(target, name + ".new"), os.path.join(target, name))
        data["plugins"] = [plugin for plugin in data["plugins"] if not _is_mine(plugin)] + [_entry()]
        _write_list(data)
        _remove_folders(keep=_folder())
    except (OSError, ValueError) as e:
        note(f"No se pudo instalar DowP Presets: {e!r}")
        return "failed"
    note(f"DowP Presets {_version()} instalado en {target}. Hay que reiniciar Premiere")
    return "updated"


def remove():
    """Lo quita, sin tocar los paneles de otros."""
    if not _root():
        return
    try:
        data = _read_list()
        others = [plugin for plugin in data["plugins"] if not _is_mine(plugin)]
        if len(others) != len(data["plugins"]):
            data["plugins"] = others
            _write_list(data)
        _remove_folders()
    except (OSError, ValueError) as e:
        logger.warning(f"No se pudo quitar DowP Presets: {e}")


def _remove_folders(keep=""):
    for name in os.listdir(_plugins()) if os.path.isdir(_plugins()) else ():
        if name.startswith(PLUGIN_ID + "_") and name != keep:
            shutil.rmtree(os.path.join(_plugins(), name), ignore_errors=True)

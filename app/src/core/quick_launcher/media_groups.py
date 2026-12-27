"""Las colecciones del Gestor de Medios de DowP, vistas desde el lanzador: leerlas, y poner o quitar un archivo.

DowP las tiene en memoria y reescribe el archivo entero al guardar, así que solo escribe quien sirve el canal de
editores (ver editor_link.py): DowP si está abierto, o su proceso sin ventana."""
import json
import os
import sys

from core.utils.media_files import DEFAULT_COLLECTIONS
from core.utils.paths import get_indexed_media_path

OWN = ("Descargados", "Subclips", "Default", "Favoritos")  # las que lleva DowP: no son "colecciones" del usuario


def load() -> dict:
    try:
        with open(get_indexed_media_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}  # nunca se abrió el Gestor de Medios
    if not isinstance(data, dict):
        raise ValueError("indexed_media.json no es un objeto")
    return data


def local_path(entry) -> str:
    """La ruta de una entrada; "" si es un medio web sin descargar."""
    path = entry.get("dest_path") or entry.get("ruta") if isinstance(entry, dict) else entry
    return os.path.normpath(path) if isinstance(path, str) and path and "://" not in path else ""


def _key(path) -> str:
    return os.path.normcase(os.path.normpath(path))


def names() -> list:
    """Las del usuario, para el menú."""
    return [name for name in load().get("collections") or DEFAULT_COLLECTIONS if name not in OWN]


def members() -> dict:
    """{ruta sin distinguir mayúsculas: [colecciones]}, sin las que no son grupos (Descargados y Default)."""
    found = {}
    for name, entries in (load().get("collections") or {}).items():
        if name not in ("Descargados", "Default"):
            for entry in entries:
                path = local_path(entry)
                if path:
                    found.setdefault(_key(path), []).append(name)
    return found


def change(name: str, path: str, on: bool) -> bool:
    """Pone o quita el archivo de una colección que ya existe. -> si quedó como se pidió"""
    logic = sys.modules.get("core.tabs.editing_media.editing_media_logic")
    controller = logic and logic.EditingMediaController.get_instance()
    collections = controller.collections if controller else None
    data = None
    if collections is None:  # el Gestor no está abierto: nadie más tiene el archivo
        data = load()
        collections = data.setdefault("collections", {}) or data["collections"]
        for default in DEFAULT_COLLECTIONS if not collections else ():
            collections[default] = []
        if name in OWN:
            collections.setdefault(name, [])
    if name not in collections:
        return False  # la borraron mientras tanto
    there = [entry for entry in collections[name] if local_path(entry) and _key(local_path(entry)) == _key(path)]
    if bool(there) == on:
        return True
    if controller:
        if not on:
            controller.remove_items_from_collection(name, there)
        elif name == "Subclips":
            controller.add_to_subclips_collection(path)
        else:
            controller.add_to_collection(name, path)
        return True
    if on:
        entry = os.path.normpath(path).replace("\\", "/")  # como las guarda DowP
        collections[name].insert(0 if name == "Subclips" else len(collections[name]), entry)
    else:
        collections[name] = [entry for entry in collections[name] if entry not in there]
    target = get_indexed_media_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    os.replace(target + ".tmp", target)
    return True

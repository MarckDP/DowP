"""Los ajustes preestablecidos (presets) de efectos de Premiere, para aplicarlos desde el lanzador. Sin Qt.

Premiere no deja aplicar un preset ni escribir sus curvas desde fuera. Lo que se hace: carrier() escribe un proyecto
temporal con un clip por cada clip elegido, que ya lleva los efectos del preset, y el panel DowP Presets
(importer_premiere) lo importa, pasa esos efectos a los clips del usuario y borra lo temporal. Desde Premiere 27."""
import copy
import ctypes
import glob
import gzip
import os
import platform
import re
import threading
import uuid
import xml.etree.ElementTree as ET

from core.logger.logger_manager import logger
from core.utils.paths import get_cache_dir, get_src_dir

FIRST_VERSION = 27
SECOND = 254016000000  # unidades de tiempo de Premiere
FIXED = {"AE.ADBE Opacity": ("2", "DefaultOpacity"), "AE.ADBE Motion": ("1", "DefaultMotion")}  # propios de cada clip, en su orden
OWN, FACTORY = "preset|", "preset-factory|"  # clase de cada fila, con su carpeta detrás
USER_FILE = "Effect Presets and Custom Items.prfpset"


def supported(version) -> bool:
    return bool(re.match(r"\d+", str(version or ""))) and int(re.match(r"\d+", str(version))[0]) >= FIRST_VERSION


def _documents() -> str:
    if platform.system() == "Windows":  # pudo moverla OneDrive
        found = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, found) == 0:
            return found.value
    return os.path.expanduser("~/Documents")


def user_file(version) -> str:
    """La biblioteca del usuario en esa versión: la del último perfil que se usó."""
    major = str(version).split(".")[0]
    found = glob.glob(os.path.join(glob.escape(_documents()), "Adobe", "Premiere Pro", f"{major}.*", "Profile-*", USER_FILE))
    return max(found, key=os.path.getmtime, default="")


def factory_file(folder, locale) -> str:
    path = os.path.join(folder or "", "LocalizedPresets", locale or "", "Effect Presets", "Factory Presets.prfpset")
    return path if os.path.isfile(path) else ""


def _objects(root) -> dict:
    return {node.get("ObjectID"): node for node in root if node.get("ObjectID")}


def _filters(objects, item) -> list:
    return [objects[ref.get("ObjectRef")] for ref in item.iter("FilterPreset") if ref.get("ObjectRef") in objects]


def _walk(path):
    """(carpeta, nombre, FilterPresetItem, objetos) de cada preset, en el orden de Premiere."""
    root = ET.parse(path).getroot()
    objects = _objects(root)
    tree = next((node for node in root if node.tag == "Tree" and node.get("ObjectID")), None)
    start = tree.find("RootBin") if tree is not None else None

    def visit(node, folders, depth):
        for ref in node.findall("Items/Item"):
            child = objects.get(ref.get("ObjectRef"))
            if child is None:
                continue
            name = (child.findtext("TreeItemBase/Name") or "").strip()
            if child.tag == "BinTreeItem":
                yield from visit(child, folders + [name] if depth else folders, depth + 1)  # la primera es "Ajustes preestablecidos"
                continue
            data = child.find("TreeItemBase/Data")
            item = objects.get(data.get("ObjectRef")) if data is not None else None
            if item is not None and item.tag == "FilterPresetItem" and name:
                yield "/".join(folders), name, item, objects

    if start is not None and start.get("ObjectRef") in objects:
        yield from visit(objects[start.get("ObjectRef")], [], 0)


def _component(objects, preset):
    ref = preset.find("Component")
    return objects.get(ref.get("ObjectRef")) if ref is not None else None


def listing(path, prefix=OWN) -> list:
    """[[nombre, clase, []]] de los presets de video. Los de audio aún no se pueden aplicar."""
    rows, seen = [], set()
    for folder, name, item, objects in _walk(path):
        parts = [_component(objects, preset) for preset in _filters(objects, item)]
        if parts and all(part is not None and part.tag == "VideoFilterComponent" for part in parts) and (folder, name) not in seen:
            seen.add((folder, name))
            rows.append([name, prefix + folder, []])
    return rows


class Presets:
    """Los del usuario y los de fábrica. Solo vuelve a leer un archivo si cambió."""

    def __init__(self):
        self.rows, self._files, self._read, self._busy = [], {}, {}, threading.Lock()

    def update(self, version, folder, locale) -> bool:
        """-> si cambió la lista. Una biblioteca enorme tarda: mejor en un hilo."""
        with self._busy:
            return self._update(version, folder, locale)

    def _update(self, version, folder, locale):
        self._files = {OWN: user_file(version), FACTORY: factory_file(folder, locale)} if supported(version) else {}
        rows = []
        for prefix, path in self._files.items():
            try:
                stat = os.stat(path)
                stamp = (path, stat.st_mtime_ns, stat.st_size)
                if self._read.get(prefix, (None,))[0] != stamp:
                    self._read[prefix] = (stamp, listing(path, prefix))
                rows += self._read[prefix][1]
            except FileNotFoundError:
                continue
            except (OSError, ET.ParseError) as e:  # Premiere puede estar escribiéndolo
                logger.warning(f"No se pudieron leer los presets de Premiere: {e}")
                rows += self._read.get(prefix, (None, []))[1]
        changed, self.rows = rows != self.rows, rows
        return changed

    def carrier(self, name, kind, targets):
        """-> (archivo, identificador de su secuencia, [(matchName, nombre)]) o None si ese preset ya no está."""
        prefix = FACTORY if kind.startswith(FACTORY) else OWN
        if not self._files.get(prefix):
            return None
        for folder, found, item, objects in _walk(self._files[prefix]):
            if (folder, found) == (kind[len(prefix):], name):
                os.makedirs(get_cache_dir(), exist_ok=True)
                data, sequence, names = carrier(objects, item, targets)
                # Con un nombre nuevo: el anterior puede seguir en uso.
                target = os.path.join(get_cache_dir(), f"premiere_preset_{sequence[:8]}.prproj")
                for old in glob.glob(os.path.join(glob.escape(get_cache_dir()), "premiere_preset_*.prproj")):
                    try:
                        os.remove(old)
                    except OSError:
                        pass  # Premiere aún lo tiene
                with open(target, "wb") as f:
                    f.write(gzip.compress(data, 1))
                return target, sequence, names
        return None


def _retime(added, preset, start, end):
    """Lleva los fotogramas clave del preset al tramo del clip: estirados (0), desde su inicio (1) o hasta su final (2)."""
    kind = preset.findtext("Type") or "0"
    first, last = (int(preset.findtext(tag) or 0) for tag in ("AnchorInPoint", "AnchorOutPoint"))
    stretch = (end - start) / (last - first) if kind == "0" and last > first and end > start else 1.0
    shift = end - last if kind == "2" else start - first
    for node in added:
        keys = node.find("Keyframes")
        if keys is None or not keys.text:
            continue
        done = []
        for key in filter(None, keys.text.strip().split(";")):
            values = key.split(",")
            time = int(values[0])
            values[0] = str(round(start + (time - first) * stretch) if stretch != 1 else time + shift)
            if stretch != 1 and len(values) >= 8 and node.tag != "ArbVideoComponentParam":
                for at in (4, 6):  # las velocidades van por segundo
                    values[at] = repr(float(values[at]) / stretch)
            done.append(",".join(values))
        keys.text = ";".join(done) + ";"


def carrier(objects, item, targets):
    """El proyecto temporal. targets: [(entrada, salida)] de cada clip elegido, en unidades de Premiere.
    -> (xml, identificador de la secuencia, [(matchName, nombre para mostrar)] de sus efectos)"""
    root = ET.parse(os.path.join(get_src_dir(), "assets", "premiere", "carrier.xml")).getroot()
    own = _objects(root)
    last = max(map(int, own))
    names = []

    def new_id():
        nonlocal last
        last += 1
        return str(last)

    def take(source, ref, taken, added):
        if ref in taken:
            return taken[ref]
        taken[ref] = new_id()
        node = copy.deepcopy(source[ref])
        node.set("ObjectID", taken[ref])
        added.append(node)
        for part in node.iter():
            if part is not node and part.get("ObjectRef") in source:
                part.set("ObjectRef", take(source, part.get("ObjectRef"), taken, added))
        return taken[ref]

    track = next(node for node in root.iter("VideoClipTrack") if node.find(".//TrackItem") is not None)
    slots = track.find(".//TrackItems")
    model = slots.find("TrackItem").get("ObjectRef")
    parts = {tag: node for tag, node in ((node.tag, node) for node in (own[model], *(own[ref.get("ObjectRef")] for ref in own[model].iter() if ref.get("ObjectRef"))))}
    clip = parts["SubClip"].find("Clip").get("ObjectRef")
    for node in (own[clip], *parts.values()):
        root.remove(node)
    slots.clear()
    slots.set("Version", "1")
    source, at = {node.get("ObjectID"): node for node in (own[clip], *parts.values())}, 0
    for index, (start, end) in enumerate(targets):
        added = []
        slot = ET.SubElement(slots, "TrackItem", {"Index": str(index)})
        slot.set("ObjectRef", take(source, model, {}, added))
        by_tag = {node.tag: node for node in added}
        where = by_tag["VideoClipTrackItem"].find("ClipTrackItem/TrackItem")
        where.clear()
        where.set("Version", "4")
        if at:
            ET.SubElement(where, "Start").text = str(at)
        at += 5 * SECOND
        ET.SubElement(where, "End").text = str(at)
        by_tag["VideoClip"].find("Clip/ClipID").text = str(uuid.uuid4())
        chain = by_tag["VideoComponentChain"]
        inner = chain.find("ComponentChain")
        box = ET.SubElement(inner, "Components", {"Version": "1"})
        fixed, rest = {}, []
        for preset in _filters(objects, item):
            these = []
            ref = take(objects, preset.find("Component").get("ObjectRef"), {}, these)
            _retime(these, preset, start, end)
            component = these[0]
            body, match = component.find("Component"), component.findtext("MatchName")
            if not index:
                names.append((match, body.findtext("DisplayName") or match))
            number = body.find("ID")
            if number is None:
                number = ET.SubElement(body, "ID")
            if match in FIXED:
                number.text, default = FIXED[match]
                intrinsic = body.find("Intrinsic")
                if intrinsic is None:
                    intrinsic = ET.SubElement(body, "Intrinsic")
                intrinsic.text = "true"
                if chain.find(default) is not None:
                    chain.remove(chain.find(default))
                fixed[match] = ref
            else:
                rest.append(ref)
                number.text = str(len(rest) + 2)
            added += these
        for position, ref in enumerate([fixed[match] for match in FIXED if match in fixed] + rest):
            ET.SubElement(box, "Component", {"Index": str(position), "ObjectRef": ref})
        root.extend(added)
    sequence = next(node for node in root if node.tag == "Sequence").get("ObjectUID")
    # Con identificadores nuevos: los del anterior siguen en el historial de Premiere.
    fresh = {uid: str(uuid.uuid4()) for uid in (node.get("ObjectUID") for node in root) if uid}
    for node in root.iter():
        for name in ("ObjectUID", "ObjectURef"):
            if node.get(name) in fresh:
                node.set(name, fresh[node.get(name)])
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8", xml_declaration=False), fresh[sequence], names

"""Los ajustes preestablecidos (presets) de efectos de Premiere, para aplicarlos desde el lanzador. Sin Qt.

Premiere no deja aplicar un preset ni escribir sus curvas desde fuera. Lo que se hace: carrier() escribe un proyecto
temporal con un clip por cada clip elegido, que ya lleva los efectos del preset, y el panel DowP Presets
(importer_premiere) lo importa, pasa esos efectos a los clips del usuario y borra lo temporal. La plantilla va en el formato de
Premiere 2025, que los siguientes convierten al abrirla. Desde Premiere 25.6, el primero con paneles UXP."""
import base64
import copy
import ctypes
import glob
import gzip
import json
import os
import platform
import re
import threading
import uuid
import wave
import zlib
import xml.etree.ElementTree as ET

from core.logger.logger_manager import logger
from core.quick_launcher.presets_log import note
from core.utils.paths import get_cache_dir, get_src_dir

FIRST_VERSION = (25, 6)
SECOND = 254016000000  # unidades de tiempo de Premiere
FIXED = {"AE.ADBE Opacity": ("2", "DefaultOpacity"), "AE.ADBE Motion": ("1", "DefaultMotion")}  # propios de cada clip, en su orden
LEVEL = re.compile(r"Internal (Channel )?Volume.*")  # lo mismo en los de audio: el nivel, y el de cada canal
# Cómo suena un clip, según lo llama Premiere en su nivel: (ChannelType, canales).
LAYOUTS = {"Mono": ("0", [0]), "Stereo": ("1", [100, 101]), "5.1": ("2", [100, 101, 102, 103, 104, 105])}
OWN, FACTORY = "preset|", "preset-factory|"  # clase de cada fila, con su carpeta detrás
LUMETRI = "lumetri"  # los looks de color de fábrica: van en otro archivo, pero son de la clase FACTORY
USER_FILE = "Effect Presets and Custom Items.prfpset"


def supported(version) -> bool:
    found = re.match(r"(\d+)(?:\.(\d+))?", str(version or ""))
    return bool(found) and (int(found[1]), int(found[2] or 0)) >= FIRST_VERSION


def _documents() -> str:
    if platform.system() == "Windows":  # pudo moverla OneDrive
        found = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, found) == 0:
            return found.value
    return os.path.expanduser("~/Documents")


def resource(folder, name) -> str:
    """Una carpeta de las que trae Premiere. En Mac van dentro de su .app, y él puede dar la ruta de la app o la de dentro."""
    places = [os.path.join(folder or "", *inside, name) for inside in ((), ("Contents",), ("Contents", "Resources"), ("Resources",))]
    return next((place for place in places if folder and os.path.isdir(place)), places[0])


def user_file(version) -> str:
    """La biblioteca del usuario en esa versión: la del último perfil que se usó."""
    major = str(version).split(".")[0]
    found = glob.glob(os.path.join(glob.escape(_documents()), "Adobe", "Premiere Pro", f"{major}.*", "Profile-*", USER_FILE))
    return max(found, key=os.path.getmtime, default="")


def factory_file(folder, locale) -> str:
    """Premiere no trae todas las variantes de un idioma: con es_419 usa los de es_ES."""
    base = resource(folder, "LocalizedPresets")
    near = sorted(glob.glob(os.path.join(glob.escape(base), (locale or "").split("_")[0] + "_*"))) if locale else []
    for option in (os.path.join(base, locale or ""), *near, os.path.join(base, "en_US")):
        path = os.path.join(option, "Effect Presets", "Factory Presets.prfpset")
        if locale and os.path.isfile(path):
            return path
    return ""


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


def _keep(objects, item) -> bytes:
    """El preset con todo lo que usa, comprimido: para aplicarlo sin volver a leer la biblioteca."""
    parts, waiting = {}, [item]
    while waiting:
        node = waiting.pop()
        if node.get("ObjectID") not in parts:
            parts[node.get("ObjectID")] = node
            waiting += [objects[ref.get("ObjectRef")] for ref in node.iter() if ref is not node and ref.get("ObjectRef") in objects]
    root = ET.Element("Preset")
    root.extend(parts.values())
    return zlib.compress(ET.tostring(root), 1)


def listing(path, prefix=OWN) -> tuple:
    """([[nombre, clase, []]], {(clase, nombre): _keep}) de los presets, de video o de audio."""
    rows, seen = [], {}
    for folder, name, item, objects in _walk(path):
        parts = [_component(objects, preset) for preset in _filters(objects, item)]
        kinds = {part.tag if part is not None else "" for part in parts}
        if kinds in ({"VideoFilterComponent"}, {"AudioFilterComponent"}) and (prefix + folder, name) not in seen:
            seen[prefix + folder, name] = _keep(objects, item)
            rows.append([name, prefix + folder, []])
    return rows, seen


def is_camera_look(kind) -> bool:
    """Los SpeedLooks repiten los mismos looks para cada cámara."""
    return kind.startswith(FACTORY) and "/SpeedLooks/" in kind and kind.count("/") > 2


def lumetri_listing(path, stamp) -> tuple:
    """listing() del archivo de Lumetri. Son 24 MB y tarda unos segundos: se lee una vez y se guarda hasta que cambie."""
    kept, key = os.path.join(get_cache_dir(), "quick_lumetri.json"), [1, *stamp]
    try:
        with open(kept, encoding="utf-8") as f:
            data = json.load(f)
        if data["key"] == key:
            return ([[name, kind, []] for name, kind, _ in data["rows"]], {(kind, name): base64.b64decode(blob) for name, kind, blob in data["rows"]})
    except (OSError, ValueError, KeyError, TypeError):
        pass  # aún no está, o es de otra versión
    rows, seen = listing(path, FACTORY)
    try:
        os.makedirs(get_cache_dir(), exist_ok=True)
        with open(kept + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"key": key, "rows": [[name, kind, base64.b64encode(blob).decode()] for (kind, name), blob in seen.items()]}, f)
        os.replace(kept + ".tmp", kept)
    except OSError as e:
        logger.warning(f"No se pudieron guardar los looks de Lumetri: {e}")
    return rows, seen


class Presets:
    """Los del usuario y los de fábrica. Solo vuelve a leer un archivo si cambió."""

    def __init__(self):
        self.rows, self._files, self._read, self._busy, self._told = [], {}, {}, threading.Lock(), None

    def update(self, version, folder, locale) -> bool:
        """-> si cambió la lista. Una biblioteca enorme tarda: mejor en un hilo."""
        with self._busy:
            return self._update(version, folder, locale)

    def _update(self, version, folder, locale):
        factory = factory_file(folder, locale)
        looks = os.path.join(os.path.dirname(factory), "Lumetri Presets.prfpset") if factory else ""
        self._files = {OWN: user_file(version), FACTORY: factory, LUMETRI: looks} if supported(version) else {}
        rows = []
        for prefix, path in self._files.items():
            try:
                stat = os.stat(path)
                stamp = (path, stat.st_mtime_ns, stat.st_size)
                if self._read.get(prefix, (None,))[0] != stamp:
                    self._read[prefix] = (stamp, lumetri_listing(path, stamp) if prefix == LUMETRI else listing(path, prefix))
                rows += self._read[prefix][1][0]
            except FileNotFoundError:
                continue
            except (OSError, ET.ParseError) as e:  # Premiere puede estar escribiéndolo
                logger.warning(f"No se pudieron leer los presets de Premiere: {e}")
                rows += self._read.get(prefix, (None, ([], {})))[1][0]
        changed, self.rows = rows != self.rows, rows
        if version and (changed or self._told != version):
            self._told = version
            own = sum(row[1].startswith(OWN) for row in rows)
            note(f"Premiere {version} ({locale}): {own} presets propios, {len(rows) - own} de fábrica"
                 + "".join(f" · {prefix.rstrip('|')}: {path or 'no se encontró su archivo'}" for prefix, path in self._files.items())
                 + ("" if supported(version) else " · versión sin presets"))
        return changed

    def carrier(self, name, kind, targets, sound=()):
        """sound: los clips de audio elegidos, [(entrada, salida, cómo suena)]. Se usan unos u otros, según sea el preset.
        -> (archivo, identificador de su secuencia, [(matchName, nombre)], si es de audio), o None si ese preset ya no está.
        Sin clips de su tipo, el archivo viene vacío."""
        with self._busy:  # puede estar leyéndola todavía
            kept = next((self._read[prefix][1][1][kind, name] for prefix, path in self._files.items()
                         if path and (kind, name) in self._read.get(prefix, (None, ([], {})))[1][1]), None)
        if not kept:
            return None
        root = ET.fromstring(zlib.decompress(kept))
        objects, is_sound = _objects(root), root.find("AudioFilterComponent") is not None
        targets = sound if is_sound else targets
        if not targets:
            return "", "", [], is_sound
        os.makedirs(get_cache_dir(), exist_ok=True)
        data, sequence, names = (sound_carrier if is_sound else carrier)(objects, root[0], targets)
        # Con un nombre nuevo: el anterior puede seguir en uso.
        target = os.path.join(get_cache_dir(), f"premiere_preset_{sequence[:8]}.prproj")
        for old in glob.glob(os.path.join(glob.escape(get_cache_dir()), "premiere_preset_*.prproj")):
            try:
                os.remove(old)
            except OSError:
                pass  # Premiere aún lo tiene
        with open(target, "wb") as f:
            f.write(gzip.compress(data, 1))
        return target, sequence, names, is_sound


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


def _taker(own):
    """take(objetos, id, {}, lista): copia ese y todo lo que usa, con números que no estén en `own`, y los agrega a la lista."""
    last = max(map(int, own))

    def take(source, ref, taken, added):
        nonlocal last
        if ref in taken:
            return taken[ref]
        last += 1
        taken[ref] = str(last)
        node = copy.deepcopy(source[ref])
        node.set("ObjectID", taken[ref])
        added.append(node)
        for part in node.iter():
            if part is not node and part.get("ObjectRef") in source:
                part.set("ObjectRef", take(source, part.get("ObjectRef"), taken, added))
        return taken[ref]
    return take


def _finish(root) -> tuple:
    """-> (xml, identificador de su secuencia). Con identificadores nuevos: los del anterior siguen en el historial de Premiere."""
    sequence = next(node for node in root if node.tag == "Sequence").get("ObjectUID")
    fresh = {uid: str(uuid.uuid4()) for uid in (node.get("ObjectUID") for node in root) if uid}
    for node in root.iter():
        for name in ("ObjectUID", "ObjectURef"):
            if node.get(name) in fresh:
                node.set(name, fresh[node.get(name)])
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8", xml_declaration=False), fresh[sequence]


def _silence() -> str:
    """Un segundo de silencio, el medio de los clips temporales de audio: si no existiera, Premiere preguntaría dónde está."""
    path = os.path.join(get_cache_dir(), "premiere_silencio.wav")
    if not os.path.isfile(path):
        with open(path + ".tmp", "wb") as f, wave.open(f, "wb") as sound:
            sound.setnchannels(2)
            sound.setsampwidth(2)
            sound.setframerate(48000)
            sound.writeframes(bytes(48000 * 4))
        os.replace(path + ".tmp", path)
    return os.path.normpath(path)


def _sound_effects(objects, item, number) -> list:
    """Los FilterPreset de un preset de audio para un clip de ese ChannelType. Premiere guarda cada efecto tres veces: el original y luego
    los de las otras clases de clip, que pueden llevar los valores de fábrica. Se usa el original, si tiene los mismos controles."""
    order, seen = {}, {}
    for preset in _filters(objects, item):
        component = _component(objects, preset)
        match = LEVEL.sub(r"Internal \1Volume", component.findtext("FilterMatchName") or "")
        own = component.findtext("AudioComponent/ChannelType") or "0"
        nth = seen[match, own] = seen.get((match, own), -1) + 1  # el mismo efecto puede estar varias veces
        order.setdefault((match, nth), []).append((own, len(component.findall("AudioComponent/Component/Params/Param")), preset))
    chosen = []
    for options in order.values():
        alike = next((option for option in options if option[0] == number), options[0])
        chosen.append((options[0] if options[0][1] == alike[1] else alike)[2])
    return chosen


def sound_carrier(objects, item, targets):
    """Como carrier(), con clips de audio. targets: [(entrada, salida, cómo suena)]."""
    root = ET.parse(os.path.join(get_src_dir(), "assets", "premiere", "carrier_audio.xml")).getroot()
    own, names = _objects(root), []
    take = _taker(own)
    for node in root.iter():
        if node.text == "DOWP_SILENCIO":
            node.text = _silence()
    track = next(node for node in root.iter("AudioClipTrack") if node.find(".//TrackItem") is not None)
    slots = track.find(".//TrackItems")
    model = slots.find("TrackItem").get("ObjectRef")
    parts = [own[model], *(own[ref.get("ObjectRef")] for ref in own[model].iter() if ref.get("ObjectRef"))]
    parts.append(own[next(node for node in parts if node.tag == "SubClip").find("Clip").get("ObjectRef")])
    for node in parts:
        root.remove(node)
    slots.clear()
    slots.set("Version", "1")
    source = {node.get("ObjectID"): node for node in parts}
    for index, (start, end, sounds) in enumerate(targets):
        number, channels = LAYOUTS.get(sounds, LAYOUTS["Stereo"])
        layout = json.dumps([{"channellabel": n} for n in channels], separators=(",", ":"))
        config = json.dumps({way: [{"layout": channels, "name": "", "type": 0}] for way in ("in", "out")}, separators=(",", ":"))
        added = []
        slot = ET.SubElement(slots, "TrackItem", {"Index": str(index)})
        slot.set("ObjectRef", take(source, model, {}, added))
        by_tag = {node.tag: node for node in added}
        where = by_tag["AudioClipTrackItem"].find("ClipTrackItem/TrackItem")
        where.find("Start").text, where.find("End").text = str(index * SECOND), str((index + 1) * SECOND)
        by_tag["AudioClipTrackItem"].find("ID").text = str(uuid.uuid4())
        by_tag["AudioClip"].find("Clip/ClipID").text = str(uuid.uuid4())
        chain = by_tag["AudioComponentChain"]
        chain.find("AudioChannelLayout").text, chain.find("ChannelType").text = layout, number
        box = ET.SubElement(chain.find("ComponentChain"), "Components", {"Version": "1"})
        for preset in _sound_effects(objects, item, number):
            these = []
            ref = take(objects, preset.find("Component").get("ObjectRef"), {}, these)
            _retime(these, preset, start, end)
            component = these[0]
            sound, match = component.find("AudioComponent"), component.findtext("FilterMatchName")
            if not index:
                names.append((match, sound.findtext("Component/DisplayName") or match))
            for node, tag, text in ((sound, "AudioChannelLayout", layout), (sound, "ChannelType", number), (component, "ChannelConfigData", config)):
                place = node.find(tag)
                if place is None:
                    place = ET.SubElement(node, tag)
                place.text = text
            body = sound.find("Component")
            own_id = body.find("ID")
            if own_id is None:
                own_id = ET.SubElement(body, "ID")
            own_id.text = str(len(box) + 3)  # el 1 y el 2 son sus niveles
            ET.SubElement(box, "Component", {"Index": str(len(box)), "ObjectRef": ref})
            added += these
        root.extend(added)
    return *_finish(root), names


def carrier(objects, item, targets):
    """El proyecto temporal. targets: [(entrada, salida)] de cada clip elegido, en unidades de Premiere.
    -> (xml, identificador de la secuencia, [(matchName, nombre para mostrar)] de sus efectos)"""
    root = ET.parse(os.path.join(get_src_dir(), "assets", "premiere", "carrier.xml")).getroot()
    own, names = _objects(root), []
    take = _taker(own)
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
        version = where.get("Version")
        where.clear()
        where.set("Version", version)
        ET.SubElement(where, "Start").text = str(at)  # también el 0: hasta la 2025 es obligatorio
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
    return *_finish(root), names

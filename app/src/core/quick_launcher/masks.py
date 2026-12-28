"""Las propiedades animadas de las máscaras de Premiere. Van dentro de cada efecto, y a los paneles no se las enseña: solo salen en el archivo
de la secuencia exportada. Se lee una vez, y luego basta con saber dónde está el cabezal. Se curvan como las demás (ver curves.edit)."""
import bisect
import glob
import gzip
import os
import uuid
import xml.etree.ElementTree as ET

from core.quick_launcher import curves
from core.utils.paths import get_cache_dir


def export_path() -> str:
    """Dónde pedir la exportación que se va a leer. No es la de aplicar una curva: pueden coincidir."""
    os.makedirs(get_cache_dir(), exist_ok=True)
    for old in glob.glob(os.path.join(glob.escape(get_cache_dir()), "premiere_masks_*.prproj")):
        try:
            os.remove(old)
        except OSError:
            pass  # Premiere aún lo tiene
    return os.path.join(get_cache_dir(), f"premiere_masks_{uuid.uuid4().hex[:8]}.prproj")


def read(path, guid) -> dict:
    """{(pista, inicio del clip): [propiedad con dos fotogramas clave o más]} de la secuencia con ese identificador."""
    with open(path, "rb") as f:
        data = f.read()
    root = ET.fromstring(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
    objects = {node.get("ObjectID") or node.get("ObjectUID"): node for node in root if node.get("ObjectID") or node.get("ObjectUID")}
    sequence = next((node for node in root if node.tag == "Sequence" and _same(node.get("ObjectUID"), guid)), None)
    found = {}
    for n, track in enumerate(curves._tracks(sequence, objects)) if sequence is not None else ():
        for ref in track.findall("ClipTrack/ClipItems/TrackItems/TrackItem") if track is not None else ():
            item = objects.get(ref.get("ObjectRef"))
            rows = _clip(item, objects) if item is not None else []
            if rows:
                found[n, int(item.findtext("ClipTrackItem/TrackItem/Start") or 0)] = rows
    return found


def _same(one, other) -> bool:
    return (one or "").strip("{}").lower() == (other or "").strip("{}").lower()


def _clip(item, objects) -> list:
    rows, times = [], {}
    for part in curves.components(item, objects):
        match = part.findtext("MatchName")
        nth = times[match] = times.get(match, -1) + 1
        inside = curves.masks_of(part, objects)
        for m, mask in enumerate(inside):
            name = mask.findtext("Component/DisplayName") or ""
            if len(inside) > 1:
                name = f"{name} {mask.findtext('Component/InstanceName') or m + 1}"
            for ref in mask.iter("Param"):
                param = objects.get(ref.get("ObjectRef"))
                known = _keys(param) if param is not None else None
                if known:
                    rows.append({"match": match, "nth": nth, "mask": m, "param": int(ref.get("Index")), "label": param.findtext("Name"),
                                 "effect": name, "times": known[0], "all": known[1], "path": param.tag == "ArbVideoComponentParam"})
    return rows


def _keys(param):
    """(tiempos, valores), o None si no es una propiedad que se pueda curvar."""
    keys = [key.split(",") for key in (param.findtext("Keyframes") or "").strip().split(";") if key.strip()]
    if len(keys) < 2 or not param.findtext("Name") or param.findtext("DiscontinuousInterpolate") == "true":
        return None
    try:
        times = [int(key[0]) for key in keys]
        if param.tag == "ArbVideoComponentParam":
            return times, [curves.read_path(key[1])[::2] for key in keys]  # sin los puntos: solo si se parecen
        values = [[float(n) for n in key[1].split(":")] for key in keys]
    except (ValueError, IndexError):
        return None  # una casilla, el rastreador...
    if param.tag == "PointComponentParam":
        return times, values
    return (times, [value[0] for value in values]) if param.tag == "VideoComponentParam" and param.findtext("ParameterControlType") != "5" else None


def rows(found, place) -> list:
    """Las que están entre dos fotogramas clave ahí, como las cuenta el panel. place: {"track", "start", "at", "speed", "back"}."""
    here = []
    if place.get("sound"):
        return here
    for one in found.get((place["track"], int(place["start"])), ()):
        times, n = one["times"], bisect.bisect_right(one["times"], int(place["at"])) - 1
        if not 0 <= n < len(times) - 1:
            continue
        values = one["all"][n:n + 2]
        if one["path"]:
            if values[0] != values[1]:
                continue  # con otros puntos a cada lado no hay a dónde llevarlos
            values = []
        here.append({**{key: one[key] for key in ("match", "nth", "mask", "param", "label", "effect", "path")}, "track": place["track"],
                     "start": str(place["start"]), "from": str(times[n]), "to": str(times[n + 1]), "keys": [str(time) for time in times],
                     "values": values[::-1] if place["back"] else values, "speed": place["speed"], "back": place["back"], "color": one["path"]})
    return here

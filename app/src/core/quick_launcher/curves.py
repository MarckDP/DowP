"""Las curvas de velocidad de DowP Quick y cómo se escriben en Premiere. Sin Qt.

Una curva dice cómo va una propiedad de un fotograma clave al siguiente, con el tiempo y el recorrido de 0 a 1:
  ("asas", x1, y1, x2, y2)     como cubic-bezier
  ("elastico", fuerza, veces)  se pasa y vuelve, cada vez menos
  ("rebote", fuerza, veces)    choca con el destino y rebota

Premiere deja leer y poner fotogramas clave, pero no sus asas. Por eso se exporta la secuencia (exportAsProject, por DowP
Importer), aquí se cambian los del tramo elegido en ese archivo, y DowP Presets lo importa y sustituye solo los efectos
cambiados. Los tramos vecinos no se tocan: el modo de un fotograma clave solo manda en el tramo que sale de él."""
import base64
import bisect
import copy
import functools
import glob
import gzip
import math
import os
import struct
import uuid
import xml.etree.ElementTree as ET

from core.utils.paths import get_cache_dir

SECOND = 254016000000  # unidades de tiempo de Premiere
LOW, HIGH = -4.0, 5.0  # hasta dónde se puede exagerar un asa
BEZIER = "5"
PRESETS = (("soft", ("asas", .65, 0, .35, 1)), ("arrive", ("asas", .15, .85, .3, 1)), ("leave", ("asas", .7, 0, .85, .15)),
           ("sharp", ("asas", .85, 0, .1, 1)), ("over", ("asas", .34, 1.56, .64, 1)), ("back", ("asas", .5, -.45, .4, 1)),
           ("elastic", ("elastico", .4, 4)), ("bounce", ("rebote", .3, 3)))


class Problem(Exception):
    """Su mensaje es el código que entiende el lanzador."""


# --- la forma ---

def is_valid(curve) -> bool:
    try:
        kind, *numbers = curve
        if not all(isinstance(n, (int, float)) and math.isfinite(n) for n in numbers):
            return False
        if kind == "asas":
            x1, y1, x2, y2 = numbers
            return 0 <= x1 <= 1 and 0 <= x2 <= 1 and LOW <= y1 <= HIGH and LOW <= y2 <= HIGH
        force, times = numbers
        return kind in ("elastico", "rebote") and 0 <= force <= 1 and times in range(1, 7)
    except (TypeError, ValueError):
        return False


def _bezier(t, a, b, c, d):
    u = 1 - t
    return u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d


def _solve(x, x1, x2):
    """En qué punto del bezier se está a la altura x del tiempo."""
    low, high = 0.0, 1.0
    for _ in range(24):
        middle = (low + high) / 2
        low, high = (middle, high) if _bezier(middle, 0, x1, x2, 1) < x else (low, middle)
    return low


def bounces(force, times) -> list:
    """[(inicio, fin, altura)] de cada salto. El primero, sin altura, es la caída."""
    keep = .25 + .5 * force
    wide = [math.sqrt(keep) ** n for n in range(1, times + 1)]
    unit = 1 / (1 + 2 * sum(wide))
    at, found = unit, [(0, unit, None)]
    for n, width in enumerate(wide, 1):
        found.append((at, at + 2 * width * unit, keep ** n))
        at += 2 * width * unit
    return found


def value(curve, x) -> float:
    """Cuánto del recorrido lleva."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    if curve[0] == "asas":
        _, x1, y1, x2, y2 = curve
        return _bezier(_solve(x, x1, x2), 0, y1, y2, 1)
    _, force, times = curve
    if curve[0] == "elastico":
        return 1 - math.exp(-(9 - 6 * force) * x) * math.cos((times + .5) * math.pi * x) * (1 - x ** 6)
    for start, end, high in bounces(force, times):
        if x <= end:
            return (x / end) ** 2 if high is None else 1 - high * (1 - ((2 * x - start - end) / (end - start)) ** 2)
    return 1.0


def slope(curve, x) -> float:
    return (value(curve, x + 1e-4) - value(curve, x - 1e-4)) / (min(x + 1e-4, 1) - max(x - 1e-4, 0))


def ends(curve) -> tuple:
    """De una con asas: la velocidad al salir y al llegar."""
    _, x1, y1, x2, y2 = curve
    return y1 / x1, (1 - y2) / (1 - x2)


def speeds(curve) -> list:
    """[(x, velocidad)]. En el rebote salta en cada golpe."""
    if curve[0] == "asas":
        _, x1, y1, x2, y2 = curve
        found = []
        for i in range(161):
            t = i / 160
            rate = [3 * (1 - t) ** 2 * a + 6 * (1 - t) * t * (b - a) + 3 * t * t * (1 - b) for a, b in ((x1, x2), (y1, y2))]
            found.append((_bezier(t, 0, x1, x2, 1), rate[1] / max(rate[0], 1e-4)))
        return found
    if curve[0] == "rebote":
        found = []
        for start, end, high in bounces(*curve[1:]):
            top = 2 / end if high is None else 4 * high / (end - start)
            found += [(0, 0), (end, top)] if high is None else [(start, -top), (end, top)]
        return found
    return [(x, (value(curve, x + .001) - value(curve, x - .001)) / .002) for x in (.002 + i / 300 * .996 for i in range(301))]


def turns(curve) -> list:
    """Dónde se da la vuelta el movimiento."""
    if curve[0] == "asas":
        return [_bezier(t, 0, curve[1], curve[3], 1) for t in _roots(curve)]
    if curve[0] == "rebote":
        found = []
        for start, end, high in bounces(*curve[1:]):
            found += [end] if high is None else [(start + end) / 2, end]
        return [x for x in found if x < .999]
    ys = [value(curve, i / 400) for i in range(401)]
    return [i / 400 for i in range(1, 392) if (ys[i] - ys[i - 1]) * (ys[i + 1] - ys[i]) < 0]


def _roots(curve) -> list:
    """Los puntos del bezier con velocidad cero, sin contar las puntas."""
    _, _, y1, _, y2 = curve
    a, b = 1 + 3 * y1 - 3 * y2, 2 * y2 - 4 * y1
    if abs(a) < 1e-9:
        found = [-y1 / b] if abs(b) > 1e-9 else []
    else:
        inside = b * b - 4 * a * y1
        found = sorted((-b + sign * math.sqrt(inside)) / (2 * a) for sign in (1, -1)) if inside > 1e-12 else []
    return [t for t in found if 1e-6 < t < 1 - 1e-6]


def frames(curve, moves=False, color=False) -> int:
    """Cuántos fotogramas clave hacen falta. moves: es una posición."""
    if color:
        return 2 + len(steps(curve))
    return 2 if curve[0] == "asas" and not moves else 2 + len(turns(curve))


def simulated(row, curve) -> bool:
    """Esa propiedad no admite esa curva, y hay que imitarla con más fotogramas clave. Elástica y rebote los llevan en cualquiera."""
    if row.get("color"):
        return frames(curve, color=True) > 2
    return is_point(row) and curve[0] == "asas" and frames(curve, True) > 2


def decibels(row):
    """[desde, hasta] del volumen de un clip de audio, o None si es otra propiedad. Premiere lo cuenta de 0 a 1, y 1 son 15 dB."""
    if not row.get("sound") or not row["match"].startswith("Internal ") or not row["values"]:
        return None
    return [20 * math.log10(value) + 15 if value > 0 else -math.inf for value in row["values"]]


def is_point(row) -> bool:
    return bool(row["values"]) and isinstance(row["values"][0], list)


# --- los tramos que entiende Premiere: velocidad e influencia en cada punta ---

@functools.lru_cache(maxsize=32)
def pieces(curve, moves=False) -> list:
    """[(x0, y0, x1, y1, velocidad e influencia al salir, velocidad e influencia al llegar)]. Una posición solo tiene velocidad a lo
    largo de su recorrido, nunca negativa: se parte donde se da la vuelta."""
    if curve[0] == "asas":
        _, x1, y1, x2, y2 = curve
        x1, x2 = max(x1, .001), min(x2, .999)
        cuts, found = [0.0, *(_roots(curve) if moves else ()), 1.0], []
        for a, b in zip(cuts, cuts[1:]):
            xs, ys = _split(a, b, 0, x1, x2, 1), _split(a, b, 0, y1, y2, 1)
            wide = xs[3] - xs[0]
            out, into = max(xs[1] - xs[0], wide * .001), max(xs[3] - xs[2], wide * .001)
            found.append((xs[0], ys[0], xs[3], ys[3], (ys[1] - ys[0]) / out, out / wide, (ys[3] - ys[2]) / into, into / wide))
        return found
    if curve[0] == "rebote":  # parábolas: con un tercio de influencia salen exactas
        found = []
        for start, end, high in bounces(*curve[1:]):
            if high is None:
                found.append((0.0, 0.0, end, 1.0, 0.0, 1 / 3, 2 / end, 1 / 3))
            else:
                middle, top = (start + end) / 2, 4 * high / (end - start)
                found += [(start, 1.0, middle, 1 - high, -top, 1 / 3, 0.0, 1 / 3), (middle, 1 - high, end, 1.0, 0.0, 1 / 3, top, 1 / 3)]
        return found
    cuts = [0.0, *turns(curve), 1.0]
    return [_fit(curve, a, b, 0.0 if n else slope(curve, a), 0.0 if n < len(cuts) - 2 else slope(curve, b))
            for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]


def _split(a, b, *points) -> list:
    """Los puntos de control del trozo entre a y b de un bezier."""
    def blossom(*at):
        row = list(points)
        for t in at:
            row = [p + (q - p) * t for p, q in zip(row, row[1:])]
        return row[0]
    return [blossom(a, a, a), blossom(a, a, b), blossom(a, b, b), blossom(b, b, b)]


def _fit(curve, a, b, out, into):
    """Las influencias con las que un bezier se parece más a ese trozo, sabiendo ya las velocidades."""
    wide, ya, yb = b - a, value(curve, a), value(curve, b)
    wanted = [value(curve, a + wide * i / 12) for i in range(1, 12)]

    def far(left, right):
        return max(abs(_bezier(_solve(i / 12, left, 1 - right), ya, ya + out * left * wide, yb - into * right * wide, yb) - wanted[i - 1])
                   for i in range(1, 12))
    best, step = (far(.35, .35), .35, .35), .15
    while step > .01:
        near = min((far(x, y), x, y) for x in (best[1] - step, best[1], best[1] + step) for y in (best[2] - step, best[2], best[2] + step)
                   if .02 <= x <= .98 and .02 <= y <= .98)
        if near[0] < best[0] - 1e-9:
            best = near
        else:
            step /= 2
    return a, ya, b, yb, out, best[1], into, best[2]


@functools.lru_cache(maxsize=32)
def steps(curve) -> list:
    """[(x, y)] entre las puntas, para dibujar la curva con tramos rectos: en un color, Premiere no hace caso de las asas."""
    points = [(x, value(curve, x)) for x in sorted({*(i / 240 for i in range(241)), *turns(curve)})]  # sin saltarse ningún golpe

    def split(a, b):
        (x0, y0), (x1, y1) = points[a], points[b]
        far, at = max(((abs(points[i][1] - y0 - (y1 - y0) * (points[i][0] - x0) / (x1 - x0)), i) for i in range(a + 1, b)), default=(0, 0))
        return [*split(a, at), points[at], *split(at, b)] if far > .006 else []
    return split(0, len(points) - 1)


# --- los fotogramas clave de una propiedad ---

def _numbers(text) -> list:
    return [float(n) for n in text.split(":")]


class _Path:
    """El recorrido de una posición entre dos fotogramas clave. En fracciones del cuadro, sin mirar su forma: así lo mide Premiere."""

    def __init__(self, left, right):
        start, end = _numbers(left[1]), _numbers(right[1])
        out = [float(n) for n in left[12:14]] if len(left) >= 14 else [0, 0]
        into = [float(n) for n in right[10:12]] if len(right) >= 14 else [0, 0]
        controls = self.controls = [start, [a + b for a, b in zip(start, out)], [a + b for a, b in zip(end, into)], end]
        self.points = [[_bezier(i / 400, *(c[axis] for c in controls)) for axis in (0, 1)] for i in range(401)]
        self.along = [0.0]
        for p, q in zip(self.points, self.points[1:]):
            self.along.append(self.along[-1] + math.dist(p, q))
        self.length = self.along[-1]

    def handles(self, a, b) -> tuple:
        """Las asas, hacia fuera de cada punta, para ir de una parte del recorrido a otra."""
        if 0 <= min(a, b) and max(a, b) <= 1:
            places = []
            for part in (a, b):
                want = part * self.length
                i = min(max(bisect.bisect_left(self.along, want), 1), 400)
                step = self.along[i] - self.along[i - 1]
                places.append((i - 1 + ((want - self.along[i - 1]) / step if step else 0)) / 400)
            axes = [_split(*places, *(c[axis] for c in self.controls)) for axis in (0, 1)]
            return [axis[1] - axis[0] for axis in axes], [axis[2] - axis[3] for axis in axes]
        far = (b - a) * self.length / 3  # se sale del recorrido: lo más parecido
        return [d * far for d in self.at(a)[1]], [-d * far for d in self.at(b)[1]]

    def at(self, part) -> tuple:
        """(punto, dirección) a esa parte del recorrido. Antes del principio y después del final sigue recto."""
        want = part * self.length
        i = min(max(bisect.bisect_left(self.along, want), 1), 400)
        p, q = self.points[i - 1], self.points[i]
        step = self.along[i] - self.along[i - 1]
        if step <= 0:
            return p, (0.0, 0.0)
        way = [(b - a) / step for a, b in zip(p, q)]
        return [a + w * (want - self.along[i - 1]) for a, w in zip(p, way)], way


def _write(numbers) -> str:
    return ":".join(repr(float(n)) for n in numbers)


def shape(text, start, curve, frame=0, moves=False, end=None, handles=None, back=False, straight=False, sound=False) -> tuple:
    """Los fotogramas clave de una propiedad, con la curva en el tramo que empieza en `start`. frame: lo que dura un fotograma,
    para que los añadidos caigan en uno. end, handles: si ahí ya se puso otra curva, dónde acaba de verdad el tramo y las asas que tenía
    su recorrido (ver Made). back: el clip va en reversa, así que se ve del último al primero. straight: su recorrido, en línea recta. sound: es de audio, y sus valores van de 0 a 1.
    -> (texto, los tiempos de los añadidos, esas asas)"""
    keys = [key.split(",") for key in text.strip().split(";") if key.strip()]
    n = next((n for n, key in enumerate(keys[:-1]) if int(key[0]) == start), None)
    if n is None or len(keys[n]) < 8:
        raise Problem("changed")
    if end:
        last_one = next((m for m, key in enumerate(keys) if int(key[0]) == end), None)
        if last_one is None or last_one <= n:
            raise Problem("changed")
        del keys[n + 1:last_one]
    left, right = keys[n], keys[n + 1]
    if handles and len(left) >= 14 and len(right) >= 14:
        left[12:14], right[10:12] = handles
        for key, own in zip((left, right), handles):
            if key[8] == "0" and any(map(float, own)):  # se había puesto recto
                key[8:10] = BEZIER, "0"
    handles = [left[12:14], right[10:12]] if moves and len(left) >= 14 and len(right) >= 14 else None
    if straight and handles and _numbers(left[1]) != _numbers(right[1]):  # si vuelve al mismo sitio, recto no se movería
        for key, own, other in ((left, 12, 10), (right, 10, 12)):
            key[own:own + 2] = "0", "0"
            # Solo este lado: si el otro tiene su forma, se queda. En automático, Premiere volvería a curvar los dos.
            key[8:10] = (BEZIER, "0") if any(map(float, key[other:other + 2])) else ("0", "0")
    begin, total = int(left[0]), int(right[0]) - int(left[0])
    seconds = total / SECOND
    parts = pieces(curve, moves)
    if back:
        parts = [(1 - x1, 1 - y1, 1 - x0, 1 - y0, into, into_wide, out, out_wide) for x0, y0, x1, y1, out, out_wide, into, into_wide in reversed(parts)]
    path = _Path(left, right) if moves else None
    if moves and not path.length:
        return text, [], handles
    first, last = _numbers(left[1]), _numbers(right[1])
    if not moves and (len(first) != 1 or len(last) != 1):
        raise Problem("kind")
    reach = path.length if moves else last[0] - first[0]

    def when(x):
        ticks = total * x
        return round(round(ticks / frame) * frame if frame and total / frame > 3 * len(parts) else ticks)
    times = [0, *(when(part[2]) for part in parts[:-1]), total]
    if any(b <= a for a, b in zip(times, times[1:])):  # el tramo es muy corto para ponerlos en fotogramas enteros
        times = [0, *(round(total * part[2]) for part in parts[:-1]), total]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise Problem("short")

    made = []
    for part, a, b in zip(parts, times, times[1:]):
        x0, _, x1, y1, out, out_wide, into, into_wide = part
        rate = reach / seconds * (x1 - x0) * total / (b - a)  # al llevarlo a un fotograma entero, el trozo se estira un poco
        if moves:
            out, into = abs(out), abs(into)
        before = made[-1] if made else left
        before[2], before[6], before[7] = BEZIER, repr(out * rate), repr(out_wide)
        after = right if part is parts[-1] else copy.copy(left)
        if after is not right:
            after[0], after[3] = str(begin + b), "0"
            level = None if moves else first[0] + reach * y1
            if sound:
                level = max(min(0.0, first[0], last[0]), min(max(1.0, first[0], last[0]), level))
            after[1] = _write(path.at(y1)[0]) if moves else repr(level)
            if moves and len(after) >= 14:
                after[10:14] = ["0"] * 4
        after[4], after[5] = repr(into * rate), repr(into_wide)
        if moves and len(parts) > 1 and len(before) >= 14:  # las de antes eran para el recorrido entero
            out_handle, into_handle = path.handles(part[1], y1)
            before[12:14], after[10:12] = map(repr, out_handle), map(repr, into_handle)
        if after is not right:
            made.append(after)
    # Con la marca de lineal, Premiere le borra el asa de llegada en cuanto se toca. El tramo que sale de él no cambia: ya lleva su
    # velocidad de siempre. Uno mantenido se deja: ahí la marca sí manda.
    if right[2] == "0":
        right[2] = BEZIER
    return ";".join(",".join(key) for key in keys[:n + 1] + made + keys[n + 1:]) + ";", [int(key[0]) for key in made], handles


def _ends(text, start, end) -> tuple:
    keys = [key.split(",") for key in text.strip().split(";") if key.strip()]
    times = [int(key[0]) for key in keys]
    if start not in times or end not in times or start >= end:
        raise Problem("changed")
    return keys, times.index(start), times.index(end)


def _baked(points, start, end, frame, curve, back) -> list:
    """[(tiempo, y)] de los puntos que caen dentro del tramo, uno por fotograma como mucho: si es corto, varios caen en el mismo. Al llevarlo
    a un fotograma entero, lo que vale la curva justo ahí."""
    made, total = [], end - start
    for x, y in sorted(points):
        time = start + (round(total * x / frame) * frame if frame else round(total * x))
        if (made[-1][0] if made else start) < time < end:
            x = (time - start) / total
            made.append((time, y if not frame else 1 - value(curve, 1 - x) if back else value(curve, x)))
    return made


def _steps(curve, back) -> list:
    return [(1 - x, 1 - y) for x, y in reversed(steps(curve))] if back else steps(curve)


def read_path(text) -> tuple:
    """La forma de una máscara: (cómo empieza, los números de cada punto, lo que lo separa y cierra). El punto y sus dos asas, seis por punto.
    Dos se pueden mezclar si solo cambian los números. ValueError si no es una forma que se conozca."""
    data = base64.b64decode(text)
    if data[:4] == b"2cin":  # la de las máscaras de antes
        head, at, extra = 16, 12, 8
    elif data[:8] == struct.pack("<II", 2, 1) and data[8:9] == b"V":
        head, at, extra = 21, 17, 4
    else:
        raise ValueError("path")
    count, = struct.unpack_from("<I", data, at)
    size = 24 + extra
    if not count or len(data) != head + count * size + (head == 21):
        raise ValueError("path")
    numbers, rest = [], []
    for at in range(head, head + count * size, size):
        rest += [data[at:at + 4], data[at + 28:at + size]]
        numbers += struct.unpack_from("<6f", data, at + 4)
    return data[:head], numbers, (*rest, data[head + count * size:])


def write_path(head, numbers, rest) -> str:
    points = (rest[2 * n] + struct.pack("<6f", *numbers[6 * n:6 * n + 6]) + rest[2 * n + 1] for n in range(len(numbers) // 6))
    return base64.b64encode(head + b"".join(points) + rest[-1]).decode()


def shape_path(text, start, end, curve, frame=0, back=False) -> tuple:
    """Como shape(), para la forma de una máscara: Premiere la lleva siempre en línea recta de una a otra."""
    keys, n, m = _ends(text, start, end)
    try:
        (head, first, rest), (*_, last, other) = read_path(keys[n][1]), read_path(keys[m][1])
    except (ValueError, IndexError):
        raise Problem("kind") from None
    if other != rest:
        raise Problem("kind")
    made = [[str(time), write_path(head, [a + (b - a) * y for a, b in zip(first, last)], rest)] for time, y in _baked(_steps(curve, back), start, end, frame, curve, back)]
    return ";".join(",".join(key) for key in keys[:n + 1] + made + keys[m:]) + ";", [int(key[0]) for key in made], None


def shape_color(text, start, end, curve, frame=0, back=False) -> tuple:
    """Como shape(), para un color: un número con los cuatro canales, de 16 bits cada uno. Lo que hubiera entre start y end se sustituye."""
    keys, n, m = _ends(text, start, end)
    left, right = keys[n], keys[m]
    if not (left[1].isdigit() and right[1].isdigit()):
        raise Problem("kind")
    first, last = ([int(key[1]) >> shift & 0xFFFF for shift in (48, 32, 16, 0)] for key in (left, right))
    made, points = [], [(0.0, 0.0), *_steps(curve, back), (1.0, 1.0)]
    # Otro donde un canal llega a su tope: si la curva se pasa mucho, de ahí en adelante se queda quieto.
    stops = {(top - a) / (b - a) for a, b in zip(first, last) if a != b for top in (0, 0xFF00)} - {0.0, 1.0}
    for (x0, y0), (x1, y1) in list(zip(points, points[1:])):
        points += [(x0 + (x1 - x0) * (y - y0) / (y1 - y0), y) for y in stops if min(y0, y1) < y < max(y0, y1)]
    for time, y in _baked(points, start, end, frame, curve, back):
        color = 0
        for a, b in zip(first, last):
            color = color << 16 | min(max(round(a + (b - a) * y), 0), 0xFF00)
        made.append([str(time), str(color), *"000000"])
    left[2] = "0"  # si estaba mantenido, no se movería
    return ";".join(",".join(key) for key in keys[:n + 1] + made + keys[m:]) + ";", [int(key[0]) for key in made], None


# --- el archivo ---

def export_path() -> str:
    """Dónde pedir la exportación. Con un nombre nuevo: el anterior puede seguir en uso."""
    os.makedirs(get_cache_dir(), exist_ok=True)
    for old in glob.glob(os.path.join(glob.escape(get_cache_dir()), "premiere_curve_*.prproj")):
        try:
            os.remove(old)
        except OSError:
            pass  # Premiere aún lo tiene
    return os.path.join(get_cache_dir(), f"premiere_curve_{uuid.uuid4().hex[:8]}.prproj")


def _refs(node):
    for part in node.iter():
        if part is not node:
            for name in ("ObjectRef", "ObjectURef"):
                if part.get(name):
                    yield part.get(name)


def _reach(start, objects) -> set:
    found, waiting = set(), [start]
    while waiting:
        one = waiting.pop()
        if one not in found and one in objects:
            found.add(one)
            waiting += _refs(objects[one])
    return found


def _number_again(box):
    for n, child in enumerate(child for child in box if child.get("Index") is not None):
        child.set("Index", str(n))


def _prune(root, objects, sequence, keep):
    """Deja solo los clips de `keep`: en un proyecto grande, importar lo demás tardaría."""
    kept = {item.get("ObjectID") for item in keep}
    dropped = set()
    for name in _refs(sequence):
        group = objects.get(name)
        if group is None or not group.tag.endswith("TrackGroup"):
            continue
        for track in (objects[ref] for ref in _refs(group) if ref in objects and objects[ref].tag.endswith("Track")):
            for box in track.iter("TrackItems"):
                for ref in list(box):
                    if ref.get("ObjectRef") not in kept:
                        dropped.add(ref.get("ObjectRef"))
                        box.remove(ref)
                _number_again(box)
    gone = {node.get("ObjectID") for node in root if node.tag == "Link" and dropped & set(_refs(node))}
    for node in root:
        for box in list(node.iter()):
            lost = [child for child in box if child.get("ObjectRef") in gone] if gone else []
            for child in lost:
                box.remove(child)
            if lost:
                _number_again(box)
    # En el panel de proyecto, solo los medios de esos clips.
    needed = _reach(sequence.get("ObjectUID"), objects)
    for node in root:
        if node.tag not in ("RootProjectItem", "BinProjectItem"):
            continue
        box = node.find("ProjectItemContainer/Items")
        for ref in list(box) if box is not None else ():
            item = objects.get(ref.get("ObjectURef"))
            if item is not None and item.tag == "ClipProjectItem":
                clip = item.find("MasterClip")
                master = objects.get(clip.get("ObjectURef")) if clip is not None else None
                if master is not None and master.get("ObjectUID") not in needed and sequence.get("ObjectUID") not in _reach_near(master, objects):
                    box.remove(ref)
        if box is not None:
            _number_again(box)
    start = next(node for node in root if node.tag == "Project" and node.get("ObjectRef")).get("ObjectRef")
    alive = _reach(start, objects)
    # Los datos binarios repetidos solo van en el primero que los usa; los demás llevan su huella. Si ese se quita, pasan al siguiente:
    # sin ellos, Premiere no importa nada y no lo dice.
    data = {part.get("BinaryHash"): part.text for part in root.iter() if part.get("BinaryHash") and (part.text or "").strip()}
    for node in list(root):
        name = node.get("ObjectID") or node.get("ObjectUID")
        if name and name not in alive:
            root.remove(node)
    for part in root.iter():
        if part.get("BinaryHash") in data:
            part.text = data.pop(part.get("BinaryHash"))


def _reach_near(master, objects) -> set:
    """Las secuencias que son ese medio, sin entrar en lo que tienen dentro."""
    found, waiting, seen = set(), [master], set()
    while waiting:
        for ref in _refs(waiting.pop()):
            node = objects.get(ref)
            if node is None or ref in seen:
                continue
            seen.add(ref)
            if node.tag == "Sequence":
                found.add(ref)
            else:
                waiting.append(node)
    return found


def _tracks(sequence, objects, sound=False) -> list:
    wanted = "AudioTrackGroup" if sound else "VideoTrackGroup"
    group = next((objects[ref] for ref in _refs(sequence) if ref in objects and objects[ref].tag == wanted), None)
    return [objects.get(ref.get("ObjectURef")) for ref in group.findall("TrackGroup/Tracks/Track")] if group is not None else []


def _item(track, start, objects):
    for ref in track.findall("ClipTrack/ClipItems/TrackItems/TrackItem") if track is not None else ():
        item = objects.get(ref.get("ObjectRef"))
        if item is not None and int(item.findtext("ClipTrackItem/TrackItem/Start") or 0) == start:
            return item
    return None


def components(item, objects) -> list:
    owner = item.find("ClipTrackItem/ComponentOwner/Components")
    chain = objects.get(owner.get("ObjectRef")) if owner is not None else None
    refs = chain.findall("ComponentChain/Components/Component") if chain is not None else []
    return [objects[ref.get("ObjectRef")] for ref in refs if ref.get("ObjectRef") in objects]


def masks_of(component, objects) -> list:
    """Las máscaras de un efecto, en su orden."""
    refs = component.findall("SubComponents/SubComponent")
    return [objects[ref.get("ObjectRef")] for ref in refs if "Mask" in (objects[ref.get("ObjectRef")].findtext("MatchName") or "")]


def _component(item, match, nth, objects, mask=None):
    """El efecto; o, con mask, esa máscara suya."""
    same = [part for part in components(item, objects) if (part.findtext("MatchName") or part.findtext("FilterMatchName")) == match]  # el segundo, los de audio
    if mask is None or nth >= len(same):
        return same[nth] if nth < len(same) else None
    inside = masks_of(same[nth], objects)
    return inside[mask] if mask < len(inside) else None


def place(row) -> tuple:
    """La propiedad de esa fila."""
    return row["track"], str(row["start"]), row["match"], row["nth"], row["param"], row.get("mask"), bool(row.get("sound"))


class Made:
    """Los fotogramas clave que añadió una curva, para que otra en el mismo sitio los sustituya en vez de curvar solo un pedazo."""

    def __init__(self):
        self._spans = {}

    def keep(self, sequence, rows, added):
        for row, (times, handles) in zip(rows, added):
            spans = self._spans.setdefault((sequence, *place(row)), {})
            for start in [start for start in spans if int(row["from"]) <= int(start) < int(row["to"])]:
                del spans[start]
            if times:
                spans[row["from"]] = {"to": row["to"], "values": row["values"], "times": times, "handles": handles}

    def join(self, sequence, row) -> dict:
        """La fila del panel; si está dentro de lo que puso una curva, la del tramo entero. Si se cambió a mano o se deshizo, tal cual."""
        times = [int(time) for time in row["keys"]]
        for start, span in self._spans.get((sequence, *place(row)), {}).items():
            first, last = int(start), int(span["to"])
            if first <= int(row["from"]) and int(row["to"]) <= last and [t for t in times if first <= t <= last] == [first, *span["times"], last]:
                return {**row, "from": start, "to": span["to"], "values": span["values"], "handles": span["handles"], "whole": True}
        return row


def edit(path, rows, curve, frame=0, straight=False) -> tuple:
    """Pone la curva en el archivo exportado y lo deja solo con los clips que cambian.
    rows: [{"track", "start", "match", "nth", "param", "from"}]: el clip, el efecto, la propiedad y el fotograma clave donde empieza.
    Con "sound", la pista es de audio.
    Con "whole", el tramo llega hasta "to" y lo de en medio lo puso otra curva (ver Made). straight: el recorrido de las posiciones, recto.
    -> (el identificador de su secuencia, [(tiempos añadidos, asas)] de cada fila)"""
    with open(path, "rb") as f:
        data = f.read()
    root = ET.fromstring(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
    objects = {node.get("ObjectID") or node.get("ObjectUID"): node for node in root if node.get("ObjectID") or node.get("ObjectUID")}
    def where(row):
        return row["track"], int(row["start"]), bool(row.get("sound"))
    wanted, chosen = set(map(where, rows)), None
    for sequence in (node for node in root if node.tag == "Sequence"):  # también vienen las anidadas
        tracks = {sound: _tracks(sequence, objects, sound) for sound in (False, True)}
        items = {(track, start, sound): _item(tracks[sound][track], start, objects) if track < len(tracks[sound]) else None for track, start, sound in wanted}
        if all(item is not None and all(_component(item, row["match"], row["nth"], objects, row.get("mask")) is not None for row in rows
                                        if where(row) == place) for place, item in items.items()):
            chosen = sequence, items
            break
    if not chosen:
        raise Problem("changed")
    (sequence, items), added = chosen, []
    for row in rows:
        component = _component(items[where(row)], row["match"], row["nth"], objects, row.get("mask"))
        ref = next((ref for ref in component.iter("Param") if ref.get("Index") == str(row["param"])), None)
        param = objects.get(ref.get("ObjectRef")) if ref is not None else None
        keys = param.find("Keyframes") if param is not None else None
        if keys is None or not keys.text or param.tag not in ("PointComponentParam", "VideoComponentParam", "AudioComponentParam", "ArbVideoComponentParam" if row.get("path") else ""):
            raise Problem("kind")
        if row.get("color"):
            keys.text, *extra = (shape_path if row.get("path") else shape_color)(keys.text, int(row["from"]), int(row["to"]), curve, round(frame * row.get("speed", 1)), bool(row.get("back")))
            added.append(extra)
            continue
        keys.text, *extra = shape(keys.text, int(row["from"]), curve, round(frame * row.get("speed", 1)), param.tag == "PointComponentParam",
                                  int(row["to"]) if row.get("whole") else None, row.get("handles"), bool(row.get("back")), straight, param.tag == "AudioComponentParam")
        added.append(extra)
    _prune(root, objects, sequence, list(items.values()))
    # Con identificadores nuevos: con los suyos, Premiere usaría lo que ya hay en el proyecto.
    own = sequence.get("ObjectUID")
    fresh = {uid: str(uuid.uuid4()) for uid in (node.get("ObjectUID") for node in root) if uid}
    for node in root.iter():
        for name in ("ObjectUID", "ObjectURef"):
            if node.get(name) in fresh:
                node.set(name, fresh[node.get(name)])
        if node.text in fresh:
            node.text = fresh[node.text]
    with open(path, "wb") as f:
        f.write(gzip.compress(b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8", xml_declaration=False), 1))
    return fresh[own], added

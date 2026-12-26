"""Las calidades de un video, resumidas para el lanzador: una fila por calidad, no por formato.

Junta los tres casos que Proceso Avanzado muestra por separado: video y audio en pistas aparte,
combinado, y multiidioma (un combinado por idioma). Aquí se elige cuál conviene en cada fila; el
lanzador solo enseña nombres y devuelve la petición que venía con la fila."""
import re

from PySide6.QtCore import QCoreApplication

from core.constants import DEFAULT_PRIORITY, LANG_CODE_MAP, LANGUAGE_ORDER
from core.utils.format_manager import FormatManager

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate

# Por el lado largo: un 1920x800 se conoce como 1080p, y un vertical 1080x1920 también.
_BY_LONG_SIDE = {7680: 4320, 3840: 2160, 2560: 1440, 1920: 1080, 1280: 720, 854: 480, 640: 360, 426: 240, 256: 144}
_CODECS = (("avc", "H.264"), ("h264", "H.264"), ("hev", "HEVC"), ("hvc", "HEVC"), ("h265", "HEVC"), ("av01", "AV1"),
           ("vp9", "VP9"), ("vp09", "VP9"), ("vp8", "VP8"), ("mp4a", "AAC"), ("aac", "AAC"), ("opus", "Opus"),
           ("vorbis", "Vorbis"), ("mp3", "MP3"), ("flac", "FLAC"), ("ec-3", "E-AC3"), ("ac-3", "AC3"))


def _codec(value):
    value = (value or "").lower()
    return next((name for start, name in _CODECS if value.startswith(start)), "")


def _lang(f):
    return (f.get("language") or "").replace("_", "-").lower()


def _lang_name(code):
    return LANG_CODE_MAP.get(code) or LANG_CODE_MAP.get(code.split("-")[0]) or code.upper()


def _lines(f):
    sides = [x for x in (f.get("width"), f.get("height")) if x]
    if sides:
        return max(min(sides), _BY_LONG_SIDE.get(max(sides), 0)) if len(sides) == 2 else sides[0]
    note = re.search(r"(\d{3,4})p", f.get("format_note") or "")
    return int(note[1]) if note else 0


def _id(f):
    value = str(f.get("format_id") or "")
    return value if re.fullmatch(r"[\w.-]+", value) else f'best*[format_id="{value}"]'


def _size(*formats, duration):
    total = 0
    for f in formats:
        size = f.get("filesize") or f.get("filesize_approx") or FormatManager.estimate_size(
            f.get("tbr") or f.get("abr"), duration)
        if not size:
            return ""  # sumar solo una parte engañaría
        total += size
    mb = total / 2**20
    return f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB" if mb >= 1 else "< 1 MB"


def _rate(f):
    return f.get("abr") or f.get("tbr") or 0


def _compatible(f):
    return FormatManager.check_compatibility(f) == "✨"


def _opens(f):
    """Si el sonido abre en los editores. Sin códec declarado se supone que sí: al bajarlo se comprueba."""
    codec = (f.get("acodec") or "").lower()
    if codec in ("", "none", "unknown"):
        return (f.get("ext") or "").lower() not in ("webm", "opus", "ogg", "flac")
    return codec.startswith(("mp4a", "aac", "mp3", "pcm_s", "ac-3", "ac3"))


def _is_hls(f):
    return "m3u8" in (f.get("protocol") or "")


def _video_rows(alone, both, audios, duration, only_lang):
    """Las filas de video en un idioma: {(líneas, rápida): fila}"""
    aac = max((f for f in audios if _compatible(f)), key=_rate, default=None)
    any_audio = max(audios, key=_rate, default=None)
    groups = {}
    # Un video sin sonido solo se ofrece así si el sitio no da ningún audio en este idioma.
    for f in both + (alone if audios or not both else []):
        groups.setdefault((_lines(f), (f.get("fps") or 0) > 31), []).append(f)
    rows = {}
    for key, found in groups.items():
        # Compatible con editores antes que nada; a igualdad, pistas aparte y más datos.
        found.sort(key=lambda f: (_compatible(f), f.get("dynamic_range") in (None, "SDR"),
                                  f in alone, f.get("tbr") or 0), reverse=True)
        picks = []
        for f in found:
            sound = (aac or any_audio) if _compatible(f) else any_audio
            picks.append((f, sound) if f in alone and sound else (f,))
        best = found[0]
        selectors = ["+".join(map(_id, pick)) for pick in picks]
        if best.get("height"):
            # YouTube no da siempre los mismos formatos: si para entonces no está ninguno de estos,
            # vale otro de la misma altura e idioma, pero nunca otra calidad en silencio.
            h, lang = f"[height={best['height']}]", f"[language={only_lang}]" if only_lang else ""
            selectors += [f"bestvideo{h}+bestaudio{lang}", f"best{h}{lang}"]
        # Para un fragmento, el combinado por trozos: baja solo lo que hace falta.
        quick = [_id(f) for f in found if f in both and _is_hls(f) and _compatible(f)]
        lines, fast = key
        name = (f"{lines}p" + (f"{best['fps']:.0f}" if fast else "")) if lines else translate("Launcher", "Video")
        rows[key] = {
            "name": name, "whole": not lines, "lines": lines, "compatible": _compatible(best),
            "detail": " · ".join(x for x in ("" if _compatible(best) else _codec(best.get("vcodec")),
                                             _size(*picks[0], duration=duration)) if x),
            "request": {"mode": "video+audio", "quality": str(lines or "best"), "format": "/".join(selectors),
                        "fragment_format": "/".join(dict.fromkeys(quick + selectors))}}
    return rows


def _audio_rows(both, audios, duration, only_lang):
    rows, lang = {}, f"[language={only_lang}]" if only_lang else ""
    for f in sorted(audios, key=_rate, reverse=True):
        codec = _codec(f.get("acodec")) or (f.get("ext") or translate("Launcher", "Audio")).upper()
        rate = f" {_rate(f):.0f} kbps" if _rate(f) else ""
        rows.setdefault(codec, {"name": codec, "detail": " · ".join(
            x for x in (rate.strip(), _size(f, duration=duration)) if x), "source": _id(f), "opens": _opens(f)})
    if not rows and both:
        # Solo viene dentro del video: se baja el más ligero que no recorta el sonido, y se extrae.
        enough = min(360, max(map(_lines, both)))
        good = [f for f in both if _lines(f) >= enough]
        chosen = min(good, key=lambda f: (_lines(f), f.get("tbr") or 0))
        rows["original"] = {"name": translate("Launcher", "Audio original"), "whole": True, "detail": "", "source": _id(chosen), "opens": _opens(chosen)}
    if not rows:
        return {}
    best = rows.get("AAC") or next((r for r in rows.values() if r["opens"]), None)
    if not best:  # ninguna abre en los editores: se ofrece la mejor, convertida
        best = {"name": "M4A", "detail": translate("Launcher", "convertido"), "source": next(iter(rows.values()))["source"]}
        rows = {"m4a": best, **rows}
    best["star"] = True
    found = {**rows, "mp3": {"name": "MP3", "detail": "", "source": best["source"]}}
    for key, row in found.items():
        source = row.pop("source")
        row.pop("opens", None)
        # "best_compatible" convierte si hace falta; "best" deja la pista intacta.
        row["request"] = {"mode": "audio_only",
                          "quality": "320" if key == "mp3" else "best_compatible" if row is best else "best",
                          "format": f"{source}/bestaudio{lang}/best{lang}"}
    if "MP3" in found:  # la pista ya es MP3: no hace falta convertirla
        del found["mp3"]
    return found


def find_qualities(info) -> dict:
    """-> {"video": [fila], "audio": [fila], "langs": [[código, nombre]]}. Cada fila: name, detail y
    requests {código: petición}; el primer idioma es el original. Sin idiomas, el código es ""."""
    duration, alone, both, audios = info.get("duration") or 0, [], [], []
    for f in info.get("formats") or []:
        if f.get("has_drm"):
            continue
        kind = FormatManager.classify_format(f)
        {"VIDEO": both, "VIDEO_ONLY": alone, "AUDIO": audios}.get(kind, []).append(f)
    # DRC: la misma pista con el volumen comprimido.
    audios = [f for f in audios if "drc" not in (f.get("format_note") or "").lower()] or audios

    spoken = [f for f in both + audios if _lang(f)]
    codes = {_lang(f) for f in spoken}
    original = ""
    if spoken:
        first = max(spoken, key=lambda f: f.get("language_preference") or -1)
        own = (info.get("language") or "").replace("_", "-").lower()
        original = _lang(first) if (first.get("language_preference") or -1) > 0 or own not in codes else own
    order = sorted(codes - {original}, key=lambda c: (LANGUAGE_ORDER.get(c, DEFAULT_PRIORITY), _lang_name(c)))
    langs = [original, *order]

    result = {"video": {}, "audio": {}}
    for code in langs:
        here = lambda f: _lang(f) == code or code == original and not _lang(f)
        mine_both, mine_audio = list(filter(here, both)), list(filter(here, audios))
        # Con doblajes, que ningún respaldo cambie de idioma. yt-dlp compara el código tal cual.
        raw = next((f["language"] for f in mine_both + mine_audio if f.get("language")), "") if order else ""
        silent = alone if mine_audio or not (both or audios) else []
        for kind, rows in (("video", _video_rows(silent, mine_both, mine_audio, duration, raw)),
                           ("audio", _audio_rows(mine_both, mine_audio, duration, raw))):
            for key, row in rows.items():
                request = row.pop("request")
                result[kind].setdefault(key, {**row, "requests": {}})["requests"][code] = request
    video = [result["video"][k] for k in sorted(result["video"], reverse=True)]
    best = next((r for r in video if r["compatible"]), None)
    for row in video:
        row["star"] = row is best
    return {"video": video, "audio": list(result["audio"].values()),
            "langs": [[c, _lang_name(c)] for c in langs] if len(langs) > 1 else []}

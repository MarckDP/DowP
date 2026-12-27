"""Las conversiones rápidas del lanzador: pocas y ya decididas. Para lo demás está DowP.

Aquí se elige qué hacer con cada archivo; los perfiles, la tabla de qué cabe en cada contenedor y ffmpeg son
los de siempre (codec_profiles, convert_advisor y queue_manager)."""
import json
import os
import re
import shutil
import subprocess

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from core.logger.logger_manager import logger

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate

# clave: (grupo, nombre, extensión, Mbps a 1080p30 o None). La lista también la usa la ventana del lanzador.
GROUP_NAMES = (QT_TRANSLATE_NOOP("Launcher", "Contenedor"), QT_TRANSLATE_NOOP("Launcher", "Códec"), QT_TRANSLATE_NOOP("Launcher", "Edición"),
               QT_TRANSLATE_NOOP("Launcher", "Audio"))  # los traduce la ventana
PRESETS = {
    "mp4": ("Contenedor", "MP4", "mp4", None),
    "mov": ("Contenedor", "MOV", "mov", None),
    "mkv": ("Contenedor", "MKV", "mkv", None),
    "h264": ("Códec", "H.264", "mp4", None),
    "hevc": ("Códec", "H.265", "mp4", None),
    "prores_proxy": ("Edición", "ProRes Proxy", "mov", 45),
    "prores_lt": ("Edición", "ProRes LT", "mov", 102),
    "prores_hq": ("Edición", "ProRes HQ", "mov", 220),
    "prores_4444": ("Edición", "ProRes 4444", "mov", 330),
    "dnxhr_lb": ("Edición", "DNxHR LB", "mov", 45),
    "dnxhr_sq": ("Edición", "DNxHR SQ", "mov", 145),
    "dnxhr_hq": ("Edición", "DNxHR HQ", "mov", 220),
    "cineform": ("Edición", "CineForm", "mov", None),
    "a_mp3": ("Audio", "MP3", "mp3", None),
    "a_wav": ("Audio", "WAV", "wav", None),
    "a_m4a": ("Audio", "M4A", "m4a", None),
}
AUDIO = "Audio"
# Los de edición: códec de DowP, y el valor que distingue su perfil en codec_profiles.
_EDITING = {
    "prores_proxy": ("prores", "-profile:v", "0"), "prores_lt": ("prores", "-profile:v", "1"),
    "prores_hq": ("prores", "-profile:v", "3"), "prores_4444": ("prores", "-profile:v", "4"),
    "dnxhr_lb": ("dnxhd", "-profile:v", "dnxhr_lb"), "dnxhr_sq": ("dnxhd", "-profile:v", "dnxhr_sq"),
    "dnxhr_hq": ("dnxhd", "-profile:v", "dnxhr_hq"), "cineform": ("cfhd", "-quality", "high"),
}
_ENCODER = {"prores": "prores_ks", "dnxhd": "dnxhd", "cfhd": "cfhd"}
# Caben más en un MP4 o un MOV, pero los editores no los oyen. Convertir solo el sonido tarda muy poco.
_HEARD = {"aac", "mp3", "ac3", "eac3", "alac"}


def is_audio(key: str) -> bool:
    return PRESETS[key][0] == AUDIO


def estimate_gb(key: str, seconds, pixels, fps) -> float | None:
    """Lo que pesará, en GB. Solo en los de edición, que tienen un caudal fijo."""
    rate = PRESETS[key][3]
    if not (rate and seconds and pixels):
        return None
    return rate * (pixels / (1920 * 1080)) * ((fps or 30) / 30) * seconds / 8000


def probe(path: str) -> dict:
    """{"duration", "video", "audio": [códecs], "alpha", "width", "height", "fps", "pix_fmt", "deep"}. ValueError si no es
    un video ni un audio."""
    from core.setup.ffmpeg_setup import get_ffprobe_path
    from core.tabs.video_tools.ia_video_common import probe_video_source
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run([get_ffprobe_path(), "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL, **flags)
    data = json.loads(done.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if not (video or audio):
        raise ValueError(translate("Launcher", "No se pudo leer el archivo."))
    width, height = (video or {}).get("width") or 0, (video or {}).get("height") or 0
    turn = next((x["rotation"] for x in (video or {}).get("side_data_list") or [] if "rotation" in x), 0)
    if abs(int(turn)) % 180 == 90:  # grabado de pie con un teléfono: ffmpeg lo endereza al convertir
        width, height = height, width
    top, _, bottom = ((video or {}).get("avg_frame_rate") or "0/1").partition("/")
    return {
        "duration": float((data.get("format") or {}).get("duration") or 0),
        "video": video and video.get("codec_name"), "audio": [s.get("codec_name") for s in audio],
        "alpha": bool(video and probe_video_source(path).get("has_alpha")),
        "width": width, "height": height,
        "fps": float(top) / float(bottom) if float(bottom or 0) else 0, "pix_fmt": (video or {}).get("pix_fmt") or "",
        "deep": any(int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0) > 16 for s in audio),
    }


def _editing_args(key: str) -> tuple:
    from core.tabs.video_tools.codec_profiles import get_profiles, preferred_encoder
    codec, flag, value = _EDITING[key]
    encoder = preferred_encoder(codec, _ENCODER[codec])
    for profile in get_profiles("video", encoder):
        args = profile.get("args") or []
        if flag in args and args[args.index(flag) + 1] == value:
            return codec, list(args)
    raise ValueError(f"{encoder} no tiene el perfil {value}")


def _delivery_args(key: str, meta: dict) -> list:
    from core.utils.recode_guard import resolve_video_encoding
    tag = ["-tag:v", "hvc1"] if key == "hevc" else []  # sin él, Apple y algunos editores no abren un H.265
    if meta["video"] == key and meta["pix_fmt"] in ("yuv420p", "yuvj420p", *(["yuv420p10le"] if key == "hevc" else [])):
        return ["-c:v", "copy", *tag]  # ya lo es: ni espera ni pérdida
    args, _ = resolve_video_encoding(key, "media")  # con la GPU de este equipo, si tiene
    if not args:
        raise ValueError(translate("Launcher", "Este equipo no puede crear {}.").format(PRESETS[key][1]))
    return args + ([] if "-tag:v" in args else tag)


def plan(key: str, meta: dict) -> dict:
    """Los ajustes para el motor de recodificación de DowP."""
    from core.tabs.video_tools import convert_advisor
    group, _, ext, _ = PRESETS[key]
    if group == AUDIO:
        if not meta["audio"]:
            raise ValueError(translate("Launcher", "No tiene sonido."))
        first = meta["audio"][0]
        if ext == {"aac": "m4a", "mp3": "mp3"}.get(first):
            args = ["-c:a", "copy"]
        else:
            args = {"mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], "m4a": ["-c:a", "aac", "-b:a", "256k"],
                    "wav": ["-c:a", "pcm_s24le" if meta["deep"] else "pcm_s16le"]}[ext]
        return {"container": ext, "stream_mode": "audio_only", "video_mode": "none", "audio_mode": "recode", "audio_args": args}
    if not meta["video"]:
        raise ValueError(translate("Launcher", "No tiene video: elige un formato de audio."))
    settings = {"container": ext, "stream_mode": "video+audio" if meta["audio"] else "video_only"}
    if group == "Contenedor":
        settings.update(convert_advisor.build_settings(
            {"video_codec": meta["video"], "audio_codec": (meta["audio"] or [None])[0], "has_alpha": meta["alpha"]}, ext,
            keep_alpha=True if meta["alpha"] else None))
        if ext == "mkv":
            copy_audio = all(convert_advisor.is_stream_copy_compatible(c, ext) for c in meta["audio"])
        else:
            copy_audio = all(c in _HEARD or ext == "mov" and c.startswith("pcm_") for c in meta["audio"])
    else:
        if group == "Códec":
            settings.update(video_codec=key, video_tier="media", video_args=_delivery_args(key, meta))
            copy_audio = all(c == "aac" for c in meta["audio"])
        else:
            codec, args = _editing_args(key)
            settings.update(video_codec=codec, video_args=args)
            copy_audio = False
            settings["audio_args"] = ["-c:a", "pcm_s24le" if meta["deep"] else "pcm_s16le"]
        settings["video_mode"] = "recode"
    if group != "Edición":
        settings["audio_args"] = ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "256k"]
    settings["audio_mode"] = "recode"  # los argumentos ya dicen si se copia
    if len(meta["audio"]) > 1:
        settings["audio_track_selection"] = "all"  # las de una grabación de OBS, por ejemplo
    if settings["video_mode"] == "recode" and "copy" not in settings["video_args"]:
        if key == "cineform" and meta["width"] % 16:
            # Solo admite anchos múltiplos de 16: crece unos píxeles y se recorta lo que sobra de alto, sin deformar.
            wide = -(-meta["width"] // 16) * 16
            settings["video_args"] = [*settings["video_args"], "-vf", f"scale={wide}:-2,crop={wide}:{meta['height'] // 2 * 2}"]
        elif (meta["width"] % 2 or meta["height"] % 2) and "-vf" not in settings["video_args"]:
            settings["video_args"] = [*settings["video_args"], "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2"]
    return settings


def cut_quality(key: str) -> int | None:
    """Para un fragmento que después se recodifica: que el corte casi no pierda calidad. None = el corte de siempre."""
    return 12 if key == "hevc" or PRESETS[key][0] == "Edición" else None


def convert(key: str, source: str, folder: str, stem: str, cancelled, progress) -> str:
    """-> el archivo nuevo, en `folder`, sin pisar nada. "" si se canceló. ValueError con el motivo si no se pudo.
    progress(porcentaje, velocidad)."""
    from core.utils.file_conflict_manager import resolve_conflict
    from core.utils.queue_manager import QueueWorker
    ext, meta = PRESETS[key][2], probe(source)
    settings = plan(key, meta)
    os.makedirs(folder, exist_ok=True)
    free = shutil.disk_usage(folder).free / 1e9
    need = estimate_gb(key, meta["duration"], meta["width"] * meta["height"], meta["fps"])
    if need and need > free:
        raise ValueError(translate("Launcher", "No cabe: hacen falta unos {0} GB y quedan {1}.").format(round(need), round(free)))
    # Con otro nombre hasta terminar: que nadie abra uno a medias.
    working, _ = resolve_conflict(os.path.join(folder, f"{stem}.convirtiendo.{ext}"), "conservar")
    try:
        ok, problem = QueueWorker(None)._run_ffmpeg_command(
            source, working, settings, meta["duration"], cancelled, lambda percent, speed, eta: progress(percent, speed))
        if cancelled.is_set():
            return ""
        if not ok:
            raise ValueError(problem or translate("Launcher", "No se pudo convertir."))
        final, _ = resolve_conflict(os.path.join(folder, f"{stem}.{ext}"), "conservar")
        os.replace(working, final)
        return final
    finally:
        if os.path.exists(working):
            os.remove(working)


# En estos cada fotograma es completo: se corta por donde sea sin recodificar.
WHOLE_FRAMES = {"prores", "dnxhd", "cfhd", "hap", "mjpeg", "png", "qtrle", "utvideo", "huffyuv", "ffvhuff", "ffv1", "magicyuv",
                "rawvideo", "v210", "dvvideo", "gif"}


def cut(source: str, start: float, end: float, folder: str, cancelled) -> str:
    """-> el tramo, en `folder`; "" si se canceló. El audio se copia; el video se recodifica como en los fragmentos de
    enlaces, porque copiándolo solo se puede empezar en un fotograma clave, a veces varios segundos antes. Y sin
    copypriorss, en WebM y MKV el audio copiado trae también esos segundos."""
    from core.setup.ffmpeg_setup import get_ffmpeg_path
    from core.tabs.video_tools.codec_profiles import precise_cut_args
    from core.utils.hardware_detector import detect_hardware
    from core.utils.subclip_export import unique_subclip_path
    meta = probe(source)
    stem, ext = os.path.splitext(os.path.basename(source))
    os.makedirs(folder, exist_ok=True)
    final = unique_subclip_path(folder, stem, ext)
    working = f"{os.path.splitext(final)[0]}.cortando{ext}"
    if not meta["video"] or meta["video"] in WHOLE_FRAMES:
        ways = [["-c", "copy"], []]
    else:
        gpu = None
        if ext.lower() in (".mp4", ".mov", ".m4v", ".mkv") and not meta["alpha"]:
            try:
                gpu = detect_hardware().get("preferred_encoder")
            except Exception as e:  # sin GPU también se corta
                logger.warning(f"No se pudo consultar el encoder de GPU: {e}")
        ways = [[*precise_cut_args(name, 18), "-c:a", "copy"] for name in ([gpu] if gpu and gpu != "libx264" else []) + [None]]
        ways.append(precise_cut_args(None, 18))  # hay contenedores que no admiten copiar ese audio
    problem = ""
    try:
        for way in ways:
            flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            maps = ["-map", "0:v:0", "-map", "0:a?"] if meta["video"] else ["-map", "0:a"]
            run = subprocess.Popen([get_ffmpeg_path(), "-v", "error", "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", source,
                                    "-t", f"{end - start:.3f}", *maps, "-map_metadata", "0", *way,
                                    "-copypriorss", "0", working],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   encoding="utf-8", errors="replace", **flags)
            while True:
                try:
                    problem = run.communicate(timeout=0.2)[1]
                    break
                except subprocess.TimeoutExpired:
                    if cancelled.is_set():
                        run.kill()
                        run.communicate()
                        return ""
            if run.returncode == 0 and os.path.getsize(working) > 0:
                os.replace(working, final)
                return os.path.normpath(final)
            logger.warning(f"No se pudo cortar con {way}: {problem.strip()[-300:]}")
        raise ValueError(translate("Launcher", "No se pudo cortar."))
    finally:
        if os.path.exists(working):
            os.remove(working)


def file_stem(key: str, source: str) -> str:
    """El nombre para un archivo del usuario: si cambia el códec, se dice cuál."""
    stem = os.path.splitext(os.path.basename(source))[0]
    if PRESETS[key][0] in ("Códec", "Edición"):
        stem = f"{stem} {re.sub(r'[.]', '', PRESETS[key][1])}"
    return stem

"""Los componentes que DowP necesita para arrancar, para quien los instale: la ventana de carga o,
si se abre antes, el lanzador (--quick-worker). Son dos procesos sobre la misma carpeta, así que un
candado deja instalar a uno solo; el otro espera y se los encuentra puestos."""
import os
import time
from contextlib import contextmanager

from PySide6.QtCore import QLockFile

from core.logger.logger_manager import logger
from core.utils.paths import get_bin_root_dir

CHECK_EVERY = 24 * 3600  # segundos entre dos comprobaciones de yt-dlp del lanzador


def _dependences_dir() -> str:
    folder = os.path.join(get_bin_root_dir(), "bin", "dependences")
    os.makedirs(folder, exist_ok=True)
    return folder


def _lock() -> QLockFile:
    lock = QLockFile(os.path.join(_dependences_dir(), ".install.lock"))
    lock.setStaleLockTime(0)  # instalar puede tardar minutos; si el dueño muere, Qt lo nota por su proceso
    return lock


def _taken(lock) -> bool:
    return lock.error() == QLockFile.LockError.LockFailedError  # otro error (permisos...) no es de nadie


@contextmanager
def install_lock(on_wait=None):
    """Mientras dura, nadie más instala. on_wait() se llama una vez si hay que esperar a otro."""
    lock = _lock()
    if not lock.tryLock(0) and _taken(lock):
        logger.info("Componentes: otro proceso de DowP los está instalando, se espera.")
        if on_wait:
            on_wait()
        while not lock.tryLock(500) and _taken(lock):
            pass
    try:
        yield
    finally:
        lock.unlock()


def being_installed() -> bool:
    lock = _lock()
    if lock.tryLock(500):  # el margen: otra comprobación como esta lo ocupa un instante
        lock.unlock()
        return False
    return _taken(lock)


def steps() -> list:
    """[(id, nombre, comprobar, instalar, versión, opcional)], en orden. Opcional: si falla se sigue sin
    él (YouTube funciona con el cliente sin token)."""
    from core.setup import deno_setup, ffmpeg_setup, potprovider_setup, wpc_setup, ytdlp_setup
    return [
        ("ytdlp", "yt-dlp", ytdlp_setup.check_ytdlp, ytdlp_setup.download_ytdlp, ytdlp_setup.get_local_version, False),
        ("ffmpeg", "FFmpeg", ffmpeg_setup.check_ffmpeg, ffmpeg_setup.download_ffmpeg, ffmpeg_setup.get_local_version, False),
        ("deno", "Deno", deno_setup.check_deno, deno_setup.download_deno, deno_setup.get_local_version, False),
        ("potprovider", "PO Provider", potprovider_setup.check_all, potprovider_setup.download_potprovider,
         potprovider_setup.get_local_version, False),
        ("wpc", "WPC", wpc_setup.check_wpc, wpc_setup.install_wpc, wpc_setup.get_local_version, True),
    ]


def ready() -> bool:
    """Si se puede descargar ya: está lo obligatorio y nadie lo está cambiando."""
    return all(check() for _, _, check, _, _, optional in steps() if not optional) and not being_installed()


def install_missing(on_progress, on_wait=None) -> tuple:
    """Instala lo que falte. on_progress(nombre, porcentaje). -> (nombre, error) de lo que falló, o ()"""
    with install_lock(on_wait):
        from core.utils.paths import migrate_bin_to_local_appdata
        migrate_bin_to_local_appdata()  # el bin/ de una versión antigua: moverlo evita bajarlo todo otra vez
        for _, name, check, install, _, optional in steps():
            if check():
                continue
            on_progress(name, 0)
            ok, message = install(progress_callback=lambda percent, n=name: on_progress(n, percent))
            if not ok:
                logger.warning(f"Componentes: no se pudo instalar {name}: {message}")
                if not optional:
                    return name, message
        from core.setup.ffmpeg_setup import ensure_mac_ffprobe
        try:
            ensure_mac_ffprobe()
        except Exception as e:
            logger.debug(f"Componentes: no se pudo comprobar ffprobe ({e})")
    return ()


def _stamp() -> str:
    return os.path.join(_dependences_dir(), ".ytdlp_checked")


def mark_ytdlp_checked():
    try:
        with open(_stamp(), "w"):
            pass
    except OSError as e:
        logger.debug(f"Componentes: no se pudo anotar la comprobación de yt-dlp ({e})")


def ytdlp_check_due() -> bool:
    try:
        return abs(time.time() - os.path.getmtime(_stamp())) >= CHECK_EVERY
    except OSError:
        return True

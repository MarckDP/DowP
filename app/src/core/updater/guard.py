"""Lo primero que corre al abrir DowP o el lanzador: que no arranquen con los archivos de dos
versiones mezclados. Sin Qt a propósito: durante una actualización Qt puede ser justo lo que no carga
("DLL load failed while importing QtCore"), y entonces no habría llegado ni a comprobarlo."""
import json
import os
import platform
import sys
import time

_TEXTS = {
    "es": "DowP se está actualizando.\n\nEspera un momento: se abrirá solo al terminar.",
    "en": "DowP is updating.\n\nPlease wait a moment: it will open by itself when it finishes.",
    "pt": "O DowP está sendo atualizado.\n\nAguarde um momento: ele abrirá sozinho ao terminar.",
}


def helper_running(state_dir: str) -> bool:
    """El sistema no deja abrir para escribir un programa en marcha. Vale con cualquier versión del
    helper. Se insiste un poco: un antivirus puede tenerlo abierto un instante."""
    from core.updater.launcher import helper_name
    path = os.path.join(state_dir, helper_name())
    for _ in range(4):
        try:
            with open(path, "r+b"):
                return False
        except FileNotFoundError:
            return False
        except OSError:
            time.sleep(0.25)
    return True


def updating(state_dir: str) -> bool:
    from core.updater.journal import STATUS_PENDING, STATUS_SWAPPING, read_journal
    try:
        journal = read_journal(state_dir)
    except (OSError, ValueError):
        return False
    return bool(journal and journal.get("status") in (STATUS_PENDING, STATUS_SWAPPING) and helper_running(state_dir))


def _language() -> str:
    from core.utils.paths import get_config_path
    try:
        with open(get_config_path(), encoding="utf-8") as f:
            return str(json.load(f).get("language") or "en")[:2]
    except (OSError, ValueError, AttributeError):
        return "en"


def _tell(timeout: float = 0.0):
    from core.updater.window import bring_to_front
    if bring_to_front(timeout):
        return  # la actualización ya se ve en su ventana: basta con ponerla delante
    text = _TEXTS.get(_language(), _TEXTS["en"])
    if platform.system() == "Windows":
        import ctypes
        # Se cierra solo: mientras está abierto, quien actualiza espera a que este proceso termine.
        ctypes.windll.user32.MessageBoxTimeoutW(None, text, "DowP", 0x40 | 0x10000, 0, 6000)  # información, al frente
    else:
        print(text, file=sys.stderr)


def leave_if_updating(quiet: bool = False) -> None:
    """Sale del programa si hay una actualización en marcha, o si quedó a medias (un corte de luz):
    en ese caso antes la reanuda. En modo fuente no hace nada."""
    if not getattr(sys, "frozen", False):
        return
    from core.utils.paths import get_updater_state_dir
    state_dir = get_updater_state_dir()
    wait = 0.0
    if not updating(state_dir):
        from core.updater.launcher import resume_pending_swap
        if not resume_pending_swap():
            return
        wait = 4.0  # acaba de salir: tarda un momento en poner su ventana
    if not quiet:
        _tell(wait)
    os._exit(0)

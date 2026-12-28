# src/core/updater/launcher.py
"""Todo lo que necesita el lado de la APP PRINCIPAL para entregarle un swap
al helper (proceso aparte) y salir -- y lo que necesita el HELPER para
esperar a que la app vieja termine y comprobar si la nueva arranco bien.
Ambos lados viven en el mismo modulo porque comparten primitivas (esperar/
comprobar un PID, lanzar un proceso desacoplado) que no tiene sentido
duplicar.
"""
import ctypes
import os
import platform
import shutil
import subprocess
import sys
import time

from core.logger.logger_manager import logger
from core.updater.journal import STATUS_DONE, STATUS_ROLLED_BACK, clear_journal, journal_path, read_journal
from core.updater.update_checker import version_key
from core.version import APP_VERSION

HELPER_NAME_WINDOWS = "DowP_Updater.exe"
HELPER_NAME_POSIX = "DowP_Updater"

_WAIT_TIMEOUT = 0x00000102  # WAIT_TIMEOUT de winapi
_STILL_ACTIVE = 259


def helper_name() -> str:
    return HELPER_NAME_WINDOWS if platform.system() == "Windows" else HELPER_NAME_POSIX


def install_dir_from_executable(executable_path: str) -> str:
    """Dado sys.executable del proceso principal en marcha, devuelve la raiz
    que el updater debe tratar como "la instalacion" -- el mismo arbol que
    hashea tools/updater/publish.py al publicar.

    Es la carpeta que contiene el ejecutable (el --onedir de PyInstaller, plano).
    macOS no pasa por aqui: se actualiza con el .dmg."""
    return os.path.dirname(executable_path)


def helper_path_in(install_dir: str) -> str:
    """Ruta real del binario del helper de swap dentro de `install_dir`."""
    return os.path.join(install_dir, helper_name())


def is_process_alive(pid: int) -> bool:
    """True si el proceso `pid` sigue vivo. En Windows distingue un PID
    reciclado por otro proceso de uno de verdad sigue corriendo, via el
    codigo de salida (STILL_ACTIVE) -- OpenProcess solo no basta, un PID
    zombie brevemente sigue abrible."""
    if platform.system() == "Windows":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)

    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:  # lo lanzamos nosotros y ya termino: sin esto seguiria "vivo"
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # existe, solo no es nuestro (no deberia pasar aqui, pero sigue vivo)


def wait_for_pid_exit(pid: int, timeout: float | None = None) -> bool:
    """Bloquea hasta que `pid` termina. Devuelve True si termino, False si se
    agoto `timeout` (None = sin limite).

    En Windows usa OpenProcess(SYNCHRONIZE) + WaitForSingleObject: se entera
    de cuando el proceso de verdad libero sus DLLs, no solo de que "el PID ya
    no aparece". En POSIX no hay equivalente para un proceso que no es hijo
    nuestro (el padre helper no es hijo de la app vieja), asi que se sondea
    is_process_alive() en un bucle corto."""
    if platform.system() == "Windows":
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return True  # ya no existe
        try:
            wait_ms = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
            result = ctypes.windll.kernel32.WaitForSingleObject(handle, wait_ms)
            return result != _WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)

    deadline = None if timeout is None else time.monotonic() + timeout
    while is_process_alive(pid):
        if deadline is not None and time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    return True


def _processes_in(folder: str) -> list:
    """[(pid, ruta)] de los programas abiertos desde `folder` (solo Windows)."""
    from ctypes import wintypes
    kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    pids, used = (wintypes.DWORD * 8192)(), wintypes.DWORD()
    psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used))
    inside, found = os.path.normcase(os.path.abspath(folder)) + os.sep, []
    for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        name, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        if (kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
                and os.path.normcase(name.value).startswith(inside)):
            found.append((pid, name.value))
        kernel32.CloseHandle(handle)
    return found


def wait_until_unused(install_dir: str, timeout: float) -> list:
    """Espera a que se cierre todo lo abierto desde la instalacion (el lanzador y lo que tenga en
    marcha tardan un momento mas que DowP). Devuelve lo que siga abierto al agotar `timeout`."""
    if platform.system() != "Windows":
        return []
    deadline = time.monotonic() + timeout
    while True:
        left = _processes_in(install_dir)
        if not left or time.monotonic() >= deadline:
            return left
        time.sleep(0.2)


def shows_startup_error(pid: int) -> bool:
    """Si `pid` esta mostrando el error de arranque de PyInstaller. Con esa ventana abierta el proceso
    sigue vivo, y una version que no arranca pasaba por buena."""
    if platform.system() != "Windows":
        return False
    from ctypes import wintypes
    user32, hwnd = ctypes.WinDLL("user32"), None
    user32.FindWindowExW.restype = wintypes.HWND
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    while True:
        hwnd = user32.FindWindowExW(None, hwnd, None, "Unhandled exception in script")
        if not hwnd:
            return False
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value == pid:
            return True


def shows_window(pid: int) -> bool:
    """Si `pid` ya tiene algo en pantalla (la presentacion de DowP o su ventana)."""
    if platform.system() != "Windows":
        return False
    from ctypes import wintypes
    user32, found = ctypes.WinDLL("user32"), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            found.append(hwnd)
        return not found

    user32.EnumWindows(look, 0)
    return bool(found)


def spawn_detached(exe_path: str, args: list) -> int:
    """Lanza exe_path totalmente desligado de este proceso -- tiene que seguir
    vivo aunque el padre termine (el padre esta a punto de salir a proposito,
    para soltar sus DLLs). Devuelve el PID del proceso lanzado."""
    if platform.system() == "Windows":
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        proc = subprocess.Popen(
            [exe_path, *args],
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )
    else:
        proc = subprocess.Popen([exe_path, *args], start_new_session=True, close_fds=True)
    return proc.pid


def hand_off_to_helper(state_dir: str, install_dir: str, own_pid: int, relaunch_exe: str) -> None:
    """Copia el helper del install dir a state_dir (para que no se auto-bloquee
    si el journal tambien lo reemplaza a el) y lo lanza con
    [journal_path, own_pid, relaunch_exe]. Quien llama es responsable de
    salir (sys.exit) inmediatamente despues -- seguir ejecutando con archivos
    a punto de moverse debajo es como se corrompe una instalacion."""
    helper_src = helper_path_in(install_dir)
    if not os.path.exists(helper_src):
        raise FileNotFoundError(f"No se encontro el helper de swap en {helper_src}")

    os.makedirs(state_dir, exist_ok=True)
    helper_run_copy = os.path.join(state_dir, helper_name())
    shutil.copy2(helper_src, helper_run_copy)
    if platform.system() != "Windows":
        os.chmod(helper_run_copy, 0o755)

    logger.info(f"Updater: entregando el swap a {helper_run_copy}, esperando a PID {own_pid}.")
    spawn_detached(helper_run_copy, [journal_path(state_dir), str(own_pid), relaunch_exe])


def resume_pending_swap_at(state_dir: str, install_dir: str) -> bool:
    """Version parametrizada, para poder probarla contra un directorio de
    instalacion falso sin necesitar un build congelado real."""
    journal = read_journal(state_dir)
    if journal is None or journal.get("status") in (STATUS_DONE, STATUS_ROLLED_BACK):
        return False

    # Si ya se instalo una version posterior con el instalador, aplicar esto la bajaria.
    target = journal.get("target_version")
    if target and version_key(APP_VERSION) > version_key(target):
        logger.warning(f"Updater: se descarta un swap a medias hacia {target}: ya esta instalada la {APP_VERSION}.")
        clear_journal(state_dir)
        return False

    logger.warning("Updater: se encontro un swap sin terminar (corte a mitad de camino) -- reanudando.")
    hand_off_to_helper(state_dir, install_dir, os.getpid(), journal["relaunch_exe"])
    return True


def resume_pending_swap() -> bool:
    """Se llama al principio de main.py, antes de crear la QApplication. En
    modo fuente (no congelado) no hay arbol --onedir real que gestionar, asi
    que no hace nada -- solo tiene efecto en una instalacion de verdad."""
    if not getattr(sys, "frozen", False):
        return False

    from core.utils.paths import get_updater_state_dir
    state_dir = get_updater_state_dir()
    if platform.system() == "Darwin":
        # macOS ya no lleva helper: un swap de una version anterior no se puede reanudar.
        clear_journal(state_dir)
        return False
    install_dir = install_dir_from_executable(sys.executable)
    return resume_pending_swap_at(state_dir, install_dir)

"""Activar el lanzador desde DowP y que arranque con el sistema (Ajustes > General y el aviso de la primera vez).

"activado" va en launcher.json. Si arranca con el sistema no se guarda aparte: lo dice Windows, que también
deja apagarlo en Administrador de tareas > Inicio, o un archivo: en Mac en LaunchAgents y en Linux en autostart. En los dos casos, abrir DowP
lo abre si estaba cerrado."""
import os
import plistlib
import subprocess
import sys

from core.logger.logger_manager import logger
from core.quick_launcher import control, settings

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_MAC, _LINUX = sys.platform == "darwin", sys.platform.startswith("linux")
# El instalador borra este valor al desinstalar (installer/DowP.iss).
_VALUE = "DowP Quick" if control.NAME == "com.dowp.quick" else control.NAME  # otro: para pruebas


def available() -> bool:
    """Solo en el DowP instalado, que trae el lanzador."""
    return getattr(sys, "frozen", False) and control.is_shipped()


def enabled() -> bool:
    return settings.load().get("activado") is True


def _read(key: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, _VALUE)[0]
    except OSError:
        return None


def _delete(key: str) -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, _VALUE)
    except FileNotFoundError:
        pass


def _agent() -> str:
    """Lo que macOS, o el escritorio de Linux, abre al iniciar sesión."""
    if _LINUX:
        return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "autostart", f"{control.NAME}.desktop")
    return os.path.expanduser(f"~/Library/LaunchAgents/{control.NAME}.plist")


def _agent_exe() -> str:
    try:
        if _LINUX:
            with open(_agent(), encoding="utf-8") as f:
                return next((line.split('"')[1].replace("\\\\", "\\") for line in f if line.startswith('Exec="')), "")
        with open(_agent(), "rb") as f:
            return str(plistlib.load(f)["ProgramArguments"][0])
    except (OSError, ValueError, KeyError, IndexError, TypeError, plistlib.InvalidFileException):
        return ""


def _set_agent(on: bool) -> None:
    if not on:
        if os.path.exists(_agent()):
            os.remove(_agent())
        return
    os.makedirs(os.path.dirname(_agent()), exist_ok=True)
    if _LINUX:
        with open(_agent() + ".tmp", "w", encoding="utf-8") as f:
            f.write(f'[Desktop Entry]\nType=Application\nName=DowP Quick\nExec="{control._exe()}" --background\nTerminal=false\n')
        os.replace(_agent() + ".tmp", _agent())
        return
    with open(_agent() + ".tmp", "wb") as f:
        # AbandonProcessGroup: que al cerrarlo no se lleve el DowP o la descarga que abrió.
        plistlib.dump({"Label": control.NAME, "ProgramArguments": [control._exe(), "--background"], "RunAtLoad": True,
                       "ProcessType": "Interactive", "AbandonProcessGroup": True}, f)
    os.replace(_agent() + ".tmp", _agent())


def _command() -> str:
    return f'"{control._exe()}" --background'


def with_system() -> bool:
    """Si el sistema lo va a abrir de verdad: apuntado, y en Windows no apagado en el Administrador de tareas."""
    if _MAC or _LINUX:
        return bool(_agent_exe())
    approved = _read(_APPROVED)
    return bool(_read(_RUN)) and not (isinstance(approved, bytes) and approved and approved[0] & 1)


def set_with_system(on: bool) -> bool:
    try:
        if _MAC or _LINUX:
            _set_agent(on)
            logger.info(f"[Lanzador] Iniciar con el sistema: {on}")
            return True
        import winreg
        if on:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as handle:
                winreg.SetValueEx(handle, _VALUE, 0, winreg.REG_SZ, _command())
        else:
            _delete(_RUN)
        _delete(_APPROVED)  # lo que se elige aquí manda sobre lo apagado antes en Windows
    except OSError as e:
        logger.error(f"[Lanzador] No se pudo cambiar el inicio con el sistema: {e}")
        return False
    logger.info(f"[Lanzador] Iniciar con el sistema: {on}")
    return True


def _open(*args) -> bool:
    from core.updater.launcher import spawn_detached
    try:
        if _LINUX and not os.access(control._exe(), os.X_OK):
            os.chmod(control._exe(), 0o755)  # la actualización por partes no conserva el permiso
        spawn_detached(control._exe(), list(args))
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logger.error(f"[Lanzador] No se pudo abrir: {e}")
        return False


def enable(system: bool) -> bool:
    """Sin --background: al abrirse avisa de con qué teclas se usa."""
    set_with_system(system)
    settings.save("activado", True)
    return control.ask({"status": True}) is not None or _open()


def disable() -> None:
    settings.save("activado", None)
    set_with_system(False)
    control.ask({"quit": True})


def on_dowp_start() -> None:
    if not (available() and enabled()):
        return
    if _MAC or _LINUX:
        saved = _agent_exe()
        if saved and saved != control._exe() and not os.path.isfile(saved):  # DowP cambió de carpeta
            set_with_system(True)
    command = None if _MAC or _LINUX else _read(_RUN)
    if command and command != _command() and not os.path.isfile(command.split('"')[1] if '"' in command else command):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as handle:  # DowP cambió de carpeta
            winreg.SetValueEx(handle, _VALUE, 0, winreg.REG_SZ, _command())
    if control.ask({"status": True}) is None:
        _open("--background")

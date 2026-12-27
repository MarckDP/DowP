"""Activar el lanzador desde DowP y que arranque con Windows (Ajustes > General y el aviso de la primera vez).

"activado" va en launcher.json. Si arranca con el sistema no se guarda aparte: lo dice Windows, que también
deja apagarlo en Administrador de tareas > Inicio. En los dos casos, abrir DowP lo abre si estaba cerrado."""
import os
import subprocess
import sys

from core.logger.logger_manager import logger
from core.quick_launcher import control, settings

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
# El instalador borra este valor al desinstalar (installer/DowP.iss).
_VALUE = "DowP Quick" if control.NAME == "com.dowp.quick" else control.NAME  # otro: para pruebas


def available() -> bool:
    """Solo en el DowP instalado de Windows, que trae el lanzador al lado."""
    return os.name == "nt" and getattr(sys, "frozen", False) and control.is_shipped()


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


def _command() -> str:
    return f'"{control._exe()}" --background'


def with_system() -> bool:
    """Si Windows lo va a abrir de verdad: apuntado, y no apagado en el Administrador de tareas."""
    approved = _read(_APPROVED)
    return bool(_read(_RUN)) and not (isinstance(approved, bytes) and approved and approved[0] & 1)


def set_with_system(on: bool) -> bool:
    import winreg
    try:
        if on:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as handle:
                winreg.SetValueEx(handle, _VALUE, 0, winreg.REG_SZ, _command())
        else:
            _delete(_RUN)
        _delete(_APPROVED)  # lo que se elige aquí manda sobre lo apagado antes en Windows
    except OSError as e:
        logger.error(f"[Lanzador] No se pudo cambiar el inicio con Windows: {e}")
        return False
    logger.info(f"[Lanzador] Iniciar con Windows: {on}")
    return True


def _open(*args) -> bool:
    from core.updater.launcher import spawn_detached
    try:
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
    command = _read(_RUN)
    if command and command != _command() and not os.path.isfile(command.split('"')[1] if '"' in command else command):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as handle:  # DowP cambió de carpeta
            winreg.SetValueEx(handle, _VALUE, 0, winreg.REG_SZ, _command())
    if control.ask({"status": True}) is None:
        _open("--background")

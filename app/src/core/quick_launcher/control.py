"""Lo que DowP le pide al lanzador, y otra instancia del lanzador a la que ya está abierta.

Una línea JSON por conexión: {"show": true} muestra su ventana; {"reload": true} relee sus ajustes;
{"hold": true} suelta el atajo global mientras dure la conexión; {"status": true} -> {"active": descargas};
{"quit": true} -> {"pid"} y se cierra."""
import json
import os
import subprocess
import sys

from PySide6.QtNetwork import QLocalSocket

from core.logger.logger_manager import logger

NAME = os.environ.get("DOWP_QUICK_INSTANCIA") or "com.dowp.quick"  # otro: para pruebas
EXE = "DowP_Quick.exe" if os.name == "nt" else "DowP_Quick"
_REOPEN = "reopen_launcher"


def _exe() -> str:
    """El lanzador que viaja con este DowP. En Mac es otra app dentro de la suya: si compartieran paquete, macOS los tomaría
    por el mismo programa, y abrir DowP solo traería delante el lanzador."""
    own = os.path.abspath(sys.executable)
    if os.path.basename(own) == EXE:
        return own
    if sys.platform == "darwin":
        return os.path.join(os.path.dirname(os.path.dirname(own)), "Helpers", "DowP Quick.app", "Contents", "MacOS", EXE)
    return os.path.join(os.path.dirname(own), EXE)


def is_shipped() -> bool:
    """Si este DowP trae el lanzador. Desde el código, siempre; en Linux no hay."""
    return not sys.platform.startswith("linux") and (not getattr(sys, "frozen", False) or os.path.isfile(_exe()))


def connect(order: dict) -> QLocalSocket | None:
    socket = QLocalSocket()
    socket.connectToServer(NAME)
    if not socket.waitForConnected(200):
        return None
    socket.write((json.dumps(order) + "\n").encode("utf-8"))
    socket.waitForBytesWritten(500)
    return socket


def tell(order: dict) -> bool:
    socket = connect(order)
    if socket:
        socket.disconnectFromServer()
    return bool(socket)


def ask(order: dict) -> dict | None:
    """La respuesta, o None si el lanzador no está abierto o no contesta."""
    socket = connect(order)
    if not socket:
        return None
    answer = b""
    while not answer.endswith(b"\n") and socket.waitForReadyRead(1500):
        answer += socket.readAll().data()
    socket.abort()
    try:
        return json.loads(answer)
    except ValueError:
        return None


def active_downloads() -> int:
    return int((ask({"status": True}) or {}).get("active", 0))


def close_for_update(state_dir: str) -> None:
    """Comparte archivos con DowP: para reemplazarlos tiene que cerrarse. Se anota para reabrirlo."""
    if ask({"quit": True}):
        logger.info("[Lanzador] Se cierra para actualizar DowP.")
        with open(os.path.join(state_dir, _REOPEN), "w"):
            pass


def reopen_after_update(state_dir: str) -> bool:
    """True si estaba abierto antes de actualizar."""
    try:
        os.remove(os.path.join(state_dir, _REOPEN))
    except OSError:
        return False
    if getattr(sys, "frozen", False) and is_shipped():
        from core.updater.launcher import spawn_detached
        try:
            spawn_detached(_exe(), ["--background"])
            logger.info("[Lanzador] Se vuelve a abrir tras la actualización.")
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning(f"[Lanzador] No se pudo volver a abrir: {e}")
    return True

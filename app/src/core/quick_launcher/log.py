"""El registro del lanzador y de los procesos que lanza. Va a su propio archivo (dowp.log rota, y dos
procesos se estorbarían); DowP lo va leyendo y lo pasa a su consola y a su log, también lo que se
escribió con DowP cerrado."""
import logging
import os
import re
import sys
import time

from PySide6.QtCore import QObject, QTimer

from core.logger.logger_manager import CustomFormatter, _get_log_dir, logger

MAX_SIZE = 2 * 1024 * 1024
MAX_OLD = 256 * 1024  # de lo escrito con DowP cerrado, como mucho esto
_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (\w+)\s+\[DowP\] (.*)$")


def path() -> str:
    return os.path.join(_get_log_dir(), "lanzador.log")


def attach():
    try:
        os.makedirs(os.path.dirname(path()), exist_ok=True)
        handler = logging.FileHandler(path(), encoding="utf-8", delay=True)
    except OSError as e:
        print(f"Registro: {e}", file=sys.stderr)
        return
    handler.setFormatter(CustomFormatter())
    logger.addHandler(handler)


def rotate():
    """Al abrir el lanzador, antes de escribir nada."""
    try:
        if os.path.getsize(path()) > MAX_SIZE:
            os.replace(path(), path() + ".1")
    except OSError:
        pass  # no existe, o lo tiene abierto otro proceso: la próxima vez


class LauncherLogTail(QObject):
    """En DowP: pasa a su log lo que el lanzador va escribiendo."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mark = path() + ".leido"
        self._rest, self._began = b"", time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(self._mark, encoding="utf-8") as f:
                self._at = int(f.read())
        except (OSError, ValueError):
            self._at = 0
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.read)
        self._timer.start()
        self.read(first=True)

    def read(self, first=False):
        try:
            size = os.path.getsize(path())
        except OSError:
            return
        if size < self._at:  # empezó un archivo nuevo
            self._at, self._rest = 0, b""
        if size == self._at:
            return
        try:
            with open(path(), "rb") as f:
                skipped = first and size - self._at > MAX_OLD
                f.seek(size - MAX_OLD if skipped else self._at)
                data = f.read()
                self._at = f.tell()
            with open(self._mark, "w", encoding="utf-8") as f:
                f.write(str(self._at))
        except OSError:
            return  # se reintenta en un segundo
        if skipped:
            data = data.partition(b"\n")[2]
        *lines, self._rest = (self._rest + data).split(b"\n")
        self._pass_on([line.decode("utf-8", "replace").rstrip("\r") for line in lines])

    def _pass_on(self, lines):
        entries = []
        for line in lines:
            found = _LINE.match(line)
            if found:
                entries.append(list(found.groups()))
            elif entries:
                entries[-1][2] += "\n" + line  # la traza de un error
        for when, level, text in entries:
            old = f"({when}) " if when < self._began else ""  # de antes de abrir DowP
            logger.log(logging.getLevelNamesMapping().get(level, logging.INFO), f"[Lanzador] {old}{text}")

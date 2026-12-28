"""Los atajos de las acciones: solo existen mientras Premiere está delante, para no quitarle esas teclas a los demás
programas. Windows avisa cuando cambia el programa de delante; no se lee el teclado. En Mac todavía no hay."""
import ctypes
import os
import threading
import time

from PySide6.QtCore import QObject, Signal

from core.logger.logger_manager import logger
from core.quick_launcher import hotkeys, selection

AVAILABLE = os.name == "nt"


class ActionKeys(QObject):
    pressed = Signal(str, float)  # el id de la acción
    front = Signal(bool)          # Premiere pasó delante, o dejó de estarlo. Solo se mira si hay atajos
    WM_HOTKEY, WM_QUIT, WM_TIMER, WM_APP = 0x0312, 0x0012, 0x0113, 0x8000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._specs, self._thread, self._tid, self._ready = {}, None, 0, threading.Event()

    def set(self, specs):
        """{id: atajo}, en lugar de los anteriores."""
        self._specs = dict(specs)
        if not AVAILABLE or not specs and not self._thread:
            return
        if not self._thread:
            self._user = ctypes.WinDLL("user32")
            self._user.PostThreadMessageW.argtypes = [ctypes.c_uint32, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
            self._ready.wait(3)
        self._user.PostThreadMessageW(self._tid, self.WM_APP, 0, 0)

    def stop(self):
        if self._thread:
            self._user.PostThreadMessageW(self._tid, self.WM_QUIT, 0, 0)
            self._thread.join(2)
            self._thread = None

    def _run(self):
        from ctypes import wintypes
        user, message = self._user, wintypes.MSG()
        self._tid = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        user.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # crea la cola de mensajes
        taken, state = {}, {"front": False}

        def look(again=False):
            """Pone los atajos al llegar a Premiere y los suelta al salir."""
            specs = self._specs
            front = bool(specs) and selection.premiere_in_front()
            if front == state["front"] and not again:
                return
            for number in taken:
                user.UnregisterHotKey(None, number)
            taken.clear()
            for number, (action, spec) in enumerate(specs.items() if front else (), 1):
                mods = 0x4000 | sum(hotkeys._WinHotkey.MODS[m] for m in spec["mods"])  # sin repetirse al dejarla pulsada
                if user.RegisterHotKey(None, number, mods, spec["code"]):
                    taken[number] = action
                else:
                    logger.warning(f"El atajo {hotkeys.label(spec)} de una acción lo usa otro programa.")
            if front != state["front"]:
                state["front"] = front
                self.front.emit(front)

        kind = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32)
        changed = kind(lambda *_: look())  # guardado: si se lo lleva el recolector, se cae
        user.SetWinEventHook.restype = ctypes.c_void_p
        hook = user.SetWinEventHook(3, 3, None, changed, 0, 0, 0)  # EVENT_SYSTEM_FOREGROUND
        user.SetTimer(None, 0, 2000, None)  # por si algún cambio llega antes de tiempo
        self._ready.set()
        while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == self.WM_HOTKEY and message.wParam in taken:
                self.pressed.emit(taken[message.wParam], time.perf_counter())
            elif message.message in (self.WM_TIMER, self.WM_APP):
                look(again=message.message == self.WM_APP)
        for number in taken:
            user.UnregisterHotKey(None, number)
        if hook:
            user.UnhookWinEvent(ctypes.c_void_p(hook))

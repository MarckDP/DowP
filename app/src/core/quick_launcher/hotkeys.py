"""Atajo global editable. Windows: RegisterHotKey. macOS: RegisterEventHotKey (Carbon), que
no pide permiso de Accesibilidad. Linux: XGrabKey, solo en sesiones X11; en Wayland ningún programa puede poner uno
por su cuenta, y se asigna en los ajustes del sistema (ver by_hand). Ninguno lee el teclado: el sistema avisa solo de esa
combinación.

Un atajo es {"mods": [...], "code": int, "key": "D"}. `code` es el código nativo de la tecla
y los modificadores son los físicos: ctrl, alt, shift, win (Windows) o cmd (macOS)."""
import ctypes
import os
import select
import sys
import threading
import time

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, Qt, Signal
from PySide6.QtGui import QKeySequence

MAC, LINUX = sys.platform == "darwin", sys.platform.startswith("linux")
DEFAULT = {"mods": ["ctrl", "alt"], "code": 2 if MAC else 0x64 if LINUX else 0x44, "key": "D"}  # en Linux, el keysym
ORDER = ("ctrl", "alt", "shift", "cmd", "win")
translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
NAMES = {"ctrl": "Control", "alt": QT_TRANSLATE_NOOP("Launcher", "Opción"), "shift": QT_TRANSLATE_NOOP("Launcher", "Mayús"), "cmd": "Cmd"} if MAC else \
        {"ctrl": "Ctrl", "alt": "Alt", "shift": QT_TRANSLATE_NOOP("Launcher", "Mayús"), "win": "Super" if LINUX else "Win"}
MODIFIER_KEYS = {Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta,
                 Qt.Key.Key_AltGr, Qt.Key.Key_CapsLock, Qt.Key.Key_unknown}


def label(spec) -> str:
    return "+".join([QCoreApplication.translate("Launcher", NAMES[m]) for m in ORDER if m in spec["mods"]] + [spec["key"]])


def portable(spec) -> str:
    """La misma combinación como la escribe QKeySequence ("Ctrl+Alt+D"), para mostrarla con las demás."""
    names = {"cmd": "Ctrl", "ctrl": "Meta", "alt": "Alt", "shift": "Shift"} if MAC else \
            {"ctrl": "Ctrl", "win": "Meta", "alt": "Alt", "shift": "Shift"}
    code = spec["code"]
    if not MAC and (0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A):
        key = chr(code)
    else:
        key = QKeySequence(spec["qt"]).toString(QKeySequence.SequenceFormat.PortableText) if spec.get("qt") else spec["key"]
    return "+".join([names[m] for m in ORDER if m in spec["mods"]] + [key])


def is_valid(spec) -> bool:
    return (isinstance(spec, dict) and isinstance(spec.get("code"), int) and isinstance(spec.get("key"), str)
            and isinstance(spec.get("mods"), list) and all(m in NAMES for m in spec["mods"]))


def from_event(event):
    """Atajo pulsado, o None si de momento solo hay modificadores."""
    if event.key() in MODIFIER_KEYS:
        return None
    m, Mod = event.modifiers(), Qt.KeyboardModifier
    # En macOS Qt llama Control a Cmd y Meta a Control.
    pairs = ((Mod.ControlModifier, "cmd" if MAC else "ctrl"), (Mod.MetaModifier, "ctrl" if MAC else "win"),
             (Mod.AltModifier, "alt"), (Mod.ShiftModifier, "shift"))
    mods = [name for flag, name in pairs if m & flag]
    code = event.nativeVirtualKey()
    if not MAC and (0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A):
        key = chr(code)  # con Mayús, Qt daría "!" en vez de "1"
    elif event.key() == Qt.Key.Key_Space:
        key = "Espacio"
    else:
        key = QKeySequence(event.key()).toString(QKeySequence.SequenceFormat.NativeText)
    return {"mods": [m for m in ORDER if m in mods], "code": code, "key": key, "qt": int(event.key())}


def problem(spec) -> str:
    """Por qué no conviene ese atajo, o "" si vale."""
    qt, main = spec.get("qt", 0), [m for m in spec["mods"] if m != "shift"]
    function_key = Qt.Key.Key_F1 <= qt <= Qt.Key.Key_F24
    if spec["mods"] == ["alt"] and qt == Qt.Key.Key_F4:
        return translate("Launcher", "Alt+F4 cierra ventanas. Prueba otro.")
    if not function_key and not (main and (len(spec["mods"]) >= 2 or qt == Qt.Key.Key_Space)):
        return translate("Launcher", "Usa dos modificadores, como Ctrl+Alt.")
    if os.name == "nt" and {"ctrl", "alt"} <= set(spec["mods"]) and "win" not in spec["mods"]:
        char = _altgr_char(spec["code"], "shift" in spec["mods"])
        if char:
            return translate("Launcher", "Con AltGr escribe «{}». Prueba otro.").format(char)
    return ""


def _altgr_char(code, shift) -> str:
    """En Windows AltGr = Ctrl+Alt: ese atajo impediría escribir el carácter (p. ej. la @)."""
    u = ctypes.WinDLL("user32")
    u.GetKeyboardLayout.restype = ctypes.c_void_p
    u.ToUnicodeEx.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_char_p, ctypes.c_wchar_p,
                              ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
    state = bytearray(256)
    for vk in (0x11, 0x12, 0xA2, 0xA5) + ((0x10,) if shift else ()):
        state[vk] = 0x80
    buf = ctypes.create_unicode_buffer(8)
    # 4 = no alterar el estado del teclado (tildes a medio escribir)
    n = u.ToUnicodeEx(code, 0, bytes(state), buf, 8, 4, u.GetKeyboardLayout(0))
    return buf.value[:1] if n and buf.value[:1].isprintable() else ""


class _WinHotkey(QObject):
    pressed = Signal(float)
    MODS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
    WM_HOTKEY, WM_QUIT, WM_APP = 0x0312, 0x0012, 0x8000

    def __init__(self):
        super().__init__()
        from ctypes import wintypes
        self._w = wintypes
        self._u = ctypes.WinDLL("user32", use_last_error=True)
        self._u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._spec, self._ok, self._done = None, False, threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._done.wait(3)

    def _run(self):
        self._tid = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        msg, registered = self._w.MSG(), False
        self._u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # crea la cola de mensajes
        self._done.set()
        while self._u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY:
                self.pressed.emit(time.perf_counter())
            elif msg.message == self.WM_APP:
                if registered:
                    self._u.UnregisterHotKey(None, 1)
                s = self._spec
                registered = self._ok = bool(s) and bool(self._u.RegisterHotKey(
                    None, 1, 0x4000 | sum(self.MODS[m] for m in s["mods"]), s["code"]))
                self._done.set()
        if registered:
            self._u.UnregisterHotKey(None, 1)

    def set(self, spec) -> bool:
        """Registra `spec` en lugar del anterior; None lo suspende. False: lo usa otro programa."""
        self._spec, self._ok = spec, False
        self._done.clear()
        self._u.PostThreadMessageW(self._tid, self.WM_APP, 0, 0)
        return self._done.wait(3) and self._ok

    def simulate(self):
        self._u.PostThreadMessageW(self._tid, self.WM_HOTKEY, 1, 0)

    def stop(self):
        self._u.PostThreadMessageW(self._tid, self.WM_QUIT, 0, 0)
        self._thread.join(2)


class _MacHotkey(QObject):
    """SIN PROBAR en un Mac real todavía."""
    pressed = Signal(float)
    MODS = {"cmd": 0x100, "shift": 0x200, "alt": 0x800, "ctrl": 0x1000}

    class _Id(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    class _Type(ctypes.Structure):
        _fields_ = [("cls", ctypes.c_uint32), ("kind", ctypes.c_uint32)]

    def __init__(self):
        super().__init__()
        c = self._c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        p, u32 = ctypes.c_void_p, ctypes.c_uint32
        c.GetApplicationEventTarget.restype = p
        handler_type = ctypes.CFUNCTYPE(ctypes.c_int32, p, p, p)
        c.InstallEventHandler.argtypes = [p, handler_type, ctypes.c_ulong, p, p, p]
        c.RegisterEventHotKey.argtypes = [u32, u32, self._Id, p, u32, p]
        c.UnregisterEventHotKey.argtypes = [p]
        self._ref = None

        def on_event(_next, _event, _data):
            self.pressed.emit(time.perf_counter())
            return 0
        self._handler = handler_type(on_event)  # guardado: si el GC se lo lleva, crash
        self._types = self._Type(0x6B657962, 5)  # 'keyb', kEventHotKeyPressed
        c.InstallEventHandler(c.GetApplicationEventTarget(), self._handler, 1,
                              ctypes.byref(self._types), None, None)

    def set(self, spec) -> bool:
        if self._ref:
            self._c.UnregisterEventHotKey(self._ref)
            self._ref = None
        if not spec:
            return False
        ref = ctypes.c_void_p()
        status = self._c.RegisterEventHotKey(
            spec["code"], sum(self.MODS[m] for m in spec["mods"]), self._Id(0x446F7750, 1),
            self._c.GetApplicationEventTarget(), 0, ctypes.byref(ref))
        if status == 0:
            self._ref = ref
        return status == 0

    def simulate(self):
        self.pressed.emit(time.perf_counter())

    def stop(self):
        self.set(None)


class _XKey(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("sent", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("root", ctypes.c_ulong), ("child", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("at", ctypes.c_int * 4), ("state", ctypes.c_uint), ("keycode", ctypes.c_uint), ("same", ctypes.c_int)]


class _XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("key", _XKey), ("pad", ctypes.c_long * 24)]


def x11():
    """libX11, o None si no hay servidor X."""
    try:
        x = ctypes.CDLL("libX11.so.6")
    except OSError:
        return None
    p, ulong, integer = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [ctypes.c_char_p], p
    x.XDefaultRootWindow.argtypes, x.XDefaultRootWindow.restype = [p], ulong
    x.XKeysymToKeycode.argtypes, x.XKeysymToKeycode.restype = [p, ulong], ctypes.c_ubyte
    x.XGrabKey.argtypes = [p, integer, ctypes.c_uint, ulong, integer, integer, integer]
    x.XUngrabKey.argtypes = [p, integer, ctypes.c_uint, ulong]
    x.XkbSetDetectableAutoRepeat.argtypes = [p, integer, p]
    x.XNextEvent.argtypes = [p, p]
    x.XSync.argtypes = [p, integer]
    x.XSetErrorHandler.argtypes, x.XSetErrorHandler.restype = [p], p
    for name in ("XPending", "XConnectionNumber", "XCloseDisplay"):
        getattr(x, name).argtypes = [p]
    x.XQueryPointer.argtypes = [p, ulong] + [p] * 7
    return x


class _LinuxHotkey(QObject):
    """Con su propia conexión al servidor X, en un hilo: Qt no deja pasar las teclas de la ventana raíz."""
    pressed = Signal(float)
    MODS = {"shift": 1, "ctrl": 4, "alt": 8, "win": 64}
    LOCKS = (0, 2, 16, 18)  # Bloq Mayús y Bloq Num cuentan como modificadores

    def __init__(self):
        super().__init__()
        self._x = None if by_hand() else x11()
        self._display = self._x and self._x.XOpenDisplay(None)
        self._order, self._ok, self._done, self._thread = None, False, threading.Event(), None
        if self._display:
            self._read, self._write = os.pipe()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _run(self):
        x, display, grabbed, held = self._x, self._display, None, False
        root, event = x.XDefaultRootWindow(display), _XEvent()
        x.XkbSetDetectableAutoRepeat(display, 1, None)  # si no, mantenerla pulsada serían muchas pulsaciones
        while True:
            while x.XPending(display):
                x.XNextEvent(display, ctypes.byref(event))
                if event.type == 2 and not held:
                    held = True
                    self.pressed.emit(time.perf_counter())
                elif event.type == 3:
                    held = False
            if self._read not in select.select([x.XConnectionNumber(display), self._read], [], [])[0]:
                continue
            order = os.read(self._read, 1)
            for lock in self.LOCKS if grabbed else ():
                x.XUngrabKey(display, grabbed[0], grabbed[1] | lock, root)
            x.XSync(display, 0)
            grabbed, held, self._ok = None, False, False
            if order == b"q":
                x.XCloseDisplay(display)
                self._done.set()
                return
            if self._order:
                grabbed = (x.XKeysymToKeycode(display, self._order["code"]), sum(self.MODS.get(m, 0) for m in self._order["mods"]))
                self._ok = bool(grabbed[0]) and self._grab(root, *grabbed)
            self._done.set()

    def _grab(self, root, code, mods) -> bool:
        """Si ya la tiene otro programa, X lo dice con un error, que sin esto cerraría el lanzador."""
        failed = []
        handler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda *_: failed.append(1) or 0)
        before = self._x.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
        for lock in self.LOCKS:
            self._x.XGrabKey(self._display, code, mods | lock, root, 0, 1, 1)
        self._x.XSync(self._display, 0)
        self._x.XSetErrorHandler(before)
        return not failed

    def _tell(self, order):
        self._done.clear()
        os.write(self._write, order)
        self._done.wait(3)

    def set(self, spec) -> bool:
        if not self._thread:
            return False
        self._order = spec
        self._tell(b"s")
        return self._ok

    def simulate(self):
        self.pressed.emit(time.perf_counter())

    def stop(self):
        if self._thread:
            self._tell(b"q")
            self._thread.join(2)
            self._thread = None
            os.close(self._read)
            os.close(self._write)


def by_hand() -> bool:
    """Si el atajo solo se puede asignar en los ajustes del sistema: en Linux con Wayland."""
    return LINUX and (os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))


def how_by_hand() -> str:
    from core.quick_launcher import control
    return translate("Launcher", "En este escritorio el atajo se asigna en los ajustes de teclado del sistema, con este comando: {}").format(control._exe())


GlobalHotkey = _MacHotkey if MAC else _LinuxHotkey if LINUX else _WinHotkey


def is_free(spec) -> bool:
    """Si ningún programa lo tiene ya: se registra un momento y se suelta."""
    probe = GlobalHotkey()
    try:
        return probe.set(spec)
    finally:
        probe.stop()

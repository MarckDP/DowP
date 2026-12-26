"""La ventanita que muestra el helper mientras cambia los archivos: sin ella no se veía nada en pantalla
y la gente volvía a abrir DowP a mitad de la actualización. Copia la pantalla de inicio de DowP cuando
instala dependencias (gui/splash_screen.py): si aquella cambia, esta también.

Dibujada con lo que trae Windows (GDI y GDI+): el helper no lleva Qt, y tampoco podría usar el de DowP,
que es justo lo que está reemplazando. Es un adorno: si algo de aquí falla, se registra y la
actualización sigue igual. En los demás sistemas no hace nada."""
import ctypes
import platform
import sys
import threading
import time

from core.logger.logger_manager import logger

CLASS_NAME = "DowP_Updater"
WIDTH, HEIGHT = 420, 245

# El tema "DowP" oscuro: lo que se usa si quien actualiza no dejó dicho el suyo (ver window_look.py).
DEFAULT_LOOK = {
    "background": "#121212", "inner": "#0a0a0a", "border": "#222222", "title": "#e0e0e0", "name": "#cccccc",
    "text": "#666666", "accent": "#B9E640", "success": "#40d66b", "warning": "#d8c94a", "error": "#ff6b5f",
    "radius": "16", "inner_radius": "10", "font": "Segoe UI", "font_file": "", "language": "en",
}

_TEXTS = {
    "es": {"title": "Actualizando DowP", "steps": ("Cerrar", "Archivos", "Abrir"), "waiting": "Pendiente", "failed": "Error",
           "close": "Cerrando DowP...", "closing": "Cerrando...", "install": "Instalando la actualización...",
           "installing": "Instalando... {0}%", "open": "Abriendo DowP...", "opening": "Abriendo...",
           "undo": "Algo falló. Volviendo a la versión anterior..."},
    "en": {"title": "Updating DowP", "steps": ("Close", "Files", "Open"), "waiting": "Pending", "failed": "Error",
           "close": "Closing DowP...", "closing": "Closing...", "install": "Installing the update...",
           "installing": "Installing... {0}%", "open": "Opening DowP...", "opening": "Opening...",
           "undo": "Something failed. Going back to the previous version..."},
    "pt": {"title": "Atualizando o DowP", "steps": ("Fechar", "Arquivos", "Abrir"), "waiting": "Pendente", "failed": "Erro",
           "close": "Fechando o DowP...", "closing": "Fechando...", "install": "Instalando a atualização...",
           "installing": "Instalando... {0}%", "open": "Abrindo o DowP...", "opening": "Abrindo...",
           "undo": "Algo falhou. Voltando à versão anterior..."},
}


def _rgb(color, default: str) -> int:
    for value in (color, default):
        try:
            text = str(value).lstrip("#")
            text = text[-6:] if len(text) == 8 else text  # Qt escribe la transparencia delante
            if len(text) == 6:
                return int(text, 16)
        except ValueError:
            pass
    return 0


def _raise(user32, hwnd):
    """Delante de todo. Windows no deja que un programa en segundo plano tome el foco, pero sí que se ponga
    encima un momento; no se queda fija, para no tapar lo que se abra después."""
    from ctypes import wintypes
    user32.SetWindowPos.argtypes = [wintypes.HWND, ctypes.c_void_p] + [ctypes.c_int] * 4 + [wintypes.UINT]
    for place in (-1, -2):  # HWND_TOPMOST, HWND_NOTOPMOST
        user32.SetWindowPos(hwnd, place, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # sin mover, medir ni activar
    user32.SetForegroundWindow(wintypes.HWND(hwnd))


def bring_to_front(timeout: float = 0.0) -> bool:
    """Pone delante la ventana de la actualización en marcha. False si no la hay (un helper anterior)."""
    if platform.system() != "Windows":
        return False
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = wintypes.HWND
    deadline = time.monotonic() + timeout
    while True:
        hwnd = user32.FindWindowW(CLASS_NAME, None)
        if hwnd:
            user32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
            _raise(user32, hwnd)
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


class UpdateWindow:
    """Vive en su propio hilo; los métodos se pueden llamar desde cualquiera y nunca fallan."""

    def __init__(self, look: dict | None, version: str = "", logo_exe: str = ""):
        look = look if isinstance(look, dict) else {}
        self._look = {**DEFAULT_LOOK, **{k: v for k, v in look.items() if isinstance(v, str) and v}}
        self._texts = _TEXTS.get(self._look["language"], _TEXTS["en"])
        self._version, self._logo_exe = version, logo_exe
        self._target, self._shown = 0.0, 0.0
        self._set("close", ("warning", "closing"), ("text", "waiting"), ("text", "waiting"))
        self._hwnd, self._ready, self._closed = None, threading.Event(), False
        if platform.system() == "Windows":
            threading.Thread(target=self._run, daemon=True).start()
            self._ready.wait(3)

    def _set(self, text: str, *steps):
        """`steps`: (color, texto) de cada paso. Se cambia todo de una vez: se lee desde otro hilo."""
        self._state = self._texts[text], tuple((color, self._texts.get(what, what)) for color, what in steps)

    def progress(self, done: int, total: int):
        self._target = done / total if total else 1.0
        percent = self._texts["installing"].format(int(self._target * 100))
        self._set("install", ("success", "OK"), ("warning", percent), ("text", "waiting"))

    def opening(self):
        self._target = 1.0
        self._set("open", ("success", "OK"), self._state[1][1] if self._failed() else ("success", "OK"), ("warning", "opening"))

    def undoing(self):
        self._set("undo", ("success", "OK"), ("error", "failed"), ("text", "waiting"))

    def _failed(self) -> bool:
        return self._state[1][1][0] == "error"

    def close(self):
        self._closed = True  # lo ve el temporizador: una ventana solo la destruye su propio hilo

    def _run(self):
        try:
            _Painter(self).loop()
        except Exception as e:
            logger.warning(f"Updater helper: sin ventana de progreso: {e}", exc_info=True)
        finally:
            self._ready.set()


class _Painter:
    WM_DESTROY, WM_CLOSE, WM_NCHITTEST, WM_TIMER = 0x02, 0x10, 0x84, 0x113

    def __init__(self, owner: UpdateWindow):
        from ctypes import wintypes as w
        self.owner, self.w = owner, w
        self.user32, self.gdi32, self.gdip = (ctypes.WinDLL(n) for n in ("user32", "gdi32", "gdiplus"))
        self._declare()
        self.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))  # nítida con la escala de la pantalla
        self.scale = self.user32.GetDpiForSystem() / 96
        self._load_font()
        self._start_gdip()
        self._create()

    def _declare(self):
        """Sin los tipos, ctypes corta los identificadores a 32 bits."""
        w, P, I, F = self.w, ctypes.c_void_p, ctypes.c_int, ctypes.c_float
        self.WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", self.WNDPROC), ("clsextra", I), ("wndextra", I), ("instance", P),
                        ("icon", P), ("cursor", P), ("background", P), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

        class GdipInput(ctypes.Structure):
            _fields_ = [("version", w.UINT), ("callback", P), ("no_thread", w.BOOL), ("no_codecs", w.BOOL)]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                        ("rest", w.DWORD * 7)]

        class BLEND(ctypes.Structure):
            _fields_ = [("op", w.BYTE), ("flags", w.BYTE), ("alpha", w.BYTE), ("format", w.BYTE)]

        self.WNDCLASS, self.GdipInput, self.BITMAPINFO, self.BLEND = WNDCLASS, GdipInput, BITMAPINFO, BLEND
        for dll, name, result, args in (
                (self.user32, "SetThreadDpiAwarenessContext", P, [P]),
                (self.user32, "DefWindowProcW", ctypes.c_ssize_t, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (self.user32, "RegisterClassW", w.ATOM, [P]),
                (self.user32, "CreateWindowExW", w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, I, I, I, I, P, P, P, P]),
                (self.user32, "LoadCursorW", P, [P, P]),
                (self.user32, "GetDC", P, [w.HWND]), (self.user32, "ReleaseDC", I, [w.HWND, P]),
                (self.user32, "UpdateLayeredWindow", w.BOOL, [w.HWND, P, P, P, P, P, w.DWORD, P, w.DWORD]),
                (self.user32, "SetTimer", P, [w.HWND, P, w.UINT, P]),
                (self.user32, "DestroyWindow", w.BOOL, [w.HWND]),
                (self.user32, "DrawTextW", I, [P, w.LPCWSTR, I, P, w.UINT]),
                (self.user32, "FillRect", I, [P, P, P]),
                (self.user32, "DrawIconEx", w.BOOL, [P, I, I, P, I, I, w.UINT, P, w.UINT]),
                (self.user32, "PrivateExtractIconsW", w.UINT, [w.LPCWSTR, I, I, I, P, P, w.UINT, w.UINT]),
                (self.gdi32, "CreateCompatibleDC", P, [P]), (self.gdi32, "CreateDIBSection", P, [P, P, w.UINT, P, P, w.DWORD]),
                (self.gdi32, "SelectObject", P, [P, P]), (self.gdi32, "DeleteObject", w.BOOL, [P]),
                (self.gdi32, "DeleteDC", w.BOOL, [P]), (self.gdi32, "CreateSolidBrush", P, [w.DWORD]),
                (self.gdi32, "SetTextColor", w.DWORD, [P, w.DWORD]), (self.gdi32, "SetBkMode", I, [P, I]),
                (self.gdi32, "GetTextExtentPoint32W", w.BOOL, [P, w.LPCWSTR, I, P]),
                (self.gdi32, "CreateFontW", P, [I] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]),
                (self.gdi32, "AddFontMemResourceEx", P, [ctypes.c_char_p, w.DWORD, P, P]),
                (self.gdip, "GdiplusStartup", I, [P, P, P]), (self.gdip, "GdipCreateFromHDC", I, [P, P]),
                (self.gdip, "GdipDeleteGraphics", I, [P]), (self.gdip, "GdipSetSmoothingMode", I, [P, I]),
                (self.gdip, "GdipSetPixelOffsetMode", I, [P, I]), (self.gdip, "GdipCreatePath", I, [I, P]), (self.gdip, "GdipDeletePath", I, [P]),
                (self.gdip, "GdipAddPathArc", I, [P] + [F] * 6), (self.gdip, "GdipClosePathFigure", I, [P]),
                (self.gdip, "GdipCreateSolidFill", I, [w.DWORD, P]), (self.gdip, "GdipDeleteBrush", I, [P]),
                (self.gdip, "GdipFillPath", I, [P, P, P])):
            function = getattr(dll, name)
            function.restype, function.argtypes = result, args

    def _load_font(self):
        """Desde memoria: abrir el archivo lo bloquearía, y es uno de los que se pueden reemplazar."""
        look = self.owner._look
        self.family = "Segoe UI"
        try:
            with open(look["font_file"], "rb") as f:
                data = f.read()
            count = self.w.DWORD()
            if self.gdi32.AddFontMemResourceEx(data, len(data), None, ctypes.byref(count)):
                self.family = look["font"]
        except OSError:
            pass
        self.fonts = {"title": self._font(26, 800), "text": self._font(11, 300), "name": self._font(11, 700),
                      "status": self._font(10, 600)}

    def _font(self, size: int, weight: int):
        return self.gdi32.CreateFontW(-self.px(size), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, self.family)

    def _start_gdip(self):
        token = ctypes.c_size_t()
        status = self.gdip.GdiplusStartup(ctypes.byref(token), ctypes.byref(self.GdipInput(1, None, False, False)), None)
        if status:
            raise OSError(f"GDI+ no arranca ({status})")

    def _icon(self, path: str, size: int):
        """El icono se copia: el .exe no queda abierto."""
        icon = ctypes.c_void_p()
        found = self.user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(icon), None, 1, 0) if path else 0
        return icon.value if found == 1 else None

    def px(self, value: float) -> int:
        return round(value * self.scale)

    def _create(self):
        user32, w, owner = self.user32, self.w, self.owner
        self.size = self.px(WIDTH), self.px(HEIGHT)
        # El de DowP, que es su cara; el del helper solo distingue su .exe.
        own = self._icon(owner._logo_exe, 32) or self._icon(sys.executable, 32)
        self.logo = self._icon(owner._logo_exe, self.px(68)) or self._icon(sys.executable, self.px(68))
        self.proc = self.WNDPROC(self._on_message)  # guardada: Windows la llama mientras exista la ventana
        wndclass = self.WNDCLASS(0, self.proc, 0, 0, None, own, user32.LoadCursorW(None, 32512), None, None, CLASS_NAME)
        if not user32.RegisterClassW(ctypes.byref(wndclass)):
            raise ctypes.WinError()
        area = w.RECT()
        user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # la pantalla sin la barra de tareas
        x = area.left + (area.right - area.left - self.size[0]) // 2
        y = area.top + (area.bottom - area.top - self.size[1]) // 2
        # WS_EX_LAYERED: con transparencia, para las esquinas. WS_EX_APPWINDOW: con botón en la barra de tareas.
        # WS_POPUP: sin marco.
        self.hwnd = user32.CreateWindowExW(0x80000 | 0x40000, CLASS_NAME, owner._texts["title"], 0x80000000, x, y, *self.size,
                                           None, None, None, None)
        if not self.hwnd:
            raise ctypes.WinError()
        self._make_canvas()
        self._paint(self.hwnd)
        user32.SetTimer(self.hwnd, 1, 16, None)
        user32.ShowWindow(w.HWND(self.hwnd), 5)
        _raise(user32, self.hwnd)
        owner._hwnd = self.hwnd
        owner._ready.set()

    def _make_canvas(self):
        """La imagen de la ventana, y qué píxeles de las esquinas son transparentes."""
        width, height = self.size
        info = self.BITMAPINFO(40, width, -height, 1, 32)
        bits, screen = ctypes.c_void_p(), self.user32.GetDC(None)
        self.dc = self.gdi32.CreateCompatibleDC(screen)
        self.user32.ReleaseDC(None, screen)
        bitmap = self.gdi32.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            raise ctypes.WinError()
        self.gdi32.SelectObject(self.dc, bitmap)
        self.gdi32.SetBkMode(self.dc, 1)
        self.pixels = memoryview((ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)).cast("B")
        self.opaque = b"\xff" * (width * height)
        radius, self.corners = self._radius("radius"), []
        for y in range(int(radius + 1)):
            for x in range(int(radius + 1)):
                away = ((radius - x - 0.5) ** 2 + (radius - y - 0.5) ** 2) ** 0.5
                cover = min(1.0, max(0.0, radius - away + 0.5)) if x < radius and y < radius else 1.0
                if cover < 1.0:
                    self.corners += [((yy * width + xx) * 4, cover) for xx in (x, width - 1 - x) for yy in (y, height - 1 - y)]

    def _radius(self, key: str) -> float:
        try:
            return float(self.owner._look[key]) * self.scale
        except ValueError:
            return float(DEFAULT_LOOK[key]) * self.scale

    def loop(self):
        message = self.w.MSG()
        while self.user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            self.user32.DispatchMessageW(ctypes.byref(message))

    def _on_message(self, hwnd, message, wparam, lparam):
        try:
            if message == self.WM_TIMER:
                self._tick(hwnd)
                return 0
            if message == self.WM_NCHITTEST:
                return 2  # HTCAPTION: se puede mover desde cualquier punto
            if message == self.WM_CLOSE:
                return 0  # cerrarla no cancelaría nada
            if message == self.WM_DESTROY:
                self.user32.PostQuitMessage(0)
                return 0
        except Exception as e:
            logger.warning(f"Updater helper: la ventana de progreso falló: {e}")
            self.user32.DestroyWindow(hwnd)
            return 0
        return self.user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _tick(self, hwnd):
        owner = self.owner
        if owner._closed:
            self.user32.DestroyWindow(hwnd)
            return
        gap = owner._target - owner._shown
        owner._shown = owner._target if abs(gap) < 0.002 else owner._shown + gap * 0.18
        self._paint(hwnd)

    def _paint(self, hwnd):
        w = self.w
        self._draw(self.dc)
        self.gdi32.GdiFlush()
        self.pixels[3::4] = self.opaque  # GDI deja la transparencia a cero donde escribe
        for at, cover in self.corners:
            for channel in range(4):
                self.pixels[at + channel] = int(self.pixels[at + channel] * cover)
        size, origin, blend = w.SIZE(*self.size), w.POINT(0, 0), self.BLEND(0, 0, 255, 1)
        self.user32.UpdateLayeredWindow(hwnd, None, None, ctypes.byref(size), self.dc, ctypes.byref(origin), 0,
                                        ctypes.byref(blend), 2)

    def _bgr(self, key: str) -> int:
        color = _rgb(self.owner._look[key], DEFAULT_LOOK[key])
        return (color & 0xFF) << 16 | color & 0xFF00 | color >> 16

    def _argb(self, key: str) -> int:
        return 0xFF000000 | _rgb(self.owner._look[key], DEFAULT_LOOK[key])

    def _measure(self, dc, text: str, font: str) -> float:
        size = self.w.SIZE()
        self.gdi32.SelectObject(dc, self.fonts[font])
        self.gdi32.GetTextExtentPoint32W(dc, text, len(text), ctypes.byref(size))
        return size.cx / self.scale

    def _write(self, dc, text: str, font: str, color: str, left: float, top: float, right: float, height: float, flags: int = 0):
        self.gdi32.SelectObject(dc, self.fonts[font])
        self.gdi32.SetTextColor(dc, self._bgr(color))
        rect = self.w.RECT(self.px(left), self.px(top), self.px(right), self.px(top + height))
        # Una línea, centrada en alto, con puntos suspensivos si no cabe y sin tratar "&" como atajo.
        self.user32.DrawTextW(dc, text, -1, ctypes.byref(rect), 0x20 | 0x4 | 0x8000 | 0x800 | flags)

    def _draw(self, dc):
        owner, (text, steps) = self.owner, self.owner._state
        graphics = ctypes.c_void_p()
        brush, rect = self.gdi32.CreateSolidBrush(self._bgr("border")), self.w.RECT(0, 0, *self.size)
        self.user32.FillRect(dc, ctypes.byref(rect), brush)
        self.gdi32.DeleteObject(brush)
        self.gdip.GdipCreateFromHDC(dc, ctypes.byref(graphics))
        self.gdip.GdipSetSmoothingMode(graphics, 4)
        radius, inner = self._radius("radius") / self.scale, self._radius("inner_radius") / self.scale
        self._box(graphics, 1, 1, WIDTH - 2, HEIGHT - 2, radius - 1, "background")

        # La barra fina de "sigo trabajando", que va y viene como la del inicio.
        left, right, panel = 32, WIDTH - 32, 134
        self._box(graphics, left, 121, right - left, 3, 1, "inner")
        at = (time.monotonic() * 0.6) % 1.0 * (right - left + 90) - 90
        start, end = max(left, left + at), min(right, left + at + 90)
        if end - start > 2:
            self._box(graphics, start, 121, end - start, 3, 1, "accent")

        self._box(graphics, left, panel, right - left, HEIGHT - 16 - panel, inner, "border")
        self._box(graphics, left + 1, panel + 1, right - left - 2, HEIGHT - 18 - panel, inner - 1, "inner")
        for row, (color, status) in enumerate(steps):
            middle = panel + 21 + row * 26
            self._box(graphics, left + 18, middle - 3, 6, 6, 3, color)
            if row == 1 and color == "warning":
                x, width = left + 104, right - left - 104 - 122
                self._box(graphics, x, middle - 3, width, 6, 3, "border")
                self._box(graphics, x + 1, middle - 2, width - 2, 4, 2, "background")
                if owner._shown * width > 4:
                    self._box(graphics, x + 1, middle - 2, (width - 2) * min(1.0, owner._shown), 4, 2, "accent")
        self.gdip.GdipDeleteGraphics(graphics)  # antes de escribir con GDI en el mismo sitio

        title = f"DowP {owner._version}".strip()
        wide = min(right - left - 84, max(self._measure(dc, title, "title"), self._measure(dc, text, "text")) + 2)
        x = (WIDTH - 84 - wide) / 2
        if self.logo:
            self.user32.DrawIconEx(dc, self.px(x), self.px(30), self.logo, self.px(68), self.px(68), 0, None, 3)
        self._write(dc, title, "title", "title", x + 84, 31, x + 84 + wide, 33)
        self._write(dc, text, "text", "text", x + 84, 63, x + 84 + wide, 16)
        for row, (color, status) in enumerate(steps):
            top = panel + 12 + row * 26
            self._write(dc, owner._texts["steps"][row], "name", "name", left + 36, top, left + 100, 18)
            self._write(dc, status, "status", color, right - 124, top, right - 14, 18, flags=0x2)

    def _box(self, graphics, x, y, width, height, radius, color):
        x, y, width, height = (value * self.scale for value in (x, y, width, height))
        d = max(0.1, min(2 * radius * self.scale, width, height))
        path, brush = ctypes.c_void_p(), ctypes.c_void_p()
        self.gdip.GdipCreatePath(0, ctypes.byref(path))
        for ax, ay, angle in ((x, y, 180), (x + width - d, y, 270), (x + width - d, y + height - d, 0), (x, y + height - d, 90)):
            self.gdip.GdipAddPathArc(path, ax, ay, d, d, angle, 90)
        self.gdip.GdipClosePathFigure(path)
        self.gdip.GdipCreateSolidFill(self._argb(color), ctypes.byref(brush))
        self.gdip.GdipSetPixelOffsetMode(graphics, 4)
        self.gdip.GdipFillPath(graphics, brush, path)
        self.gdip.GdipDeleteBrush(brush)
        self.gdip.GdipDeletePath(path)

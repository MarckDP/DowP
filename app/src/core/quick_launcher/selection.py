"""El archivo que hay seleccionado en el Explorador o el escritorio (en Mac, el Finder), y si el botón del mouse está
pulsado fuera de la aplicación. Sin Qt ni dependencias."""
import ctypes
import os
import subprocess
import sys
import threading

MAC = sys.platform == "darwin"
ADOBE = MAC or os.name == "nt"  # en Linux no hay Premiere: ni sus efectos, ni acciones, ni curvas


def grab(late, wait=0.15) -> list:
    """Las rutas, si delante está el Explorador. Se le pregunta en otro hilo, porque puede estar ocupado: si tarda más de
    `wait`, se devuelve [] y llegan por late(rutas) desde ese hilo."""
    window = _finder_in_front() if MAC else _front_folder() if os.name == "nt" else 0
    if not window:
        return []
    lock, answer = threading.Condition(), {}

    def work():
        try:
            paths = _finder() if MAC else _explorer(window)
        except Exception:  # sin permiso, o el Explorador se cerró: es como no tener nada seleccionado
            paths = []
        with lock:
            answer["paths"] = paths
            lock.notify()
            gone = "gone" in answer
        if gone and paths:
            late(paths)
    threading.Thread(target=work, daemon=True).start()
    with lock:
        if not lock.wait_for(lambda: "paths" in answer, wait):
            answer["gone"] = True
        return answer.get("paths", [])


def front_app() -> str:
    """El programa que está delante: su ejecutable, o su identificador en Mac. En minúsculas."""
    if MAC:
        def ask(*args):
            return subprocess.run(["lsappinfo", *args], capture_output=True, text=True, timeout=2).stdout.strip()
        try:
            return ask("info", "-only", "bundleid", ask("front")).lower()
        except (OSError, subprocess.SubprocessError):
            return ""
    if os.name != "nt":
        return ""
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetForegroundWindow.restype = kernel.OpenProcess.restype = ctypes.c_void_p
    pid, name, size = ctypes.c_ulong(), ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
    user.GetWindowThreadProcessId(ctypes.c_void_p(user.GetForegroundWindow()), ctypes.byref(pid))
    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        kernel.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, name, ctypes.byref(size))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(process))
    return os.path.basename(name.value).lower()


def premiere_in_front() -> bool:
    name = front_app()
    return "com.adobe.premierepro" in name if MAC else name.startswith("adobe premiere") and "elements" not in name


def button_down() -> bool:
    """El botón principal, esté el cursor donde esté."""
    if os.name == "nt":
        user = ctypes.windll.user32
        return bool(user.GetAsyncKeyState(2 if user.GetSystemMetrics(23) else 1) & 0x8000)  # SM_SWAPBUTTON: zurdos
    if MAC:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        graphics.CGEventSourceButtonState.restype = ctypes.c_bool
        return graphics.CGEventSourceButtonState(0, 0)
    return _x11_button()


def _x11_button() -> bool:
    from core.quick_launcher.hotkeys import x11
    x = x11()
    display = x and x.XOpenDisplay(None)
    if not display:
        return False
    try:
        skip, state = (ctypes.c_ulong * 6)(), ctypes.c_uint()
        x.XQueryPointer(display, x.XDefaultRootWindow(display), *[ctypes.byref(skip, i * ctypes.sizeof(ctypes.c_ulong)) for i in range(6)], ctypes.byref(state))
        return bool(state.value & 0x100)
    finally:
        x.XCloseDisplay(display)


def come_forward(window) -> None:
    """Windows no deja pasar delante a quien no recibió la última pulsación; tras soltarle algo encima, hace falta."""
    if os.name != "nt":
        return
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetForegroundWindow.restype = ctypes.c_void_p
    other, own = user.GetWindowThreadProcessId(ctypes.c_void_p(user.GetForegroundWindow()), None), kernel.GetCurrentThreadId()
    joined = other and other != own and user.AttachThreadInput(own, other, True)
    user.SetForegroundWindow(ctypes.c_void_p(window))
    if joined:
        user.AttachThreadInput(own, other, False)


def _finder_in_front() -> bool:
    def ask(*args):
        return subprocess.run(["lsappinfo", *args], capture_output=True, text=True, timeout=2).stdout.strip()
    try:
        return "com.apple.finder" in ask("info", "-only", "bundleid", ask("front"))
    except (OSError, subprocess.SubprocessError):
        return False


def _finder() -> list:
    script = ('tell application "Finder"\nset found to ""\nrepeat with one in (selection as alias list)\n'
              'set found to found & POSIX path of one & linefeed\nend repeat\nend tell\nreturn found')
    # La primera vez el sistema pide permiso, y se espera a que el usuario conteste.
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60).stdout.splitlines()


def _front_folder() -> int:
    """La ventana de delante, si es del Explorador o el escritorio."""
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = ctypes.c_void_p
    window, name = user.GetForegroundWindow() or 0, ctypes.create_unicode_buffer(64)
    user.GetClassNameW(ctypes.c_void_p(window), name, 64)
    return window if name.value in ("CabinetWClass", "ExploreWClass", "Progman", "WorkerW") else 0


class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 16)]

    def __init__(self, text):
        super().__init__()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p("{" + text + "}"), ctypes.byref(self))


class _Variant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("value", ctypes.c_longlong), ("more", ctypes.c_longlong)]


def _explorer(window) -> list:
    """Por COM, a mano: así el lanzador no carga ninguna biblioteca para esto."""
    ole = ctypes.oledll.ole32
    ole.CoInitializeEx(None, 2)
    kept = []

    def call(pointer, slot, *args):
        """El método número `slot` de un objeto COM. Lanza OSError si falla."""
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *(type(a) if isinstance(a, (_Variant, ctypes._SimpleCData)) else ctypes.c_void_p for a in args))(
            table[slot])(pointer, *args)

    def get(pointer, slot, *args):
        """Uno que devuelve otro objeto en su último argumento."""
        out = ctypes.c_void_p()
        call(pointer, slot, *args, ctypes.addressof(out))
        if out:
            kept.append(out)
        return out

    def ref(guid):
        kept_guids.append(_Guid(guid))
        return ctypes.addressof(kept_guids[-1])
    kept_guids = []
    try:
        shell = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(_Guid("9BA05972-F6A8-11CF-A442-00A0C90A8F39")), None, 23,  # ShellWindows
                             ctypes.byref(_Guid("85CB6900-4D95-11CF-960C-0080C7F4EE85")), ctypes.byref(shell))
        kept.append(shell)
        folders, count = [], ctypes.c_long()
        name = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(window), name, 64)
        if name.value in ("Progman", "WorkerW"):
            empty, found = _Variant(), ctypes.c_long()
            folders.append(get(shell, 15, ctypes.addressof(empty), ctypes.addressof(empty), ctypes.c_int(8),  # el escritorio
                               ctypes.addressof(found), ctypes.c_int(1)))
        else:
            call(shell, 7, ctypes.addressof(count))
            for i in range(count.value):
                try:
                    folders.append(get(shell, 8, _Variant(vt=3, value=i)))
                except OSError:
                    continue
        user = ctypes.WinDLL("user32")
        user.FindWindowExW.restype = user.GetAncestor.restype = ctypes.c_void_p
        tab = user.FindWindowExW(ctypes.c_void_p(window), None, "ShellTabWindowClass", None)  # la pestaña a la vista (Windows 11)
        for folder in folders:
            if not folder:
                continue
            try:
                service = get(folder, 0, ref("6D5140C1-7436-11CE-8034-00AA006009FA"))
                browser = get(service, 3, ref("4C96BE40-915C-11CF-99D3-00AA004AE837"), ref("000214E2-0000-0000-C000-000000000046"))
                own = ctypes.c_void_p()
                call(browser, 3, ctypes.addressof(own))
                if len(folders) > 1 and own.value not in (tab, window) and (tab or user.GetAncestor(own, 2) != window):
                    continue
                view = get(get(browser, 15), 0, ref("CDE725B0-CCC9-4519-917E-325D72FAB4CE"))
                items = get(view, 8, ctypes.c_uint(1), ref("B63EA76D-1F85-456F-A19C-48159EFA858B"))  # SVGIO_SELECTION
            except OSError:
                continue  # otra clase de ventana, o nada seleccionado
            total, paths = ctypes.c_uint(), []
            call(items, 7, ctypes.addressof(total))
            for i in range(min(total.value, 2)):  # con dos ya se sabe que no es uno
                text = ctypes.c_void_p()
                try:
                    call(get(items, 8, ctypes.c_uint(i)), 5, ctypes.c_uint(0x80058000), ctypes.addressof(text))  # su ruta
                except OSError:
                    paths.append("")  # "Este equipo", la papelera...
                    continue
                paths.append(ctypes.wstring_at(text.value))
                ctypes.windll.ole32.CoTaskMemFree(text)
            return paths
        return []
    finally:
        for pointer in reversed(kept):
            table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(pointer)
        ctypes.windll.ole32.CoUninitialize()

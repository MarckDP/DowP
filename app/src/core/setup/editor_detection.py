"""Dónde están instalados los editores (Adobe, DaVinci, VEGAS). Sin interfaz: se puede
llamar desde otro hilo."""
import os
import platform
import re


def detect_adobe_path(app_id):
    """Busca y devuelve la versión instalada más reciente de Premiere Pro o After Effects."""
    sys_name = platform.system()

    def extract_version_score(text, filepath=""):
        # 1. Buscar año de 4 dígitos (ej: 2026, 2025, 2024...)
        year_match = re.search(r'(20\d\d)', text)
        if year_match:
            return int(year_match.group(1)) * 1000
        # 2. Buscar versión numérica (ej: 25.0, 24.1...)
        ver_match = re.search(r'(\d+(?:\.\d+)?)', text)
        if ver_match:
            try:
                return int(float(ver_match.group(1)) * 10)
            except ValueError:
                pass
        # 3. Fallback a la fecha de modificación del archivo
        if filepath and os.path.exists(filepath):
            try:
                return int(os.path.getmtime(filepath) // 86400)
            except Exception:
                pass
        return 1000

    candidates = []

    # Datos por app en vez de ternarios encadenados: al sumar Photoshop, "el que no es
    # Premiere es After Effects" dejaba de ser cierto.
    ADOBE_APPS = {
        "premiere":     {"exe": "Adobe Premiere Pro.exe", "reg": "Adobe Premiere Pro.exe",
                         "keyword": "premiere pro", "mac": "Adobe Premiere Pro"},
        "aftereffects": {"exe": "Support Files\\AfterFX.exe", "reg": "AfterFX.exe",
                         "keyword": "after effects", "mac": "Adobe After Effects"},
        "photoshop":    {"exe": "Photoshop.exe", "reg": "Photoshop.exe",
                         "keyword": "photoshop", "mac": "Adobe Photoshop"},
    }
    app_info = ADOBE_APPS.get(app_id)
    if not app_info:
        return ""

    if sys_name == 'Windows':
        exe_name = app_info["exe"]
        target_keyword = app_info["keyword"]

        # Paso 1: Consultar el Registro de Windows (App Paths registra la versión activa principal)
        try:
            import winreg
            reg_exe = app_info["reg"]
            for root_key in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root_key, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{reg_exe}") as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        if val:
                            val = val.strip('"\'' )
                            if os.path.exists(val):
                                score = extract_version_score(val, val)
                                candidates.append((score, val))
                except Exception:
                    pass
        except Exception:
            pass

        # Paso 2: Escanear Program Files en discos comunes
        possible_roots = [os.environ.get("ProgramFiles", r"C:\Program Files")]
        for drive in ("C", "D", "E"):
            d_path = f"{drive}:\\Program Files"
            if d_path not in possible_roots and os.path.exists(d_path):
                possible_roots.append(d_path)

        for pf in possible_roots:
            adobe_base = os.path.join(pf, "Adobe")
            if not os.path.exists(adobe_base):
                continue
            try:
                for item in os.listdir(adobe_base):
                    if target_keyword in item.lower():
                        full_exe = os.path.join(adobe_base, item, exe_name)
                        if os.path.exists(full_exe):
                            score = extract_version_score(item, full_exe)
                            candidates.append((score, full_exe))
            except Exception:
                pass

    elif sys_name == 'Darwin':
        target_keyword = app_info["keyword"]

        # Paso 1: Spotlight (mdfind) para localizar bundles .app al instante
        try:
            import subprocess
            kw_query = app_info["mac"]
            out = subprocess.check_output(['mdfind', f'kMDItemFSName == "{kw_query}*.app"'], text=True, errors='ignore').strip()
            for line in out.splitlines():
                path = line.strip()
                if path.endswith(".app") and os.path.exists(path):
                    score = extract_version_score(path, path)
                    candidates.append((score, path))
        except Exception:
            pass

        # Paso 2: Escanear /Applications y ~/Applications
        for base_apps in ("/Applications", os.path.expanduser("~/Applications")):
            if not os.path.exists(base_apps):
                continue
            try:
                for item in os.listdir(base_apps):
                    if target_keyword in item.lower():
                        full_item = os.path.join(base_apps, item)
                        if item.endswith(".app") and os.path.exists(full_item):
                            score = extract_version_score(item, full_item)
                            candidates.append((score, full_item))
                        elif os.path.isdir(full_item):
                            for sub in os.listdir(full_item):
                                if target_keyword in sub.lower() and sub.endswith(".app"):
                                    app_bundle = os.path.join(full_item, sub)
                                    score = extract_version_score(item + " " + sub, app_bundle)
                                    candidates.append((score, app_bundle))
            except Exception:
                pass

    if candidates:
        # Eliminar duplicados y ordenar por versión/año descendente
        seen = set()
        unique_candidates = []
        for score, path in candidates:
            norm = os.path.normpath(path)
            if norm not in seen:
                seen.add(norm)
                unique_candidates.append((score, norm))
        unique_candidates.sort(key=lambda x: x[0], reverse=True)
        return unique_candidates[0][1]

    return ""


def detect_davinci_path():
    sys_name = platform.system()
    if sys_name == 'Windows':
        candidates = [
            r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe",
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
    elif sys_name == 'Darwin':
        candidates = [
            "/Applications/DaVinci Resolve/DaVinci Resolve.app",
            "/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app",
            "/Applications/DaVinci Resolve.app",
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
    elif sys_name == 'Linux':
        candidates = [
            "/opt/resolve/bin/resolve",
            "/home/resolve/bin/resolve",
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
    return ""


def detect_editor_path(app_id):
    if app_id == "davinci":
        return detect_davinci_path()
    if app_id == "vegas":
        from core.setup.vegas_setup import find_vegas_installations

        def version(path):
            digits = re.findall(r"\d+", os.path.basename(path))
            number = int(digits[0]) if digits else 0
            return number / 10 if 100 <= number < 1000 else number % 2000  # vegas160 -> 16; vegas2026 -> 26
        return max(find_vegas_installations(), key=version, default="")
    return detect_adobe_path(app_id)


def is_editor_present(app_id, integrations, running, active):
    """Activado en Integraciones y presente en el equipo. Abierto o conectado cuenta como
    presente aunque no se encuentre su ruta (instalado en una carpeta poco común)."""
    if not integrations.get(f"{app_id}_enabled", False):
        return False
    path = integrations.get(f"{app_id}_path", "")
    return bool(path and os.path.exists(path)) or running.get(app_id, False) or active == app_id


def launch_editor(path):
    """Abre el programa sin quedar ligado a DowP. Devuelve si pudo."""
    if not path or not os.path.exists(path):
        return False
    import subprocess
    from PySide6.QtCore import QProcess
    if platform.system() == "Darwin":
        # Un .app es una carpeta: se arranca con 'open'.
        subprocess.Popen(["open", path])
    elif not QProcess.startDetached(path):
        if hasattr(os, "startfile"):
            os.startfile(path)
        else:
            subprocess.Popen(path, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return True


def locate_editors(saved_paths):
    """{app_id: ruta guardada} -> {app_id: ruta que existe, o "" si el programa no está}. Una
    ruta que sigue en el disco se respeta aunque haya una versión más nueva."""
    return {app_id: path if path and os.path.exists(path) else detect_editor_path(app_id)
            for app_id, path in saved_paths.items()}

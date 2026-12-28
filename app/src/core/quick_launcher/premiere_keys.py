"""Si Premiere ya usa una combinación de teclas, para avisar al elegir la de una acción. Solo lee sus archivos."""
import ctypes
import glob
import html
import os
import re

from core.quick_launcher import presets

ITEM = re.compile(r"<virtualkey>(\d+)</virtualkey>\s*<modifier\.ctrl>(\w+)</modifier\.ctrl>\s*<modifier\.alt>(\w+)</modifier\.alt>\s*"
                  r"<modifier\.shift>(\w+)</modifier\.shift>\s*<commandname>([^<]+)<")
# Las teclas especiales tienen un número propio; las demás, su letra con el bit más alto.
SPECIAL = {0x20: 1, 0x08: 2, 0x09: 3, 0x0D: 4, 0x2E: 0x23, 0x24: 0x24, 0x23: 0x25, 0x21: 0x26, 0x22: 0x27,
           0x25: 0x2A, 0x27: 0x2B, 0x26: 0x2C, 0x28: 0x2D, **{0x70 + n: 7 + n for n in range(12)}}


def _file(version, folder) -> str:
    """El juego de atajos en uso: el del usuario, o uno de los que trae Premiere."""
    major = str(version or "").split(".")[0]
    profiles = glob.glob(os.path.join(glob.escape(presets._documents()), "Adobe", "Premiere Pro", f"{major}.*", "Profile-*", "Adobe Premiere Pro Prefs"))
    if not major or not profiles:
        return ""
    used = max(profiles, key=os.path.getmtime)
    with open(used, encoding="utf-8", errors="replace") as f:
        name = re.search(r"<FE\.Prefs\.Shortcuts\.Filename>([^<]+)<", f.read())
    name = html.unescape(name[1]) if name else "Adobe Premiere Pro Defaults.kys"
    own = os.path.join(os.path.dirname(used), "Win", name)
    if os.path.isfile(own):
        return own
    return next(iter(glob.glob(os.path.join(glob.escape(folder or ""), "Keyboard Shortcuts", "en", glob.escape(name)))), "") if folder else ""


def taken(spec, version, folder) -> bool:
    if os.name != "nt" or "win" in spec["mods"]:
        return False
    code = SPECIAL.get(spec["code"])
    if code is None:
        letter = ctypes.windll.user32.MapVirtualKeyW(spec["code"], 2) & 0xFFFF
        if not letter:
            return False
        code = 0x80000000 | ord(chr(letter).upper()[0])
    try:
        path = _file(version, folder)
        if not path:
            return False
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False
    wanted = (str(code), *("true" if name in spec["mods"] else "false" for name in ("ctrl", "alt", "shift")))
    return any(found[:4] == wanted for found in ITEM.findall(text))

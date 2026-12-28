"""El registro de los efectos y presets de Premiere: un .txt aparte, para que quien los pruebe mande un solo archivo.
También va al registro normal, y por ahí a la consola de DowP."""
import os
import platform
import re
import time

from core.logger.logger_manager import _get_log_dir, logger
from core.version import APP_VERSION

MAX_SIZE = 1024 * 1024


def path() -> str:
    return os.path.join(_get_log_dir(), "presets_premiere.txt")


def note(text):
    """Sin la carpeta personal ni el nombre del perfil: el archivo es para compartirlo."""
    home = os.path.expanduser("~")
    text = str(text).replace(home, "~").replace(home.replace("\\", "/"), "~")
    text = re.sub(r"Profile-[^\\/]+", "Profile-…", text)
    logger.info(f"[Presets] {text}")
    try:
        os.makedirs(os.path.dirname(path()), exist_ok=True)
        new = not os.path.exists(path()) or os.path.getsize(path()) > MAX_SIZE
        with open(path(), "w" if new else "a", encoding="utf-8") as f:
            if new:
                f.write(f"DowP {APP_VERSION}, efectos y presets de Premiere · {platform.platform()}\n")
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError as e:
        logger.warning(f"[Presets] No se pudo escribir el registro: {e}")

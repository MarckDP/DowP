"""El aspecto de la ventana de progreso de la actualización (window.py). Aparte porque lo prepara DowP y no
el helper: importarlo desde allí metería las fuentes y los temas dentro del helper (de 8,6 a 16 MB)."""
import re

from core.updater.guard import _language
from core.updater.window import DEFAULT_LOOK
from core.utils.font_manager import active_font_file
from core.utils.theme_loader import get_active_token
from gui.styles import apply_shapes

_TOKENS = {"background": "fondo_secundario", "inner": "fondo_principal", "border": "borde_normal",
           "title": "texto_principal", "name": "texto_medio", "text": "texto_secundario", "accent": "acento_primario",
           "success": "estado_exito", "warning": "estado_aviso", "error": "estado_error"}


def _radius(pixels: int) -> str:
    """Lo redondeado que deja el tema un borde de `pixels`."""
    return re.search(r"[\d.]+", apply_shapes(f"border-radius: {pixels}px;")).group()


def look() -> dict:
    """Los colores, la letra y el idioma que DowP tiene ahora, para dejarlos en el journal: el helper no
    puede leer los temas, porque están entre los archivos que cambia."""
    family, path = active_font_file()
    return {**{key: get_active_token(token, DEFAULT_LOOK[key]) for key, token in _TOKENS.items()},
            "radius": _radius(16), "inner_radius": _radius(10),
            "font": family, "font_file": path, "language": _language()}

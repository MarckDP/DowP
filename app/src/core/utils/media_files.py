# src/core/utils/media_files.py
"""Qué archivos son medios del Gestor de Medios. Aparte y sin dependencias, porque el lanzador
(core/quick_launcher/media_index.py) indexa las mismas carpetas."""

RAW_EXTS = {'.cr2', '.dng', '.arw', '.nef', '.orf', '.rw2', '.sr2', '.raf', '.cr3', '.pef'}

VALID_IMAGE_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.ico', '.tiff', '.tif', '.avif', '.psd',
    # Qt ya los lee nativo (confirmado con QImageReader.supportedImageFormats())
    '.cur', '.icns', '.jfif', '.tga',
    # Requieren el fallback a Pillow ya construido en thumbnail_cache_manager.py / preview_panel.py
    '.jp2', '.jpx', '.j2k', '.dds', '.apng',
    # Requieren pillow-heif instalado (ver requirements.txt)
    '.heic', '.heif',
} | RAW_EXTS
VALID_VECTOR_EXTS = {'.svg', '.svgz', '.ai', '.eps', '.ps', '.pdf'}
VALID_VIDEO_EXTS = {
    '.mp4', '.mkv', '.avi', '.mov', '.webm', '.m4v', '.wmv', '.flv',
    '.mpg', '.mpeg', '.3gp', '.3g2', '.mts', '.m2ts', '.ts', '.mxf',
    '.vob', '.ogv', '.asf', '.rm', '.rmvb', '.f4v', '.dv',
}
VALID_AUDIO_EXTS = {
    '.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg', '.opus', '.wma',
    '.aiff', '.aif', '.ac3', '.amr', '.ape', '.caf', '.dsf', '.au',
    '.gsm', '.voc', '.wv', '.tta', '.mka', '.eac3', '.m4b', '.3ga', '.adts',
    '.dts', '.thd', '.mlp', '.mpc', '.w64', '.shn',
    '.oga', '.aifc', '.weba', '.spx', '.mp2', '.mpa', '.ra', '.mp31', '.mp32',
}
VALID_EXTS = VALID_IMAGE_EXTS | VALID_VECTOR_EXTS | VALID_VIDEO_EXTS | VALID_AUDIO_EXTS

# Lo que crean los sistemas en un disco compartido entre Mac y Windows (exFAT, FAT32,
# NTFS, unidades de red). El caso grave son los "._nombre.jpg" de macOS (AppleDouble):
# guardan metadatos, no la imagen, pero tienen la extensión del original, así que se
# indexaban como medios rotos (miniaturas que fallan, videos que no se reproducen).
_SYSTEM_FILES = {".ds_store", "thumbs.db", "ehthumbs.db", "desktop.ini", ".localized"}
_SYSTEM_DIRS = {
    "$recycle.bin", "system volume information", "recycler",               # Windows
    ".spotlight-v100", ".trashes", ".fseventsd", ".temporaryitems",        # macOS
    ".documentrevisions-v100", ".appledouble", "__macosx",
    "@eadir",                                                              # NAS Synology
}

# Cabecera de AppleSingle/AppleDouble (RFC 1740): firma (00 05 16 00 / 00 05 16 07) y
# versión (00 01 00 00 / 00 02 00 00). Hacen falta los 8 bytes: en MP4/MOV los 4 primeros
# son el tamaño del primer bloque y podrían coincidir con la firma, pero los 4 siguientes
# son siempre su nombre en letras ("ftyp", "moov"...), nunca una versión de AppleDouble.
_APPLE_MAGICS = {b"\x00\x05\x16\x00", b"\x00\x05\x16\x07"}
_APPLE_VERSIONS = {b"\x00\x01\x00\x00", b"\x00\x02\x00\x00"}


def _is_apple_metadata(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return True  # Ilegible: tampoco se podría mostrar como medio.
    # Vacío o más corto que la cabecera: no es un medio en ningún caso.
    return len(head) < 8 or (head[:4] in _APPLE_MAGICS and head[4:] in _APPLE_VERSIONS)


def is_system_file(name: str, path: str | None = None) -> bool:
    """Archivo de sistema (de Mac o de Windows), no un medio del usuario.

    "._nombre" es metadato de macOS solo si su contenido lo confirma (con `path`): un
    medio real que alguien llamó así se sigue mostrando. Sin `path` (la vigilancia de
    cambios, donde el archivo puede estar a medio escribir) basta el nombre: como mucho
    se pierde un rescaneo automático."""
    if name.startswith("._"):
        return path is None or _is_apple_metadata(path)
    return name.lower() in _SYSTEM_FILES


def is_system_dir(name: str) -> bool:
    """Carpeta de sistema (papelera, índices de Spotlight...), no una carpeta del usuario."""
    return name.lower() in _SYSTEM_DIRS


def get_media_type(ext: str) -> str:
    if ext in VALID_IMAGE_EXTS or ext in VALID_VECTOR_EXTS:
        return "imagen"
    elif ext in VALID_VIDEO_EXTS:
        return "video"
    elif ext in VALID_AUDIO_EXTS:
        return "audio"
    return "desconocido"


# Las colecciones con las que nace el Gestor de Medios.
DEFAULT_COLLECTIONS = ("Descargados", "Subclips", "Default", "Favoritos", "SFX", "Música")

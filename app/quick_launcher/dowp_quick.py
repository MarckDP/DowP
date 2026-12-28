"""El lanzador de DowP. Ver LEEME.txt.

Descarga enlaces con el motor de DowP en un proceso aparte (downloads.py y
DowP --quick-worker) y busca en los medios del usuario (media.py). Solo LEE la configuración
de DowP; no escribe nada en ella.

    python dowp_quick.py            uso normal
    python dowp_quick.py --bench    mide y sale; deja el resultado en bench.json
    python dowp_quick.py --test-download URL CARPETA    descarga una vez y sale; deja test.json en CARPETA
"""
import time
T0 = time.perf_counter()

import base64
import ctypes
import json
import os
import re
import shutil
import sys
import threading

# El log de DowP rota archivos: dos procesos escribiendo en él se estorbarían.
os.environ["DOWP_NO_FILE_LOG"] = "1"
FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
if not FROZEN:
    sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "src")))
if sys.platform.startswith("linux"):  # en Wayland una ventana no puede colocarse ni quedarse encima; por XWayland, sí
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")

from core.updater.guard import leave_if_updating
leave_if_updating()  # antes de Qt: con DowP a medio actualizar no cargaría

from PySide6.QtCore import (QT_TRANSLATE_NOOP, QCoreApplication, QEvent, QPoint, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QAction, QColor, QContextMenuEvent, QCursor, QDesktopServices, QFont, QFontMetricsF, QGuiApplication, QIcon,
                           QKeySequence, QLinearGradient, QPainter, QPixmap, QTransform)
from PySide6.QtNetwork import QLocalServer
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QStyledItemDelegate, QStyleOptionViewItem, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from core.logger.logger_manager import logger
from core.quick_launcher import control, hotkeys, log, media_groups, selection, settings
from core.quick_launcher.action_keys import AVAILABLE as ACTION_KEYS, ActionKeys
from core.quick_launcher.actions import CURVES, KIND as ACTION, Actions, effect_step, is_single
from core.quick_launcher.effects import Effects, group_of
from core.quick_launcher.media_index import plain
from core.quick_launcher.presets_log import note
from core.quick_launcher.convert import AUDIO as TO_AUDIO, PRESETS, estimate_gb, is_audio
from core.tabs.quick_mode.quick_mode_logic import reveal_in_file_manager
from core.utils import shortcuts
from core.utils.i18n import load_language
from core.utils.paths import get_src_dir
from core.utils.media_files import get_media_type
from core.utils.theme_loader import effective_mode, resolve_shapes, resolve_theme
from clip import ClipPanel, time_text
from core.version import APP_VERSION
from downloads import Download, DownloadList, Helper, start_dowp
from editors import EditorBar, EditorClient
from media import EFFECT, PATH, PREMIERE, SIDES, MediaFinder, MediaList, Peek, paint_title, place_beside
from curves_window import CurvesWindow
from settings_window import SettingsWindow
from setup_row import SetupRow
from toast import Toast

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate

URL_RE = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.IGNORECASE)


# Modos de descarga: id -> (texto, nombre corto, petición para DowP --quick-worker).
# Los de Modo Rápido usan su mismo modo y calidad.
MODES = {
    "compatible": (QT_TRANSLATE_NOOP("Launcher", "Mejor compatible"), QT_TRANSLATE_NOOP("Launcher", "Video"), {"mode": "video+audio", "quality": "best_compatible"}),
    "maxima": (QT_TRANSLATE_NOOP("Launcher", "Máxima calidad"), QT_TRANSLATE_NOOP("Launcher", "Video máx."), {"mode": "video+audio", "quality": "best"}),
    "1080": (QT_TRANSLATE_NOOP("Launcher", "Hasta 1080p"), QT_TRANSLATE_NOOP("Launcher", "Video 1080p"), {"mode": "video+audio", "quality": "1080"}),
    "720": (QT_TRANSLATE_NOOP("Launcher", "Hasta 720p"), QT_TRANSLATE_NOOP("Launcher", "Video 720p"), {"mode": "video+audio", "quality": "720"}),
    "sin_audio": (QT_TRANSLATE_NOOP("Launcher", "Video sin audio"), QT_TRANSLATE_NOOP("Launcher", "Video sin audio"), {"mode": "video_only", "quality": "best_compatible"}),
    "audio": (QT_TRANSLATE_NOOP("Launcher", "Mejor compatible"), QT_TRANSLATE_NOOP("Launcher", "Audio"), {"mode": "audio_only", "quality": "best_compatible"}),
    "audio_max": (QT_TRANSLATE_NOOP("Launcher", "Máxima calidad"), QT_TRANSLATE_NOOP("Launcher", "Audio máx."), {"mode": "audio_only", "quality": "best"}),
    "mp3": ("MP3", QT_TRANSLATE_NOOP("Launcher", "Audio MP3"), {"mode": "audio_only", "quality": "320"}),
}
GROUPS = ((QT_TRANSLATE_NOOP("Launcher", "Video"), ("compatible", "maxima", "1080", "720", "sin_audio")), (QT_TRANSLATE_NOOP("Launcher", "Audio"), ("audio", "audio_max", "mp3")))
AUDIO_MODES = GROUPS[1][1]
LANGUAGE = ["es"]  # el cargado: el de DowP, ver speak()
BEST = ("compatible", "compatible", "audio")  # modo, y a qué vuelve el botón de audio en cada sentido
STAR = "#58cf5c"  # el verde fijo de DowP para "mejor compatible": no depende del tema
CTRL = "Cmd" if hotkeys.MAC else "Ctrl"


def tinted(name, color, size=16) -> QPixmap:
    """Un SVG de DowP en un solo color, al doble de resolución para pantallas densas."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(os.path.join(get_src_dir(), "assets", "icons", "svg", name)).render(painter)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


def arrow(side, color) -> QPixmap:
    """La flecha del teclado que lleva a otra lista."""
    pixmap = tinted("arrow_upward_alt.svg", color, 24).copy(8, 8, 32, 32)  # sin el margen del icono: a 16 px no se veía
    pixmap = pixmap.transformed(QTransform().rotate(-90 if side == "left" else 90))
    pixmap.setDevicePixelRatio(2)
    return pixmap


def bring_old_settings():
    """Los del prototipo vivían en otra carpeta."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
    old = os.path.join(base, "DowP_Quick_prototipo", "config.json")
    if os.path.isfile(old) and not os.path.exists(settings.path()):
        try:
            os.makedirs(os.path.dirname(settings.path()), exist_ok=True)
            shutil.copyfile(old, settings.path())
        except OSError as e:
            logger.warning(f"No se pudieron traer los ajustes anteriores: {e}")


def classify(text: str):
    """-> (tipo, lo que se puede hacer con ese archivo)"""
    text = text.strip().strip('"')
    if not text:
        return "vacio", []
    if URL_RE.match(text):
        return "enlace", []
    if os.path.isfile(text):
        kind = get_media_type(os.path.splitext(text)[1].lower())
        if kind in ("video", "audio"):
            return kind, ["convert", "cut", "send", "open", "reveal"]
        if kind == "imagen":
            return kind, ["send", "open", "reveal"]
        return "archivo", ["open", "reveal"]
    return "texto", []


def local_files(mime) -> list:
    return [os.path.normpath(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


def refusal(files) -> str:
    """Por qué no se puede usar eso, o ""."""
    if len(files) > 1:
        return translate("Launcher", "Solo un archivo a la vez")
    return "" if "send" in classify(files[0])[1] else translate("Launcher", "Eso no es un video, audio o imagen")


def clipboard_candidate() -> str:
    mime = QGuiApplication.clipboard().mimeData()
    if mime is None:
        return ""
    files = local_files(mime)
    if files:
        return "" if refusal(files) else files[0]
    text = (mime.text() or "").strip()
    return text if URL_RE.match(text) else ""  # texto suelto no: podría ser algo privado


def until_end(color, size) -> QPixmap:
    """El triángulo de reproducir contra una barra: "hasta el final"."""
    pixmap = tinted("play_arrow.svg", color, size)
    painter = QPainter(pixmap)
    painter.fillRect(QRectF(size * 0.8, size * 0.22, size * 0.1, size * 0.56), QColor(color))
    painter.end()
    return pixmap


def dowp_config() -> dict:
    """La configuración de DowP, solo para leer."""
    try:
        base = os.path.expanduser("~/Library/Application Support") if hotkeys.MAC else os.environ["APPDATA"]
        with open(os.path.join(base, "DowP2", "config.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def dowp_folder() -> str:
    """La del Modo Rápido: donde descarga el lanzador si no se elige otra."""
    return dowp_config().get("quick_output_path") or os.path.join(os.path.expanduser("~"), "Downloads")


def saved_volume() -> tuple:
    """(0-100, en silencio). Hasta que se cambie aquí, el del reproductor de recortes de DowP."""
    saved = settings.load().get("volumen") or dowp_config().get("player_volume_trim")
    if not isinstance(saved, dict) or not isinstance(saved.get("volume"), (int, float)):
        return 70, False
    return max(0, min(100, int(saved["volume"]))), bool(saved.get("muted"))


def own_folder() -> str:
    """La elegida en el lanzador, o "" si usa la de DowP."""
    saved = settings.load().get("carpeta")
    return saved if isinstance(saved, str) else ""


def speak() -> bool:
    """El idioma de DowP. -> si cambió desde la última vez."""
    wanted = dowp_config().get("language") or "es"
    if wanted == LANGUAGE[0]:
        return False
    LANGUAGE[0] = wanted
    load_language(QCoreApplication.instance(), wanted)
    return True


def theme():
    cfg = dowp_config()
    theme_id = cfg.get("theme_id") or "dowp"
    return resolve_theme(theme_id, effective_mode(cfg.get("theme_mode", "dark"))), resolve_shapes(theme_id)


KEY = Qt.ItemDataRole.UserRole + 1  # la tecla de esa fila: "left", "right" o su nombre


class PanelRows(QStyledItemDelegate):
    """Títulos con una línea hasta el borde, la estrella a la derecha y, al analizar, filas en gris."""
    muted, base, light, at = "#999", "#1e1e1e", "#333", 0.0  # colores: los pone la ventana

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.decorationPosition = QStyleOptionViewItem.Position.Left if index.data(KEY) == "left" else QStyleOptionViewItem.Position.Right

    def paint(self, painter, option, index):
        key, text = index.data(Qt.ItemDataRole.UserRole), index.data()
        if key and key != "!gris":
            super().paint(painter, option, index)
            if index.data(KEY) not in (None, "left", "right"):
                painter.save()
                painter.setPen(QColor(self.muted))
                painter.drawText(QRectF(option.rect).adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, index.data(KEY))
                painter.restore()
            return
        painter.save()
        area = QRectF(option.rect).adjusted(11, 0, -8, 0)
        if key:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            x = area.left() + (self.at * 2 - 0.5) * area.width()
            shine = QLinearGradient(x - 60, 0, x + 60, 0)
            for stop, color in ((0, self.base), (0.5, self.light), (1, self.base)):
                shine.setColorAt(stop, QColor(color))
            painter.setBrush(shine)
            width = area.width() * (0.72, 0.5, 0.6, 0.42, 0.66)[index.row() % 5]
            painter.drawRoundedRect(QRectF(area.left(), area.center().y() - 5, width, 10), 4, 4)
        else:
            paint_title(painter, option.rect, option.font, self.muted, text)
        painter.restore()


class OptionsPanel(QWidget):
    """Lista de modos a un lado de la barra. Nunca toma el foco: se maneja desde la caja."""
    chosen = Signal(str)  # con Enter
    clicked = Signal(str)
    moved = Signal(str)
    ROW, WIDTH, MOST = 29, 180, 14.5  # media fila asomando: se nota que hay más

    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName="panel")
        outer.addWidget(frame)
        box = QVBoxLayout(frame)
        box.setContentsMargins(6, 6, 6, 6)
        self.list = QListWidget()
        self.delegate = PanelRows(self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.setMouseTracking(True)  # para resaltar la fila bajo el mouse
        self.list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._pulse = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1400, loopCount=-1)
        self._pulse.valueChanged.connect(self._on_pulse)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._star = QIcon()
        for state in (QIcon.Mode.Normal, QIcon.Mode.Selected):
            self._star.addPixmap(tinted("star.svg", STAR), state)
        self._rows = {}
        box.addWidget(self.list)
        self.list.itemClicked.connect(lambda item: self.key(item) and self.clicked.emit(self.key(item)))
        self.list.currentItemChanged.connect(
            lambda item, _: item and self.isVisible() and self.moved.emit(self.key(item)))

    @staticmethod
    def key(item) -> str:
        return (item and item.data(Qt.ItemDataRole.UserRole)) or ""

    def fill(self, groups, selected, back="left"):
        """groups: [(título, [(clave, texto, con estrella)])]. Las claves con "!" son acciones;
        "!gris", una fila que aún no se conoce. back: la tecla con la que se vuelve de esta lista."""
        keys = {"!volver": back, "!convertir": "left", "!idioma": "right",
                "!analizar": shortcuts.display_keys("launcher.analyze").split(" / ")[0]}
        self.list.blockSignals(True)
        self.list.clear()
        self._rows = {}
        for title, rows in groups:
            header = QListWidgetItem(title.upper(), self.list)
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            for key, text, star in rows:
                item = QListWidgetItem(text, self.list)
                item.setData(Qt.ItemDataRole.UserRole, key)
                if star:
                    item.setIcon(self._star)
                elif keys.get(key):
                    item.setData(KEY, keys[key])
                    if keys[key] in ("left", "right"):
                        icon, pixmap = QIcon(), arrow(keys[key], self.delegate.muted)
                        for state in (QIcon.Mode.Normal, QIcon.Mode.Selected):
                            icon.addPixmap(pixmap, state)
                        item.setIcon(icon)
                if key == "!gris":
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                else:
                    self._rows[key] = self.list.row(item)
        self.list.blockSignals(False)
        height = round(min(self.list.count(), self.MOST) * self.ROW)
        self.list.setFixedHeight(height + 2)
        self.setFixedSize(self.WIDTH, height + 16)
        self.select(selected)
        self._animate()

    def _on_pulse(self, value):
        self.delegate.at = value
        self.list.viewport().update()

    def _animate(self):
        loading = self.isVisible() and self.list.count() and not self._rows
        self._pulse.start() if loading else self._pulse.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._animate()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._animate()

    def select(self, key):
        self.list.setCurrentRow(self._rows.get(key, -1))
        if self.list.currentRow() <= 2:  # el título y, si lo hay, "Volver"
            self.list.scrollToTop()  # con el título a la vista

    def step(self, delta):
        rows = list(self._rows.values())
        if not rows:
            return  # analizando
        at = rows.index(self.list.currentRow()) if self.list.currentRow() in rows else -1 if delta > 0 else 0
        self.list.setCurrentRow(rows[(at + delta) % len(rows)])

    def place(self):
        place_beside(self)


class Grip(QWidget):
    """Seis puntos para arrastrar la barra. El clic lo atiende la ventana, como en cualquier hueco libre."""
    def __init__(self):
        super().__init__()
        self.color = "#999"
        self.setFixedSize(14, 28)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.color))
        for x in (3.5, 8.5):
            for y in (9, 14, 19):
                painter.drawEllipse(QRectF(x - 1.3, y - 1.3, 2.6, 2.6))


class ModeButton(QPushButton):
    """El de las calidades: con la estrella del menú en la esquina si lo elegido es lo mejor compatible."""
    def __init__(self):
        super().__init__(objectName="tool", checkable=True)
        self.starred, self.star, self.edge = False, QPixmap(), QPixmap()

    def set_starred(self, on):
        self.starred = on
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.starred:
            painter = QPainter(self)
            painter.drawPixmap(self.width() - 14, 0, self.edge)  # un borde del color del fondo la separa del icono
            painter.drawPixmap(self.width() - 12, 2, self.star)


class QuickWindow(QWidget):
    painted = Signal(float)
    selected = Signal(list)  # lo del Explorador, si tardó en contestar

    hotkey_changed = Signal(str)
    language_changed = Signal()
    worked = Signal(str, object)  # lo que se pidió con _work(), y su resultado

    def __init__(self, hotkey, spec, hide_on_blur=True):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAcceptDrops(True)
        self._hide_on_blur = hide_on_blur
        self._pressed_at = None
        self._hotkey, self._spec = hotkey, spec
        self._settings = None  # la ventana de configuración, si está abierta
        self._curves = None    # la de curvas
        self._last_url = ""
        self._mode, self._video_mode, self._audio_mode = BEST  # como DowP: no se recuerda el último
        self._cut, self._thumb = False, False
        self._own, self._taken = "", 0  # el archivo del usuario que se recorta, y cuántos tramos se enviaron
        self._picked = False    # se eligió una fila: el espacio reproduce en vez de escribirse
        self._chain = False     # escuchando: al pasar de una fila a otra, suena la nueva
        self._home = False      # con la caja vacía: favoritos y últimas descargas
        self._news = ("", 0)    # el último cambio de una colección, y hasta cuándo se cuenta
        self._collecting = {}   # número de pedido -> qué decir cuando se cumpla
        self._premiere = False  # se abrió desde Premiere: se buscan también sus efectos
        self._only = ""         # al buscar: "efectos", "medios" o todo
        self._side = "both"     # dónde va la transición: "start", "end" o "both"
        self._alone = False     # a un solo lado, no cruza con el clip de al lado
        self._found_media = []  # los medios de la última búsqueda
        self._effects, self._clips = None, None  # la lista de efectos, y {"video": n, "audio": n} seleccionados en Premiere
        self._asked = {}        # número de pedido a Premiere -> qué se pidió
        self._opened_at, self._effects_were = 0, 0
        self._run, self._pending = None, False  # los pasos que se están aplicando, y si se espera a Premiere para empezar
        self._front, self._toast = False, None  # si Premiere está delante (solo se sabe con atajos), y el aviso
        self.actions = Actions()
        self._factory = False    # los presets de fábrica, siempre a la vista
        self._targets, self._parts, self._building = ([], []), {}, False  # al aplicar uno: los clips, los nombres de sus efectos, y si se está preparando
        self._waiting = QTimer(self, singleShot=True, interval=1500)  # Premiere puede estar preguntando algo: que se vea
        self._waiting.timeout.connect(self._on_slow)
        self._player_on = None  # lo que tiene abierto el reproductor
        self._keep_modes()
        self._preview, self._preview_url, self._editor, self._player = None, "", None, None
        self._seen = []         # lo que ha contado ese proceso, por si el recorte se abre después
        self._analysis = False  # si se pidió analizar este enlace
        self._langs, self._choosing_lang = [], False
        self._convert, self._convert_before, self._choosing_convert = "", "", False  # la conversión: solo para lo que hay escrito
        self._probe, self._file = None, {}                 # quien lee el archivo soltado, y lo que dijo
        self._found, self._lang, self._usual = {}, "", None  # calidades, idioma y los modos de antes
        self._place, self._drag, self._moved = None, None, False  # dónde quiere estar, y de dónde se agarró
        self._choosing = False  # con el selector de carpeta abierto no se esconde
        self.selected.connect(self._on_selected)
        self._pressing = QTimer(self, interval=30)  # se pulsó fuera: ¿un clic, o traen algo arrastrando?
        self._pressing.timeout.connect(self._on_pressing)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # La ventana sigue siempre al contenido: con adjustSize() crecía, pero no encogía.
        outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
        self.panel = QFrame(objectName="panel")
        self.panel.setFixedWidth(456)
        outer.addWidget(self.panel)
        box = QVBoxLayout(self.panel)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(5)
        self.input = QLineEdit()
        self.input.setAcceptDrops(False)  # lo recoge la ventana entera
        self.list = QListWidget()
        self.list.setMouseTracking(True)
        self.list.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hint = QLabel(objectName="hint")
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.grip = Grip()
        self.mode_button, self.go_button = self._tool("tune.svg", self.toggle_options, ModeButton()), QPushButton(objectName="go")
        self.go_button.setFixedSize(28, 28)
        self.go_button.setIconSize(QSize(18, 18))
        self.go_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.go_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.go_button.clicked.connect(lambda: self.go())
        self.split = QFrame(objectName="split")  # a la izquierda, lo de este enlace; a la derecha, lo de siempre
        self.split.setFixedSize(9, 18)
        self.cut_button = self._tool("content_cut.svg", self.toggle_cut)
        self.audio_button = self._tool("music_note.svg", self.toggle_audio)
        self.thumb_button = self._tool("image.svg", self.toggle_thumb)
        self.tools = (self.cut_button, self.audio_button, self.thumb_button)
        self.dowp_button = QPushButton(objectName="tool")
        self.dowp_button.setFixedSize(28, 28)
        self.dowp_button.setIconSize(QSize(20, 20))
        self.dowp_button.setIcon(QIcon(os.path.join(get_src_dir(), "assets", "icons", "app", "DowP_Logo.ico")))
        self.dowp_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dowp_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dowp_button.clicked.connect(self.open_dowp)
        self.home_button = self._tool("star.svg", self.toggle_home)
        self.more_button = self._tool("more_horiz.svg", self.show_actions)
        self.more_button.setCheckable(False)
        bar.addWidget(self.grip)
        bar.addWidget(self.input, 1)
        for widget in (self.mode_button, *self.tools, self.go_button, self.split, self.home_button, self.dowp_button, self.more_button):
            bar.addWidget(widget)
        box.addLayout(bar)
        box.addWidget(self.list)
        self.finder = MediaFinder(self)
        self.media = MediaList(self.finder)
        self.media.hide()
        self.media.used.connect(lambda: self.use_media())
        self.media.sided.connect(self.move_side)
        self.media.played.connect(self.listen_to)
        self.media.currentItemChanged.connect(lambda *_: self._on_pick())
        self.media.itemClicked.connect(lambda _: setattr(self, "_picked", True))
        self._next = QTimer(self, singleShot=True, interval=150)  # con la flecha pulsada no suena cada fila
        self._next.timeout.connect(self._listen_next)
        self.peek = Peek(self)
        self.media.customContextMenuRequested.connect(self.media_menu)
        self.finder.found.connect(self._on_media)
        self.finder.refreshed.connect(self._on_media_read)
        box.addWidget(self.media)
        self.clip = ClipPanel()
        self.clip.range.installEventFilter(self)
        self.clip.editor_requested.connect(self.open_editor)
        self.clip.save_requested.connect(lambda: self.take_own(save=True))
        self.clip.play_requested.connect(self.play)
        self.clip.player_needed.connect(self._start_player)
        self.clip.frame_requested.connect(self._ask_frame)
        self.clip.set_volume(*saved_volume())
        self.clip.volume_changed.connect(self._on_volume)
        self._save_volume = QTimer(self, singleShot=True, interval=600)  # no uno por píxel arrastrado
        self._save_volume.timeout.connect(self._keep_volume)
        box.addWidget(self.clip)
        self.downloads = DownloadList(reveal_in_file_manager, os.path.dirname(self._log("")))
        self.setup = SetupRow(self._log("preparar.log"), self._idle)
        self.setup.ready.connect(self._on_ready)
        self.setup.broke.connect(self._on_broke)
        self.downloads.missing.connect(self.setup.need)
        box.addWidget(self.setup)
        box.addWidget(self.downloads)
        box.addWidget(self.hint)  # solo ocupa sitio cuando hay algo que avisar
        self.input.textChanged.connect(self._on_text)
        self.input.installEventFilter(self)
        self.list.itemClicked.connect(lambda _: self.run_selected())
        self.options = OptionsPanel(self)
        self.options.chosen.connect(self._on_chosen)
        self.options.clicked.connect(self._on_clicked)
        self.options.moved.connect(self._on_moved)
        self.link = EditorClient(self._log("editores.log"), self)
        self.link.said.connect(self.say)
        self.link.sent.connect(self._on_sent)
        self.link.collected.connect(self._on_collected)
        self.link.changed.connect(self._on_editors)
        self.link.answered.connect(self._on_answer)
        self.worked.connect(self._on_worked)
        self._linked = ""  # el editor conectado
        self.editors = EditorBar(self, self.link)
        self._sending = {}  # número de envío -> fila
        self.downloads.finished.connect(self._deliver)
        self._rest = QTimer(self, interval=60000)
        self._rest.timeout.connect(self._rest_link)
        self._reload = QTimer(self, singleShot=True, interval=500)
        self._reload.timeout.connect(self._load_preview)
        self.apply_theme()
        self.retranslate()
        self._action_keys = ActionKeys(self)
        self._action_keys.pressed.connect(self._on_action_key)
        self._action_keys.front.connect(self._on_front)
        self.load_action_keys()

    def retranslate(self):
        """Los textos fijos, en el idioma cargado."""
        self.setWindowTitle(translate("Launcher", "DowP Quick"))
        self.input.setPlaceholderText(translate("Launcher", "Pega un enlace o busca en tus medios"))
        for button, name in ((self.cut_button, translate("Launcher", "Recortar un fragmento")),
                             (self.audio_button, translate("Launcher", "Solo audio")),
                             (self.thumb_button, translate("Launcher", "Solo la miniatura")),
                             (self.home_button, translate("Launcher", "Favoritos y últimas descargas")),
                             (self.more_button, translate("Launcher", "Todo lo que puedes hacer")),
                             (self.dowp_button, translate("Launcher", "Abrir DowP"))):
            button.setToolTip(name)
            button.setAccessibleName(name)
        self.grip.setToolTip(translate("Launcher", "Arrastra para mover la barra. Doble clic: vuelve a su sitio"))
        self.load_keys()
        self.clip.retranslate()
        self.setup.retranslate()
        self.refresh()

    @staticmethod
    def _tool(icon, slot, button=None):
        button = button or QPushButton(objectName="tool", checkable=True)
        button.setProperty("svg", icon)
        button.setFixedSize(28, 28)
        button.setIconSize(QSize(17, 17))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def apply_theme(self):
        self._theme = c, s = theme()
        self.colors = c
        for button in (self.mode_button, *self.tools, self.home_button, self.more_button):
            icon, name = QIcon(), button.property("svg")
            icon.addPixmap(tinted(name, c["texto_medio"], 17), QIcon.Mode.Normal, QIcon.State.Off)
            icon.addPixmap(tinted(name, c["texto_activo"], 17), QIcon.Mode.Active, QIcon.State.Off)
            for mode in (QIcon.Mode.Normal, QIcon.Mode.Active):
                icon.addPixmap(tinted(name, c["acento_primario"], 17), mode, QIcon.State.On)
            button.setIcon(icon)
        self.mode_button.star, self.mode_button.edge = tinted("star.svg", STAR, 10), tinted("star.svg", c["fondo_secundario"], 14)
        self._go_icons = {key: QIcon(tinted(name, c["boton_texto"], 18)) for key, name in
                          (("save", "download.svg"), ("send", "login.svg"), ("convert", "repeat.svg"))}
        self.downloads.folder_icon = QIcon(tinted("folder_open.svg", c["texto_medio"]))
        self.clip.icons = {key: QIcon(tinted(name, c["texto_principal"], 18)) for key, name in
                           (("play", "play_arrow.svg"), ("stop", "pause.svg"))}
        self.clip.icons["tail"] = QIcon(until_end(c["texto_principal"], 18))
        self.clip.editor.setIcon(QIcon(tinted("edit.svg", c["texto_principal"], 18)))
        self.clip.save.setIcon(QIcon(tinted("download.svg", c["texto_principal"], 18)))
        self.clip.icons.update({key: QIcon(tinted(f"volume_{key}.svg", c["texto_medio"], 18)) for key in ("up", "down", "off")})
        self.clip.show_icons()
        rows = self.options.delegate
        self.grip.color = c["texto_medio"]
        self.media.delegate.muted, self.media.delegate.base = c["texto_medio"], c["fondo_elemento"]
        self.media.delegate.icons = {kind: tinted(icon, c["texto_medio"]) for kind, icon in
                                     (("video", "play_arrow.svg"), ("audio", "music_note.svg"), ("imagen", "image.svg"), ("effect", "magic_button.svg"), ("action", "stacks.svg"), ("curves", "curve.svg"), ("transition", "transition.svg"), ("preset", "tune.svg"))}
        self.media.delegate.icons["side"] = tinted("arrow_right.svg", c["texto_principal"], 18)
        self.media.delegate.icons.update(play=tinted("play_arrow.svg", "white", 18), stop=tinted("pause.svg", "white", 18))
        self.media.delegate.accent = c["acento_primario"]
        self.finder.wave_color = "0x" + QColor(c["acento_primario"]).name()[1:]
        rows.muted, rows.base, rows.light = (c[k] for k in ("texto_medio", "fondo_elemento", "borde_normal"))
        for shot in self.clip.shots:
            shot.colors = (c["fondo_elemento"], c["borde_normal"])
        self.clip.strip.colors = (c["acento_primario"], c["fondo_principal"])
        self.setStyleSheet(f"""
            QWidget {{ font-size: 13px; color: {c['texto_principal']}; }}
            #panel {{ background: {c['fondo_secundario']}; border: 1px solid {c['borde_fuerte']};
                      border-radius: {s['radio_grande']}px; }}
            QLineEdit {{ background: transparent; border: none; font-size: 16px; padding: 4px 2px;
                         color: {c['texto_activo']}; selection-background-color: {c['seleccion_fondo']}; }}
            QListWidget {{ background: transparent; border: none; outline: 0; }}
            QListWidget::item {{ height: 29px; padding-left: 8px; border-radius: {s['radio']}px; }}
            QListWidget::item:hover {{ background: {c['fondo_elemento']}; color: {c['texto_activo']}; }}
            QListWidget::item:selected {{ background: {c['seleccion_fondo']}; color: {c['texto_activo']}; }}
            QListWidget::item:disabled {{ color: {c['texto_medio']}; }}
            QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {c['borde_fuerte']}; border-radius: 3px; min-height: 28px; margin: 0 0 0 2px; }}
            QScrollBar::handle:vertical:hover {{ background: {c['texto_medio']}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            #tool {{ background: transparent; border: 1px solid transparent; border-radius: {s['radio_chico']}px; }}
            #tool:hover {{ background: {c['fondo_elemento']}; }}
            #tool:checked {{ background: {c['seleccion_fondo']}; border-color: {c['acento_primario']}; }}
            #row {{ border-radius: {s['radio_chico']}px; }}
            #row[done="true"]:hover {{ background: {c['fondo_elemento']}; }}
            #shot {{ background: {c['fondo_principal']}; color: {c['texto_medio']}; font-size: 11px; }}
            #split {{ background: {c['borde_fuerte']}; border: none; margin: 0 4px; }}
            #range {{ font-size: 14px; background: {c['fondo_elemento']}; border: 1px solid {c['borde_normal']};
                      border-radius: {s['radio_chico']}px; padding: 3px 7px; }}
            #range:focus {{ border-color: {c['acento_primario']}; }}
            QProgressBar {{ background: {c['progreso_fondo']}; border: none; border-radius: 2px; }}
            QProgressBar::chunk {{ background: {c['acento_primario']}; border-radius: 2px; }}
            QSlider::groove:horizontal {{ height: 3px; border-radius: 1px; background: {c['borde_fuerte']}; }}
            QSlider::sub-page:horizontal {{ border-radius: 1px; background: {c['acento_primario']}; }}
            QSlider::handle:horizontal {{ width: 10px; margin: -4px 0; border-radius: 5px; background: {c['texto_principal']}; }}
            #hint {{ color: {c['texto_medio']}; font-size: 11px; }}
            #hotkey {{ color: {c['texto_medio']}; font-size: 11px; background: {c['fondo_elemento']};
                       border: 1px solid {c['borde_normal']}; border-radius: {s['radio_chico']}px; padding: 2px 7px; }}
            #hotkey:hover {{ color: {c['texto_activo']}; border-color: {c['acento_primario']}; }}
            #go {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {c['boton_fondo_inicio']}, stop:1 {c['boton_fondo_fin']});
                   border: none; border-radius: {s['radio_chico']}px; padding: 0; color: {c['boton_texto']}; }}
            #tab {{ background: transparent; border: none; border-bottom: 2px solid transparent; padding: 4px 2px 6px 2px; color: {c['texto_medio']}; }}
            #tab:hover, #tab:checked {{ color: {c['texto_activo']}; }}
            #tab:checked {{ border-bottom-color: {c['acento_primario']}; }}
            #field {{ font-size: 13px; background: {c['fondo_elemento']}; border: 1px solid {c['borde_normal']};
                      border-radius: {s['radio_chico']}px; padding: 4px 8px; }}
            #field:focus {{ border-color: {c['acento_primario']}; }}
            #go:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {c['boton_fondo_fin']}, stop:1 {c['boton_fondo_inicio']}); }}
            QMenu {{ background: {c['fondo_secundario']}; border: 1px solid {c['borde_fuerte']}; padding: 4px; }}
            QMenu::item {{ padding: 5px 22px; border-radius: {s['radio_chico']}px; }}
            QMenu::item:selected {{ background: {c['seleccion_fondo']}; color: {c['texto_activo']}; }}
            QMenu::item:disabled {{ color: {c['texto_medio']}; }}
            QMenu::separator {{ height: 1px; background: {c['borde_normal']}; margin: 4px 8px; }}
        """)
        self._show_mode()

    def load_keys(self):
        """Los atajos que se cambian en DowP (Ajustes > Atajos de teclado)."""
        self._keys = []
        for button, name in zip(self.tools, ("launcher.cut", "launcher.audio", "launcher.thumb")):
            self._keys.append((button.click, shortcuts.get_sequences(name)))
            keys = shortcuts.display_keys(name)
            button.setToolTip(button.accessibleName() + (f" ({keys})" if keys else ""))
        self._keys.append((self.analyze_link, shortcuts.get_sequences("launcher.analyze")))
        self._keys_only, self._keys_alone = (shortcuts.get_sequences("launcher." + name) for name in ("only", "alone"))
        self._always = [(slot, shortcuts.get_sequences(name)) for slot, name in
                        ((lambda: self.show_actions(True), "launcher.actions"), (self.open_settings, "launcher.settings"))]
        keys = shortcuts.display_keys("launcher.actions")
        self.more_button.setToolTip(self.more_button.accessibleName() + (f" ({keys})" if keys else ""))

    def open_dowp(self):
        """Lo abre, o trae delante el que ya esté abierto."""
        start_dowp(self._log("dowp.log"))
        self.hide()

    def reload_settings(self):
        """DowP cambió los ajustes."""
        self.load_keys()
        self._show_mode()
        spec = settings.load_hotkey()
        if not self._hotkey.set(spec):
            logger.warning(f"El atajo {hotkeys.label(spec)} lo usa otro programa.")
        self._spec = spec
        self.hotkey_changed.emit(hotkeys.label(spec))

    def release_hotkey(self):
        self._hotkey.set(None)

    def open_settings(self):
        """La ventana de configuración: cambia lo mismo que DowP en sus Ajustes."""
        self.hide()
        if not self._settings:
            color = theme()[0]["texto_medio"]
            self._settings = SettingsWindow(self, lambda name: QIcon(tinted(name, color, 17)), tinted)
            self._settings.destroyed.connect(self._on_settings_closed)
            self._settings.adjustSize()
            area = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
            self._settings.move(area.center() - self._settings.rect().center())
        self._settings.show()
        self._settings.raise_()
        self._settings.activateWindow()

    def _on_settings_closed(self):
        self._settings = None

    def open_curves(self):
        """La ventana de curvas, sobre Premiere. Pedirla otra vez con ella abierta la trae delante."""
        self.hide()
        self.link.want(True)
        if not self._curves:
            color = theme()[0]["texto_medio"]
            self._curves = CurvesWindow(self, lambda name: QIcon(tinted(name, color, 17)), comma=LANGUAGE[0] != "en")
            self._curves.destroyed.connect(self._on_curves_closed)
            self._curves.place()
        self._curves.show()
        self._curves.raise_()

    def _on_curves_closed(self):
        self._curves = None
        self._rest.start()

    @staticmethod
    def folder() -> tuple:
        """(dónde descarga, si es una propia del lanzador)"""
        return own_folder() or dowp_folder(), bool(own_folder())

    @staticmethod
    def keep_active():
        """Para arrancar con el sistema tiene que constar como activado en DowP."""
        settings.save("activado", True)

    def active_downloads(self) -> int:
        return sum(row.download.state in Download.ACTIVE for row in self.downloads.rows)

    def say(self, text):
        # Un aviso largo no debe ensanchar la ventana: entero queda en la ayuda emergente.
        self.hint.setText(self.hint.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 350))
        self.hint.setToolTip(text)
        self.hint.setVisible(bool(text))

    def notice(self, text):
        """Un aviso que se va solo."""
        self.say(text)
        QTimer.singleShot(4000, lambda: self.hint.toolTip() == text and self.refresh())

    # --- archivos de fuera: seleccionados, pegados o soltados ---

    def take_files(self, files):
        problem = refusal(files)
        if problem:
            self.notice(problem)
            return
        self.input.setText(files[0])
        self.input.setFocus()

    def _on_selected(self, files):
        if self.isVisible() and self.input.text() == self._opened_with and not self._own:
            self.take_files(files)

    def paste(self):
        """Lo pegado, si son archivos. -> si lo eran"""
        files = local_files(QGuiApplication.clipboard().mimeData())
        if files:
            self.take_files(files)
        return bool(files)

    def _on_pressing(self):
        if selection.button_down():
            return
        self._pressing.stop()
        if not self.isVisible() or self.isActiveWindow():
            return
        if self.frameGeometry().contains(QCursor.pos()):  # se lo soltaron encima, valga o no
            self.reappear()
            selection.come_forward(int(self.winId()))
        else:
            self.hide()

    def _is_link(self):
        return classify(self.input.text())[0] == "enlace"

    def _on_text(self):
        self.options.hide()
        self._convert = ""
        self._forget_file()
        self._home = self._picked = self._chain = False
        self.stop_listening()
        if self._own:
            self._set_cut(False)
        if self._searched():
            self.finder.search(self._searched())
        else:
            self.media.fill([])
        if self._cut or self._analysis:
            if self.input.text().strip() != self._preview_url:
                self._forget_analysis()
                self._stop_preview()
                if self._cut:
                    self._reload.start()
        self.refresh()

    # --- los medios del usuario ---

    def _searched(self) -> str:
        """Lo que se busca, o "". Un enlace a medio escribir no es una búsqueda."""
        text = self.input.text().strip()
        return text if classify(text)[0] == "texto" and not re.match(r"https?:|www\.", text, re.IGNORECASE) else ""

    def _empty(self) -> bool:
        return not self.input.text().strip() and not self._own

    def _looking(self) -> bool:
        return bool(self._searched()) or self._home and not self.input.text().strip()

    def show_home(self):
        """Los favoritos y lo último descargado, sin escribir nada."""
        self._home = True
        self.finder.search("")

    def toggle_home(self):
        if self._home:
            self._home = False
            self.media.fill([])
            self.refresh()
        else:
            self.show_home()
            self.home_button.setChecked(True)

    def _on_media(self, text, groups):
        if text != self._searched() or not self._looking():
            return
        self._found_media = groups
        self._show_found()

    def _show_found(self):
        """Los medios encontrados y, si se abrió desde Premiere, sus efectos delante."""
        text, groups = self._searched(), self._found_media
        if text and self._premiere:
            effects = self._find_effects(text) if self._only != "medios" else []
            groups = effects + (groups if self._only != "efectos" else [])
        elif not text and self._premiere and self._effects.rows:  # con la caja vacía, los que más usa
            groups = self._effect_groups(self._effects.most_used, home=True) + groups
        self.media.fill(groups, text)
        if groups and groups[0][0] in PREMIERE and groups[0][1] and not self._picked and not self.media.effect():
            self.media.to_first()  # llegaron después que los medios
        self.refresh()
        if time.monotonic() < self._news[1]:
            self.say(self._news[0])  # la lista se rehace justo después de cambiar algo
        if not groups and not self._own and text and self._premiere:
            self.say(translate("Launcher", "Nada con ese nombre en Premiere") if self._only == "efectos"
                     else translate("Launcher", "Nada con ese nombre en tus medios") if self._only == "medios"
                     else translate("Launcher", "Nada con ese nombre en Premiere ni en tus medios"))
        elif not groups and not self._own:
            self.say(translate("Launcher", "Buscando en tus carpetas…") if self.finder.reading
                     else translate("Launcher", "Nada con ese nombre en el Gestor de Medios ni en tus descargas") if text
                     else translate("Launcher", "Aún no tienes favoritos ni descargas"))

    def _on_media_read(self, changed):
        if self._looking() and (changed or not self.media.count()):
            self.finder.search(self._searched())

    # --- los efectos de Premiere ---

    def _find_effects(self, text):
        """Los grupos de Premiere: lo encontrado, o por qué no hay. La ventana de curvas sale como un efecto más, la primera."""
        curves = translate("Launcher", "Curvas")
        words = " ".join(map(plain, (curves, "Curvas Curves Easing Ease Bezier", translate("Launcher", "Velocidad"))))
        own = [self._with_key(curves, CURVES, "")] if len(text) > 2 and all(re.search(rf"\b{re.escape(word)}", words) for word in plain(text).split()) else []
        if not self._effects.rows:
            return [("efectos", own or self._effects_problem())]
        groups = self._effect_groups(lambda *of: self._effects.search(text, *of))
        if own:
            effects = next((rows for group, rows in groups if group == "efectos"), [])
            groups = [("efectos", own + effects)] + [group for group in groups if group[0] != "efectos"]
        return groups

    def _effect_groups(self, find, home=False):
        """Los presets de fábrica van plegados al final, salvo que se pidan siempre. Al inicio, los que más usa son suyos ya."""
        together = home or self._factory
        presets = find("presets", "fabrica") if together else find("presets")
        factory = [] if together else find("fabrica")
        groups = [group for group in ((name, find(name)) for name in ("acciones", "efectos", "transiciones")) if group[1]]
        if presets or factory:
            groups.append(("presets", presets))
        return [(group, [self._with_key(*row) for row in rows]) for group, rows in groups + ([("fabrica", factory)] if factory else [])]

    def _with_key(self, name, kind, other) -> tuple:
        """La fila con su atajo a la derecha, si tiene."""
        action = self.actions.get(kind.removeprefix(ACTION)) if kind.startswith(ACTION) else self.actions.single(name, kind)
        if action and action["hotkey"]:
            other = hotkeys.label(action["hotkey"])
        elif kind.startswith(ACTION):
            steps = len(action["steps"])
            other = translate("Launcher", "1 paso") if steps == 1 else translate("Launcher", "{} pasos").format(steps)
        return name, kind, other

    def set_factory(self, on):
        """Los presets de fábrica, siempre con los del usuario."""
        self._factory = on
        settings.save("presets_fabrica", True if on else None)

    def _work(self, what, job):
        """job() en un hilo; el resultado llega a _on_worked."""
        def run():
            try:
                result = job()
            except Exception as e:
                note(f"{what}: {e!r}")
                result = None
            try:
                self.worked.emit(what, result)
            except RuntimeError:
                pass  # la ventana ya no está
        threading.Thread(target=run, daemon=True).start()

    def _on_worked(self, what, result):
        if what == "presets" and result and self.isVisible() and self._premiere and not self._own and (self._searched() or self._home and self.media.count()):
            self._show_found()
        elif what == "carrier":
            self._building = False
            if not self._run:
                return
            if not result:
                self._on_applied({"error": "gone"})
                return
            path, _, parts, sound = result
            if not path:  # ninguno de los elegidos es de su tipo
                self._on_applied({"error": "selection"})
                return
            self._parts = dict(parts)
            self._asked[self.link.ask_effects("preset", path=path, targets=self._targets[sound], sound=sound, names=[match for match, _ in parts],
                                              title=translate("Launcher", "Preset: {}").format(self._applying[0]))] = "preset"

    def set_side(self, side):
        """Dónde se pone la transición."""
        self._side = side
        self.media.set_side(side, self._alone)

    def set_alone(self, alone):
        self._alone = alone
        settings.save("transicion_sola", True if alone else None)
        self.set_side(self._side)

    def toggle_alone(self):
        """A un solo lado: si cruza con el clip de al lado, o usa solo el suyo. Se recuerda."""
        self.set_alone(not self._alone)
        self.say(translate("Launcher", "A un solo lado: sin cruzar con el otro clip") if self._alone
                 else translate("Launcher", "A un solo lado: cruza con el otro clip"))

    def move_side(self, step):
        order = list(SIDES)
        self.set_side(order[min(len(order) - 1, max(0, order.index(self._side) + step))])

    def _effects_problem(self) -> str:
        if self.link.effects == 1:
            return translate("Launcher", "Actualiza DowP Importer desde DowP para usar los efectos")
        if self.link.effects == 0 and time.monotonic() - self._opened_at > 6:
            return translate("Launcher", "Abre el panel DowP Importer en Premiere para usar los efectos")
        return translate("Launcher", "Conectando con Premiere…")

    def _start_effects(self):
        """Al abrir la barra desde Premiere: cuántos clips hay seleccionados, y si su lista de efectos cambió."""
        self._clips, self._opened_at, self._only = None, time.monotonic(), ""
        self._alone, self._factory = (bool(settings.load().get(name)) for name in ("transicion_sola", "presets_fabrica"))
        self.set_side("both")
        self._show_clips()
        if not self._premiere:
            return
        self._work("presets", self.effects().update_presets)
        self._ask_premiere()
        QTimer.singleShot(6100, self._effects_late)

    def _ask_premiere(self):
        if (self._premiere or self._front) and self.link.effects == 2:
            for what in ("count", "list"):
                if what not in self._asked.values():
                    self._asked[self.link.ask_effects(what)] = what

    def _effects_late(self):
        """Sigue sin contestar: la fila que decía "Conectando" lo explica."""
        if self.isVisible() and self._premiere and self._searched() and not self._effects.rows:
            self._show_found()

    def _show_clips(self):
        count = max(self._clips.values()) if self._clips else 0
        self.media.effects_title = "" if self._clips is None else " · " + (
            translate("Launcher", "sin clips seleccionados") if not count else translate("Launcher", "1 clip") if count == 1
            else translate("Launcher", "{} clips").format(count))

    def _on_answer(self, number, d):
        what, problem = self._asked.pop(number, ""), d.get("error")
        if what == "list" and not problem:
            changed = self._effects.update(d, LANGUAGE[0])
            if changed:  # puede ser otro Premiere
                self._work("presets", self._effects.update_presets)
        elif what == "count":
            self._clips = {kind: d.get(kind, 0) for kind in ("video", "audio")} if problem in (None, "sequence") else None
            self._show_clips()
            changed = True
        elif what == "targets" and not problem:
            self._targets, self._building = (d["targets"], d.get("sound") or []), True  # los de video y los de audio
            video, audio = ([(int(start), int(end), *sounds) for start, end, *sounds in clips] for clips in self._targets)
            presets, wanted = self._effects.presets, self._applying
            self._work("carrier", lambda: ((presets.rows or self._effects.update_presets()), presets.carrier(*wanted, video, audio))[1])
            return
        elif what in ("apply", "targets", "preset"):
            self._on_applied(d)
            return
        else:
            return
        if changed and self.isVisible() and self._searched() and self._premiere and not self._own:
            self._show_found()

    def apply_effect(self, keep=False):
        """Lo marcado, a los clips seleccionados en Premiere. keep: la barra sigue abierta."""
        name, kind = self.media.effect()
        if kind == CURVES:
            self.open_curves()
            return
        if self.media.is_action():
            steps = self.actions.get(kind.removeprefix(ACTION))["steps"]
        else:
            steps = [effect_step(name, kind, (), self._side, self._alone)]
        self._run_steps(steps, (name, kind), keep)

    # --- los pasos de una acción, o el único de un efecto suelto ---

    def _not_ready(self, steps) -> str:
        """Por qué no se puede empezar, o nada. Se mira antes del primer paso: mejor ninguno que la mitad."""
        if any(step["do"] != "effect" for step in steps):
            return translate("Launcher", "Esa acción tiene pasos de un DowP más nuevo")
        preset = [group_of(step["kind"]) in ("presets", "fabrica") for step in steps]
        if any(preset) and not self.link.presets:
            note("El panel DowP Presets no está conectado")
            return translate("Launcher", "Para aplicar presets, abre DowP y luego reinicia Premiere")
        return self._effects_problem() if not all(preset) and self.link.effects != 2 else ""

    def _run_steps(self, steps, used, keep=False, quiet=False, confirm=False):
        """used: (nombre, clase) de lo que se eligió. quiet: con la barra cerrada, y solo se avisa si algo falla o con confirm."""
        if self._run or self._building or not steps:
            return
        problem = self._not_ready(steps)
        if problem:
            self._tell(problem)
            return
        self._run = {"steps": steps, "at": 0, "used": used, "keep": keep, "quiet": quiet, "confirm": confirm, "warning": ""}
        if not quiet:
            self.say(translate("Launcher", "Aplicando {}…").format(used[0]))
        self._waiting.start()
        self._next_step()

    def _next_step(self):
        step = self._run["steps"][self._run["at"]]
        kind = step["kind"]
        name = self.effects().named(step["name"], kind, step.get("others", ()))
        self._applying, self._applied_at = (name, kind), time.monotonic()
        note(f"{kind} \"{name}\": se pide a Premiere")
        if group_of(kind) in ("presets", "fabrica"):
            self._asked[self.link.ask_effects("targets")] = "targets"
            return
        side = {"side": step.get("side", "both"), "alone": bool(step.get("alone"))} if group_of(kind) == "transiciones" else {}
        self._asked[self.link.ask_effects("apply", kind=kind.split("-")[0], name=name, **side)] = "apply"

    def _on_slow(self):
        """Premiere tarda: puede estar preguntando algo, y la barra lo taparía."""
        if self._run and self._run["quiet"]:
            self._tell(translate("Launcher", "Aplicando {}…").format(self._run["used"][0]), seconds=0)
        else:
            self.hide()

    def _tell(self, text, seconds=3.5):
        """En la barra o, si está cerrada, en un aviso."""
        if self.isVisible():
            self.say(text)
            return
        if not self._toast:
            self._toast = Toast()
        self._toast.tell(text, self.styleSheet(), seconds)

    def _on_applied(self, d):
        """Contestó a un paso: se sigue con el próximo, o se acaba."""
        run, problem, text = self._run, d.get("error"), ""
        if not run:
            return
        note(f"{self._applying[1]} \"{self._applying[0]}\": " + (f"ERROR {problem}" if problem else f"aplicado a {d.get('done')} de {d.get('of')} clips")
             + f" en {time.monotonic() - self._applied_at:.1f} s" + "".join(f" · {key}: {d[key]}" for key in ("missing", "steps", "detail") if d.get(key)))
        missing = d.get("missing")
        if problem:
            text = {"selection": translate("Launcher", "Selecciona en Premiere un clip de ese tipo"),
                    "sequence": translate("Launcher", "Abre una secuencia en Premiere"),
                    "missing": translate("Launcher", "Este Premiere no tiene ese efecto"),
                    "changed": translate("Launcher", "La selección cambió: vuelve a intentarlo"),
                    "gone": translate("Launcher", "Ese preset ya no está en Premiere"),
                    "panel": translate("Launcher", "El panel DowP Importer se cerró")}.get(
                        problem, translate("Launcher", "Premiere no pudo aplicarlo"))
        elif missing:
            text = translate("Launcher", "Aplicado. Falta {}").format(", ".join(self._parts.get(name, name) for name in missing))
        elif d["done"] < d["of"]:
            text = translate("Launcher", "Aplicado a {0} de {1} clips").format(d["done"], d["of"])
        if text and len(run["steps"]) > 1:
            text = translate("Launcher", "Paso {0}, {1}: {2}").format(run["at"] + 1, self._applying[0], text)
        run["warning"] = run["warning"] or text
        run["at"] += 1
        if not problem and run["at"] < len(run["steps"]):
            self._next_step()
            return
        if not problem:
            self._effects.use(*run["used"])
        self._end_run()

    def _end_run(self):
        run, self._run = self._run, None
        self._waiting.stop()
        if run["warning"]:
            self._tell(run["warning"])
        elif run["confirm"] or run["keep"]:
            self._tell(translate("Launcher", "Aplicado"))
        elif not run["quiet"]:
            self.hide()
        if self._toast and run["quiet"] and not run["warning"] and not run["confirm"]:
            self._toast.hide()

    def _cut_run(self):
        """Se fue el panel que tenía que contestar."""
        if self._run:
            self._run["warning"] = translate("Launcher", "Se cortó la conexión con Premiere")
            self._end_run()

    # --- los atajos de las acciones ---

    def effects(self) -> Effects:
        if not self._effects:
            self._effects = Effects(self.actions)
        return self._effects

    def load_action_keys(self):
        self._action_keys.set(self.actions.keys())

    def _on_front(self, front):
        """Premiere pasó delante y hay atajos: se deja todo listo, para que el primero no tarde."""
        self._front = front
        if front:
            self._work("presets", self.effects().update_presets)
            self.link.want(True)
            self._rest.start()

    def _on_action_key(self, number, _pressed_at):
        action = self.actions.get(number)
        if action:
            note(f"Atajo de \"{action['name']}\"")
            self.run_action(action)

    def run_action(self, action, confirm=False):
        """Con la barra cerrada. Si aún se está conectando con Premiere, espera un poco."""
        if any(step.get("kind") == CURVES for step in action["steps"]):
            self.open_curves()
            return
        if self._run or self._pending:
            return
        self.link.want(True)
        self._rest.start()
        self._pending = True
        steps, used, until = list(action["steps"]), (action["name"], ACTION + action["id"]), time.monotonic() + 8
        if is_single(action):
            used = action["name"], action["steps"][0]["kind"]

        def start():
            waiting = self.link.effects == 0 or self.link.effects == 2 and not self.link.presets
            if self._not_ready(steps) and waiting and time.monotonic() < until and all(step["do"] == "effect" for step in steps):
                if time.monotonic() > until - 6.5:
                    self._tell(translate("Launcher", "Conectando con Premiere…"), seconds=0)
                QTimer.singleShot(250, start)
                return
            self._pending = False
            self._run_steps(steps, used, quiet=True, confirm=confirm)
        start()

    def _edit_actions(self, do):
        """do(página) en la configuración, por la pestaña Acciones."""
        self.open_settings()
        self._settings.show_actions()
        do(self._settings.actions)

    def _fill_effect_menu(self, menu):
        """Lo que se puede hacer con el efecto, el preset o la acción que está marcada, además de aplicarla."""
        name, kind = self.media.effect()
        if self.media.is_action():
            action = self.actions.get(kind.removeprefix(ACTION))
            menu.addAction(translate("Launcher", "Editar acción…"), lambda: self._edit_actions(lambda page: page.edit(action)))
            return
        step = effect_step(name, kind, self._effects.others(name, kind), self._side, self._alone)
        if ACTION_KEYS:
            menu.addAction(translate("Launcher", "Asignar atajo…"), lambda: self._edit_actions(lambda page: page.assign(step)))
        if kind == CURVES:
            return
        more = menu.addMenu(translate("Launcher", "Agregar a una acción"))
        for action in self.actions.all:
            if not is_single(action):
                more.addAction(action["name"].replace("&", "&&"), lambda a=action: self._edit_actions(lambda page: page.edit(a, step)))
        more.addSeparator()
        more.addAction(translate("Launcher", "Nueva acción"), lambda: self._edit_actions(lambda page: page.create(step)))

    def switch_only(self):
        """Todo, solo los efectos o solo los medios."""
        self._only = {"": "efectos", "efectos": "medios", "medios": ""}[self._only]
        self._show_found()

    def _on_pick(self):
        """Se marcó otra fila."""
        if self.media.path() != self.media.playing:
            self.stop_listening()
        self._show_cut()
        if self.media.isVisible() and not self._own:
            self._explain_media()

    def _on_editors(self):
        if not self.link.presets and {"targets", "preset"} & set(self._asked.values()):
            self._asked = {number: what for number, what in self._asked.items() if what not in ("targets", "preset")}
            self._cut_run()
        if self.link.effects != self._effects_were:
            self._effects_were = self.link.effects
            if not self.link.effects:
                self._asked = {}  # nadie las va a contestar
                self._cut_run()
            self._ask_premiere()
            if self._premiere and self.isVisible() and self._searched() and not self._effects.rows:
                self._show_found()
        if self.link.linked() != self._linked:
            self._linked = self.link.linked()
            if self.media.count() or self.list.count() or self._own:
                self.refresh()

    def use_media(self, keep=False):
        """Al editor conectado; si no hay, se abre. Un efecto se aplica."""
        if self.media.expand(self.media.currentItem()):
            return
        if self.media.effect():
            self.apply_effect(keep)
            return
        self._send_own(self.media.path()) if self._linked else self._open_file(self.media.path())

    def _send_own(self, path):
        if not os.path.isfile(path):
            self.say(translate("Launcher", "Ese archivo ya no está"))
            return
        number = self.link.send_own(path)
        if number:
            self._sending[number] = None

    def _open_file(self, path):
        if not os.path.isfile(path) or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.say(translate("Launcher", "Ese archivo ya no está") if not os.path.isfile(path)
                     else translate("Launcher", "No se pudo abrir"))

    def _convert_media(self, path):
        """Como si lo hubieran soltado en la barra."""
        self.input.setText(path)
        self._convert_before = ""
        self.show_conversions()

    def _file_action(self, key, path):
        {"convert": self._convert_media, "cut": self._cut_file, "send": self._send_own, "open": self._open_file,
         "reveal": reveal_in_file_manager}[key](path)

    def _action_name(self, key):
        return {"convert": translate("Launcher", "Convertir"), "send": translate("Launcher", "Enviar a {}").format(self._linked),
                "cut": translate("Launcher", "Recortar"), "open": translate("Launcher", "Abrir"),
                "reveal": translate("Launcher", "Mostrar en su carpeta")}[key]

    def _actions(self, path):
        return [key for key in classify(path)[1] if key != "send" or self._linked]

    def media_menu(self, at):
        item = self.media.itemAt(at)
        path = item and item.data(PATH)
        effect = item and item.data(EFFECT)
        if not path and not effect:
            return
        menu = QMenu(self)
        if effect:
            self.media.setCurrentItem(item)
            if effect[1] == CURVES:
                menu.addAction(translate("Launcher", "Abrir"), self.open_curves)
            else:
                menu.addAction(translate("Launcher", "Aplicar"), self.apply_effect)
                menu.addAction(translate("Launcher", "Aplicar sin cerrar"), lambda: self.apply_effect(True))
            menu.addSeparator()
            self._fill_effect_menu(menu)
        else:
            self._fill_file_menu(menu, path)
        menu.exec(self.media.viewport().mapToGlobal(at))
        menu.deleteLater()

    def _fill_file_menu(self, menu, path):
        actions = self._actions(path)
        for key in ("send", "cut", "convert", "open", "reveal"):
            if key in actions:
                menu.addAction(self._action_name(key), lambda k=key: self._file_action(k, path))
        try:
            names, members = media_groups.names(), media_groups.members().get(os.path.normcase(path), [])
        except (OSError, ValueError) as e:
            logger.warning(f"No se pudieron leer las colecciones: {e}")
        else:
            menu.addSeparator()
            liked = "Favoritos" in members
            menu.addAction(translate("Launcher", "Quitar de Favoritos") if liked else translate("Launcher", "Añadir a Favoritos"),
                           lambda: self._collect("Favoritos", path, not liked))
            if names:
                more = menu.addMenu(translate("Launcher", "Añadir a colección"))
                for name in names:
                    action = more.addAction(name.replace("&", "&&"))
                    action.setCheckable(True)
                    action.setChecked(name in members)
                    action.triggered.connect(lambda on, n=name: self._collect(n, path, on))

    # --- el menú con todo ---

    def show_actions(self, with_keys=False):
        """Todo lo que se puede hacer ahora mismo, con el mouse o con el teclado."""
        menu, link = QMenu(self), self._is_link()
        text = self.input.text().strip()
        file = "" if self._own else self._dropped() or (text.strip('"') if self._actions(text) else self.media.path() if self.media.isVisible() else "")

        def add(name, slot, keys="", to=menu, on=None):
            action = to.addAction(name.replace("&", "&&") + (f"\t{keys}" if keys else ""))
            if on is not None:
                action.setCheckable(True)
                action.setChecked(on)
            action.triggered.connect(lambda _=False: slot())

        def keys_of(name):
            return shortcuts.display_keys("launcher." + name)

        if self.go_button.isVisible():
            add(self.go_button.accessibleName(), self.go, keys_of("download"))
        if self._own:
            if self._linked:
                add(translate("Launcher", "Guardar el fragmento en Subclips"), lambda: self.take_own(save=True))
            add(translate("Launcher", "Volver"), self.toggle_cut, keys_of("back"))
        elif link:
            add(translate("Launcher", "Opciones y calidades"), self.toggle_options, keys_of("options"))
            if not self._analysis:
                add(translate("Launcher", "Analizar calidades"), self.analyze_link, keys_of("analyze"))
            add(translate("Launcher", "Convertir a otro formato…"), self.convert_link)
            for button, slot, name in ((self.cut_button, self.toggle_cut, "cut"), (self.audio_button, self.toggle_audio, "audio"),
                                       (self.thumb_button, self.toggle_thumb, "thumb")):
                add(button.accessibleName(), slot, keys_of(name), on=button.isChecked())
        elif not text:
            add(translate("Launcher", "Favoritos y últimas descargas"), self.toggle_home, "↓", on=self._home)
            add(translate("Launcher", "Pegar"), lambda: self.paste() or self.input.paste(), shortcuts.native_text("Ctrl+V"))
        if file:
            menu.addSeparator()
            if self.media.isVisible() and self.media.kind() in ("video", "audio"):
                add(translate("Launcher", "Reproducir"), lambda: self.listen_to(file), shortcuts.native_text("Space"))
            self._fill_file_menu(menu, file)
        if self.media.isVisible() and self.media.effect():
            menu.addSeparator()
            if self.media.effect()[1] == CURVES:
                add(translate("Launcher", "Abrir"), self.open_curves, "Enter")
            else:
                add(translate("Launcher", "Aplicar"), self.apply_effect, "Enter")
                add(translate("Launcher", "Aplicar sin cerrar"), lambda: self.apply_effect(True), CTRL + "+Enter")
            for side, name in SIDES.items() if self.media.is_transition() else ():
                text = translate("Launcher", name)
                add(text[0].upper() + text[1:], lambda side=side: self.set_side(side), on=self._side == side)
            if self.media.is_transition():
                add(translate("Launcher", "A un solo lado, cruzar con el otro clip"), self.toggle_alone, keys_of("alone"), on=not self._alone)
            self._fill_effect_menu(menu)
        if self._premiere and self._searched() and not self._own:
            add(translate("Launcher", "Ver todo, solo efectos o solo medios"), self.switch_only, keys_of("only"))
        if self.clip.isVisible():
            sound = menu.addMenu(translate("Launcher", "Vista previa"))
            add(translate("Launcher", "Reproducir o parar el tramo"), self.clip.listen, shortcuts.native_text("Space"), sound)
            add(translate("Launcher", "Reproducir los últimos 2 segundos"), lambda: self.clip.listen(ending=True), shortcuts.native_text("Shift+Space"), sound)
            sound.addSeparator()
            add(translate("Launcher", "Silenciar"), self.clip.toggle_mute, to=sound, on=not self.clip.loudness())
            for volume in (25, 50, 75, 100):
                add(translate("Launcher", "Volumen {} %").format(volume), lambda v=volume: self.clip.set_loudness(v), to=sound)
            if not self._own and self.clip.editor.isEnabled():
                add(translate("Launcher", "Abrir el editor, para varios fragmentos"), self.open_editor)

        rows = [(row, row.actions()) for row in self.downloads.rows if row.actions()]
        if rows or self.setup.failed:
            menu.addSeparator()
        if self.setup.failed:
            add(translate("Launcher", "Reintentar"), self.setup.need)
        for row, actions in rows:
            title = self.fontMetrics().elidedText(row.title.toolTip(), Qt.TextElideMode.ElideRight, 260)
            sub = menu.addMenu(title.replace("&", "&&"))
            for name, slot in actions:
                add(name, slot, to=sub)

        menu.addSeparator()
        if self._premiere or self.link.presets:
            add(translate("Launcher", "Curvas…"), self.open_curves)
        if self.link.editors:
            sub = menu.addMenu(translate("Launcher", "Editores"))
            for editor in self.link.editors:
                name = {1: translate("Launcher", "Abrir {}"), 2: translate("Launcher", "Conectar {}"), 3: translate("Launcher", "Desconectar {}")}[editor["state"]]
                add(name.format(editor["name"]), lambda i=editor["id"]: self.editors.press(i), to=sub)
            sub.addSeparator()
            add(translate("Launcher", "Enviar las descargas al editor"), lambda: self.link.set_auto(not self.link.auto), to=sub, on=self.link.auto)
        self._fill_folder_menu(menu.addMenu(translate("Launcher", "Carpeta de descarga")))
        add(translate("Launcher", "Abrir DowP"), self.open_dowp)
        add(translate("Launcher", "Configuración…"), self.open_settings, keys_of("settings"))
        if with_keys:
            menu.setActiveAction(menu.actions()[0])
        menu.exec(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))
        menu.deleteLater()

    def _collect(self, name, path, on):
        shown = translate("Launcher", "Favoritos") if name == "Favoritos" else name
        text = translate("Launcher", "Añadido a {}") if on else translate("Launcher", "Quitado de {}")
        self._collecting[self.link.collect(name, path, on)] = text.format(shown)

    def _on_collected(self, number, ok):
        text = self._collecting.pop(number, "")
        text = text if ok else translate("Launcher", "No se pudo cambiar la colección")
        self._news = (text, time.monotonic() + 4)
        self.say(text)
        if self._looking():
            self.finder.search(self._searched())

    # --- escucharlos ---

    def listen_to(self, path):
        """Reproduce uno de la lista, o lo calla si es el que suena."""
        self._chain = path != self.media.playing
        if not self._chain:
            self.stop_listening()
            return
        if not os.path.isfile(path):
            self.say(translate("Launcher", "Ese archivo ya no está"))
            return
        if self._setup_blocks():
            return
        self.stop_listening()
        if self._open_player(path, "", self.peek.SIZE):
            self.media.set_playing(path)
            self._player.send(json.dumps({"play": [0, None]}))

    def _listen_next(self):
        path = self.media.path()
        if self._chain and self.media.isVisible() and self.media.kind() in ("video", "audio") and path != self.media.playing:
            self.listen_to(path)

    def stop_listening(self):
        if self.media.playing:
            self.media.set_playing("")
            self.peek.hide()
            if self._player:
                self._player.send("stop")

    def _on_listening(self, d):
        if d["event"] == "playing":
            self.media.set_playing(self.media.playing, min(1, d["at"] / d["of"]) if d.get("of") else 0)
            self.peek.time.setText(f"{time_text(int(d['at']))} / {time_text(int(d.get('of') or 0))}")
        elif d["event"] == "frame" and d["side"] == "play":
            pixmap = QPixmap()
            if pixmap.loadFromData(base64.b64decode(d["data"])):
                self.peek.show_frame(pixmap)
        elif d["event"] in ("stopped", "error"):
            self.stop_listening()

    # --- recortarlos ---

    def _cuttable(self) -> str:
        """El archivo que recortaría la tijera: el que ya se recorta, el marcado en la lista o el escrito."""
        if self._own:
            return self._own
        if self._looking():
            return self.media.path() if self.media.kind() in ("video", "audio") else ""
        return self._dropped()

    def _cut_file(self, path):
        if not os.path.isfile(path):
            self.say(translate("Launcher", "Ese archivo ya no está"))
            return
        self.options.hide()
        self.stop_listening()
        self._set_cut(True, path)
        self.refresh()
        self.clip.range.setFocus()

    def take_own(self, save=False):
        """El tramo del archivo del usuario: marcado sobre el original en el editor, o a un archivo nuevo."""
        span, problem = self.clip.selection()
        if not span:
            self.say(problem)
            return
        path = self._own
        if self._linked and not save:
            self._taken += 1  # dos tramos del mismo archivo, con distinto nombre en el editor
            number = self.link.send_span(path, span, f"{os.path.splitext(os.path.basename(path))[0]}_clip{self._taken:02d}")
            if number:
                self._sending[number] = None
            return
        self.downloads.hold(self._setup_blocks())
        problem = self.downloads.add({"url": path, "file": path, "fragment": list(span), "mode": "video+audio"},
                                     translate("Launcher", "Fragmento"))
        if problem:
            self.say(problem)

    def _is_audio(self, mode):
        return mode in AUDIO_MODES or mode.startswith("audio:")

    def _keep_modes(self):
        self._before = (self._mode, self._video_mode, self._audio_mode)

    def _restore_modes(self):
        """Lo que había al abrir el panel: llegar con flechas a una acción pasa por otros modos."""
        self._mode, self._video_mode, self._audio_mode = self._before

    def set_mode(self, mode):
        self._mode = mode
        if self._is_audio(mode):
            self._audio_mode = mode
        else:
            self._video_mode = mode
        self._thumb = False
        if self._is_audio(mode) and self._convert and not is_audio(self._convert):
            self._convert = ""
        self.refresh()

    def toggle_audio(self):
        self.set_mode(self._video_mode if self._is_audio(self._mode) and not self._thumb else self._audio_mode)
        self._sync_options()

    def toggle_thumb(self):
        self._thumb = not self._thumb
        if self._thumb:
            self._set_cut(False)
        self.options.hide()
        self.refresh()

    def toggle_cut(self):
        if not self._is_link() and not self._own:
            if self._cuttable():
                self._cut_file(self._cuttable())
            return
        self._set_cut(not self._cut)
        self.refresh()
        (self.clip.range if self._cut else self.input).setFocus()

    def _set_cut(self, on, path=""):
        """path: un archivo del usuario, en vez del enlace escrito."""
        if path or self._own:
            self._stop_preview()
            self._own, self._cut = path, on
            if path:
                self.clip.set_file(path)
                self._load_preview()
            return
        was, self._cut = self._cut, on
        if on:
            self._thumb = False
            if self._analysis and not was:
                for d in self._seen:  # ya se leyó al analizar, o se está leyendo
                    self.clip.on_event(d)
            self._load_preview()
        else:
            self._reload.stop()
            if self._analysis:
                self._drop_player()
                self.clip.reset()
            else:
                self._stop_preview()

    def _load_preview(self):
        url = self._own or self.input.text().strip()
        if not (self._cut or self._analysis) or not (self._is_link() or self._own) or url == self._preview_url:
            return
        if self._setup_blocks():
            return  # _on_ready lo retoma
        self._stop_preview()
        self._preview_url = url
        if self._own:
            self.clip.set_file(self._own, bool(self._linked))
        self._preview = Helper({"look": url, "wave": self.finder.wave_color} if self._own else {"info": url}, self._log("vista.log"), self)
        self._preview.event.connect(self._on_preview)
        self._preview.start()

    # --- preparar DowP ---

    def _idle(self):
        return not (self._preview or self._editor or self._player
                    or self.active_downloads())

    def _setup_blocks(self):
        if self.setup.failed:
            self.setup.need()  # pedir algo también es reintentar
        return self.setup.busy

    def _on_ready(self):
        self.downloads.hold(False)
        self._load_preview()

    def _on_broke(self):
        self.downloads.hold(True)
        if self._analysis and not self._found:
            self._forget_analysis()
            self._fill_options()
        if self._cut and not self._seen:
            self.clip.on_event({"event": "error", "message": ""})

    def _on_preview(self, d):
        if d["event"] == "missing":
            self._stop_preview()
            self.setup.need()
            return
        self._seen.append(d)
        if self._cut:
            self.clip.on_event(d)
        if d["event"] == "info" and self._analysis:
            self._show_qualities()
        elif d["event"] == "error":
            if self._analysis and not self._found:
                self._forget_analysis()
                self._fill_options()
                if not self._cut:
                    self._stop_preview()
                self.say(translate("Launcher", "No se pudo analizar el enlace"))
            elif self._cut:
                self.say(translate("Launcher", "Sin vista previa: escribe los tiempos"))

    # --- calidades del video ---

    def analyze_link(self):
        """El atajo: abre el panel y lee el enlace; si ya se leyó, solo lo enseña."""
        if not self.options.isVisible():
            self.show_options()
        self.analyze()

    def analyze(self):
        if self._analysis:
            return
        self._analysis = True
        last = {d["event"] for d in self._seen}
        if "info" in last:
            self._show_qualities()  # el recorte ya lo había leído
            return
        if "error" in last:
            self._stop_preview()
        self._load_preview()
        self._fill_options()

    def _show_qualities(self):
        found = next(d for d in self._seen if d["event"] == "info").get("qualities") or {}
        rows = {f"{kind}:{i}": row for kind in ("video", "audio") for i, row in enumerate(found.get(kind) or [])}
        if not rows:
            self._forget_analysis()
            self._fill_options()
            if not self._cut:
                self._stop_preview()
            self.say(translate("Launcher", "No se encontraron calidades"))
            return
        self._usual = (self._mode, self._video_mode, self._audio_mode)
        self._found, self._langs = rows, found.get("langs") or []
        self._lang = self._langs[0][0] if self._langs else next(iter(next(iter(rows.values()))["requests"]))
        # Marcada de entrada, la mejor compatible: igual que DowP al analizar.
        self._video_mode, self._audio_mode = self._best("video"), self._best("audio")
        self._mode = self._audio_mode if self._is_audio(self._mode) else self._video_mode
        self._keep_modes()
        self._fill_options()
        self.refresh()

    def _rows(self, kind):
        return {k: row for k, row in self._found.items() if k.startswith(kind) and self._lang in row["requests"]}

    def _best(self, kind):
        rows = self._rows(kind) or self._rows("video") or self._rows("audio")
        return next((k for k, row in rows.items() if row.get("star")), next(iter(rows)))

    def _forget_analysis(self):
        self._analysis = False
        if self._usual:
            self._mode, self._video_mode, self._audio_mode = self._usual
        self._found, self._lang, self._langs, self._usual = {}, "", [], None

    # --- conversiones ---

    def _dropped(self):
        """El archivo de video o audio que hay escrito, o ""."""
        text = self.input.text().strip().strip('"')
        return text if classify(text)[0] in ("video", "audio") else ""

    def _forget_file(self):
        self._file = {}
        if self._probe:
            self._probe.stop()
            self._probe.deleteLater()
            self._probe = None

    def show_conversions(self):
        """La lista para un archivo soltado en la barra."""
        if not self._probe and not self._file and not self._setup_blocks():
            self._probe = Helper({"probe": self._dropped()}, self._log("archivo.log"), self)
            self._probe.event.connect(self._on_probe)
            self._probe.start()
        self._fill_conversions()
        self.options.place()
        self.options.show()
        self.refresh()

    def _on_probe(self, d):
        if d["event"] == "missing":
            self._forget_file()
            self.setup.need()
        elif d["event"] == "probe":
            self._file = d
            if self.options.isVisible() and self._choosing_convert:
                self._fill_conversions()
        elif d["event"] == "error":
            self.say(d["message"])

    def _measures(self):
        """(segundos, píxeles, fps) de lo que se va a convertir, si ya se sabe."""
        if self._file:
            return self._file["duration"], self._file["width"] * self._file["height"], self._file["fps"]
        info = next((d for d in self._seen if d["event"] == "info"), None)
        row = self._found.get(self._mode) or self._found.get(self._best("video") if self._found else "")
        size = re.match(r"(\d+)p(\d*)", row["name"]) if row else None
        if not info or not size:
            return 0, 0, 0
        span = self.clip.selection()[0] if self._cut else None
        lines = int(size[1])
        return span[1] - span[0] if span else info.get("duration") or 0, lines * lines * 16 / 9, int(size[2] or 30)

    def _fill_conversions(self):
        """La columna a la izquierda de las calidades."""
        dropped, groups = self._dropped(), {}
        only_audio = classify(dropped)[0] == "audio" if dropped else self._is_audio(self._mode)
        measures = self._measures()
        row = self._found.get(self._mode) if self._found else None
        codec = self._file.get("video") or (row["detail"] if row else "")
        for key, (group, name, *_) in PRESETS.items():
            if only_audio and group != TO_AUDIO or key == "prores_4444" and not self._file.get("alpha"):
                continue  # sin transparencia, 4444 solo pesa más
            weight = estimate_gb(key, *measures)
            if weight:
                size = f"{weight:.1f} GB" if weight >= 1 else f"{weight * 1000:.0f} MB"
                name += " · " + (size if LANGUAGE[0] == "en" else size.replace(".", ","))
            elif key == "mov" and re.search("vp8|vp9|av1", codec or "", re.IGNORECASE):
                name += " · " + translate("Launcher", "tarda más")  # no caben en un MOV: hay que recodificar
            groups.setdefault(group, []).append((">" + key, name, False))
        rows = [(translate("Launcher", group), found) for group, found in groups.items()]
        if dropped:
            self._convert = self._convert or rows[0][1][0][0][1:]
        else:
            rows.insert(0, (translate("Launcher", "Convertir a"), [(">", translate("Launcher", "Sin convertir"), False)]))
        rows[0][1].insert(0, ("!volver", translate("Launcher", "Volver"), False))
        self._choosing_convert, self._choosing_lang = True, False
        self.options.fill(rows, ">" + self._convert, back=shortcuts.display_keys("launcher.back") if dropped else "right")
        if self.options.isVisible():
            self.options.place()

    def _leave_conversions(self):
        """Esc: como estaba al entrar."""
        self._convert = self._convert_before
        self.refresh()
        if self._dropped():
            self.options.hide()
        else:
            self._fill_options()

    def _fill_options(self, langs=False, only_mode=False):
        """langs: los idiomas del video, o con only_mode, solo los de la calidad marcada."""
        if langs:
            spoken = self._found[self._mode]["requests"] if only_mode and self._mode in self._found else dict(self._langs)
            self.options.fill([(translate("Launcher", "Idioma"), [("!volver", translate("Launcher", "Volver"), False)] + [("!" + code, translate("constants", name) + (" (original)" if i == 0 else ""), False)
                                           for i, (code, name) in enumerate(self._langs) if code in spoken])], "!" + self._lang)
        elif self._found:
            to_convert = ("!convertir", translate("Launcher", "Convertir a otro…"), False)
            text = lambda row: " · ".join(x for x in (row["name"], row["detail"]) if x)
            groups = []
            for title, kind in ((translate("Launcher", "Video"), "video"), (translate("Launcher", "Audio"), "audio")):
                rows = [(k, text(row), row.get("star")) for k, row in self._rows(kind).items()]
                if kind == "video" and rows:
                    rows.append(("sin_audio", translate("Launcher", MODES["sin_audio"][0]), False))
                if rows:
                    groups.append((title, rows))
            if self._langs:
                groups.append((translate("Launcher", "Idioma"), [("!idioma", translate("constants", dict(self._langs)[self._lang]), False)]))
            groups.append((translate("Launcher", "Formato"), [to_convert]))
            self.options.fill(groups, self._mode)
        else:
            groups = [(translate("Launcher", title), [(m, translate("Launcher", MODES[m][0]), m in BEST) for m in modes]) for title, modes in GROUPS]
            if self._analysis:  # del mismo alto, para que nada salte
                self.options.fill([(translate("Launcher", "Analizando…"), [("!gris", "", False)] * (sum(len(g[1]) + 1 for g in groups) + 2))], "")
            else:
                self.options.fill(groups + [(translate("Launcher", "Este video"), [
                    ("!analizar", translate("Launcher", "Analizar calidades"), False),
                    ("!convertir", translate("Launcher", "Convertir a otro…"), False)])], self._mode)
        self._choosing_lang, self._choosing_convert = langs, False
        if self.options.isVisible():
            self.options.place()

    def _on_moved(self, key):
        if key.startswith(">"):
            self._convert = key[1:]
            self.refresh()
        elif key and not key.startswith("!"):
            self.set_mode(key)

    def toggle_options(self):
        if self.options.isVisible():
            self.options.hide()
            self.refresh()
        elif self._is_link():
            self.show_options()
        elif self._dropped():
            self._convert_before = ""
            self.show_conversions()

    def convert_link(self):
        """Directo a los formatos, sin pasar por las calidades."""
        if not self.options.isVisible():
            self.show_options()
        if not self._choosing_convert and (self._found or not self._analysis):
            self._on_chosen("!convertir")

    def _on_clicked(self, key):
        """Un clic en una calidad solo la elige; descargar es cosa del botón o de Enter."""
        if key.startswith((">", "!")):
            self._on_chosen(key)
        else:
            self.set_mode(key)
            self.options.hide()
            self.refresh()

    def _on_chosen(self, key):
        if key.startswith(">"):  # elige y vuelve, como en los idiomas; el siguiente Enter ya empieza
            self._convert = key[1:]
            if self._dropped():
                self.options.hide()
            else:
                self._fill_options()
            self.refresh()
        elif not key.startswith("!"):
            self.run_selected()
        elif key == "!analizar":
            self._restore_modes()
            self.refresh()
            self.analyze()
        elif key == "!convertir":
            self._restore_modes()
            self.refresh()
            self._convert_before = self._convert
            self._fill_conversions()
        elif key == "!volver":
            self._leave_conversions() if self._choosing_convert else self._fill_options()
        elif key == "!idioma":
            self._restore_modes()
            self.refresh()
            self._fill_options(langs=True)
        else:
            self._set_lang(key[1:])

    def _set_lang(self, code):
        name = self._found[self._mode]["name"] if self._mode in self._found else ""
        self._lang = code
        for kind in ("video", "audio"):  # no todas las calidades están en todos los idiomas
            attr, rows = f"_{kind}_mode", self._rows(kind)
            if getattr(self, attr) in self._found and getattr(self, attr) not in rows and rows:
                setattr(self, attr, next((k for k, row in rows.items() if row["name"] == name), next(iter(rows))))
        self._mode = self._audio_mode if self._is_audio(self._mode) else self._video_mode
        self._keep_modes()
        self._fill_options()
        self.refresh()

    def _start_player(self):
        """El del recorte. -> si está"""
        info = self.clip.info
        if info and info.get("player"):
            return self._open_player(info["player"], "" if self._own else self._preview_url, self.clip.PREVIEW)
        return bool(self._player)

    def _open_player(self, media, source, size) -> bool:
        """El reproductor nace cuando hace falta y vive hasta que se cierre el recorte o la barra; de un medio a otro
        solo cambia lo que tiene abierto. -> si está"""
        wanted = {"source": source, "size": [round(x * self.devicePixelRatioF()) for x in size]}
        if self._player and self._player_on != (media, size):
            self._player.send(json.dumps({"open": media, **wanted}))
        elif not self._player:
            self._player = Helper({"player": media, **wanted, "volume": self.clip.loudness()}, self._log("video.log"), self)
            self._player.event.connect(self._on_player)
            self._player.start()
        self._player_on = (media, size)
        return bool(self._player)  # start() ya pudo fallar

    def play(self, span):
        if span is None:
            if self._player:
                self._player.send("stop")
        elif self._start_player():
            self._player.send(json.dumps({"play": span}))

    def _on_volume(self):
        if self._player:
            self._player.send(json.dumps({"volume": self.clip.loudness()}))
        self._save_volume.start()

    def _keep_volume(self):
        try:
            settings.save("volumen", {"volume": self.clip.volume.value(), "muted": self.clip.muted})
        except OSError as e:
            logger.warning(f"No se pudo guardar el volumen: {e}")

    def _ask_frame(self, side, at):
        if self._start_player():
            self._player.send(json.dumps({"frame": [side, at]}))

    def _on_player(self, d):
        self._on_listening(d) if self.media.playing else self.clip.on_player(d)
        if d["event"] == "error":
            self._drop_player()
            self.say(d["message"])

    def _drop_player(self):
        if self._player:
            self._player.stop()
            self._player.deleteLater()
            self._player = None
            self.clip.forget_asked()

    # --- editores ---

    def _deliver(self, download):
        if download.state == "done" and "file" in download.request and "fragment" in download.request:
            self.finder.stale()
            self._collecting[self.link.collect("Subclips", download.path, True)] = translate("Launcher", "Guardado en Subclips")
        elif download.state == "done":
            mode = "thumbnail_only" if download.request.get("thumbnail") else download.request["mode"]
            number = self.link.send(download.path, mode)
            if number:
                self._sending[number] = next(row for row in self.downloads.rows if row.download is download)

    def _on_sent(self, number, ok, editor, rejected):
        row = self._sending.pop(number, None)
        if row is None:  # un medio elegido a mano, no una descarga
            self.say(translate("Launcher", "Enviado a {}").format(editor) if ok
                     else translate("Launcher", "{} no pudo abrirlo").format(editor) if rejected
                     else translate("Launcher", "No se pudo enviar al editor"))
            return
        if row not in self.downloads.rows:
            return
        if ok:
            row.note(translate("Launcher", "Enviado a {}").format(editor))
        else:
            row.note(translate("Launcher", "{} no pudo abrirlo; está en tu carpeta").format(editor) if rejected
                     else translate("Launcher", "No se pudo enviar al editor"), passing=True)

    def _rest_link(self):
        """Un minuto con la ventana cerrada, sin editores abiertos ni descargas: se suelta, y el DowP sin
        ventana se cierra. Con un editor abierto sigue: su panel perdería la conexión."""
        busy = any(row.download.state in Download.ACTIVE for row in self.downloads.rows)
        if not (self.isVisible() or busy or self._front or self._run or self._pending or self._curves or self.link.in_use()):
            self._rest.stop()
            self.link.want(False)

    def showEvent(self, event):
        super().showEvent(event)
        self._rest.stop()
        self.link.want(True)
        self.editors.place()

    def _fill_folder_menu(self, menu):
        menu.addAction(translate("Launcher", "Cambiar carpeta…"), self.choose_folder)
        menu.addAction(translate("Launcher", "Abrir carpeta"), self.open_folder)
        if own_folder():
            menu.addAction(translate("Launcher", "Usar la de DowP"), lambda: self.set_folder(""))

    def open_folder(self):
        folder = own_folder() or dowp_folder()
        if not os.path.isdir(folder) or not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            self.say(translate("Launcher", "No se encuentra esa carpeta"))

    def choose_folder(self):
        self._choosing = True
        try:
            folder = QFileDialog.getExistingDirectory(self, translate("Launcher", "Dónde guardar las descargas"), own_folder() or dowp_folder())
        finally:
            self._choosing = False
        if folder:
            self.set_folder(os.path.normpath(folder))
        self.reappear()

    def set_folder(self, folder):
        try:
            settings.save("carpeta", folder)
        except OSError:
            self.say(translate("Launcher", "No se pudo guardar el cambio de carpeta"))
        self._show_mode()

    def _stop_preview(self):
        self._drop_player()
        self._preview_url, self._seen = "", []
        if self._preview:
            self._preview.stop()
            self._preview.deleteLater()
            self._preview = None
        self.clip.reset()

    @staticmethod
    def _log(name):
        """Lo que cada proceso escribe a su aire; lo importante va a log.py."""
        return os.path.join(os.path.dirname(log.path()), "lanzador", name)

    def open_editor(self):
        info = self.clip.info
        if self._editor or not info:
            return
        self._editor_job = (self._preview_url, self._mode)
        self._editor = Helper({"editor": self._preview_url, "stream": info["stream"], "fps": info["fps"],
                               "duration": info["duration"]}, self._log("editor.log"), self)
        self._editor.event.connect(self._on_editor)
        self.clip.editor.setEnabled(False)
        self.say(translate("Launcher", "Abriendo el editor…"))
        self._editor.start()

    def _on_editor(self, d):
        self._editor.deleteLater()
        self._editor = None
        self.clip.editor.setEnabled(bool(self.clip.info))
        problem = d.get("message", "")
        if d["event"] == "clips":
            (url, mode), added = self._editor_job, 0
            for span in d["fragments"]:
                problem = self._queue(url, mode, fragment=tuple(span))
                added += not problem
            if added:
                self._finish_request(url)
            if problem and added:
                problem = translate("Launcher", "{0} de {1} en cola.").format(added, len(d["fragments"])) + f" {problem}"
        self.reappear()
        if problem:
            self.say(problem)

    def show_options(self):
        self._keep_modes()
        self._thumb = False
        self._fill_options()
        self.options.place()
        self.options.show()
        self.refresh()

    def _sync_options(self):
        if self.options.isVisible() and self._choosing_convert:
            self._fill_conversions()  # las de audio no son las de video
        elif self.options.isVisible():
            self.options.select(self._mode)

    def _starred(self) -> bool:
        """Si lo elegido lleva la estrella en el menú, y se baja tal cual."""
        star = self._found[self._mode].get("star") if self._mode in self._found else not self._found and self._mode in BEST
        return bool(star and not self._convert and not self._thumb)

    def _mode_name(self):
        """Lo que se va a descargar, entero: calidad, idioma y conversión."""
        if self._thumb:
            return translate("Launcher", "Miniatura")
        if not self._is_link():
            return "→ " + PRESETS[self._convert][1]
        name = (self._found.get(self._mode) or {}).get("name") or translate("Launcher", MODES[self._mode][0])
        parts = [translate("Launcher", "Audio"), name] if self._is_audio(self._mode) and self._mode != "mp3" else [name]
        if self._langs and self._lang != self._langs[0][0]:
            parts.append(self._lang.split("-")[0].upper())
        if self._convert:
            return " · ".join(parts) + " → " + PRESETS[self._convert][1]
        return " · ".join(parts)

    def _show_mode(self):
        """Lo que decide cómo se descarga, y el botón que lo hace."""
        link = self._is_link() and not self._own
        converting = bool(self._dropped() and self._convert) and not self._own
        for widget in (self.go_button, self.split):
            widget.setVisible(link or bool(self._own) or converting)
        self.mode_button.setVisible(link or converting)
        self.mode_button.setChecked((link or converting) and not self._thumb)  # siempre hay una calidad elegida, salvo con la miniatura
        self.mode_button.set_starred(link and self._starred())
        self.mode_button.setAccessibleName(translate("Launcher", "Opciones y calidades"))
        now = "\n" + self._mode_name() if link or converting else ""
        self.mode_button.setToolTip(f"{self.mode_button.accessibleName()} ({shortcuts.display_keys('launcher.options')}){now}")
        if self._own:
            icon, name = ("send", translate("Launcher", "Enviar a {}").format(self._linked)) if self._linked else ("save", translate("Launcher", "Guardar fragmento"))
        else:
            icon, name = ("convert", translate("Launcher", "Convertir")) if converting else ("save", translate("Launcher", "Descargar"))
        self.go_button.setIcon(self._go_icons[icon])
        self.go_button.setAccessibleName(name)
        where = "\n" + translate("Launcher", "Se guarda en {}").format(os.path.normpath(own_folder() or dowp_folder())) if link else ""
        self.go_button.setToolTip(f"{name} ({shortcuts.display_keys('launcher.download')}){where}")

    def _show_cut(self):
        """Con un enlace, con un video o audio marcado en la lista, o encendida mientras se recorta uno."""
        self.cut_button.setVisible(self._is_link() or bool(self._cuttable()))

    def refresh(self):
        text = self.input.text().strip().strip('"')
        kind, actions = classify(text)[0], [] if self._own else self._actions(text)
        link, cutting = kind == "enlace", self._cut and (kind == "enlace" or bool(self._own))
        self.list.clear()
        for key in actions:
            QListWidgetItem(self._action_name(key), self.list).setData(Qt.ItemDataRole.UserRole, key)
        self.home_button.setVisible(not text and not self._own)
        self.home_button.setChecked(self._home)
        self.media.setVisible(self._looking() and not self._own and self.media.count() > 0)
        self.list.setVisible(bool(actions))
        self.list.setFixedHeight(len(actions) * 29 + 2)
        if actions:
            self.list.setCurrentRow(0)
        for button, on in zip(self.tools, (self._cut, self._is_audio(self._mode) and not self._thumb, self._thumb)):
            button.setChecked(on)
            button.setVisible(link and not self._own)
        self.cut_button.setChecked(cutting)
        self._show_cut()
        self._show_mode()
        self.clip.setVisible(cutting)
        if self._own:
            self.clip.set_file(self._own, bool(self._linked))
        if link:
            self.input.setToolTip(translate("Launcher", "Enter: {}\nTab: opciones").format(self._mode_name()))
        else:
            self.input.setToolTip("" if text else translate("Launcher", "Flecha abajo: favoritos y últimas descargas"))
        if self._own:
            self.say(translate("Launcher", "Enter: enviar el fragmento a {} · Esc: volver").format(self._linked) if self._linked
                     else translate("Launcher", "Enter: guardar el fragmento en Subclips · Esc: volver"))
        elif self.media.isVisibleTo(self):
            self._explain_media()
        else:
            self.say("")

    def _explain_media(self):
        if self.media.effect():
            keys = shortcuts.display_keys("launcher.only")
            if self.media.is_transition():
                keys = shortcuts.display_keys("launcher.alone")
                self.say(translate("Launcher", "Enter: aplicar · Flechas: inicio o final")
                         + (" · " + translate("Launcher", "{}: cruzar o no").format(keys) if keys else ""))
                return
            self.say(translate("Launcher", "Enter: aplicar · {}+Enter: sin cerrar").format(CTRL)
                     + (" · " + translate("Launcher", "{}: filtrar").format(keys) if keys else ""))
        elif self.media.path():
            self.say(translate("Launcher", "Enter o doble clic: enviar a {} · Clic derecho: más").format(self._linked) if self._linked
                     else translate("Launcher", "Enter o doble clic: abrir · Clic derecho: más"))
        else:
            self.say("")

    def hideEvent(self, event):
        super().hideEvent(event)
        self._pressing.stop()
        self.options.hide()
        self.editors.hide()
        self._rest.start()
        self._waiting.stop()
        self.clip.silence()
        self.stop_listening()
        self._drop_player()  # con la ventana cerrada, que no ocupe memoria

    def open_at(self, pressed_at, pick=True):
        if self.isVisible():
            self.hide()
            return
        self._pressed_at = pressed_at
        files = selection.grab(self.selected.emit) if pick else []  # antes de ponerse delante
        self._premiere = bool(pick and not files and settings.load().get("efectos", True) and selection.premiere_in_front())
        if self.setup.failed:
            self.setup.need()  # quizá ya hay conexión
        if speak():
            self.retranslate()
            self.language_changed.emit()
        if theme() != self._theme:
            self.apply_theme()
        self._show_mode()  # pudo cambiar en DowP
        if self._editor:  # vuelve al recorte que dejó abierto
            self.reappear()
            return
        self._thumb = self._home = self._picked = self._chain = False
        self._start_effects()
        self._set_cut(False)
        text, problem = clipboard_candidate(), refusal(files) if files else ""
        self.input.setText(files[0] if files and not problem else "" if text == self._last_url else text)  # ese ya se pidió
        self._opened_with = self.input.text()
        if not self.input.text():
            self.media.fill([])
        if not self._found:
            self._mode, self._video_mode, self._audio_mode = BEST
            self._convert = ""
            self.refresh()
        self.input.selectAll()
        self._go_to_place(at_mouse=pick)  # desde el icono de la bandeja, en su sitio de siempre
        self.reappear()
        self.input.setFocus()
        if problem and not self.input.text():
            self.notice(problem)

    # --- moverla ---

    def _go_to_place(self, at_mouse=False):
        """En la pantalla del mouse: donde la dejó el usuario, o centrada en el cuarto de arriba. Se guarda
        en proporción, para que valga en pantallas de otro tamaño. Con at_mouse y ese ajuste, con la caja bajo el mouse."""
        area = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        self._drag, x, y = None, 0.5, 0.25
        self.layout().activate()  # la primera vez aún no tiene su tamaño
        if at_mouse and settings.load().get("en_el_mouse"):
            self._place = QCursor.pos() - self.input.mapTo(self, self.input.rect().center())
            self._settle(area)
            return
        saved = settings.load().get("posicion")
        if isinstance(saved, list) and len(saved) == 2 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in saved):
            x, y = saved
        self._place = QPoint(area.left() + round((area.width() - self.width()) * x), area.top() + round(area.height() * y))
        self._settle(area)

    def _settle(self, area=None):
        """En su sitio, o lo más cerca que quepa: abajo del todo, al crecer sube, y al encoger vuelve."""
        if self._place is None or self._drag is not None:
            return
        area = area or (QGuiApplication.screenAt(self._place + QPoint(self.width() // 2, 10)) or self.screen()).availableGeometry()
        self.move(max(area.left(), min(self._place.x(), area.right() + 1 - self.width())),
                  max(area.top(), min(self._place.y(), area.bottom() + 1 - self.height())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag, self._moved = event.globalPosition().toPoint() - self.pos(), False

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            to = event.globalPosition().toPoint() - self._drag
            if self._moved or (to - self.pos()).manhattanLength() >= 3:  # un clic tembloroso no la mueve
                self._moved, self._place = True, to
                self.move(to)

    def mouseReleaseEvent(self, event):
        self._drag = None
        if not self._moved:
            return
        self._moved = False
        self._settle()
        self._place = self.pos()
        if settings.load().get("en_el_mouse"):
            return  # esta vez la movió, pero no es su sitio de siempre
        area = self.screen().availableGeometry()
        room = max(1, area.width() - self.width())
        saved = [round(min(1, max(0, v)), 4) for v in ((self.x() - area.left()) / room, (self.y() - area.top()) / area.height())]
        settings.save("posicion", saved)

    def mouseDoubleClickEvent(self, event):
        if self.grip.geometry().contains(self.panel.mapFrom(self, event.position().toPoint())):
            if "posicion" in settings.load():
                settings.save("posicion", None)
            self._go_to_place()

    def reappear(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def shutdown(self):
        self._action_keys.stop()
        self.link.want(False)
        self.finder.close()
        for helper in (self._preview, self._editor, self._player, self._probe):
            if helper:
                helper.stop()

    def go(self):
        """El botón: lo que dice, sin importar qué fila esté marcada."""
        if self._dropped() and self._convert and not self._own:
            self._convert_file(self._dropped())
        else:
            self.run_selected()

    def run_selected(self):
        if self._own:
            self.take_own()
            return
        url = self.input.text().strip()
        if not self._is_link():
            key = self.list.currentItem() and self.list.currentItem().data(Qt.ItemDataRole.UserRole)
            if self._dropped() and self._convert and key in (None, "convert"):  # "Abrir" y las demás siguen siendo lo suyo
                self._convert_file(self._dropped())
                return
            if key == "convert":
                self._convert_before = ""
                self.show_conversions()
            elif key:
                self._file_action(key, url.strip('"'))
            elif self.media.isVisible():
                self.use_media()
            return
        self.options.hide()
        extra = {}
        if self._cut:
            span, problem = self.clip.selection()
            if not span:
                self.refresh()
                self.say(problem)
                self.clip.range.setFocus()
                return
            extra["fragment"] = span
        problem = self._queue(url, self._mode, **extra)
        if problem:
            self.say(problem)
        else:
            self._finish_request(url)

    def _convert_file(self, path):
        self.options.hide()
        self.downloads.hold(self._setup_blocks())
        request = {"url": path, "file": path, "convert": self._convert,
                   "mode": "audio_only" if is_audio(self._convert) else "video+audio"}
        if own_folder():
            request["output"] = own_folder()  # solo si no se puede escribir al lado del original
        problem = self.downloads.add(request, PRESETS[self._convert][1])
        if problem:
            self.say(problem)
        else:
            self._finish_request(path)

    def _queue(self, url, mode, **extra):
        if self._convert and not self._thumb:
            extra["convert"] = self._convert
            if is_audio(self._convert) and not self._is_audio(mode):
                # Solo se baja el sonido; el mejor, salvo para M4A, que casi siempre existe ya hecho.
                mode = self._audio_mode if self._found else "audio" if self._convert == "a_m4a" else "audio_max"
        if mode in self._found:
            row = self._found[mode]
            name = row["name"] if row.get("whole") else (translate("Launcher", "Audio {}") if self._is_audio(mode) else translate("Launcher", "Video {}")).format(row["name"])
            request = row["requests"][self._lang]
        else:
            _, name, request = MODES[mode]
            name = translate("Launcher", name)
        if "fragment" in extra:
            name = translate("Launcher", "Fragmento")
        elif "convert" in extra:
            name = PRESETS[self._convert][1]
        elif self._thumb:
            name, request = translate("Launcher", "Miniatura"), {**MODES["compatible"][2], "thumbnail": True}
        self.downloads.hold(self._setup_blocks())
        folder = own_folder()
        if folder:
            if not os.path.isdir(folder):
                return translate("Launcher", "No se encuentra tu carpeta de descarga")
            extra["output"] = folder
        request = {**request, **extra}
        if (request["mode"], request["quality"]) == ("audio_only", "best_compatible") and "convert" not in request and self.link.vegas_linked():
            request["wav"] = True  # VEGAS no abre todos los M4A
            if "fragment" not in request:
                name = translate("Launcher", "Audio {}").format("WAV")
        return self.downloads.add({"url": url, **request}, name)

    def _finish_request(self, url):
        self._last_url = url
        self._thumb = False
        self._set_cut(False)
        self.input.clear()
        self.input.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._settle()
        self.editors.place()
        if self.options.isVisible():
            self.options.place()

    def moveEvent(self, event):
        super().moveEvent(event)
        self.editors.place()
        if self.options.isVisible():
            self.options.place()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._pressed_at is not None:
            start, self._pressed_at = self._pressed_at, None
            # En la siguiente vuelta del bucle los hijos ya están pintados.
            QTimer.singleShot(0, lambda: self.painted.emit((time.perf_counter() - start) * 1000))

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.ContextMenu and event.reason() == QContextMenuEvent.Reason.Keyboard:
            self.show_actions(True)
            return True
        if event.type() == QEvent.Type.ContextMenu and obj is self.input:
            menu = self.input.createStandardContextMenu()
            for action in menu.actions():
                if action.objectName() == "edit-paste":
                    action.triggered.disconnect()
                    action.triggered.connect(lambda: self.paste() or self.input.paste())
            menu.exec(event.globalPos())
            menu.deleteLater()
            return True
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if obj is self.input and event.matches(QKeySequence.StandardKey.Paste) and self.paste():
                return True
            pressed = QKeySequence((event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier).value | key)
            always = next((slot for slot, keys in self._always if pressed in keys), None)
            if always:
                always()
                return True
            if key == Qt.Key.Key_Tab:
                if self._own:
                    pass
                elif self.options.isVisible() or self._is_link() or self._dropped():
                    self.toggle_options()
                elif self.media.isVisible() and "convert" in classify(self.media.path())[1]:
                    self._convert_media(self.media.path())
                return True
            if key == Qt.Key.Key_Space and not event.modifiers() & ~(Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier):
                listing = self.media.isVisible() and (self._picked or self._empty()) and not self.media.effect()  # ahí, el espacio se escribe
                if self.clip.isVisible() or listing:
                    if event.isAutoRepeat():
                        pass
                    elif self.clip.isVisible():
                        self.clip.listen(ending=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                    elif self.media.kind() in ("video", "audio"):
                        self.listen_to(self.media.path())
                    return True
            if pressed in self._keys_only and self._premiere and self._searched() and not self._own:
                self.switch_only()
                return True
            if pressed in self._keys_alone and self.media.isVisible() and self.media.is_transition():
                self.toggle_alone()
                return True
            if self._is_link() or self._cuttable():
                keys = self._keys if self._is_link() else self._keys[:1]  # de un archivo, solo se recorta
                slot = next((slot for slot, keys in keys if pressed in keys), None)
                if key == Qt.Key.Key_P and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    ending = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    if self.clip.isVisible():
                        slot = lambda: self.clip.listen(ending)
                    elif self.media.isVisible():
                        slot = lambda: self.listen_to(self.media.path())
                if slot:
                    slot()
                    return True
            if key == Qt.Key.Key_Escape:
                if self.options.isVisible() and self._choosing_convert:
                    self._leave_conversions()
                elif self.options.isVisible() and self._choosing_lang:
                    self._fill_options()
                elif self.options.isVisible():
                    self.options.hide()
                    self._restore_modes()
                    self.refresh()
                elif self._cut and (self._is_link() or self._own):
                    self.toggle_cut()
                elif self._home and self.media.isVisible():
                    self._home = False
                    self.media.fill([])
                    self.refresh()
                else:
                    self.hide()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                row = self.options.key(self.options.list.currentItem()) if self.options.isVisible() else ""
                if row:
                    self._on_chosen(row)
                elif self.media.isVisible() and self.media.effect():
                    self.apply_effect(bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
                else:
                    self.run_selected()
                return True
            if (key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.options.isVisible()
                    and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):  # en Mac las flechas lo llevan
                if key == Qt.Key.Key_Left and self._choosing_lang:
                    self._fill_options()
                elif self._choosing_convert:
                    if key == Qt.Key.Key_Right and self._is_link():  # sobre "Volver" es lo mismo que Enter; si no, con lo elegido
                        on_back = self.options.key(self.options.list.currentItem()) == "!volver"
                        self._leave_conversions() if on_back else self._fill_options()
                elif key == Qt.Key.Key_Left:
                    if self._found or not self._analysis:  # analizando, la lista va a cambiar
                        self._convert_before = self._convert
                        self._fill_conversions()
                elif key == Qt.Key.Key_Right and self._langs and not self._choosing_lang:
                    if self.options.key(self.options.list.currentItem()) == "!idioma":
                        self._on_chosen("!idioma")
                    else:
                        self._fill_options(langs=True, only_mode=True)  # sin perder la calidad marcada
                return True
            if (key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.media.isVisible() and self.media.is_transition()
                    and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
                self.move_side(1 if key == Qt.Key.Key_Right else -1)
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                step = 1 if key == Qt.Key.Key_Down else -1
                if self.options.isVisible():
                    self.options.step(step)
                    return True
                if self.media.isVisible():
                    self.media.step(step)
                    self._picked = True
                    if self._chain:
                        self._next.start()
                    return True
                if step > 0 and not self.input.text().strip() and not self._own:
                    self.show_home()
                    return True
                if self.list.count():
                    self.list.setCurrentRow((self.list.currentRow() + step) % self.list.count())
                    return True
        return super().eventFilter(obj, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.ActivationChange and self._hide_on_blur and not self._choosing
                and self.isVisible() and not self.isActiveWindow()):
            self._pressing.start() if selection.button_down() else self.hide()

    def dragEnterEvent(self, event):
        if not event.mimeData().hasUrls() or event.source() is not None:  # no lo que sale de aquí mismo
            return
        files = local_files(event.mimeData())
        problem = refusal(files) if files else ""
        if problem:
            self.notice(problem)
        else:
            event.acceptProposedAction()

    def dropEvent(self, event):
        files = local_files(event.mimeData())
        event.setDropAction(Qt.DropAction.CopyAction)  # si no, el Explorador podría darlo por movido
        event.accept()
        if files:
            self.take_files(files)
        else:
            self.input.setText(event.mimeData().urls()[0].toString())


def memory_mb() -> dict:
    if os.name != "nt":
        import resource
        return {"pico_residente_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if hotkeys.MAC else 2**10), 1)}
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile", "private")]
    m = Counters()
    m.cb = ctypes.sizeof(m)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(m), m.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"residente_mb": round(m.ws / 2**20, 1), "privada_mb": round(m.private / 2**20, 1)}


def run_bench(app, hotkey, window, ready_ms):
    """10 aperturas por el mismo camino que el atajo (WM_HOTKEY), sin tocar el teclado."""
    out = {"congelado": FROZEN, "listo_ms": round(ready_ms), "atajo": hotkeys.label(window._spec), "aperturas_ms": []}

    def on_painted(ms):
        out["aperturas_ms"].append(round(ms, 1))
        window.hide()
        if len(out["aperturas_ms"]) < 10:
            QTimer.singleShot(150, hotkey.simulate)
        else:
            QTimer.singleShot(1000, start_idle)

    def start_idle():
        cpu = time.process_time()
        QTimer.singleShot(4000, lambda: finish(cpu))

    def finish(cpu):
        out["memoria_tras_uso"] = memory_mb()
        out["cpu_en_reposo_pct"] = round((time.process_time() - cpu) / 4 * 100, 3)
        with open(os.path.join(HERE, "bench.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        app.quit()

    def begin():
        out["memoria_sin_abrir"] = memory_mb()
        hotkey.simulate()

    window.painted.connect(on_painted)
    QTimer.singleShot(1000, begin)


def test_download(url, folder) -> int:
    """Comprueba el .exe compilado: que sabe lanzar el proceso de descarga y recibe el resultado."""
    app = QApplication(sys.argv[:1])
    downloads = DownloadList(reveal_in_file_manager, folder)

    def finish(download):
        with open(os.path.join(folder, "test.json"), "w", encoding="utf-8") as f:
            json.dump({"estado": download.state, "archivo": download.path}, f)
        code = 0 if download.state == "done" else 1
        QTimer.singleShot(0, lambda: app.exit(code))  # puede fallar antes de app.exec()
    downloads.finished.connect(finish)
    downloads.add({"url": url, "mode": "audio_only", "quality": "320", "output": folder}, "Audio")
    return app.exec()


def test_presets(documents, folder) -> int:
    """Comprueba el compilado: lee los presets de esa carpeta de documentos y escribe el proyecto temporal de cada uno."""
    from core.quick_launcher import presets
    presets._documents = lambda: documents
    library, found, second = presets.Presets(), {}, presets.SECOND
    library.update("27.0.0", "", "es_ES")
    for name, kind, _ in library.rows:
        path, _sequence, names, sound = library.carrier(name, kind, [(0, 4 * second)], [(0, 4 * second, "Stereo"), (0, second, "Mono")])
        copy = shutil.copy(path, os.path.join(folder, f"preset_{len(found)}.prproj"))
        found[name] = {"archivo": copy, "efectos": names, "audio": sound}
    with open(os.path.join(folder, "presets.json"), "w", encoding="utf-8") as f:
        json.dump(found, f, ensure_ascii=False, indent=2)
    return 0


def main() -> int:
    if "--test-presets" in sys.argv:
        return test_presets(*sys.argv[2:4])
    if "--test-download" in sys.argv:
        return test_download(*sys.argv[2:4])
    bench, background = "--bench" in sys.argv, "--background" in sys.argv
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    server = None
    if not bench:
        if control.tell({"status": True} if background else {"show": True}):
            return 0  # ya hay uno
        QLocalServer.removeServer(control.NAME)
        server = QLocalServer(app)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.listen(control.NAME)
        log.rotate()
        log.attach()
        bring_old_settings()
        logger.info(f"Abierto. DowP {APP_VERSION}.")

    spec = settings.load_hotkey()
    hotkey = hotkeys.GlobalHotkey()
    hotkey_ok = hotkey.set(spec)
    speak()
    window = QuickWindow(hotkey, spec, hide_on_blur=not bench)
    hotkey.pressed.connect(window.open_at)

    def show_now():
        if not window.isVisible():
            window.open_at(time.perf_counter(), pick=False)

    if server:
        def on_order(client):
            if not client.canReadLine():
                return
            try:
                order = json.loads(client.readLine().data())
            except ValueError:
                return
            if "show" in order:
                show_now()
            elif "reload" in order:
                window.reload_settings()
            elif "hold" in order:
                window.release_hotkey()
                client.disconnected.connect(window.reload_settings)
            elif "status" in order or "quit" in order:
                client.write((json.dumps({"active": window.active_downloads(), "pid": os.getpid(), "visible": window.isVisible()}) + "\n").encode())
                client.flush()
                if "quit" in order:
                    logger.info("Se cierra porque lo pide DowP.")
                    QTimer.singleShot(200, app.quit)

        def on_connection():
            client = server.nextPendingConnection()
            client.readyRead.connect(lambda: on_order(client))
            client.disconnected.connect(lambda: (on_order(client), client.deleteLater()))  # pudo escribir e irse
            on_order(client)
        server.newConnection.connect(on_connection)

    # El verde es la cara de DowP; el azul (DowP_Quick.ico) solo distingue el archivo .exe.
    icon = QIcon(os.path.join(get_src_dir(), "assets", "icons", "app", "DowP_Logo.ico"))
    tray = QSystemTrayIcon(icon, app)
    menu = QMenu()

    shortcuts.tell_launcher = window.reload_settings  # aquí mismo, sin escribirse por el canal

    actions = []
    for slot in (show_now, window.open_settings, app.quit):
        actions.append(QAction(menu))
        actions[-1].triggered.connect(slot)
        menu.addAction(actions[-1])

    def name_tray(*_):
        tray.setToolTip(translate("Launcher", "DowP rápido") + " · " + hotkeys.label(window._spec))
        for action, text in zip(actions, (translate("Launcher", "Abrir"), translate("Launcher", "Configuración…"), translate("Launcher", "Salir"))):
            action.setText(text)
    window.hotkey_changed.connect(name_tray)
    window.language_changed.connect(name_tray)
    name_tray()
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: show_now() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    if bench:
        run_bench(app, hotkey, window, (time.perf_counter() - T0) * 1000)
    elif hotkey_ok and background:
        pass  # se abre solo (con el sistema, con DowP o tras actualizar): no hay nada que contar
    elif hotkey_ok:
        tray.showMessage(translate("Launcher", "DowP rápido"), translate("Launcher", "Pulsa {} para abrirlo.").format(hotkeys.label(spec)), icon, 4000)
    elif hotkeys.by_hand():
        tray.showMessage(translate("Launcher", "DowP rápido"), hotkeys.how_by_hand(), icon, 10000)
    else:
        tray.showMessage(translate("Launcher", "DowP rápido"), translate("Launcher", "{} ya lo usa otro programa. Ábrelo desde este icono.").format(hotkeys.label(spec)), icon, 6000)

    last_path = [""]

    def on_finished(download):
        if window.isVisible() or download.state == "cancelled":
            return
        last_path[0] = download.path
        if download.state == "done":
            tray.showMessage(translate("Launcher", "Descarga lista"), os.path.basename(download.path), icon, 5000)
        else:
            tray.showMessage(translate("Launcher", "No se pudo descargar"), translate("Launcher", "Abre el lanzador para ver el motivo."), icon, 5000)
    window.downloads.finished.connect(on_finished)

    def on_message_clicked():
        if last_path[0] == "dowp":
            start_dowp(window._log("dowp.log"))
        elif last_path[0]:
            reveal_in_file_manager(last_path[0])
        else:
            show_now()
    tray.messageClicked.connect(on_message_clicked)

    update = QAction(menu)
    update.triggered.connect(lambda: start_dowp(window._log("dowp.log")))

    def on_app_update(version):
        """DowP se actualiza desde DowP: aquí solo se avisa. Al abrirse, él mismo lo ofrece."""
        logger.info(f"Hay una versión nueva de DowP: {version}.")
        update.setText(translate("Launcher", "Actualizar a DowP {}…").format(version))
        menu.insertAction(menu.actions()[0], update)
        last_path[0] = "dowp"
        tray.showMessage(translate("Launcher", "DowP {} está disponible").format(version), translate("Launcher", "Haz clic para abrir DowP y actualizar."), icon, 8000)
    window.setup.app_update.connect(on_app_update)

    def on_setup(title, text):
        if not window.isVisible():
            last_path[0] = ""
            tray.showMessage(title, text, icon, 5000)
    window.setup.installed.connect(lambda: on_setup(translate("Launcher", "DowP está listo"), translate("Launcher", "Ya puedes descargar.")))
    window.setup.broke.connect(lambda: on_setup(translate("Launcher", "No se pudo preparar DowP"), translate("Launcher", "Abre el lanzador para reintentarlo.")))
    if not bench:
        window.setup.check()

    code = app.exec()
    window.shutdown()
    hotkey.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())

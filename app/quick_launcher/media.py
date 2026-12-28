"""Buscar en los medios del usuario al escribir en la barra: la lista con miniaturas y ondas, y los hilos
que leen el disco. El índice está en core/quick_launcher/media_index.py."""
import hashlib
import os
import queue
import subprocess
import threading
import time
from collections import OrderedDict

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetricsF, QImage, QImageReader, QPainter, QPainterPath, QTransform
from PySide6.QtWidgets import QFrame, QLabel, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget

from core.logger.logger_manager import logger
from core.quick_launcher.actions import CURVES
from core.quick_launcher.effects import OLD, group_of
from core.quick_launcher.media_index import MediaIndex
from core.utils.paths import get_thumbnail_cache_dir

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
PATH, KIND, TAGS, GROUP, EFFECT = (Qt.ItemDataRole.UserRole + i for i in range(5))
# Los de media_index.GROUPS, con los nombres que tienen en DowP.
TITLES = {"favoritos": QT_TRANSLATE_NOOP("Launcher", "Favoritos"), "subclips": QT_TRANSLATE_NOOP("Launcher", "Subclips"),
          "colecciones": QT_TRANSLATE_NOOP("Launcher", "Colecciones"), "carpetas": QT_TRANSLATE_NOOP("Launcher", "Carpetas"),
          "descargas": QT_TRANSLATE_NOOP("Launcher", "Descargas"), "acciones": QT_TRANSLATE_NOOP("Launcher", "Acciones"),
          "efectos": QT_TRANSLATE_NOOP("Launcher", "Efectos"),
          "transiciones": QT_TRANSLATE_NOOP("Launcher", "Transiciones"),
          "presets": QT_TRANSLATE_NOOP("Launcher", "Presets")}
PREMIERE = ("acciones", "efectos", "transiciones", "presets", "fabrica")  # los grupos que vienen de ahí. "fabrica" va plegado bajo "presets"
SIDES = {"start": QT_TRANSLATE_NOOP("Launcher", "solo al inicio"), "both": QT_TRANSLATE_NOOP("Launcher", "inicio y final"),
         "end": QT_TRANSLATE_NOOP("Launcher", "solo al final")}  # de izquierda a derecha, como las flechas
ALONE = {"start": QT_TRANSLATE_NOOP("Launcher", "inicio, sin cruzar"), "end": QT_TRANSLATE_NOOP("Launcher", "final, sin cruzar")}
PICTURE = QSize(56, 32)
FRESH = 30  # segundos sin volver a leer el disco


class MediaFinder(QObject):
    found = Signal(str, list)   # lo buscado, y los grupos de MediaIndex.search
    refreshed = Signal(bool)    # el disco ya se leyó, y si cambió algo
    pictured = Signal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.wave_color, self.reading, self._read_at = "#B9E640", False, None
        self._index, self._stop, self._asked = None, threading.Event(), queue.Queue()
        self._wanted, self._known, self._more = [], set(), threading.Condition()
        self._started, self._reader = False, None

    def _start(self):
        if not self._started:
            self._started, self._index = True, MediaIndex()
            for work in (self._answer, self._draw):
                threading.Thread(target=work, daemon=True).start()

    def stale(self):
        """Hay un archivo nuevo: la próxima búsqueda vuelve a leer el disco."""
        self._read_at = None

    def search(self, text):
        """Con "", los favoritos y lo último descargado."""
        self._start()
        self._asked.put(text)
        if not self.reading and (self._read_at is None or time.monotonic() - self._read_at > FRESH):
            self.reading = True
            self._reader = threading.Thread(target=self._read, daemon=True)
            self._reader.start()

    def close(self):
        self._stop.set()
        self._asked.put(None)
        with self._more:
            self._more.notify_all()

    def _say(self, signal, *args):
        if not self._stop.is_set():
            try:
                signal.emit(*args)
            except RuntimeError:
                pass  # la ventana ya no está

    def _read(self):
        changed = False
        try:
            changed = self._index.refresh(self._stop.is_set)
        except Exception as e:
            logger.warning(f"No se pudo leer la lista de medios: {e}")
        self._read_at, self.reading = time.monotonic(), False
        self._say(self.refreshed, changed)

    def _answer(self):
        while True:
            text = self._asked.get()
            while text is not None and not self._asked.empty():
                text = self._asked.get()  # solo lo último escrito
            if text is None:
                return
            try:
                rows = self._index.search(text) if text else self._index.home()
            except Exception as e:
                logger.warning(f"No se pudo buscar en los medios: {e}")
                rows = []
            self._say(self.found, text, rows)

    # --- miniaturas y ondas ---

    def want(self, path, kind):
        with self._more:
            if path not in self._known:
                self._known.add(path)
                self._wanted.append((path, kind))
                self._more.notify()

    def forget_wanted(self):
        """Cambió la lista: lo que no se llegó a dibujar ya no hace falta."""
        with self._more:
            self._known.difference_update(path for path, _ in self._wanted)
            self._wanted.clear()

    def forget(self, path):
        with self._more:
            self._known.discard(path)

    def _draw(self):
        while not self._stop.is_set():
            with self._more:
                while not self._wanted and not self._stop.is_set():
                    self._more.wait()
                if self._stop.is_set():
                    return
                path, kind = self._wanted.pop(0)
            try:
                image = self._picture(path, kind)
            except Exception as e:
                logger.debug(f"Sin miniatura de {os.path.basename(path)}: {e}")
                image = QImage()
            self._say(self.pictured, path, image)

    def _picture(self, path, kind) -> QImage:
        size = PICTURE * 2  # para pantallas densas
        if kind != "audio":
            stat = os.stat(path)  # la que ya hizo el Gestor de Medios (ver ThumbnailCacheManager._get_hash_key)
            key = hashlib.sha256(f"{os.path.abspath(path)}_{stat.st_mtime}_{stat.st_size}_v3".encode()).hexdigest()
            for source in (os.path.join(get_thumbnail_cache_dir(), key + ".jpg"), path if kind == "imagen" else ""):
                if source and os.path.isfile(source):
                    reader = QImageReader(source)
                    reader.setAutoTransform(True)
                    full = reader.size()
                    if full.isValid():
                        reader.setScaledSize(full.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding))
                    image = reader.read()
                    if not image.isNull():
                        return image
        w, h = size.width(), size.height()
        if kind == "audio":
            look = ["-t", "60", "-i", path, "-filter_complex",
                    f"[0:a]aformat=channel_layouts=mono,compand=gain=4,showwavespic=s={w}x{h}:colors={self.wave_color}", "-frames:v", "1"]
            return self._ffmpeg(look)
        fill = ["-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase"]
        if kind == "imagen":
            return self._ffmpeg(["-i", path, *fill])
        image = self._ffmpeg(["-ss", "1", "-i", path, *fill])
        return image if not image.isNull() else self._ffmpeg(["-i", path, *fill])  # dura menos de un segundo

    @staticmethod
    def _ffmpeg(args) -> QImage:
        from core.setup.ffmpeg_setup import get_ffmpeg_dir, get_platform_info
        program = os.path.join(get_ffmpeg_dir(), get_platform_info()["binary_name"])
        if not os.path.isfile(program):
            return QImage()
        done = subprocess.run([program, "-v", "error", "-nostdin", *args, "-f", "image2pipe", "-c:v", "png", "-"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return QImage.fromData(done.stdout)


def paint_title(painter, rect, font, color, text):
    """Un título con una línea hasta el borde."""
    area, font = QRectF(rect).adjusted(11, 0, -8, 0), QFont(font)
    font.setPixelSize(10)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)
    line = QColor(color)
    line.setAlpha(110)
    start = area.left() + QFontMetricsF(font).horizontalAdvance(text) + 8
    painter.fillRect(QRectF(start, round(area.center().y()), area.right() - start, 1), line)


class MediaRows(QStyledItemDelegate):
    muted, base, accent = "#999", "#1e1e1e", "#B9E640"  # colores: los pone la ventana
    icons = {}  # por tipo, y "play" y "stop" en blanco
    side, alone = "both", False  # el de la transición marcada, y si no cruza con el clip de al lado

    SIDE = 150  # lo que ocupa el lado de la transición, con sus flechas

    def _paint_side(self, painter, zone, font):
        painter.save()
        painter.setFont(font)
        painter.setPen(QColor(self.muted))
        painter.drawText(zone, Qt.AlignmentFlag.AlignCenter, translate("Launcher", (self.alone and ALONE.get(self.side)) or SIDES[self.side]))
        arrow = self.icons.get("side")
        for flip, over in ((True, "start"), (False, "end")) if arrow else ():
            painter.setOpacity(.3 if self.side == over else 1)  # ya no hay más hacia ese lado
            size = arrow.deviceIndependentSize()
            x = zone.left() if flip else zone.right() - size.width()
            painter.drawPixmap(QPointF(x, zone.center().y() - size.height() / 2),
                               arrow.transformed(QTransform().scale(-1, 1)) if flip else arrow)
        painter.restore()

    @staticmethod
    def picture_box(rect) -> QRect:
        return QRect(rect.left() + 8, rect.center().y() - PICTURE.height() // 2 + 1, PICTURE.width(), PICTURE.height())

    def paint(self, painter, option, index):
        widget, path, kind = option.widget, index.data(PATH), index.data(KIND)
        if kind == "title":
            painter.save()
            paint_title(painter, option.rect, option.font, self.muted, index.data())
            painter.restore()
            return
        self.initStyleOption(option, index)
        name, option.text = option.text, ""
        widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, widget)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area = option.rect
        small = QFont(option.font)
        small.setPixelSize(11)
        box = self.picture_box(area)
        left = box.right() + 11
        if kind == "more":
            left = area.left() + 34 if index.data(GROUP) in PREMIERE else left  # alineado con sus filas
            painter.setFont(small)
            painter.setPen(QColor(self.muted))
            painter.drawText(QRectF(left, area.top(), area.right() - left, area.height()), Qt.AlignmentFlag.AlignVCenter, name)
            painter.restore()
            return
        if kind in ("effect", "note"):
            left, right = area.left() + (34 if kind == "effect" else 11), area.right() - 10
            if kind == "effect":
                kind_of = index.data(EFFECT)[1]
                family = group_of(kind_of)
                icon = self.icons.get("audio" if kind_of.startswith("audio") else CURVES if kind_of == CURVES else {"acciones": "action", "efectos": "effect", "transiciones": "transition"}.get(family, "preset"))
                if icon:
                    painter.drawPixmap(area.left() + 10, area.center().y() - 8, icon)
            other = index.data(TAGS) or ""
            if kind == "effect" and family == "transiciones" and option.state & QStyle.StateFlag.State_Selected:
                other, zone = "", QRectF(area.right() - self.SIDE, area.top(), self.SIDE - 6, area.height())
                right = zone.left() - 6
                self._paint_side(painter, zone, small)
            painter.setFont(small)
            painter.setPen(QColor(self.muted))
            other = QFontMetricsF(small).elidedText(other, Qt.TextElideMode.ElideRight, 150)
            room = QFontMetricsF(small).horizontalAdvance(other)
            painter.drawText(QRectF(right - room - 1, area.top(), room + 2, area.height()), Qt.AlignmentFlag.AlignVCenter, other)
            if kind == "effect":
                painter.setFont(option.font)
                painter.setPen(option.palette.text().color())
            wide = right - left - (room + 10 if other else 0)
            painter.drawText(QRectF(left, area.top(), wide, area.height()), Qt.AlignmentFlag.AlignVCenter,
                             QFontMetricsF(painter.font()).elidedText(name, Qt.TextElideMode.ElideRight, wide))
            painter.restore()
            return
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(box), 4, 4)
        painter.setClipPath(shape)
        painter.fillRect(box, QColor(self.base))
        image = widget.picture(path, kind)
        plain = image is None or image.isNull()
        if not plain:
            size = image.size().scaled(box.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(box.center())
            painter.drawImage(target, image)
        playing = path == widget.playing
        near = option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        if kind != "imagen" and (playing or near) and "play" in self.icons:
            painter.fillRect(box, QColor(0, 0, 0, 70 if playing else 110))
            if playing:
                painter.fillRect(QRectF(box.left(), box.bottom() - 1, box.width() * widget.at, 2), QColor(self.accent))
            painter.drawPixmap(box.center().x() - 9, box.center().y() - 9, self.icons["stop" if playing else "play"])
        elif plain and kind in self.icons:
            painter.drawPixmap(box.center().x() - 8, box.center().y() - 8, self.icons[kind])
        painter.setClipping(False)
        width = area.right() - left - 10
        tags = "  ".join(self.tag(tag) for tag in index.data(TAGS) or [])
        if tags:
            painter.setFont(small)
            tags = QFontMetricsF(small).elidedText(tags, Qt.TextElideMode.ElideRight, 130)
            room = QFontMetricsF(small).horizontalAdvance(tags)
            painter.setPen(QColor(self.muted))
            painter.drawText(QRectF(left + width - room - 1, area.top() + 3, room + 2, 18), Qt.AlignmentFlag.AlignVCenter, tags)
        else:
            room = -10
        for font, color, text, top, mode, wide in (
                (option.font, option.palette.text().color(), name, 3, Qt.TextElideMode.ElideMiddle, width - room - 10),
                (small, QColor(self.muted), os.path.dirname(path), 21, Qt.TextElideMode.ElideLeft, width)):
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QRectF(left, area.top() + top, wide, 18), Qt.AlignmentFlag.AlignVCenter,
                             QFontMetricsF(font).elidedText(text, mode, wide))
        painter.restore()

    @staticmethod
    def tag(name) -> str:
        """Las colecciones del usuario llegan con "=" delante: su nombre no se traduce."""
        return name[1:] if name[0] == "=" else translate("Launcher", TITLES[name])

    def sizeHint(self, option, index):
        return QSize(100, MediaList.HEIGHTS.get(index.data(KIND), MediaList.ROW))


class MediaList(QListWidget):
    """Nunca toma el foco: se maneja desde la caja. Se puede arrastrar a la línea de tiempo del editor.
    Un clic marca, dos lo usan; un clic en la miniatura lo reproduce."""
    used = Signal()
    sided = Signal(int)  # clic en una de las flechas del lado de la transición: -1 o 1
    played = Signal(str)
    ROW, MOST, SHOWN = 42, 336, 4  # alto de fila y de la lista, y cuántos por grupo antes de "Ver más"
    HEIGHTS = {"title": 24, "more": 26, "effect": 29, "note": 29}

    def __init__(self, finder):
        super().__init__()
        self._finder, self._pictures, self._text = finder, OrderedDict(), None
        self._groups, self._open = [], set()  # los grupos, y cuáles se ven enteros
        self._pressed, self._on_picture_of, self._pressed_effect = "", "", None
        self._on_side = 0
        self.effects_title = ""  # lo que acompaña al título del primer grupo de Premiere
        self.playing, self.at = "", 0.0  # lo que suena, y por dónde va (0-1)
        self.delegate = MediaRows(self)
        self.setItemDelegate(self.delegate)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.itemClicked.connect(self._on_click)
        finder.pictured.connect(self._on_picture)

    def fill(self, groups, text=None):
        """groups: lo que da MediaIndex.search, y "efectos": [(nombre, tipo, otro nombre)], o un aviso en su lugar.
        Con el mismo texto (solo se releyó) no se pierde el sitio."""
        same = text == self._text
        kept, scroll = (self.path() or self.effect(), self.verticalScrollBar().value()) if same else (None, 0)
        if not same:
            self._open = set()
        self._groups, self._text = groups, text
        self._finder.forget_wanted()
        self.blockSignals(True)
        self.clear()
        height, first, folded = 0, None, None
        for group, rows in groups:
            if group != "fabrica":
                title = QListWidgetItem(translate("Launcher", TITLES[group]).upper()
                                        + (self.effects_title if group in PREMIERE and group == groups[0][0] else ""), self)
                title.setData(KIND, "title")
                title.setFlags(Qt.ItemFlag.NoItemFlags)
                height += self.HEIGHTS["title"]
            if isinstance(rows, str):
                note = QListWidgetItem(rows, self)
                note.setData(KIND, "note")
                note.setFlags(Qt.ItemFlag.NoItemFlags)
                height += self.HEIGHTS["note"]
                continue
            shown = (rows if group in self._open or group != "fabrica" and len(rows) <= self.SHOWN + 1  # un "Ver 1 más" ocupa lo mismo
                     else rows[:0 if group == "fabrica" else self.SHOWN])
            for path, kind, tags in shown:
                if group in PREMIERE:
                    item = QListWidgetItem(path, self)
                    tags = translate("Launcher", "obsoleto") if tags == OLD else tags
                    for role, value in ((EFFECT, (path, kind)), (KIND, "effect"), (TAGS, tags)):
                        item.setData(role, value)
                    if first is None or (path, kind) == kept:
                        first = item
                    continue
                item = QListWidgetItem(os.path.basename(path), self)
                for role, value in ((PATH, path), (KIND, kind), (TAGS, tags)):
                    item.setData(role, value)
                item.setToolTip(path)
                if first is None or path == kept:
                    first = item
            height += len(shown) * (self.HEIGHTS["effect"] if group in PREMIERE else self.ROW)
            if len(shown) < len(rows):
                text_of = translate("Launcher", "Mostrar presets de fábrica ({})") if group == "fabrica" else translate("Launcher", "Ver más ({})")
                more = QListWidgetItem(text_of.format(len(rows) - len(shown)), self)
                folded = folded or more
                more.setData(KIND, "more")
                more.setData(GROUP, group)
                height += self.HEIGHTS["more"]
        self.setFixedHeight(min(height, self.MOST) + 2)
        self.setCurrentItem(first or folded)
        self.blockSignals(False)
        if same:
            self.verticalScrollBar().setValue(scroll)
        else:
            self.scrollToTop()
        self.currentItemChanged.emit(self.currentItem(), None)

    def path(self) -> str:
        return (self.currentItem() and self.currentItem().data(PATH)) or ""

    def kind(self) -> str:
        return (self.currentItem() and self.currentItem().data(KIND)) or ""

    def effect(self):
        """(nombre, clase) del efecto marcado, o None. Las clases: las de effects.KINDS y las de los presets."""
        effect = self.currentItem() and self.currentItem().data(EFFECT)
        return tuple(effect) if effect else None

    def on_side(self, position) -> int:
        """Sobre el lado de la transición marcada: -1 en su mitad izquierda, 1 en la derecha. Si no, 0."""
        item = self.itemAt(position)
        if not item or item is not self.currentItem() or not self.is_transition():
            return 0
        from_right = self.visualItemRect(item).right() - position.x()
        return 0 if from_right > self.delegate.SIDE else 1 if from_right < self.delegate.SIDE / 2 else -1

    def is_transition(self) -> bool:
        return bool(self.effect()) and group_of(self.effect()[1]) == "transiciones"

    def is_action(self) -> bool:
        return bool(self.effect()) and group_of(self.effect()[1]) == "acciones"

    def is_preset(self) -> bool:
        return bool(self.effect()) and group_of(self.effect()[1]) in ("presets", "fabrica")

    def set_side(self, side, alone):
        self.delegate.side, self.delegate.alone = side, alone
        self.viewport().update()

    def to_first(self):
        """A la primera fila que se puede elegir."""
        row = next((i for i in range(self.count()) if self.item(i).data(KIND) not in ("title", "note")), -1)
        self.setCurrentRow(row)

    def paths(self) -> list:
        return [self.item(i).data(PATH) for i in range(self.count()) if self.item(i).data(PATH)]

    def expand(self, item) -> bool:
        """Si es un "Ver más", lo abre."""
        if not item or item.data(KIND) != "more":
            return False
        row = self.row(item)
        self._open.add(item.data(GROUP))
        self.fill(self._groups, self._text)
        self.setCurrentRow(row)  # el primero de los que no se veían
        return True

    def step(self, delta):
        rows = [i for i in range(self.count()) if self.item(i).data(KIND) not in ("title", "note")]
        if rows:
            at = rows.index(self.currentRow()) if self.currentRow() in rows else -1
            self.setCurrentRow(rows[(at + delta) % len(rows)])
            if self.currentRow() == rows[0]:
                self.scrollToTop()  # con el título a la vista

    def set_playing(self, path, at=0.0):
        self.playing, self.at = path, at
        self.viewport().update()

    def picture(self, path, kind):
        if path not in self._pictures:
            self._finder.want(path, kind)
            return None
        self._pictures.move_to_end(path)
        return self._pictures[path]

    def _on_picture(self, path, image):
        self._pictures[path] = image
        while len(self._pictures) > 200:
            self._finder.forget(self._pictures.popitem(last=False)[0])
        self.viewport().update()

    # --- mouse ---

    def _at(self, position):
        """(ruta, si es sobre la miniatura de algo que se reproduce)"""
        item = self.itemAt(position)
        path = (item and item.data(PATH)) or ""
        return path, bool(path) and item.data(KIND) != "imagen" and self.delegate.picture_box(self.visualItemRect(item)).contains(position)

    def _on_click(self, item):
        self.expand(item)

    def mousePressEvent(self, event):
        self._on_side = self.on_side(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else 0
        super().mousePressEvent(event)
        self._pressed, picture = self._at(event.position().toPoint())
        item = self.itemAt(event.position().toPoint())
        self._pressed_effect = tuple(item.data(EFFECT)) if item and item.data(EFFECT) else None
        self._on_picture_of = self._pressed if picture and event.button() == Qt.MouseButton.LeftButton else ""

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        wanted, self._on_picture_of = self._on_picture_of, ""
        if self._on_side and self.on_side(event.position().toPoint()) == self._on_side:
            self.sided.emit(self._on_side)
        self._on_side = 0
        if wanted and self._at(event.position().toPoint()) == (wanted, True):
            self.played.emit(wanted)

    def mouseDoubleClickEvent(self, event):
        if self.on_side(event.position().toPoint()):
            self.sided.emit(self.on_side(event.position().toPoint()))  # dos clics seguidos ahí son dos cambios, no aplicarla
            return
        path, picture = self._at(event.position().toPoint())
        # El primer clic pudo abrir un "Ver más" y dejar otra cosa debajo.
        item = self.itemAt(event.position().toPoint())
        if item and item.data(EFFECT) and tuple(item.data(EFFECT)) == self._pressed_effect and event.button() == Qt.MouseButton.LeftButton:
            self.used.emit()
        elif path and path == self._pressed and not picture and event.button() == Qt.MouseButton.LeftButton:
            self.used.emit()

    def startDrag(self, _actions):
        self._on_picture_of = ""
        path = self.path()
        if os.path.isfile(path):
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(path)])
            drag = QDrag(self)
            drag.setMimeData(data)
            drag.exec(Qt.DropAction.CopyAction)  # solo copiar: nadie debe llevarse el original


class Peek(QWidget):
    """El video que se está reproduciendo desde la lista, a un lado de la barra. Nunca toma el foco."""
    SIZE = (320, 180)

    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        for attribute in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                          Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow):
            self.setAttribute(attribute)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame(objectName="panel")
        outer.addWidget(frame)
        box = QVBoxLayout(frame)
        box.setContentsMargins(6, 6, 6, 6)
        box.setSpacing(4)
        self.view = QLabel(objectName="shot", alignment=Qt.AlignmentFlag.AlignCenter)
        self.view.setFixedSize(*self.SIZE)
        self.time = QLabel(objectName="hint", alignment=Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.view)
        box.addWidget(self.time)

    def show_frame(self, pixmap):
        pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        self.view.setPixmap(pixmap)
        if not self.isVisible():
            self.adjustSize()
            self.place()
            self.show()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.view.clear()
        self.time.clear()

    def place(self):
        place_beside(self)


def place_beside(panel):
    """A la izquierda de la barra; si no cabe, a la derecha."""
    bar, area = panel.parentWidget().frameGeometry(), panel.parentWidget().screen().availableGeometry()
    x = bar.left() - panel.width() - 8
    if x < area.left():
        x = bar.right() + 9
    panel.move(x, max(area.top(), min(bar.top(), area.bottom() - panel.height())))

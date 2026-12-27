"""Recorte rápido: dos fotogramas (inicio y fin), la tira con las dos asas y los tiempos."""
import base64
import os
import re
import sys

from PySide6.QtCore import QCoreApplication, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QStyle, QVBoxLayout, QWidget

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
TIME_RE = r"((?:\d+:)?(?:\d+:)?\d+(?:\.\d+)?)"
CTRL = "Cmd" if sys.platform == "darwin" else "Ctrl"
RANGE_RE = re.compile(rf"^\s*{TIME_RE}\s*(?:-|–|a|\s)\s*{TIME_RE}\s*$")


def parse_range(text):
    """"0:10-0:25", "10 25" o "1:02:03 a 1:02:10" -> (inicio, fin) en segundos, o None."""
    match = RANGE_RE.match(text)
    if not match:
        return None
    start, end = (sum(float(p) * 60 ** i for i, p in enumerate(reversed(t.split(":")))) for t in match.groups())
    return (start, end) if end > start else None


def time_text(seconds) -> str:
    tenths = round(seconds * 10)
    minutes, rest = divmod(tenths, 600)
    hours, minutes = divmod(minutes, 60)
    tail = f"{rest // 10:02d}" + (f".{rest % 10}" if rest % 10 else "")
    return f"{hours}:{minutes:02d}:{tail}" if hours else f"{minutes}:{tail}"


LOADING = "Cargando…"  # no se lee: se pinta (ver Shot)


class Strip(QWidget):
    """Fotogramas con dos asas y, encima, el agarre que mueve el tramo entero, como en el editor
    de DowP: en un video largo el tramo mide pocos píxeles y por dentro no se podría agarrar."""
    pressed, moved, released = Signal(), Signal(), Signal()
    HANDLE, RAIL, GRIP = 6, 11, 28

    def __init__(self, panel):
        super().__init__()
        self.panel, self.colors, self._drag, self.playhead = panel, ("#B9E640", "#0a0a0a"), None, None
        self._grab = 0
        self.setFixedHeight(44 + self.RAIL)
        self.setMouseTracking(True)

    def _track(self):
        return self.HANDLE, max(1, self.width() - 2 * self.HANDLE)

    def _x(self, seconds):
        left, width = self._track()
        return left + seconds / self.panel.duration * width

    def grip(self) -> QRectF:
        """Vacío si el tramo es el video entero: no hay a dónde moverlo."""
        if not self.panel.duration or self.panel.is_whole():
            return QRectF()
        x0, x1 = self._x(self.panel.start), self._x(self.panel.end)
        width = max(self.GRIP, min(x1 - x0, 60))
        x = min(max((x0 + x1 - width) / 2, 0), self.width() - width)
        return QRectF(x, 0, width, self.RAIL - 3)

    def paintEvent(self, _):
        p, panel = QPainter(self), self.panel
        accent, back = map(QColor, self.colors)
        left, width = self._track()
        top, height = self.RAIL, self.height() - self.RAIL
        p.fillRect(left, top, width, height, back)
        if not panel.duration:
            return
        if panel.wave:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(QRectF(left, top, width, height), panel.wave, QRectF(panel.wave.rect()))
        ratio = panel.meta["width"] / panel.meta["height"] if panel.meta else 16 / 9
        count = max(1, round(width / (height * ratio)))
        cell = width / count
        for i in range(count):
            found = panel.frame_at((i + 0.5) / count * panel.duration)
            if found:
                p.drawPixmap(QRectF(left + i * cell, top, cell + 1, height), *found)
        x0, x1 = self._x(panel.start), self._x(panel.end)
        shade = QColor(0, 0, 0, 165)
        p.fillRect(QRectF(left, top, x0 - left, height), shade)
        p.fillRect(QRectF(x1, top, left + width - x1, height), shade)
        p.fillRect(QRectF(x0, top, x1 - x0, 2), accent)
        p.fillRect(QRectF(x0, top + height - 2, x1 - x0, 2), accent)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(x0 - self.HANDLE, top, self.HANDLE, height), 2, 2)
        p.drawRoundedRect(QRectF(x1, top, self.HANDLE, height), 2, 2)
        grip = self.grip()
        if not grip.isEmpty():
            p.drawRoundedRect(grip, 3, 3)
            for offset in (-4, 0, 4):
                p.fillRect(QRectF(grip.center().x() + offset - 0.5, 2, 1, grip.height() - 4), back)
        if self.playhead is not None:
            p.fillRect(QRectF(self._x(min(self.playhead, panel.duration)) - 1, top, 2, height), QColor("white"))

    def _time(self, x):
        left, width = self._track()
        return min(1, max(0, (x - left) / width)) * self.panel.duration

    def _part(self, position):
        """Qué se agarra ahí: "start", "end" o "both"."""
        panel, x = self.panel, position.x()
        x0, x1 = self._x(panel.start), self._x(panel.end)
        if position.y() < self.RAIL and self.grip().adjusted(-3, 0, 3, 4).contains(position):
            return "both"
        if x <= x0 + 4 or panel.is_whole() and x < (x0 + x1) / 2:
            return "start"
        if x >= x1 - 4 or panel.is_whole():
            return "end"
        # Dentro: el tramo entero, si hay sitio para distinguirlo de las asas.
        return "both" if x1 - x0 >= 24 else "start" if x < (x0 + x1) / 2 else "end"

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.panel.duration:
            self._drag = self._part(event.position())
            self._grab = self._time(event.position().x()) - self.panel.start
            self.pressed.emit()
            if self._drag != "both":
                self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        panel = self.panel
        if not panel.duration:
            return
        if not self._drag:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._part(event.position()) == "both"
                           else Qt.CursorShape.SizeHorCursor)
            return
        t, gap = self._time(event.position().x()), min(0.5, panel.duration)
        if self._drag == "start":
            panel.start = max(0, min(round(t, 1), panel.end - gap))
        elif self._drag == "end":
            panel.end = min(panel.duration, max(round(t, 1), panel.start + gap))
        else:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            length = panel.end - panel.start  # la duración no cambia ni al topar con un extremo
            panel.start = min(max(0, round(t - self._grab, 1)), panel.duration - length)
            panel.end = panel.start + length
        self.moved.emit()

    def mouseReleaseEvent(self, _):
        if self._drag:
            self._drag = None
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.released.emit()


class Shot(QLabel):
    """Un fotograma. Mientras carga, un bloque gris con un brillo que pasa, en vez de texto."""

    def __init__(self):
        super().__init__(objectName="shot")
        self.colors, self._at, self._loading = ("#1e1e1e", "#333333"), 0.0, False
        self._pulse = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1400, loopCount=-1)
        self._pulse.valueChanged.connect(self._step)

    def _step(self, value):
        self._at = value
        self.update()

    def set_loading(self, on):
        if on != self._loading:
            self._loading = on
            self._animate()
            self.update()

    def loading(self):
        return self._loading

    def _animate(self):  # oculto no gasta nada
        self._pulse.start() if self._loading and self.isVisible() else self._pulse.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._animate()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._pulse.stop()

    def paintEvent(self, event):
        if not self.loading():
            super().paintEvent(event)
            return
        base, light = map(QColor, self.colors)
        x = (self._at * 2 - 0.5) * self.width()
        shine = QLinearGradient(x - 70, 0, x + 70, 0)
        for stop, color in ((0, base), (0.5, light), (1, base)):
            shine.setColorAt(stop, color)
        QPainter(self).fillRect(self.rect(), shine)


class VolumeSlider(QSlider):
    """Salta a donde se pulsa, como los de DowP. Nunca toma el foco: es de la caja de los tiempos."""

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal, minimum=0, maximum=100)
        self.setFixedWidth(56)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _go(self, event):
        half = 5  # medio tirador
        self.setValue(QStyle.sliderValueFromPosition(0, 100, round(event.position().x()) - half, self.width() - 2 * half))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._go(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._go(event)

    def mouseReleaseEvent(self, event):
        pass

    def wheelEvent(self, event):
        self.setValue(self.value() + (5 if event.angleDelta().y() > 0 else -5))
        event.accept()


class ClipPanel(QWidget):
    editor_requested = Signal()
    play_requested = Signal(object)  # (inicio, fin), o None para callar
    frame_requested = Signal(str, float)  # lado y segundo: el fotograma exacto
    volume_changed = Signal()
    player_needed = Signal()  # que vaya arrancando: hará falta en cuanto suelte
    save_requested = Signal()  # el tramo de un archivo del usuario, a un archivo nuevo
    PREVIEW = (194, 109)

    def __init__(self):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 2, 0, 2)
        box.setSpacing(6)
        self.title = QLabel(objectName="hint")  # solo con un archivo del usuario: la caja no dice cuál es
        box.addWidget(self.title)
        shots = QHBoxLayout()
        self.shots = [Shot() for _ in range(2)]
        for shot in self.shots:
            shot.setFixedSize(*self.PREVIEW)
            shot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            shots.addWidget(shot)
        self.strip = Strip(self)
        self.strip.moved.connect(self._on_moved)
        self.strip.pressed.connect(self.player_needed)
        self.strip.released.connect(self.ask_frames)
        self._typed = QTimer(self, singleShot=True, interval=400)  # no uno por tecla
        self._typed.timeout.connect(self.ask_frames)
        self.range = QLineEdit(placeholderText="0:10 - 0:25", objectName="range")
        self.range.textEdited.connect(self._on_edited)
        self.length = QLabel(objectName="hint")
        self.editor = self._button(self.editor_requested)
        self.save = self._button(self.save_requested)
        self.play = self._button(lambda: self.listen())
        self.tail = self._button(lambda: self.listen(ending=True))
        self.icons = {}  # "play", "stop", "tail", "up", "down" y "off": los pone la ventana
        self.mute = self._button(self.toggle_mute)
        self.muted = False
        self.volume = VolumeSlider()
        self.volume.valueChanged.connect(self._on_volume)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.range.setFixedWidth(150)
        row.addWidget(self.play)
        row.addWidget(self.tail)
        row.addWidget(self.range)
        row.addWidget(self.length, 1)
        row.addWidget(self.mute)
        row.addWidget(self.volume)
        row.addWidget(self.editor)
        row.addWidget(self.save)
        box.addLayout(shots)
        box.addWidget(self.strip)
        box.addLayout(row)
        for button in (self.play, self.tail, self.editor, self.save, self.mute):
            button.setFocusProxy(self.range)  # un lector de pantalla les da el foco, y Enter se perdería
        self.reset()

    @staticmethod
    def _button(slot):
        button = QPushButton(objectName="tool")
        button.setFixedSize(26, 26)
        button.setIconSize(QSize(18, 18))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def retranslate(self):
        self.length.setToolTip(translate("Launcher", "Duración del clip"))
        for widget, name in ((self.editor, translate("Launcher", "Abrir el editor, para varios fragmentos")),
                             (self.save, translate("Launcher", "Guardar el fragmento en Subclips")),
                             (self.play, translate("Launcher", "Reproducir el tramo ({}+P)").format(CTRL)),
                             (self.tail, translate("Launcher", "Reproducir los últimos 2 segundos ({}+Mayús+P)").format(CTRL)),
                             (self.mute, translate("Launcher", "Silenciar la vista previa")),
                             (self.volume, translate("Launcher", "Volumen de la vista previa: no cambia el del clip"))):
            widget.setToolTip(name)
            widget.setAccessibleName(name)

    # --- volumen ---

    def set_volume(self, value, muted):
        self.volume.blockSignals(True)
        self.volume.setValue(value)
        self.volume.blockSignals(False)
        self.muted = muted
        self.show_icons()

    def set_loudness(self, value):
        """Como mover la barra: también quita el silencio, aunque el volumen sea el mismo."""
        if self.volume.value() == value:
            self._on_volume()
        else:
            self.volume.setValue(value)

    def loudness(self) -> float:
        return 0 if self.muted else self.volume.value() / 100

    def toggle_mute(self):
        if not self.volume.value():
            self.volume.setValue(50)  # estaba a cero: quitar el silencio no haría nada
            return
        self.muted = not self.muted
        self.show_icons()
        self.volume_changed.emit()

    def _on_volume(self):
        self.muted = False
        self.show_icons()
        self.volume_changed.emit()

    def listen(self, ending=False):
        """El mismo botón que hace sonar, calla."""
        if self.sounding:
            self.silence()
            return
        if not (self.info and self.info.get("player")):
            return
        span = parse_range(self.range.text())
        start, end = span or (0, self.duration)
        if self.duration:
            end = min(end, self.duration)
        if end <= start:
            return
        self.play_requested.emit((max(start, end - 2) if ending else start, end))
        self._set_sounding(True)

    def silence(self):
        if self.sounding:
            self._set_sounding(False)
            self.play_requested.emit(None)

    def _set_sounding(self, on):
        self.sounding, self.strip.playhead = on, None
        if on:
            self.forget_asked()
        self.show_icons()
        self._refresh()

    def show_icons(self):
        if self.icons:
            self.play.setIcon(self.icons["stop" if self.sounding else "play"])
            self.tail.setIcon(self.icons["tail"])
            loud = self.loudness()
            self.mute.setIcon(self.icons["off" if not loud else "down" if loud < 0.5 else "up"])

    def ask_frames(self):
        """El fotograma exacto de cada lado que haya cambiado; mientras llega, el de la tira."""
        self._typed.stop()
        if not self.duration or self.sounding or not self.info.get("video"):
            return
        # A la derecha, lo último que entra en el clip: el corte termina justo antes del final.
        for side, at in (("start", self.start), ("end", max(self.start, self.end - 0.05))):
            if self.exact.get(side, (None,))[0] != at and self._asked.get(side) != at:
                self._asked[side] = at
                self.frame_requested.emit(side, at)

    def _on_frame(self, d):
        pixmap = QPixmap()
        if not pixmap.loadFromData(base64.b64decode(d["data"])):
            return
        if d["side"] == "play":
            if self.sounding:
                self.shots[0].setPixmap(self._fit(pixmap))
        else:
            self.exact[d["side"]] = (d["at"], pixmap)
            self._refresh()

    def _fit(self, pixmap):
        ratio = self.devicePixelRatioF()
        pixmap = pixmap.scaled(round(self.PREVIEW[0] * ratio), round(self.PREVIEW[1] * ratio),
                               Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pixmap.setDevicePixelRatio(ratio)
        return pixmap

    def forget_asked(self):
        """Al reproducir o cerrarse el reproductor, lo pendiente ya no llegará: se podrá repetir."""
        self._asked = {}

    def is_whole(self):
        return self.start <= 0 and self.end >= self.duration

    def on_player(self, d):
        if d["event"] == "frame":
            self._on_frame(d)
            return
        if d["event"] == "error":
            self._show_notes(translate("Launcher", "Sin vista previa"))
        if not self.sounding:
            return  # avisos atrasados de un tramo que ya se calló
        if d["event"] == "playing":
            self.strip.playhead = d["at"]
            self.strip.update()
        elif d["event"] in ("stopped", "error"):
            self._set_sounding(False)
            if d["event"] == "stopped":
                self.ask_frames()

    def reset(self):
        self._typed.stop()
        self.exact, self._asked = {}, {}  # lado -> (segundo, imagen), y lo último pedido
        self.play.setEnabled(False)
        self.tail.setEnabled(False)
        self.info, self.duration, self.meta, self.sheets = None, 0, None, {}
        self.start = self.end = 0
        self.wave = None
        self.set_file("")
        self.range.clear()
        self.editor.setEnabled(False)
        self._show_notes(LOADING)
        self._set_sounding(False)

    def set_file(self, path, savable=False):
        """El archivo del usuario que se recorta, o "" si es un enlace. savable: con un editor conectado Enter se lo
        envía, y hace falta otro modo de guardarlo."""
        self.title.setText(self.title.fontMetrics().elidedText(os.path.basename(path), Qt.TextElideMode.ElideMiddle, 420))
        self.title.setToolTip(path)
        self.title.setVisible(bool(path))
        self.editor.setVisible(not path)
        self.save.setVisible(bool(path) and savable)
        for shot in self.shots:
            shot.setVisible(not path or not self.info or bool(self.info["video"]))

    def _show_notes(self, text):
        self._note = text

    def on_event(self, d):
        if d["event"] == "info":
            self.info, self.duration, self.meta = d, d["duration"] or 0, d["frames"]
            self.end = self.duration
            self._show_notes(LOADING if self.meta else translate("Launcher", "Sin vista previa"))
            if self.title.toolTip() and not d["video"]:  # un audio no tiene nada que enseñar arriba
                for shot in self.shots:
                    shot.hide()
            self.editor.setEnabled(bool(d["stream"]))
            self.play.setEnabled(bool(d.get("player")))
            self.tail.setEnabled(bool(d.get("player")))
            self._on_edited()  # pudo escribir los tiempos mientras cargaba
            if self.meta and not self.range.text():
                self._typed.stop()  # con tira no hace falta despertar al reproductor todavía
        elif d["event"] == "sheet":
            pixmap = QPixmap()
            if pixmap.loadFromData(base64.b64decode(d["data"])):
                self.sheets[d["index"]] = pixmap
        elif d["event"] == "wave":
            pixmap = QPixmap()
            if pixmap.loadFromData(base64.b64decode(d["data"])):
                self.wave = pixmap
        elif d["event"] in ("end", "error"):
            waiting = d["event"] == "end" and self.info and self.info.get("video") and not self.exact
            self._show_notes(LOADING if waiting else translate("Launcher", "Sin vista previa"))
        self._refresh()

    def frame_at(self, seconds):
        """-> (hoja, recorte dentro de la hoja), o None si no hay o no ha llegado."""
        if not self.meta:
            return None
        m = self.meta
        per_sheet = m["rows"] * m["columns"]
        index = min(int(seconds * m["fps"]), max(0, int(self.duration * m["fps"]) - 1))
        sheet = self.sheets.get(index // per_sheet)
        if sheet is None:
            return None
        row, column = divmod(index % per_sheet, m["columns"])
        rect = QRectF(column * m["width"], row * m["height"], m["width"], m["height"])
        return (sheet, rect) if rect.bottom() <= sheet.height() + 1 else None

    def _on_moved(self):
        self.silence()
        self.range.setText(f"{time_text(self.start)} - {time_text(self.end)}")
        self._refresh()

    def _on_edited(self):
        self.silence()
        span = parse_range(self.range.text())
        if self.duration:
            self.start, self.end = (min(t, self.duration) for t in span) if span else (0, self.duration)
            self._typed.start()
        self._refresh()

    def _refresh(self):
        ends = (("start", self.start), ("end", max(self.start, self.end - 0.05)))
        for shot, (side, t) in zip(self.shots, ends):
            if side == "start" and self.sounding:
                continue  # ahí se está viendo el video
            at, exact = self.exact.get(side, (None, None))
            found = self.frame_at(t)
            if at == t:
                shot.setPixmap(self._fit(exact))
            elif found:
                sheet, rect = found
                shot.setPixmap(self._fit(sheet.copy(rect.toRect())))
            elif shot.pixmap().isNull() or not self.duration:
                shot.setText(self._note)
            shot.set_loading(self._note == LOADING and shot.pixmap().isNull())
        span = parse_range(self.range.text())
        self.length.setText(time_text(span[1] - span[0]) if span else "")
        self.strip.update()

    def selection(self):
        """-> ((inicio, fin), "") o (None, motivo)"""
        span = parse_range(self.range.text())
        if span is None:
            return None, translate("Launcher", "Mueve las asas o escribe 0:10 - 0:25")
        if self.duration and span[0] >= self.duration:
            return None, translate("Launcher", "El video dura {}").format(time_text(self.duration))
        if self.duration:
            span = (span[0], min(span[1], self.duration))
        return span, ""

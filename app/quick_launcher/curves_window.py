"""La ventana de curvas, abierta sobre Premiere: enseña las propiedades que están entre dos fotogramas clave bajo el cabezal y les
pone la curva elegida. No se queda con el teclado: el espacio y Ctrl+Z siguen siendo de Premiere.

Para aplicar: DowP Importer exporta la secuencia, core/quick_launcher/curves.py cambia ese archivo y DowP Presets lo trae."""
import math
import os
import time

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from core.quick_launcher import curves, masks, settings
from core.quick_launcher.curves import HIGH, LOW, ends, frames, speeds, turns, value
from core.quick_launcher.presets_log import note
from gui.widgets.mode_selector import ModeSelector
from settings_window import Switch

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
HAND, LEFT = Qt.CursorShape.PointingHandCursor, Qt.MouseButton.LeftButton
SOLID, ROUND = Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
REST = (-.15, 1.15)  # lo que se ve en Valor sin exagerar
MOTION = "AE.ADBE Motion"


def names() -> dict:
    return {"soft": translate("Launcher", "Suave"), "arrive": translate("Launcher", "Llegada suave"), "leave": translate("Launcher", "Salida suave"),
            "sharp": translate("Launcher", "Marcada"), "over": translate("Launcher", "Pasarse"), "back": translate("Launcher", "Tomar impulso"),
            "elastic": translate("Launcher", "Elástica"), "bounce": translate("Launcher", "Rebote")}


def saved_curves() -> list:
    found = settings.load().get("curvas")
    return [tuple(curve) for curve in found if isinstance(curve, list) and curves.is_valid(curve)] if isinstance(found, list) else []


class Graph(QWidget):
    """La curva, en valor o en velocidad, con sus dos asas."""
    changed = Signal()

    def __init__(self, colors):
        super().__init__()
        self.c, self.curve, self.speed = colors, curves.PRESETS[0][1], False
        self.span = self.target = REST  # de dónde a dónde se ve, en vertical
        self.held = self.over = 0       # el asa agarrada y la que está bajo el mouse: 1, 2 o ninguna
        self.free = self.flat = False   # en Velocidad, si ya se soltó de su altura; y si quedó recta
        self.setFixedHeight(280)
        self.setMouseTracking(True)
        self.setAccessibleName(translate("Launcher", "Curva"))
        self._zoom = QTimer(self, interval=16)
        self._zoom.timeout.connect(self._zoom_step)

    # --- la escala ---

    def goal(self) -> tuple:
        """Lo que tendría que verse."""
        if self.speed:
            ys = [y for _, y in speeds(self.curve)]
            low, high = min(0, *ys), max(1.5, *ys)
            return low - (high - low) * .04 * (low < 0), high
        ys = [value(self.curve, i / 80) for i in range(81)]
        if self.curve[0] == "asas":
            ys += [self.curve[2], self.curve[4]]
        low, high = min(ys), max(ys)
        room = .06 * (high - low)
        return REST[0] if low >= REST[0] else low - room, REST[1] if high <= REST[1] else high + room

    def fit(self, now=False):
        """now: sin animación. En Velocidad, al soltar, la escala solo cambia si la curva se sale o queda enana."""
        self.target, (low, high) = self.goal(), self.span
        if now:
            self.span = self.target
            self._zoom.stop()
            self.update()
            return
        if self.speed and low <= self.target[0] <= low * .4 + 1e-9 and high * .4 <= self.target[1] <= high:
            self.target = self.span
        self._zoom.start()

    def _zoom_step(self):
        self.span = tuple(s + (g - s) * .28 for s, g in zip(self.span, self.target))
        if max(abs(s - g) for s, g in zip(self.span, self.target)) < .003 * (self.target[1] - self.target[0]):
            self.span = self.target
            self._zoom.stop()
        self.update()

    def show_curve(self, curve):
        self.curve = curve
        self.fit(True)

    def set_speed(self, on):
        self.speed, self.held, self.over = on, 0, 0
        self.fit(True)

    def unit(self, span) -> float:
        """Los píxeles de todo el recorrido. En Valor, lo mismo a lo ancho que a lo alto."""
        return (self.height() - 32) / (span[1] - span[0])

    def spot(self, x, y) -> QPointF:
        across = 18 + x * (self.width() - 36) if self.speed else self.width() / 2 + (x - .5) * self.unit(self.span)
        return QPointF(across, self.height() - 16 - (y - self.span[0]) * self.unit(self.span))

    # --- el dibujo ---

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, own, accent = self.c, self.curve[0] == "asas", QColor(self.c["acento_primario"])
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 6, 6)
        painter.setClipPath(clip)
        self._paint_grid(painter)
        painter.setPen(QPen(QColor(c["borde_fuerte"]), 1, Qt.PenStyle.DashLine))
        for y in (0,) if self.speed else (0, 1):
            painter.drawLine(self.spot(0, y), self.spot(1, y))
        if self.held and self.flat:  # quedó recta: su línea se enciende
            y = 0 if self.speed else self.held - 1
            painter.setPen(QPen(accent, 1.4))
            painter.drawLine(self.spot(0, y), self.spot(1, y))
        line = speeds(self.curve) if self.speed else [(i / 160, value(self.curve, i / 160)) for i in range(161)]
        path = QPainterPath(self.spot(*line[0]))
        for point in line[1:]:
            path.lineTo(self.spot(*point))
        if own:
            painter.setPen(QPen(QColor(c["texto_medio"]), 1.4))
            for x, y, handle in zip((0, 1), ends(self.curve) if self.speed else (0, 1), self.handles()):
                painter.drawLine(self.spot(x, y), handle)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent, 2.6, SOLID, ROUND))
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["texto_principal"]))
        for mark in self._marks(line):
            painter.save()
            painter.translate(self.spot(*mark))
            painter.rotate(45)
            painter.drawRect(QRectF(-3.5, -3.5, 7, 7))
            painter.restore()
        painter.setBrush(accent)
        for n, handle in enumerate(self.handles() if own else (), 1):
            size = 7 if n in (self.held, self.over) else 5.5
            painter.drawEllipse(handle, size, size)

    def _paint_grid(self, painter):
        """Sigue a la escala: cuadros en Valor, cuartos del tiempo en Velocidad."""
        wide, high, unit, (low, top) = self.width(), self.height(), self.unit(self.span), self.span
        tall = 1.0 if self.speed else .25
        while unit * tall < 20:
            tall *= 2
        step = .25 if self.speed else tall
        first, last = (0, 1) if self.speed else (.5 - wide / 2 / unit, .5 + wide / 2 / unit)
        painter.setPen(QPen(QColor(self.c["borde_normal"]), 1))
        for k in range(math.ceil(first / step), math.floor(last / step) + 1):
            x = self.spot(k * step, 0).x()
            painter.drawLine(QPointF(x, 0), QPointF(x, high))
        for k in range(math.ceil((low - 16 / unit) / tall), math.floor((top + 16 / unit) / tall) + 1):
            y = self.spot(0, k * tall).y()
            painter.drawLine(QPointF(0, y), QPointF(wide, y))

    def _marks(self, line) -> list:
        """Dónde quedan los fotogramas clave."""
        if self.speed and self.curve[0] == "asas":
            return list(zip((0, 1), ends(self.curve)))
        xs = (0, *(turns(self.curve) if self.curve[0] != "asas" else ()), 1)
        if not self.speed:
            return [(x, value(self.curve, x)) for x in xs]
        return [(x, 0 if self.curve[0] == "rebote" else min(line, key=lambda point: abs(point[0] - x))[1]) for x in xs]

    def handles(self) -> tuple:
        _, x1, y1, x2, y2 = self.curve
        if self.speed:  # toda la influencia se dibuja en la mitad: como en After Effects, nunca se cruzan
            out, into = ends(self.curve)
            return self.spot(x1 / 2, out), self.spot((1 + x2) / 2, into)
        return self.spot(x1, y1), self.spot(x2, y2)

    # --- el mouse ---

    def near(self, at) -> int:
        if self.curve[0] != "asas":
            return 0
        far = [(handle - at).manhattanLength() for handle in self.handles()]
        return far.index(min(far)) + 1 if min(far) < 22 else 0

    def put(self, n, x, y):
        points = list(self.curve)
        points[n * 2 - 1:n * 2 + 1] = x, y
        self.curve = tuple(points)

    def mousePressEvent(self, event):
        self.held, self.free, self.flat = self.near(event.position()) if event.button() == LEFT else 0, False, False
        if self.held:
            self._zoom.stop()
            self._grab, self._anchor = self.handles()[self.held - 1] - event.position(), event.position()
            self._from, self._height = self.span, ends(self.curve)[self.held - 1]
        self.update()

    def mouseReleaseEvent(self, _):
        if self.held:
            self.held, self.flat = 0, False
            self.fit()

    def mouseDoubleClickEvent(self, event):
        """Un asa: recta, sin cambiar su influencia."""
        n = self.near(event.position())
        if n:
            self.put(n, self.curve[n * 2 - 1], n - 1)
            self.held = 0
            self.fit()
            self.changed.emit()

    def leaveEvent(self, _):
        self.over = 0
        self.update()

    def mouseMoveEvent(self, event):
        if self.held:
            self._drag_speed(event) if self.speed else self._drag_value(event)
            self.changed.emit()
        else:
            self.over = self.near(event.position())
            self.setCursor(HAND if self.over else Qt.CursorShape.ArrowCursor)
        self.update()

    def _drag_value(self, event):
        at, (low, high), n = event.position() + self._grab, self._from, self.held
        unit, tall = self.unit(self._from), self.height()
        beyond = min(at.y() - 8, 0) + max(at.y() - tall + 8, 0)  # fuera de la gráfica cuenta el cuádruple: se exagera sin cruzar la pantalla
        y = low + (tall - 16 - at.y() - 3 * beyond) / unit
        self.flat = abs(y - n + 1) * unit < 8
        y = n - 1 if self.flat else min(max(y, LOW), HIGH)
        self.put(n, min(max(.5 + (at.x() - self.width() / 2) / unit, .01), .99), y)
        a, b = self.goal()
        self.span = min(a, low), max(b, high)  # se aleja mientras se exagera

    def _drag_speed(self, event):
        """De lado, la altura no cambia nada. Se suelta al ir claramente arriba o abajo; con Mayús, nunca."""
        n, at, (low, high) = self.held, event.position(), self._from
        if not self.free:
            if abs(at.x() - self._anchor.x()) > 24:
                self._anchor = at
            if abs(at.y() - self._anchor.y()) > 12 and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.free = True
                self._grab.setY(self.spot(0, self._height).y() - at.y())  # sigue desde donde estaba, sin saltar
        at = at + self._grab
        x = (at.x() - 18) / (self.width() - 36) * 2 - (n == 2)
        reach, rate = min(max(x if n == 1 else 1 - x, .01), .99), self._height
        if self.free:
            rate = low + (self.height() - 16 - at.y()) / self.unit(self._from)
            rate = 0 if abs(at.y() - self.spot(0, 0).y()) < 11 else min(max(rate, LOW / reach), HIGH / reach)
        elif rate:  # si no da más, para el largo, no la altura
            reach = max(min(reach, (HIGH if rate > 0 else LOW) / rate), .01)
        self.flat = rate == 0
        self.put(n, reach, rate * reach) if n == 1 else self.put(n, 1 - reach, 1 - rate * reach)
        if self.free:
            self.span = min(low, rate), max(high, rate)


class Thumb(QPushButton):
    def __init__(self, colors, name, curve, own):
        super().__init__()
        self.c, self.curve, self.own = colors, curve, own  # own: la guardó el usuario
        self.setFixedSize(46, 38)
        self.setCheckable(True)
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setCursor(HAND)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, on, over = self.c, self.isChecked(), self.underMouse()
        painter.setPen(QColor(c["acento_primario"] if on else c["borde_fuerte" if over else "borde_normal"]))
        painter.setBrush(QColor(c["fondo_elemento"]))
        painter.drawRoundedRect(QRectF(.5, .5, 45, 37), 5, 5)
        ys = [value(self.curve, i / 50) for i in range(51)]
        low, high = min(ys), max(ys)
        size = min(18, 28 / (high - low))
        base = 33 + low * size
        if high * size < 22:
            base = min(28, base)
        points = [QPointF(9 + i / 50 * 28, base - y * size) for i, y in enumerate(ys)]
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(c["texto_activo" if on or over else "texto_medio"]), 1.7))
        painter.drawPath(path)


class Preview(QWidget):
    """Una bolita que recorre la curva: sale de una marca, llega a la otra, y si se pasa, se ve cuánto."""
    PLAY, HOLD = 1.45, .35  # segundos de recorrido, y de pausa en cada punta

    def __init__(self, colors, graph):
        super().__init__()
        self.c, self.graph, self._known, self._start = colors, graph, None, time.perf_counter()
        self.setFixedHeight(22)
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self.update)

    def showEvent(self, _):
        self._timer.start()

    def hideEvent(self, _):
        self._timer.stop()

    def place(self) -> tuple:
        """(inicio, ancho del recorrido, borde izquierdo, borde derecho), con todo dentro."""
        if self._known != self.graph.curve:
            self._known = self.graph.curve
            ys = [value(self._known, i / 200) for i in range(201)]
            self._low, self._high = min(ys), max(ys)
        wide = self.width()
        size = min(wide * .68, (wide - 22) / (self._high - self._low))
        zero = wide / 2 - size * (self._low + self._high) / 2
        return zero, size, zero + size * self._low, zero + size * self._high

    def ball(self, part) -> float:
        zero, size, *_ = self.place()
        return zero + size * value(self.graph.curve, min(max(part, 0), 1))

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        zero, size, left, right = self.place()
        part = ((time.perf_counter() - self._start) % (self.PLAY + 2 * self.HOLD) - self.HOLD) / self.PLAY
        painter.setPen(QPen(QColor(self.c["borde_normal"]), 2, SOLID, ROUND))
        painter.drawLine(QPointF(left, 11), QPointF(right, 11))
        painter.setPen(QPen(QColor(self.c["borde_fuerte"]), 2, SOLID, ROUND))
        painter.drawLine(QPointF(zero, 11), QPointF(zero + size, 11))
        for x in (zero, zero + size):
            painter.drawLine(QPointF(x, 6), QPointF(x, 16))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.c["acento_primario"]))
        painter.drawEllipse(QPointF(self.ball(part), 11), 7, 7)


class CurvesWindow(QWidget):
    WATCH = 250   # cada cuánto se mira dónde está el cabezal: a Premiere le cuesta unos 4 ms
    LATE = 30000  # sin respuesta al aplicar

    def __init__(self, bar, icon, comma=True):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)  # nunca es la ventana activa
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(translate("Launcher", "Curvas"))
        self._bar, self._link, self._comma, self.c = bar, bar.link, comma, bar.colors
        self._state, self._made = {}, curves.Made()  # lo último que contó Premiere, y lo que añadió cada curva
        self._found, self._lines, self._shown, self._off = [], {}, None, set()  # _off: las propiedades que no se quieren
        self._asked, self._asked_at = 0, 0.0  # el pedido del cabezal que está en camino
        self._masks, self._masks_in, self._mark = {}, None, None  # las de la secuencia (ver masks.py), cuál es, y por dónde iba Premiere
        self._scan, self._scan_after, self._still = None, 0.0, None  # la lectura en marcha, cuándo toca otra, y dónde estaba el cabezal
        self._job, self._opened_at = None, time.monotonic()  # lo que se está aplicando
        self._watch = QTimer(self, interval=self.WATCH)
        self._watch.timeout.connect(self._look)
        self._late = QTimer(self, singleShot=True, interval=self.LATE)
        self._late.timeout.connect(lambda: self._end(translate("Launcher", "Premiere no contestó")))
        self._message = QTimer(self, singleShot=True, interval=3500)
        self._message.timeout.connect(self._fill)
        self._build(icon)
        self._link.answered.connect(self._on_answer)
        self._link.changed.connect(self._on_link)
        bar.worked.connect(self._on_worked)
        self._watch.start()
        self._look()

    # --- lo que se ve ---

    def _build(self, icon):
        c = self.c
        box = f"background: {c['fondo_principal']}; border: 1px solid {c['borde_normal']}; border-radius: 7px;"
        self.setStyleSheet(self._bar.styleSheet() + f"""
            QCheckBox {{ spacing: 8px; }}
            QCheckBox:disabled, #hint:disabled {{ color: {c['borde_fuerte']}; }}
            QCheckBox::indicator {{ width: 13px; height: 13px; border-radius: 4px; border: 1px solid {c['borde_fuerte']}; background: {c['fondo_elemento']}; }}
            QCheckBox::indicator:checked {{ background: {c['acento_primario']}; border-color: {c['acento_primario']}; }}
            QCheckBox::indicator:checked:disabled {{ background: {c['borde_fuerte']}; border-color: {c['borde_fuerte']}; }}
            #curveList, #curveFrame {{ {box} }}
            #modeSelectorContainer {{ background: {c['fondo_elemento']}; border: none; border-bottom: 1px solid {c['borde_normal']};
                border-top-left-radius: 6px; border-top-right-radius: 6px; }}
            #modeIndicator {{ background: {c['boton_secundario_fondo']}; border-radius: 6px; }}
            #modeButton {{ background: transparent; border: none; font-weight: bold; color: {c['texto_principal']}; }}
            #modeButton[active="true"] {{ color: {c['boton_secundario_texto']}; }}""")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
        panel = QFrame(objectName="panel")
        panel.setFixedWidth(348)
        outer.addWidget(panel)
        column = QVBoxLayout(panel)
        column.setContentsMargins(12, 8, 12, 12)
        column.setSpacing(9)

        top = QHBoxLayout()
        title = QLabel(translate("Launcher", "Curvas"))
        title.setStyleSheet("font-weight: bold;")
        top.addWidget(title, 1)
        top.addWidget(self._button(icon("close.svg"), translate("Launcher", "Cerrar"), self.close, 26, 26))
        column.addLayout(top)

        self._list = QFrame(objectName="curveList")
        self._rows = QGridLayout(self._list)
        self._rows.setContentsMargins(10, 7, 10, 7)
        self._rows.setVerticalSpacing(5)
        self._rows.setHorizontalSpacing(10)
        self._rows.setColumnStretch(0, 1)
        column.addWidget(self._list)

        # Solo se ven cuando lo marcado los necesita.
        Switch.colors = c
        self._simulate = self._switch(translate("Launcher", "Simular con fotogramas"), "curvas_simular", True,
                                      translate("Launcher", "Para lo que Premiere no puede curvar"))
        self._straight = self._switch(translate("Launcher", "Recorrido recto"), "curvas_recto", False,
                                      translate("Launcher", "Interpolación espacial lineal en este tramo"))
        column.addWidget(self._simulate)
        column.addWidget(self._straight)

        # El selector de DowP, pegado a la gráfica: un solo cuadro con su barra arriba.
        self.graph = Graph(c)
        self.graph.changed.connect(self._touched)
        self.modes = ModeSelector(labels=[translate("Launcher", "Valor"), translate("Launcher", "Velocidad")])
        for button in self.modes.buttons:
            button.setCursor(HAND)
        self.modes.mode_changed.connect(lambda _: self.graph.set_speed(self.modes.buttons[1].isChecked()))
        frame = QFrame(objectName="curveFrame")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(1, 1, 1, 1)
        inside.setSpacing(0)
        inside.addWidget(self.modes)
        inside.addWidget(self.graph)
        column.addWidget(frame)
        self.preview = Preview(c, self.graph)
        column.addWidget(self.preview)

        self._thumbs = QGridLayout()
        self._thumbs.setSpacing(7)
        self._group = QButtonGroup(self)
        self._keep = self._button(icon("add.svg"), translate("Launcher", "Guardar esta curva"), self._save_curve, 46, 38)
        column.addLayout(self._thumbs)

        self._knobs = QWidget()
        grid = QGridLayout(self._knobs)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        self.force, self.times = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
        self.force.setRange(0, 100)
        self.times.setRange(1, 6)
        for n, (text, slider) in enumerate(((translate("Launcher", "Fuerza"), self.force), (translate("Launcher", "Rebotes"), self.times))):
            grid.addWidget(QLabel(text), n, 0)
            grid.addWidget(slider, n, 1)
            slider.setAccessibleName(text)
            slider.valueChanged.connect(self._on_knob)
        column.addWidget(self._knobs)

        low = QHBoxLayout()
        self._note = QLabel(objectName="hint")
        self.go = QPushButton(translate("Launcher", "Aplicar"), objectName="go")
        self.go.setStyleSheet("padding: 0 18px; font-weight: bold;")
        self.go.setFixedHeight(28)
        self.go.setCursor(HAND)
        self.go.clicked.connect(self.apply)
        low.addWidget(self._note, 1)
        low.addWidget(self.go)
        column.addLayout(low)

        titles = names()
        for key, curve in curves.PRESETS:
            self._add_thumb(titles[key], curve)
        for curve in saved_curves():
            self._add_thumb(translate("Launcher", "Mi curva"), curve, own=True)
        self._place_thumbs()
        last = settings.load().get("curva")
        last = tuple(last) if isinstance(last, list) and curves.is_valid(last) else curves.PRESETS[0][1]
        self._show_curve(last)

    def _switch(self, text, key, on, hint):
        switch = Switch(text)
        kept = settings.load().get(key)
        switch.setChecked(kept if isinstance(kept, bool) else on)
        switch.setToolTip(hint)
        switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        switch.toggled.connect(lambda now: (settings.save(key, now), self._fill()))
        return switch

    @staticmethod
    def _button(icon, name, slot, wide, high):
        button = QPushButton(objectName="tool")
        button.setFixedSize(wide, high)
        button.setIcon(icon)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setCursor(HAND)
        button.clicked.connect(lambda: slot())
        return button

    def place(self):
        """Donde se dejó, si sigue habiendo una pantalla ahí; si no, a la derecha de la del cursor."""
        self.adjustSize()
        kept = settings.load().get("curvas_lugar")
        spot = QPoint(*kept) if isinstance(kept, list) and len(kept) == 2 and all(type(n) is int for n in kept) else None
        screen = QGuiApplication.screenAt(spot + QPoint(self.width() // 2, 20)) if spot else None
        if screen:
            area = screen.availableGeometry()
            self.move(spot.x(), max(area.top(), min(spot.y(), area.bottom() - 60)))
            return
        area = (QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(area.right() - self.width() - 50, area.top() + 60)

    # --- las curvas ---

    def _add_thumb(self, name, curve, own=False):
        thumb = Thumb(self.c, name, curve, own)
        self._group.addButton(thumb)
        thumb.clicked.connect(lambda: self._show_curve(thumb.curve))
        if own:
            thumb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            thumb.customContextMenuRequested.connect(lambda at: self._thumb_menu(thumb, at))
        return thumb

    def _place_thumbs(self):
        for n, widget in enumerate((*self._group.buttons(), self._keep)):
            self._thumbs.addWidget(widget, n // 6, n % 6)

    def _thumb_menu(self, thumb, at):
        menu = QMenu(self)
        menu.addAction(translate("Launcher", "Quitar"), lambda: self._drop_curve(thumb))
        menu.exec(thumb.mapToGlobal(at))
        menu.deleteLater()

    def _save_curve(self):
        if any(thumb.curve == self.graph.curve for thumb in self._group.buttons()):
            return  # ya está
        self._add_thumb(translate("Launcher", "Mi curva"), self.graph.curve, own=True).setChecked(True)
        self._place_thumbs()
        self._write_curves()

    def _drop_curve(self, thumb):
        self._group.removeButton(thumb)
        self._thumbs.removeWidget(thumb)
        thumb.hide()
        thumb.deleteLater()
        self._place_thumbs()
        self._write_curves()

    def _write_curves(self):
        settings.save("curvas", [list(thumb.curve) for thumb in self._group.buttons() if thumb.own] or None)

    def _show_curve(self, curve):
        self.graph.show_curve(curve)
        special = curve[0] != "asas"
        self._knobs.setVisible(special)
        if special:
            for slider, number in ((self.force, round(curve[1] * 100)), (self.times, curve[2])):
                slider.blockSignals(True)
                slider.setValue(number)
                slider.blockSignals(False)
        self._touched()

    def _on_knob(self):
        self.graph.curve = (self.graph.curve[0], self.force.value() / 100, self.times.value())
        self.graph.fit()
        self._touched()

    def _touched(self):
        """Cambió la curva: se marca la miniatura que sea igual, si hay."""
        self._group.setExclusive(False)
        for thumb in self._group.buttons():
            thumb.setChecked(thumb.curve == self.graph.curve)
        self._group.setExclusive(True)
        self._fill()

    # --- lo que hay bajo el cabezal ---

    def _look(self):
        if self._job or self._asked and time.monotonic() - self._asked_at < 5:
            return
        if not self._link.presets:
            self._fill()  # el aviso cambia si tarda en conectar
            return
        self._asked, self._asked_at = self._link.ask_effects("curves"), time.monotonic()

    def _on_link(self):
        if not self._link.presets:
            self._state, self._asked, self._found = {}, 0, []
            self._masks, self._mark, self._scan = {}, None, None
            if self._job:
                self._end(translate("Launcher", "Se cortó la conexión con Premiere"))
            self._fill()
        elif not self._state:
            self._look()

    def _problem(self) -> str:
        """Por qué no hay propiedades que enseñar."""
        if not self._link.presets:
            return (translate("Launcher", "Conectando con Premiere…") if time.monotonic() - self._opened_at < 6
                    else translate("Launcher", "Abre DowP y luego reinicia Premiere"))
        error = self._state.get("error")
        if error == "panel":
            return translate("Launcher", "Reinicia Premiere para actualizar DowP Presets")
        if error == "sequence":
            return translate("Launcher", "Abre una secuencia en Premiere")
        return translate("Launcher", "Pon el cabezal entre dos fotogramas clave")

    def _span(self, row) -> str:
        """"120 a 80   1,3 s"."""
        def number(n):
            text = "−∞" if n == -math.inf else f"{n:.1f}".removesuffix(".0")
            return "0" if text == "-0" else text
        first, last = row["values"] or (None, None)  # de un color no se saben
        text = ""
        if row.get("sound"):  # las demás de audio van de 0 a 1: no dice nada
            levels = curves.decibels(row)
            text = translate("Launcher", "{0} a {1}").format(*map(number, levels)) + " dB" if levels else ""
        elif first is None:
            pass
        elif not isinstance(first, list):
            text = translate("Launcher", "{0} a {1}").format(number(first), number(last))
        elif row["match"] == MOTION and row.get("mask") is None:  # las demás no siempre van en el tamaño de la secuencia
            text = translate("Launcher", "{0} a {1}").format(*(" : ".join(f"{n * side:.0f}" for n, side in zip(point, self._state["size"]))
                                                              for point in (first, last)))
        seconds = (int(row["to"]) - int(row["from"])) / curves.SECOND / row.get("speed", 1)
        text += f"   {seconds:.1f} s" if seconds >= .1 else f"   {seconds:.2f} s"
        text = text.strip()
        return text.replace(".", ",") if self._comma else text

    @staticmethod
    def _kind(row) -> tuple:
        """La propiedad, sea del clip que sea: así se recuerda lo que no se quiere."""
        return row["match"], row["nth"], row["param"], row.get("mask")

    def _fill(self):
        rows = [] if not self._link.presets else self._found
        shown = [(curves.place(row), row["label"], row["effect"]) for row in rows]
        if shown != self._shown or not rows:
            self._rebuild(rows)
            self._shown = shown
        wanted = [row for row in rows if self._kind(row) not in self._off]
        self._simulate.setVisible(any(curves.simulated(row, self.graph.curve) for row in wanted))
        self._straight.setVisible(any(map(curves.is_point, wanted)))
        for n, (row, info) in enumerate(zip(rows, self._lines)):
            info.setText(self._span(row))
            for widget in (info, self._rows.itemAtPosition(n, 0).widget()):
                widget.setEnabled(not self._skipped(row))
        chosen = self._chosen()
        self.go.setEnabled(bool(chosen) and not self._job)
        if self._job or self._message_on():
            return
        counts = sorted({frames(self.graph.curve, curves.is_point(row), bool(row.get("color"))) for row in chosen})
        if not counts:
            self._note.setText("")
        elif counts[0] == counts[-1]:
            self._note.setText(translate("Launcher", "{} fotogramas").format(counts[0]))
        else:
            self._note.setText(translate("Launcher", "{0} a {1} fotogramas").format(counts[0], counts[-1]))

    def _rebuild(self, rows):
        self._lines = []
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        labels = [row["label"] for row in rows]
        for n, row in enumerate(rows):
            name = row["label"] if labels.count(row["label"]) == 1 and row.get("mask") is None else f"{row['label']} · {row['effect']}"
            box, info = QCheckBox(), QLabel(objectName="hint")
            box.setText(self.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, max(130, 270 - self.fontMetrics().horizontalAdvance(self._span(row)))).replace("&", "&&"))
            box.setToolTip(f"{row['effect']}: {row['label']}")
            box.setAccessibleName(name)
            box.setChecked(self._kind(row) not in self._off)
            box.setCursor(HAND)
            box.toggled.connect(lambda on, kind=self._kind(row): self._want(kind, on))
            self._rows.addWidget(box, n, 0)
            self._rows.addWidget(info, n, 1)
            self._lines.append(info)
        if not rows:
            text = QLabel(self._problem(), objectName="hint")
            text.setWordWrap(True)
            self._rows.addWidget(text, 0, 0, 1, 2)

    # --- las máscaras ---

    def _with_masks(self, d) -> list:
        """Las propiedades que cuenta el panel, con las de las máscaras. Sin nada seleccionado, las del primer clip que tenga."""
        rows = d.get("rows") or []
        found = self._masks if self._masks_in == d.get("sequence") else {}
        places, all_rows = d.get("places") or (), []
        for place in places:
            here = [row for row in rows if (row["track"], str(row["start"]), bool(row.get("sound"))) == (place["track"], str(place["start"]), bool(place.get("sound")))] + masks.rows(found, place)
            all_rows += here
            if here and not d.get("chosen"):
                break
        return [self._made.join(d["sequence"], row) for row in (all_rows if places else rows)]

    def _read_masks(self, d):
        """Vuelve a leerlas si se hizo algo en Premiere. Con el cabezal quieto: exportar corta un instante la reproducción."""
        now, still = time.monotonic(), d.get("places")
        moved, self._still = still != self._still, still
        if self._scan and now - self._scan["at"] > 10:
            self._scan = None
        if self._job or self._scan or moved or not still or now < self._scan_after or self._link.effects != 2:
            return
        self._scan = {"path": masks.export_path(), "sequence": d["sequence"], "at": now}
        self._scan["number"] = self._link.ask_effects("export", path=self._scan["path"], seen=self._mark)

    def _on_masks_exported(self, d):
        scan, self._scan_after = self._scan, time.monotonic() + .4
        if not d.get("exported") or "mark" not in d:  # nada nuevo, no se pudo, o un panel de antes: no sabe si algo cambió
            self._scan = None
            if not d.get("same"):
                self._scan_after += 10
            self._remove(scan["path"])
            return
        scan["mark"] = d["mark"]

        def read():
            try:
                return scan, masks.read(scan["path"], scan["sequence"])
            finally:
                self._remove(scan["path"])
        self._bar._work("masks", read)

    def _on_masks(self, result):
        scan, self._scan = self._scan, None
        now = time.monotonic()
        # En un proyecto enorme cuesta más: que no se le vaya el tiempo en esto.
        self._scan_after = now + max(.4, 10 * (now - scan["at"]))
        if not result:
            self._scan_after += 10
            return
        self._masks, self._masks_in, self._mark = result[1], scan["sequence"], scan["mark"] or None
        if self._state.get("sequence") == self._masks_in and not self._job:
            self._found = self._with_masks(self._state)
            self._fill()

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass  # aún en uso, o no llegó a crearse: se borra la próxima vez

    def _want(self, kind, on):
        (self._off.discard if on else self._off.add)(kind)
        self._fill()

    def _chosen(self) -> list:
        return [row for row in self._found if self._kind(row) not in self._off and not self._skipped(row)] if self._link.presets else []

    def _skipped(self, row) -> bool:
        """No admite la curva elegida, y no se quiere imitar con fotogramas."""
        return not self._simulate.isChecked() and curves.simulated(row, self.graph.curve)

    # --- aplicar ---

    def _message_on(self) -> bool:
        return self._message.isActive()

    def _say(self, text):
        self._note.setText(self._note.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 210))
        self._note.setToolTip(text)
        self._message.start()

    def apply(self):
        rows = self._chosen()
        if self._job or not rows:
            return
        if self._link.effects != 2:
            self._say(translate("Launcher", "Actualiza DowP Importer desde DowP") if self._link.effects == 1
                      else translate("Launcher", "Abre el panel DowP Importer"))
            return
        self._job = {"rows": rows, "curve": self.graph.curve, "path": curves.export_path(), "step": "export", "at": time.monotonic(),
                     "sequence": self._state["sequence"], "frame": int(self._state["frame"]), "straight": self._straight.isChecked(),
                     "places": self._state.get("places") or ()}
        self._message.stop()
        self._note.setText(translate("Launcher", "Aplicando…"))
        self._note.setToolTip("")
        self.go.setEnabled(False)
        self._late.start()
        self._job["number"] = self._link.ask_effects("export", path=self._job["path"])

    def _on_answer(self, number, d):
        job = self._job
        if number == self._asked:
            self._asked = 0
            self._state = d
            self._found = self._with_masks(d) if d.get("sequence") else []
            self._fill()
            self._read_masks(d)
        elif self._scan and number == self._scan.get("number"):
            self._on_masks_exported(d)
        elif job and number == job.get("number"):
            if job["step"] == "export":
                self._on_exported(d)
            elif d.get("error"):
                self._fail(d["error"], d)
            else:
                self._made.keep(job["sequence"], job["rows"], job["added"])
                settings.save("curva", list(job["curve"]))
                note(f"Curva {job['curve']}: {len(job['rows'])} propiedades en {time.monotonic() - job['at']:.1f} s")
                self._end(translate("Launcher", "Aplicado"))

    def _on_exported(self, d):
        job = self._job
        if not d.get("exported"):  # un panel de antes contesta otra cosa
            self._fail(d.get("error") or "old", d)
            return
        job["step"] = "edit"

        def edit():
            try:
                if any(row.get("mask") is not None for row in job["rows"]):
                    job["rows"] = self._fresh(job)
                return job, curves.edit(job["path"], job["rows"], job["curve"], job["frame"], job["straight"])
            except curves.Problem as e:
                return job, str(e)
        self._bar._work("curve", edit)

    def _fresh(self, job) -> list:
        """Las filas de las máscaras, tal como están en lo que se acaba de exportar: las de la ventana pueden ser de hace un momento."""
        found = masks.read(job["path"], job["sequence"])
        now = [self._made.join(job["sequence"], row) for place in job["places"] for row in masks.rows(found, place)]
        now = {curves.place(row): row for row in now}
        if any(row.get("mask") is not None and curves.place(row) not in now for row in job["rows"]):
            raise curves.Problem("changed")
        return [now.get(curves.place(row), row) for row in job["rows"]]

    def _on_worked(self, what, result):
        if what == "masks" and self._scan and (not result or result[0] is self._scan):
            self._on_masks(result)
            return
        if what != "curve" or not self._job or result and result[0] is not self._job:
            return
        if not result or isinstance(result[1], str):
            self._fail(result[1] if result else "apply", {})
            return
        job = self._job
        carrier, job["added"] = result[1]
        job["step"] = "curve"
        rows = [{key: row.get(key) for key in ("track", "start", "match", "nth", "param", "sound")} for row in job["rows"]]
        job["number"] = self._link.ask_effects("curve", path=job["path"], carrier=carrier, rows=rows, sequence=job["sequence"],
                                               title=translate("Launcher", "DowP: curva"))

    def _fail(self, problem, d):
        note(f"Curva {self._job['curve']}, {self._job['step']}: ERROR {problem}" + "".join(f" · {key}: {d[key]}" for key in ("steps", "detail") if d.get(key)))
        self._end({"changed": translate("Launcher", "Algo cambió: vuelve a intentarlo"),
                   "kind": translate("Launcher", "Esa propiedad no admite curvas"),
                   "short": translate("Launcher", "Muy pocos fotogramas para esa curva"),
                   "sequence": translate("Launcher", "Abre una secuencia en Premiere"),
                   "busy": translate("Launcher", "Premiere está ocupado"),
                   "old": translate("Launcher", "Cierra y abre el panel DowP Importer"),
                   "panel": translate("Launcher", "Abre el panel DowP Importer")}.get(problem, translate("Launcher", "Premiere no pudo aplicarla")))

    def _end(self, text):
        job, self._job = self._job, None
        self._late.stop()
        if job:
            self._remove(job["path"])
        self._say(text)
        self._fill()
        self._look()

    # --- la ventana ---

    def mousePressEvent(self, event):
        if event.button() == LEFT and event.position().y() < 40 and self.windowHandle():
            self.windowHandle().startSystemMove()

    def closeEvent(self, event):
        self._watch.stop()
        self._link.answered.disconnect(self._on_answer)
        self._link.changed.disconnect(self._on_link)
        self._bar.worked.disconnect(self._on_worked)
        settings.save("curvas_lugar", [self.x(), self.y()])
        super().closeEvent(event)

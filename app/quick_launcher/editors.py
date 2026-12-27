"""Los editores conectados a DowP, flotando sobre la barra. Copian los tres estados de DowP: apagado
(cerrado; un clic lo abre), encendido (abierto; un clic lo conecta) y con línea verde (conectado: ahí
llegan las descargas; un clic lo desconecta). La luz enciende o apaga el envío automático."""
import json
import os

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from core.utils.paths import get_src_dir
from downloads import start_editors

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
LINK_NAME = os.environ.get("DOWP_EDITOR_LINK") or "com.dowp.app.editor_link"  # el de editor_link.py
DOWP_OPEN = "com.dowp.app.single_instance"  # el candado de DowP: responde si su ventana está abierta


class EditorClient(QObject):
    """Habla con DowP si está abierto; si no, con un proceso suyo sin ventana, que lanza él mismo."""
    changed = Signal()
    said = Signal(str)
    sent = Signal(int, bool, str, bool)
    collected = Signal(int, bool)
    answered = Signal(int, dict)  # a ask_effects()

    def __init__(self, log_path, parent=None):
        super().__init__(parent)
        self.editors, self.auto = [], True
        self.effects = 0  # los de Premiere: 0 sin panel, 1 panel anterior, 2 listo
        self.presets = False  # si está DowP Presets, el panel que los aplica
        self._log_path, self._wanted, self._launched, self._data, self._last_id = log_path, False, 0, b"", 0
        self._waiting = []  # cambios de colecciones pedidos antes de estar conectado
        self._retry = QTimer(self, singleShot=True)
        self._retry.timeout.connect(self._connect)
        self._socket, self._probe = QLocalSocket(self), QLocalSocket(self)
        self._socket.connected.connect(self._on_connected)
        self._socket.readyRead.connect(self._on_data)
        self._socket.disconnected.connect(self._on_lost)
        self._socket.errorOccurred.connect(self._on_error)
        self._probe.connected.connect(self._on_dowp_open)
        self._probe.errorOccurred.connect(self._on_dowp_closed)

    def want(self, on):
        if on and self._wanted:
            return  # ya conectado, o en ello
        self._wanted = on
        if on:
            self._launched = 0
            self._connect()
        else:
            self._retry.stop()
            self._probe.abort()
            self._socket.abort()

    def _connect(self):
        if self._wanted and self._socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._data = b""
            self._socket.connectToServer(LINK_NAME)

    def _on_connected(self):
        self._retry.stop()
        self._launched = 0
        waiting, self._waiting = self._waiting, []
        for order in waiting:
            self._tell(**order)

    def _on_error(self, _):
        # Si se cortó estando conectado, _on_lost ya se encarga.
        if self._wanted and not self._retry.isActive() and self._socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._probe.abort()
            self._probe.connectToServer(DOWP_OPEN)

    def _on_dowp_open(self):
        self._probe.abort()
        self._retry.start(1500)  # arrancando, o una versión sin este canal: el puerto es suyo

    def _on_dowp_closed(self, _):
        if not self._wanted:
            return
        self._launched += 1
        if self._launched == 1:
            start_editors(self._log_path)
        self._retry.start(300 if self._launched < 60 else 5000)

    def _on_lost(self):
        self.editors, self.effects, self.presets = [], 0, False
        self.changed.emit()
        if self._wanted:
            self._retry.start(700)

    def _on_data(self):
        *lines, self._data = (self._data + self._socket.readAll().data()).split(b"\n")
        for line in lines:
            d = json.loads(line)
            if "editors" in d:
                self.editors, self.auto, self.effects = d["editors"], d["auto"], d.get("effects", 0)
                self.presets = d.get("presets", False)
                self.changed.emit()
            elif "say" in d:
                self.said.emit(d["say"])
            elif "sent" in d:
                self.sent.emit(d["sent"], d["ok"], d["editor"], d.get("rejected", False))
            elif "collected" in d:
                self.collected.emit(d["collected"], d["ok"])
            elif "answer" in d:
                self.answered.emit(d["answer"], d)

    def linked(self) -> str:
        """El nombre del editor conectado, o nada."""
        return next((e["name"] for e in self.editors if e["state"] == 3), "")

    def send_own(self, path) -> int:
        """Un medio elegido a mano. -> número del envío, o 0 si no hay a quién"""
        if not self.linked():
            return 0
        self._last_id += 1
        self._tell(send=path, own=True, id=self._last_id)
        return self._last_id

    def send_span(self, path, span, name) -> int:
        """Un tramo de un archivo, marcado sobre el original: no se crea ninguno. -> como send_own"""
        if not self.linked():
            return 0
        self._last_id += 1
        self._tell(send=path, own=True, span=list(span), name=name, id=self._last_id)
        return self._last_id

    def ask_effects(self, what, **more) -> int:
        """"list", "count" o "apply" (con kind y name, y side y alone si es una transición), al panel de Premiere. No necesita que esté conectado.
        "targets" y "preset", a DowP Presets (ver editor_link.py)."""
        self._last_id += 1
        self._tell(effects=what, id=self._last_id, **more)
        return self._last_id

    def collect(self, name, path, on) -> int:
        """Pone o quita el archivo de una colección del Gestor de Medios. Lo hace quien esté al otro lado; si aún
        está arrancando, en cuanto conteste."""
        self._last_id += 1
        order = {"collect": name, "path": path, "on": on, "id": self._last_id}
        if self._socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            self._tell(**order)
        else:
            self._waiting.append(order)
        return self._last_id

    def _tell(self, **order):
        if self._socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            self._socket.write((json.dumps(order) + "\n").encode("utf-8"))
            self._socket.flush()

    def click(self, editor):
        self._tell(click=editor)

    def set_auto(self, on):
        self._tell(auto=on)

    def in_use(self) -> bool:
        return any(e["state"] >= 2 for e in self.editors)

    def vegas_linked(self) -> bool:
        return any(e["id"] == "vegas" and e["state"] == 3 for e in self.editors)

    def send(self, path, mode) -> int:
        """Manda el archivo al editor conectado. -> número del envío, o 0 si no hay a quién"""
        if not (self.auto and any(e["state"] == 3 for e in self.editors)):
            return 0
        self._last_id += 1
        self._tell(send=path, mode=mode, id=self._last_id)
        return self._last_id


class _Spot(QWidget):
    """Una zona que se puede pulsar aunque el dibujo tenga huecos."""
    clicked = Signal()

    def __init__(self, width):
        super().__init__()
        self.setFixedSize(width, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def start(self) -> QPainter:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))  # donde todo es transparente, Windows deja pasar el clic
        return painter


class Light(_Spot):
    COLORS = {"off": ("#ff4d4d", QT_TRANSLATE_NOOP("Launcher", "Envío automático apagado")), "linked": ("#00e676", QT_TRANSLATE_NOOP("Launcher", "Las descargas se envían al editor")),
              "open": ("#f1c40f", QT_TRANSLATE_NOOP("Launcher", "Hay un editor abierto, sin conectar")), "none": ("#707070", QT_TRANSLATE_NOOP("Launcher", "Ningún editor abierto"))}

    def __init__(self):
        super().__init__(20)
        self.state = "none"

    def show_state(self, state):
        self.state = state
        self.setToolTip(self.COLORS[state][1])
        self.setAccessibleName(self.COLORS[state][1])
        self.update()

    def paintEvent(self, _):
        painter, color, center = self.start(), QColor(self.COLORS[self.state][0]), QPointF(10, 16.5)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.state != "none":
            glow = QRadialGradient(center, 8)
            for stop, alpha in ((0, 95), (0.65, 95), (1, 0)):
                glow.setColorAt(stop, QColor(color.red(), color.green(), color.blue(), alpha))
            painter.setBrush(glow)
            painter.drawEllipse(center, 8, 8)
        painter.setBrush(color)
        painter.drawEllipse(center, 4, 4)


class EditorIcon(_Spot):
    TIPS = {1: QT_TRANSLATE_NOOP("Launcher", "{} · clic para abrirlo"), 2: QT_TRANSLATE_NOOP("Launcher", "{} · clic para conectarlo"), 3: QT_TRANSLATE_NOOP("Launcher", "{} · conectado, clic para desconectarlo")}

    def __init__(self, editor):
        super().__init__(30)
        self.editor, self._pulse_at = editor, 0.35
        self._svg = QSvgRenderer(os.path.join(get_src_dir(), "assets", "icons", "svg", editor["icon"]))
        self._pulse = QVariantAnimation(self, startValue=0.3, endValue=0.3, duration=1200, loopCount=50)  # un minuto
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.valueChanged.connect(self._on_pulse)
        self._pulse.finished.connect(self.update)
        self.show_state(editor)

    def _on_pulse(self, value):
        self._pulse_at = value
        self.update()

    def opening(self):
        self._pulse.start()

    def show_state(self, editor):
        self.editor = editor
        if editor["state"] > 1:
            self._pulse.stop()
        tip = translate("Launcher", self.TIPS[editor["state"]]).format(editor["name"])
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.update()

    def paintEvent(self, _):
        painter, state, over = self.start(), self.editor["state"], self.underMouse()
        if self._pulse.state() == QVariantAnimation.State.Running:
            painter.setOpacity(self._pulse_at)
        else:
            painter.setOpacity({1: 0.65 if over else 0.35, 2: 1.0 if over else 0.85, 3: 1.0}[state])
        size = 30 if over else 27
        self._svg.render(painter, QRectF((30 - size) / 2, (33 - size) / 2, size, size))
        if state == 3:
            painter.setOpacity(1)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#00e676"))
            painter.drawRoundedRect(QRectF(5, 34.5, 20, 2.5), 1.25, 1.25)


class EditorBar(QWidget):
    """Sin fondo ni marco, y sin tomar nunca el foco."""

    def __init__(self, owner, client):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        for attribute in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                          Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow):
            self.setAttribute(attribute)
        self._client, self.icons = client, {}
        self.light = Light()
        self.light.clicked.connect(lambda: client.set_auto(not client.auto))
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(1)
        self._row.setSizeConstraint(QHBoxLayout.SizeConstraint.SetFixedSize)
        self._row.addWidget(self.light)
        client.changed.connect(self.refresh)

    def press(self, editor_id):
        """Como un clic en su icono."""
        if editor_id in self.icons:
            self._on_click(self.icons[editor_id])

    def _on_click(self, icon):
        if icon.editor["state"] == 1:
            icon.opening()
        self._client.click(icon.editor["id"])

    def refresh(self):
        editors = self._client.editors
        if [e["id"] for e in editors] != list(self.icons):
            for icon in self.icons.values():
                self._row.removeWidget(icon)
                icon.hide()
                icon.deleteLater()
            self.icons = {}
            for editor in editors:
                icon = self.icons[editor["id"]] = EditorIcon(editor)
                icon.clicked.connect(lambda i=icon: self._on_click(i))
                self._row.addWidget(icon)
        for editor in editors:
            self.icons[editor["id"]].show_state(editor)
        states = [e["state"] for e in editors]
        self.light.show_state("off" if not self._client.auto else "linked" if 3 in states else "open" if 2 in states else "none")
        self.place()

    def place(self):
        owner = self.parentWidget()
        if not (self._client.editors and owner.isVisible()):
            self.hide()
            return
        self._row.activate()
        bar, area = owner.frameGeometry(), owner.screen().availableGeometry()
        y = bar.top() - self.height() - 4
        self.move(bar.left() + 6, y if y >= area.top() else bar.bottom() + 5)
        self.show()

# src/gui/dialogs/quick_launcher_dialog.py
"""Presenta el lanzador, una sola vez: lo primero que sale al abrir la primera versión que lo trae,
antes de las novedades y del tutorial (ver main.py). Después se cambia en Ajustes > General.

Casi nadie lee estas ventanas: la captura enseña sola lo que hace, y al activarlo se pide pulsar las
teclas de verdad, que es como se aprende."""
import os

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.quick_launcher import control, hotkeys, settings, startup
from core.utils.config_manager import get_config, save_config
from core.utils.paths import get_src_dir
from gui.styles import get_theme_token, set_button_variant, set_themed_style

SEEN = "quick_launcher_notice_seen"


def _capture() -> QPixmap:
    """La barra de verdad en modo recorte, en el idioma de DowP (se hace con tools/capturar_quick.py)."""
    folder = os.path.join(get_src_dir(), "assets", "images", "quick")
    code = str(get_config().get("language", "es"))
    path = os.path.join(folder, f"corte_{code}.png")
    return QPixmap(path if os.path.exists(path) else os.path.join(folder, "corte_en.png"))


class Picture(QWidget):
    """La captura, sobre un resplandor del color del tema. Entra deslizándose una vez."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(518, 268)
        self._pixmap = _capture()
        self._in = QVariantAnimation(self, duration=450, startValue=0.0, endValue=1.0, easingCurve=QEasingCurve.Type.OutCubic)
        self._in.valueChanged.connect(lambda _: self.update())

    def showEvent(self, event):
        QTimer.singleShot(250, self._in.start)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, w, h + 20), 13, 13)  # solo las esquinas de arriba
        p.setClipPath(shape)
        p.fillRect(self.rect(), QColor(get_theme_token("cabecera_dialogo", "#0d0d0d")))
        glow = QRadialGradient(QPointF(w / 2, h / 2), w * 0.6)
        for at, alpha in ((0, 90), (1, 0)):
            color = QColor(get_theme_token("acento_primario", "#B9E640"))
            color.setAlpha(alpha)
            glow.setColorAt(at, color)
        p.fillRect(self.rect(), glow)
        if self._pixmap.isNull():
            return
        shown = float(self._in.currentValue() or 0)
        size = self._pixmap.size().scaled(w - 40, h - 34, Qt.AspectRatioMode.KeepAspectRatio)
        p.setOpacity(shown)
        ratio = self.devicePixelRatioF()  # reducir a la mitad de golpe con el pintor deja la letra dentada
        small = self._pixmap.scaled(size * ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap(QRectF((w - size.width()) / 2, (h - size.height()) / 2 + 16 * (1 - shown), size.width(), size.height()),
                     small, QRectF(small.rect()))


class Keys(QWidget):
    """Las teclas del atajo: se van pulsando solas; "try" las hace latir y "done" las deja encendidas."""

    def __init__(self, keys, parent=None):
        super().__init__(parent)
        self.setFixedHeight(50)
        self.keys = [k.strip() for k in keys.split("+") if k.strip()]
        self.stage, self.t = "demo", 0.0
        self._clock = QVariantAnimation(self, duration=3000, startValue=0.0, endValue=3.0, loopCount=-1)
        self._clock.valueChanged.connect(self._tick)

    def showEvent(self, event):
        self._clock.start()

    def hideEvent(self, event):
        self._clock.stop()

    def set_stage(self, stage):
        self.stage = stage
        self.update()

    def _tick(self, t):
        self.t = t
        self.update()

    def _lit(self, i):
        if self.stage == "done":
            return 1.0
        if self.stage == "try":
            return abs((self.t * 2 / 3) % 1 - 0.5) * 2
        return 1.0 if 0.6 + i * 0.15 <= self.t < 1.8 else 0.0

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(get_theme_token("acento_primario", "#B9E640"))
        face, edge = QColor(get_theme_token("fondo_elemento", "#1a1a1a")), QColor(get_theme_token("borde_hover", "#4a4a4a"))
        text = QColor(get_theme_token("texto_principal", "#e0e0e0"))
        size, gap = 40, 20
        font = QFont(self.font())
        font.setPixelSize(15)
        font.setBold(True)
        p.setFont(font)
        widths = [max(size, p.fontMetrics().horizontalAdvance(k) + 26) for k in self.keys]
        total = sum(widths) + gap * (len(widths) - 1)
        if total > self.width():  # un atajo de muchas teclas
            p.scale(self.width() / total, self.width() / total)
        x = max(0.0, (self.width() - total) / 2)
        for i, (key, kw) in enumerate(zip(self.keys, widths)):
            on = self._lit(i)
            box = QRectF(x + 1, 1 + 3 * on, kw - 2, size)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(QRectF(x + 1, 6, kw - 2, size), 8, 8)
            p.setBrush(self._mix(face, accent, on * 0.85))
            p.setPen(QPen(self._mix(edge, accent, on), 1.4))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(self._mix(text, QColor("#101010"), on))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, key)
            if i < len(widths) - 1:
                p.setPen(text)
                p.drawText(QRectF(x + kw, 1, gap, size), Qt.AlignmentFlag.AlignCenter, "+")
            x += kw + gap

    @staticmethod
    def _mix(a, b, k):
        return QColor(*(round(m + (n - m) * k) for m, n in zip(a.getRgb()[:3], b.getRgb()[:3])))


class QuickLauncherDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(self.tr("Nuevo: DowP Quick"))
        self.setFixedWidth(520)
        keys = hotkeys.label(settings.load_hotkey())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("QuickLauncherCard")
        set_themed_style(card, lambda: f"""
            QFrame#QuickLauncherCard {{
                background-color: {get_theme_token("fondo_secundario", "#1e1e1e")};
                border: 1px solid {get_theme_token("acento_primario", "#B9E640")};
                border-radius: 14px;
            }}
        """)
        root.addWidget(card)
        column = QVBoxLayout(card)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        column.addWidget(Picture())
        body = QVBoxLayout()
        body.setContentsMargins(18, 14, 16, 16)
        body.setSpacing(12)
        column.addLayout(body)
        self.scene = Keys(keys)
        self.scene.setFixedWidth(196)

        self.heading = self._label(16, "texto_activo", "#ffffff", bold=True)
        self.line = self._label(12, "texto_gris", "#aaaaaa")
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(self.heading)
        texts.addWidget(self.line)
        what = QHBoxLayout()
        what.setSpacing(14)
        what.addWidget(self.scene)
        what.addLayout(texts, 1)
        body.addLayout(what)
        self.activate = QPushButton()
        set_button_variant(self.activate, "primary")
        self.activate.setMinimumHeight(42)
        self.system = QCheckBox(self.tr("Iniciar con el sistema"))
        self.system.setChecked(True)
        self.system.setToolTip(self.tr("Si lo apagas, el lanzador se abre junto con DowP."))
        self.later = QPushButton(self.tr("Ahora no"))
        self.later.setFlat(True)
        set_themed_style(self.later, lambda: f"""
            QPushButton {{ background: transparent; border: none; padding: 6px 14px; font-size: 12px;
                           color: {get_theme_token('texto_gris', '#aaaaaa')}; }}
            QPushButton:hover {{ color: {get_theme_token('texto_activo', '#ffffff')}; }}""")
        self.activate.clicked.connect(self._on_main)
        self.later.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.system)
        actions.addStretch(1)
        actions.addWidget(self.later)
        actions.addWidget(self.activate)
        body.addLayout(actions)
        for widget in (self.system, self.later, self.activate):
            widget.setCursor(Qt.PointingHandCursor)
            if isinstance(widget, QPushButton):
                widget.setAutoDefault(False)  # un Enter sin mirar no debe activar nada
        self._say(self.tr("Descarga sin salir de lo que haces"),
                  self.tr("Pega un enlace y Enter. Así de simple."), self.tr("Activar DowP Quick"))
        self._look = QTimer(self, interval=300)
        self._look.timeout.connect(self._look_for_bar)

    def _label(self, size, token, fallback, bold=False):
        label = QLabel()
        label.setWordWrap(True)
        set_themed_style(label, lambda: f"font-size: {size}px; font-weight: {'bold' if bold else 'normal'}; "
                                        f"color: {get_theme_token(token, fallback)}; border: none; background: transparent;")
        return label

    def _say(self, heading, line, button):
        self.heading.setText(heading)
        self.line.setText(line)
        self.activate.setText(button)

    def _on_main(self):
        if self.scene.stage != "demo":
            self.accept()
            return
        opened = startup.enable(self.system.isChecked())
        # Sin quitar su hueco: la ventana no debe cambiar de tamaño bajo el mouse.
        for widget in (self.system, self.later):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            widget.setSizePolicy(policy)
            widget.hide()
        if not opened:
            self._say(self.tr("No se pudo abrir"), self.tr("Vuelve a intentarlo en Ajustes > General."), self.tr("Cerrar"))
            return
        if hotkeys.by_hand():
            self.scene.set_stage("done")
            self._say(self.tr("Falta el atajo"), hotkeys.how_by_hand(), self.tr("Entendido"))
            return
        self.scene.set_stage("try")
        self._look.start()
        set_button_variant(self.activate, "secondary")
        self._say(self.tr("Pruébalo: pulsa las teclas"), self.tr("Funciona en cualquier programa."), self.tr("Lo pruebo luego"))

    def done(self, result):
        self._look.stop()
        super().done(result)

    def _look_for_bar(self):
        if (control.ask({"status": True}) or {}).get("visible"):
            self._look.stop()
            self.scene.set_stage("done")
            set_button_variant(self.activate, "primary")
            # No se cierra sola: las novedades saldrían encima de la barra que está probando.
            self._say(self.tr("¡Eso es todo!"), self.tr("Queda junto al reloj. Se cambia en Ajustes > General."), self.tr("Entendido"))


def offer_once(parent) -> None:
    config = get_config()
    if config.get(SEEN) or not startup.available():
        return
    config[SEEN] = True
    save_config(config)
    if not startup.enabled():
        QuickLauncherDialog(parent).exec()

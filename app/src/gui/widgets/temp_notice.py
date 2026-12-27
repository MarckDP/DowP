"""Un texto que aparece unos segundos abajo, encima de la ventana, y se va solo. No quita el foco ni pide nada."""
from PySide6.QtCore import QEvent, Qt, QTimer, QVariantAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel

from gui.styles import apply_shapes, get_theme_token

SHOWN_MS = 8000


class TempNotice(QLabel):
    def __init__(self, host):
        super().__init__(host)
        self.setObjectName("tempNotice")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QVariantAnimation(self, duration=160, startValue=0.0, endValue=1.0)
        self._fade.valueChanged.connect(self._effect.setOpacity)
        self._fade.finished.connect(lambda: self._fade.direction() == QVariantAnimation.Direction.Backward and self.hide())
        self._timer = QTimer(self, singleShot=True, interval=SHOWN_MS)
        self._timer.timeout.connect(self._leave)
        host.installEventFilter(self)
        self.hide()

    def say(self, text):
        self.setStyleSheet(apply_shapes(f"""
            QLabel#tempNotice {{
                background-color: {get_theme_token("fondo_elemento", "#1a1a1a")};
                color: {get_theme_token("texto_principal", "#e0e0e0")};
                border: 1px solid {get_theme_token("acento_primario", "#B9E640")};
                border-radius: 8px; padding: 9px 16px; font-size: 12px;
            }}"""))
        self.setText(text)
        self._place()
        self.show()
        self.raise_()
        self._run(QVariantAnimation.Direction.Forward)
        self._timer.start()

    def _place(self):
        host = self.parentWidget()
        self.setWordWrap(False)
        width = self.sizeHint().width()
        if width > host.width() - 60:
            self.setWordWrap(True)
            width = max(120, host.width() - 60)
        height = max(self.heightForWidth(width), self.sizeHint().height()) if self.wordWrap() else self.sizeHint().height()
        self.setGeometry((host.width() - width) // 2, host.height() - height - 22, width, height)

    def _run(self, direction):
        self._fade.setDirection(direction)
        if self._fade.state() != QVariantAnimation.State.Running:
            self._fade.start()

    def _leave(self):
        if self.underMouse():
            self._timer.start(1500)  # lo está leyendo
        else:
            self._run(QVariantAnimation.Direction.Backward)

    def mousePressEvent(self, event):
        self._timer.stop()
        self._run(QVariantAnimation.Direction.Backward)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return super().eventFilter(watched, event)

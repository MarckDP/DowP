"""Un aviso corto cuando la barra está cerrada. Nunca toma el foco: Premiere sigue siendo el programa activo."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class Toast(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput)
        for attribute in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                          Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow):
            self.setAttribute(attribute)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(objectName="panel")
        outer.addWidget(panel)
        box = QVBoxLayout(panel)
        box.setContentsMargins(14, 9, 14, 10)
        self.label = QLabel(wordWrap=True)
        box.addWidget(self.label)
        self._gone = QTimer(self, singleShot=True)
        self._gone.timeout.connect(self.hide)

    def tell(self, text, style, seconds=3.5):
        """seconds=0: hasta que se diga otra cosa o se esconda."""
        self.setStyleSheet(style)
        self.label.setText(text)
        self.label.ensurePolished()
        self.label.setFixedWidth(min(420, self.label.fontMetrics().horizontalAdvance(text) + 6))
        self.label.setFixedHeight(self.label.heightForWidth(self.label.width()))
        self.adjustSize()
        area = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.bottom() - self.height() - 60)
        self.show()
        self._gone.start(int(seconds * 1000)) if seconds else self._gone.stop()

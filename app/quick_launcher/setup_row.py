"""Preparar DowP desde el lanzador: si se abre antes que DowP, instala lo que falte; después, una vez al
día, pone yt-dlp al día. Lo hace "DowP --quick-worker"; aquí solo se enseña y se decide cuándo."""
import time

from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from downloads import Helper

DAY = 24 * 3600
translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate


class SetupRow(QWidget):
    ready = Signal()      # ya se puede descargar
    installed = Signal()  # además, era la primera vez: se instaló algo
    broke = Signal()
    app_update = Signal(str)  # hay un DowP más nuevo

    def __init__(self, log_path, idle):
        """idle(): si el lanzador no está usando yt-dlp para nada."""
        super().__init__()
        self._log_path, self._idle = log_path, idle
        self._helper, self._checked_at, self._updating, self._worked = None, 0, False, False
        self.busy, self.failed = False, False  # busy: que nadie empiece nada
        self.text = QLabel(objectName="hint")
        self.bar = QProgressBar(textVisible=False)
        self.bar.setFixedHeight(4)
        self.retry = QPushButton(objectName="hotkey")
        self.retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry.clicked.connect(self.need)
        top = QHBoxLayout()
        top.addWidget(self.text, 1)
        top.addWidget(self.retry)
        box = QVBoxLayout(self)
        box.setContentsMargins(2, 3, 2, 3)
        box.setSpacing(4)
        box.addLayout(top)
        box.addWidget(self.bar)
        self.hide()
        self._timer = QTimer(self, interval=3600 * 1000)
        self._timer.timeout.connect(self._each_hour)

    def retranslate(self):
        self.retry.setText(translate("Launcher", "Reintentar"))

    def _each_hour(self):
        if time.time() - self._checked_at >= DAY and self._idle():
            self.check()

    def check(self):
        """Mira en silencio; solo se ve algo si hay trabajo."""
        self._timer.start()
        if self._helper:
            return
        self._updating, self._worked = False, False
        self._helper = Helper({"setup": True}, self._log_path, self)
        self._helper.event.connect(self._on_event)
        self._helper.start()

    def need(self):
        """Alguien no pudo empezar porque falta algo."""
        self._show(0, translate("Launcher", "Preparando DowP…"))
        self.check()

    def _show(self, percent, text):
        self.busy, self.failed = True, False
        self.bar.setRange(0, 100 if percent else 0)  # sin porcentaje, en movimiento
        self.bar.setValue(percent)
        self.bar.show()
        self.retry.hide()
        self._say(text)
        self.show()

    def _say(self, text, detail=""):
        self.text.setText(self.text.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 285))
        self.text.setToolTip(detail or text)

    def _on_event(self, d):
        kind = d["event"]
        if kind == "setup":
            self._worked = True
            doing = translate("Launcher", "Actualizando") if self._updating else translate("Launcher", "Preparando DowP…")
            amount = f" {d['percent']} %" if d["percent"] else ""
            self._show(d["percent"], f"{doing} {d['name']}{amount}" if d["name"] else translate("Launcher", "Terminando de instalar DowP…"))
        elif kind == "app_update":
            self.app_update.emit(d["version"])
        elif kind == "update":
            self._updating = self._idle()
            if self._updating:
                self._show(0, translate("Launcher", "Actualizando yt-dlp"))
            self._helper.send("go" if self._updating else "no")
        elif kind in ("ready", "error"):
            self._helper.deleteLater()
            self._helper = None
            if kind == "ready":
                self._checked_at = time.time() if d["checked"] else 0
                self.busy = self.failed = False
                self.hide()
                self.ready.emit()
                if self._worked and not self._updating:
                    self.installed.emit()
            else:
                self.busy, self.failed = False, True
                self.bar.hide()
                self.retry.show()
                what = translate("Launcher", "No se pudo instalar {}. Revisa tu conexión").format(d["name"]) if d.get("name") else translate("Launcher", "No se pudo preparar DowP")
                self._say(what, f"{what}.\n{d['message']}")
                self.show()
                self.broke.emit()

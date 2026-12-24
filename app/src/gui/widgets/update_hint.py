# src/gui/widgets/update_hint.py
"""Cartel de actualización que flota junto al engranaje de Ajustes.

No está en ningún layout: se dibuja encima de los íconos de los programas (que se atenúan
mientras tanto), así que no empuja nada ni les quita sitio a las pestañas, que con la
ventana angosta ya no caben enteras. Se muestra solo una vez por aviso y sesión, unos
segundos, y vuelve al pasar el mouse por el engranaje. El punto rojo queda siempre.

También sirve para actualizar sin abrir Ajustes: muestra la descarga (ahí se queda fijo) y
luego "Reiniciar para actualizar". Qué hace el clic lo decide MainWindow.
"""
from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QPushButton

from gui.styles import apply_shapes, generate_tinted_svg, get_theme_token, register_theme_callback

INTRO_MS = 5000
# Margen para pasar del engranaje al cartel sin que se oculte, y para que no aparezca
# si el mouse solo iba de paso.
HOVER_MS = 300
FADE_MS = 160
DIMMED = 0.15
# Estados con cartel (ver SettingsTab._update_state) y su ícono.
_ICONS = {
    "available": "arrow_circle_up.svg",
    "full_install": "arrow_circle_up.svg",
    "downloading": "arrow_circle_down.svg",
    "ready": "refresh.svg",
    "applying": "refresh.svg",
}
GAP = 6


class UpdateHint(QPushButton):
    def __init__(self, host, corner, tab_bar, can_show=None):
        """host: widget sobre el que flota. corner: EditorStatusCornerWidget. can_show():
        False mientras algo lo taparía (Ajustes abierto, por ejemplo)."""
        super().__init__(host)
        self._corner = corner
        self._anchor = corner.btn_settings
        self._icons = corner.editors_container
        self._tab_bar = tab_bar
        self._can_show = can_show or (lambda: True)
        self._version = None
        self._state = "idle"
        self._percent = 0
        self._introduced = None  # (estado, version) ya anunciado en esta sesion
        self._shown = False

        self.setObjectName("updateHint")
        self.setFixedHeight(26)
        self.setIconSize(QSize(16, 16))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

        self._own_effect = QGraphicsOpacityEffect(self)
        self._own_effect.setOpacity(0.0)  # Qt arranca en 0.7: sería un destello al aparecer
        self.setGraphicsEffect(self._own_effect)
        self._icons_effect = QGraphicsOpacityEffect(self._icons)
        self._icons_effect.setEnabled(False)
        self._icons.setGraphicsEffect(self._icons_effect)

        self._fade = QVariantAnimation(self)
        self._fade.setDuration(FADE_MS)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._on_fade_finished)

        self._show_timer = self._timer(HOVER_MS, self.reveal)
        self._hide_timer = self._timer(HOVER_MS, self._conceal_if_away)
        self._intro_timer = self._timer(500, self._try_intro)

        self._apply_theme()
        register_theme_callback(self, "cartel_tema", self._apply_theme)
        self._anchor.installEventFilter(self)
        corner.installEventFilter(self)
        self.hide()

    def _timer(self, interval, slot):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(slot)
        return timer

    def _apply_theme(self):
        # Texto normal sobre fondo de panel (se lee en cualquier tema) y el acento en borde
        # e ícono. Sin set_themed_style a propósito: con imagen de fondo haría translúcido
        # el cartel y se verían los íconos.
        accent = get_theme_token("acento_primario", "#B9E640")
        self.setStyleSheet(apply_shapes(f"""
            QPushButton#updateHint {{
                background-color: {get_theme_token("fondo_elemento", "#1a1a1a")};
                color: {get_theme_token("texto_principal", "#e0e0e0")};
                border: 1px solid {accent};
                border-radius: 6px;
                padding: 0px 9px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#updateHint:hover {{
                background-color: {get_theme_token("fondo_hover", "#2a2a2a")};
            }}
        """))
        self._accent = accent
        self._refresh()

    # ── Estado ────────────────────────────────────────────────────────────────

    def set_state(self, snapshot: dict):
        """snapshot: SettingsTab.update_snapshot()."""
        self._state, self._percent = snapshot["state"], snapshot["percent"]
        # Buscando o sin nada que ofrecer: no hay cartel.
        self._version = snapshot["version"] if self._state in _ICONS else None
        if self._version is None:
            self._show_timer.stop()
            self._intro_timer.stop()
            self.conceal()
            return
        self._refresh()
        if self._introduced != self._notice():
            self._try_intro()

    def _notice(self):
        return self._state, self._version

    def _is_pinned(self) -> bool:
        return self._state in ("downloading", "applying")

    def _texts(self) -> tuple:
        """(texto completo, texto corto)"""
        if self._state == "downloading":
            return self.tr("Descargando {0} %").format(self._percent), f"{self._percent} %"
        if self._state == "ready":
            return self.tr("Reiniciar para actualizar"), self.tr("Reiniciar")
        if self._state == "applying":
            return self.tr("Reiniciando…"), self.tr("Reiniciando…")
        return self.tr("Nueva versión {0}").format(self._version), str(self._version)

    def _refresh(self):
        self.setIcon(QIcon(generate_tinted_svg(_ICONS.get(self._state, "arrow_circle_up.svg"), self._accent)))
        self.setToolTip({"available": self.tr("Descargar la actualización"),
                         "ready": self.tr("Reiniciar DowP y aplicar la actualización"),
                         "applying": ""}.get(self._state, self.tr("Abrir Ajustes")))
        if self._shown:
            self._place()

    def _try_intro(self):
        """Espera a que alguien pueda verlo: ventana en uso y sin nada encima (la ventana
        de Novedades, por ejemplo, se abre justo al arrancar)."""
        if self._version is None or self._introduced == self._notice():
            return
        seen = self._is_pinned() or (self.window().isActiveWindow() and not QApplication.activeModalWidget())
        if not seen or not self.reveal():
            self._intro_timer.start()
            return
        self._introduced = self._notice()
        self._hide_timer.start(INTRO_MS)

    def reveal(self) -> bool:
        if self._version is None or not self._anchor.isVisible() or not self._can_show():
            return False
        self._hide_timer.stop()
        self._place()
        self._run_fade(True)
        return True

    def conceal(self):
        self._hide_timer.stop()
        self._run_fade(False)

    def _conceal_if_away(self):
        # Con el mouse encima no se oculta: ya lo hará al salir (leaveEvent).
        if not self._is_pinned() and not self.underMouse() and not self._anchor.underMouse():
            self.conceal()

    # ── Dibujo ────────────────────────────────────────────────────────────────

    def _run_fade(self, shown: bool):
        if shown == self._shown:
            return
        self._shown = shown
        if shown:
            self._icons_effect.setEnabled(True)
            self.show()
            self.raise_()
        self._fade.setDirection(QVariantAnimation.Forward if shown else QVariantAnimation.Backward)
        if self._fade.state() != QVariantAnimation.Running:
            self._fade.start()

    def _on_fade(self, value):
        self._own_effect.setOpacity(value)
        self._icons_effect.setOpacity(1.0 - (1.0 - DIMMED) * value)

    def _on_fade_finished(self):
        if not self._shown:
            self.hide()
            self._icons_effect.setEnabled(False)

    def _place(self):
        """Pegado al engranaje. Si el texto completo taparía pestañas (pocos programas o
        ninguno), queda solo el ícono y el número."""
        host = self.parentWidget()
        right = self._anchor.mapTo(host, QPoint(0, 0)).x() - GAP
        bar = self._tab_bar
        tabs_end = bar.mapTo(host, QPoint(0, 0)).x() + min(bar.width(), bar.sizeHint().width())
        full, short = self._texts()
        self.setText(full)
        if self.sizeHint().width() > right - tabs_end:
            self.setText(short)
        width = self.sizeHint().width()
        center = self._anchor.mapTo(host, self._anchor.rect().center()).y()
        self.setGeometry(right - width, center - self.height() // 2, width, self.height())

    # ── Mouse ─────────────────────────────────────────────────────────────────

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self._anchor:
            if kind == QEvent.Enter and self._version is not None:
                self._hide_timer.stop()
                if not self._shown:
                    self._show_timer.start()
            elif kind == QEvent.Leave:
                self._show_timer.stop()
                self._leave()
            elif kind == QEvent.MouseButtonPress:
                self._show_timer.stop()  # el clic abre Ajustes
                if not self._is_pinned():
                    self.conceal()
        elif self._shown and kind in (QEvent.Move, QEvent.Resize):
            self._place()
        return super().eventFilter(watched, event)

    def enterEvent(self, event):
        self._hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._leave()
        super().leaveEvent(event)

    def _leave(self):
        if self._shown:
            self._hide_timer.start(HOVER_MS)

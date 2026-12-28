"""La configuración del lanzador sin abrir DowP: General y Acciones (actions_page.py). General no guarda nada propio: cambia lo mismo que DowP en
Ajustes > Atajos de teclado (launcher.json, con las reglas de core/utils/shortcuts.py), así que lo que se
toca en un lado se ve en el otro."""
import os

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, QSize, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from core.quick_launcher import hotkeys, selection, settings, startup
from core.utils import shortcuts

from actions_page import ActionsPage

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate


class Switch(QCheckBox):
    """Un ajuste con el interruptor de DowP a la derecha. Vale un clic en toda la fila, o el espacio con el teclado."""
    colors = {}  # del tema: los pone la ventana

    def __init__(self, text):
        super().__init__(text)
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, _event):
        color = lambda name, other: QColor(self.colors.get(name, other))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(1 if self.isEnabled() else .4)
        painter.setPen(color("texto_principal", "#ddd"))
        painter.drawText(self.rect().adjusted(0, 0, -46, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        track, accent = QRectF(self.width() - 35, self.height() / 2 - 9, 34, 18), color("acento_primario", "#B9E640")
        painter.setBrush(accent if self.isChecked() else color("switch_apagado", "#333333"))
        painter.setPen(QPen(color("texto_principal", "#ddd") if self.hasFocus() else accent if self.isChecked()
                            else color("switch_borde", "#444444"), 1))
        painter.drawRoundedRect(track, 9, 9)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color("switch_perilla", "#ffffff"))
        painter.drawEllipse(QRectF(track.right() - 16 if self.isChecked() else track.left() + 3, track.top() + 2.5, 13, 13))


class KeyButton(QPushButton):
    """Enseña una tecla; al pulsarlo espera la nueva. Esc cancela y Retroceso la deja vacía."""
    captured = Signal(str)   # PortableText; "" = vaciar
    waiting = Signal(bool)

    def __init__(self):
        self._key, self._on, self.spec = "", False, None  # antes: event() ya los usa al crearse
        super().__init__(objectName="hotkey")
        self.setMinimumWidth(92)
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.clicked.connect(self._start)

    def set_key(self, key):
        self._key = key
        if not self._on:
            self.setText(shortcuts.native_text(key) if key else "—")

    def _start(self):
        if self._on:
            return
        self._on = True
        self.setText(translate("Launcher", "Pulsa la tecla…"))
        self.setFocus()
        self.grabKeyboard()
        self.waiting.emit(True)

    def stop(self):
        if self._on:
            self._on = False
            self.releaseKeyboard()
            self.set_key(self._key)
            self.waiting.emit(False)

    def event(self, event):
        # Sin esto, Qt usa Tab para pasar al siguiente botón.
        if self._on and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if not self._on:
            super().keyPressEvent(event)
            return
        key, alone = event.key(), event.modifiers() == Qt.KeyboardModifier.NoModifier
        if key in hotkeys.MODIFIER_KEYS:
            return
        if key == Qt.Key.Key_Escape and alone:
            self.stop()
            return
        text = ""
        if not (key == Qt.Key.Key_Backspace and alone):
            self.spec = hotkeys.from_event(event)
            text = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        self.stop()
        self.captured.emit(text)

    def focusOutEvent(self, event):
        self.stop()
        super().focusOutEvent(event)


class SettingsWindow(QWidget):
    def __init__(self, bar, icon, tinted):
        """bar: la barra, que tiene la carpeta y el atajo global. icon(nombre): un SVG con el color del tema.
        tinted(nombre, color, tamaño): uno para pintarlo."""
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(translate("Launcher", "Configuración de DowP Quick"))
        self.setStyleSheet(bar.styleSheet())
        Switch.colors = bar.colors
        self._bar, self._rows = bar, []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(objectName="panel")
        panel.setFixedWidth(500)
        outer.addWidget(panel)
        box = QVBoxLayout(panel)
        box.setContentsMargins(16, 10, 12, 14)
        box.setSpacing(8)

        top = QHBoxLayout()
        title = QLabel(translate("Launcher", "Configuración de DowP Quick"))
        title.setStyleSheet("font-size: 15px; font-weight: bold;")
        close = QPushButton(objectName="tool")
        close.setFixedSize(28, 28)
        close.setIcon(icon("close.svg"))
        close.setIconSize(QSize(17, 17))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip(translate("Launcher", "Cerrar"))
        close.setAccessibleName(translate("Launcher", "Cerrar"))
        close.clicked.connect(self.close)
        top.addWidget(title, 1)
        top.addWidget(close)
        box.addLayout(top)

        self._pages, tabs, group = QStackedWidget(), QHBoxLayout(), QButtonGroup(self)
        tabs.setSpacing(20)
        self.tabs = []
        for number, text in enumerate((translate("Launcher", "General"), translate("Launcher", "Acciones"))):
            tab = QPushButton(text, objectName="tab")
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.clicked.connect(lambda _=False, n=number: self._show_page(n))
            group.addButton(tab)
            tabs.addWidget(tab)
            self.tabs.append(tab)
        tabs.addStretch(1)
        box.addLayout(tabs)
        box.addWidget(self._pages)
        general = QWidget()
        self._pages.addWidget(general)
        box = QVBoxLayout(general)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)

        self._folder = QLabel(objectName="hint")
        change = self._button(translate("Launcher", "Cambiar…"), self._choose_folder)
        self._default = self._button(translate("Launcher", "Usar la de DowP"), lambda: self._set_folder(""))
        folder = QHBoxLayout()
        folder.addWidget(QLabel(translate("Launcher", "Carpeta de descarga")))
        folder.addStretch(1)
        folder.addWidget(self._default)
        folder.addWidget(change)
        box.addLayout(folder)
        box.addWidget(self._folder)
        self._system = None
        if startup.available():
            self._system = Switch(translate("Launcher", "Iniciar con el sistema"))
            self._system.setChecked(startup.enabled() and startup.with_system())
            self._system.toggled.connect(self._on_system)
            box.addWidget(self._system)
        at_mouse = Switch(translate("Launcher", "Abrir donde está el mouse"))
        at_mouse.setChecked(bool(settings.load().get("en_el_mouse")))
        at_mouse.toggled.connect(lambda on: settings.save("en_el_mouse", True if on else None))
        box.addWidget(at_mouse)

        effects = Switch(translate("Launcher", "Buscar efectos al abrirlo desde Premiere"))
        effects.setChecked(settings.load().get("efectos", True))
        effects.toggled.connect(lambda on: settings.save("efectos", None if on else False))
        box.addWidget(effects)
        self._crossing = Switch(translate("Launcher", "Transiciones a un solo lado: cruzar con el otro clip"))
        self._crossing.setToolTip(translate("Launcher", "Apagado, la transición usa solo su lado del clip y no toca el de al lado."))
        self._crossing.setChecked(not settings.load().get("transicion_sola"))
        self._crossing.setEnabled(effects.isChecked())
        self._crossing.toggled.connect(lambda on: self._bar.set_alone(not on))
        effects.toggled.connect(self._crossing.setEnabled)
        box.addWidget(self._crossing)
        self._factory = Switch(translate("Launcher", "Mostrar siempre los presets de fábrica"))
        self._factory.setToolTip(translate("Launcher", "Apagado, quedan plegados debajo de los tuyos. Los presets necesitan Premiere 25.6 o posterior."))
        self._factory.setChecked(bool(settings.load().get("presets_fabrica")))
        self._factory.setEnabled(effects.isChecked())
        self._factory.toggled.connect(self._bar.set_factory)
        effects.toggled.connect(self._factory.setEnabled)
        box.addWidget(self._factory)

        self._names = []
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(5)
        mine = [a for a in shortcuts.ACTIONS if a.section == shortcuts.SECTION_LAUNCHER and shortcuts.applies(a.id)]
        editable = [a for a in mine if a.editable]
        grid.addWidget(self._heading(translate("Launcher", "Atajos")), 0, 0, 1, 4)
        for row, action in enumerate(editable, 1):
            self._add_row(grid, row, action, icon)
        row = len(editable) + 1
        grid.addWidget(self._heading(translate("Launcher", "Teclas fijas")), row, 0, 1, 4)
        for row, action in enumerate((a for a in mine if not a.editable), row + 1):
            grid.addWidget(QLabel(action.display_name(), objectName="hint"), row, 0)
            grid.addWidget(QLabel(shortcuts.display_keys(action.id), objectName="hint"), row, 1, 1, 3)
        box.addLayout(grid)
        for name in self._names:  # los de dos líneas salían cortados
            name.ensurePolished()
            name.setMinimumHeight(name.heightForWidth(240))

        self._note = QLabel(objectName="hint", wordWrap=True)
        bottom = QHBoxLayout()
        bottom.addWidget(self._note, 1)
        bottom.addWidget(self._button(translate("Launcher", "Restaurar atajos"), self._reset_all), 0, Qt.AlignmentFlag.AlignBottom)
        box.addLayout(bottom)
        box.addStretch(1)
        self._help()
        self._show_folder()
        key = KeyButton()
        key.waiting.connect(self._on_waiting)
        self.actions = ActionsPage(bar, key, self._button, icon, tinted)
        self._pages.addWidget(self.actions)
        self.tabs[0].click()
        if not selection.ADOBE:
            for widget in (self.tabs[1], effects, self._crossing, self._factory):
                widget.hide()
        shortcuts.registry.changed.connect(self.refresh)
        self.refresh()

    def _show_page(self, number):
        self.tabs[number].setChecked(True)
        self._pages.setCurrentIndex(number)
        if number:
            self.actions.show_list()

    def show_actions(self):
        self._show_page(1)

    @staticmethod
    def _heading(text):
        label = QLabel(text)
        label.setStyleSheet("font-weight: bold; margin-top: 6px;")
        return label

    @staticmethod
    def _button(text, slot):
        button = QPushButton(text, objectName="hotkey")
        button.setFixedHeight(26)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda: slot())
        return button

    def _add_row(self, grid, row, action, icon):
        name = QLabel(action.display_name())
        name.setWordWrap(True)
        self._names.append(name)
        grid.addWidget(name, row, 0)
        keys = []
        for slot in range(action.max_keys):
            button = KeyButton()
            button.setToolTip(translate("Launcher", "Principal") if slot == 0 else translate("Launcher", "Alternativa (opcional)"))
            button.waiting.connect(self._on_waiting)
            button.captured.connect(lambda key, b=button, a=action, s=slot: self._on_key(a, s, key, b.spec))
            grid.addWidget(button, row, 1 + slot, 1, 3 - action.max_keys)  # el global, con tres teclas, ocupa los dos huecos
            keys.append(button)
        reset = QPushButton(objectName="tool")
        reset.setFixedSize(26, 26)
        reset.setIcon(icon("refresh.svg"))
        reset.setIconSize(QSize(15, 15))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setToolTip(translate("Launcher", "Volver al de fábrica"))
        reset.setAccessibleName(translate("Launcher", "Volver al de fábrica"))
        reset.clicked.connect(lambda: self._say(shortcuts.reset(action.id)))
        policy = reset.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        reset.setSizePolicy(policy)
        grid.addWidget(reset, row, 3)
        self._rows.append((action, keys, reset))

    def _help(self):
        self._note.setText(hotkeys.how_by_hand() if hotkeys.by_hand() else translate("Launcher", "Clic en una tecla para cambiarla · Retroceso la quita · Esc cancela"))

    def _say(self, problem):
        self._note.setText(problem) if problem else self._help()

    def refresh(self, *_):
        for action, buttons, reset in self._rows:
            keys = shortcuts.get_keys(action.id)
            for slot, button in enumerate(buttons):
                button.set_key(keys[slot] if slot < len(keys) else "")
            reset.setVisible(shortcuts.is_customized(action.id))

    # --- atajos ---

    def _on_waiting(self, on):
        """Mientras se espera la tecla, el atajo global no puede abrir la barra."""
        self._bar.release_hotkey() if on else self._bar.reload_settings()

    def _on_key(self, action, slot, key, spec):
        problem = shortcuts.key_problem(action.id, key) if not action.is_global else ""
        if problem or action.is_global and not key:  # sin atajo no habría cómo abrirlo
            self._say(problem)
            return
        other = key and shortcuts.find_conflict(action.section, key, exclude_id=action.id)
        if other:
            self._say(translate("Launcher", "{0} ya es «{1}»").format(shortcuts.native_text(key), shortcuts.action(other).display_name()))
            return
        if action.is_global:
            self._say(shortcuts.set_hotkey(spec))
            return
        keys = (shortcuts.get_keys(action.id) + [""] * action.max_keys)[:action.max_keys]
        if key and key in keys:
            return
        keys[slot] = key
        shortcuts.set_keys(action.id, [k for k in keys if k])
        self._help()

    def _reset_all(self):
        self._say(shortcuts.reset_section(shortcuts.SECTION_LAUNCHER))

    # --- lo demás ---

    def _show_folder(self):
        folder, own = self._bar.folder()
        text = os.path.normpath(folder)
        self._folder.setText(self._folder.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 450))
        self._folder.setToolTip(text)
        self._default.setVisible(own)

    def _set_folder(self, folder):
        self._bar.set_folder(folder)
        self._show_folder()

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, translate("Launcher", "Dónde guardar las descargas"), self._bar.folder()[0])
        if folder:
            self._set_folder(os.path.normpath(folder))

    def _on_system(self, on):
        if on:
            self._bar.keep_active()
        if not startup.set_with_system(on):
            self._say(translate("Launcher", "No se pudo cambiar el inicio con el sistema"))

    # --- ventana ---

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self._rows:
            self.refresh()  # pudo cambiar en DowP
            self._show_folder()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._pages.currentIndex() and self.actions.currentIndex():
            self.actions.show_list()
        elif event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def closeEvent(self, event):
        self.actions.key.stop()
        for _, buttons, _ in self._rows:
            for button in buttons:
                button.stop()
        super().closeEvent(event)

import os
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                                 QSpacerItem, QSizePolicy, QStyledItemDelegate, QScrollArea,
                                 QPushButton, QMessageBox, QToolButton, QRadioButton, QButtonGroup)
from PySide6.QtCore import Signal, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from core.logger.logger_manager import logger
from core.utils.config_manager import get_config, save_config
from core.version import APP_VERSION
from gui.styles import get_theme_token, set_button_variant
from gui.widgets.toggle_switch import ToggleSwitch
from gui.widgets.combo_box import AutoPopupComboBox
from gui.widgets.top_aligned_layout import TopAlignedVBoxLayout
from gui.styles import set_themed_style

class GeneralPage(QWidget):
    language_changed = Signal(str)
    update_channel_changed = Signal(str)
    update_action_requested = Signal()  # el mismo botón que el de la barra lateral

    def __init__(self):
        super().__init__()
        self._is_loading = True
        self.init_ui()
        self.load_current_settings()
        self._is_loading = False

    def init_ui(self):
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(12)

        # Title
        self.title_label = QLabel(self.tr("Ajustes Generales"))
        self.title_label.setObjectName("settingsTitle")
        self.main_layout.addWidget(self.title_label)
        
        # Divider
        line = QFrame()
        line.setObjectName("settingsDivider")
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        self.main_layout.addWidget(line)

        # Crear el QScrollArea
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("QScrollArea { background-color: transparent; border: none; }")
        
        # Widget contenedor para el contenido del scroll
        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("settingsScrollContent")
        self.scroll_content.setStyleSheet("QWidget#settingsScrollContent { background-color: transparent; }")
        
        # Layout para el contenido del scroll
        self.content_layout = TopAlignedVBoxLayout(self.scroll_content)
        self.content_layout.setContentsMargins(0, 10, 10, 0)
        self.content_layout.setSpacing(12)

        # --- TARJETA: ACTUALIZACIONES DOWP ---
        # Mismo mecanismo visual de tarjeta que usan DenoCardPanel/GhostscriptCardPanel
        # en deps_page.py (setProperty variant="card", estilo centralizado via QSS) --
        # arriba de todo a pedido explicito del usuario, no una fila mas de texto plano.
        self.update_channel_card = QFrame()
        self.update_channel_card.setObjectName("updateChannelCard")
        self.update_channel_card.setProperty("variant", "card")

        card_layout = QVBoxLayout(self.update_channel_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)

        card_top_row = QHBoxLayout()
        card_top_row.setSpacing(8)
        card_title = QLabel(self.tr("Actualizaciones DowP"))
        set_themed_style(card_title, lambda: f"font-size: 14px; font-weight: bold; color: {get_theme_token('texto_titulo', '#EEEEEE')};")
        card_top_row.addWidget(card_title)

        card_info_btn = QToolButton()
        card_info_btn.setText("?")
        card_info_btn.setFixedSize(20, 20)
        set_themed_style(card_info_btn, lambda: f"QToolButton {{ border: 1px solid {get_theme_token('borde_fuerte', '#555')}; border-radius: 10px;"
            f" color: {get_theme_token('texto_principal', '#e0e0e0')}; font-size: 11px; background: {get_theme_token('fondo_control', '#2a2a2a')}; }}")
        card_info_btn.setToolTip(self.tr(
            "Solo releases oficiales: recibe únicamente versiones estables, ya probadas.\n"
            "Todas (incluye experimentales): recibe también compilaciones de prueba, antes de "
            "que salgan como estables -- pueden traer errores nuevos sin detectar todavía."
        ))
        card_top_row.addWidget(card_info_btn)
        card_top_row.addStretch()
        card_layout.addLayout(card_top_row)

        update_row = QHBoxLayout()
        update_row.setSpacing(10)
        self.update_status_label = QLabel()
        self.update_status_label.setObjectName("settingsLabel")
        self.update_status_label.setWordWrap(True)
        self.update_action_button = QPushButton()
        self.update_action_button.setCursor(Qt.PointingHandCursor)
        self.update_action_button.clicked.connect(self.update_action_requested.emit)
        update_row.addWidget(self.update_status_label, 1)
        update_row.addWidget(self.update_action_button)
        card_layout.addLayout(update_row)
        self.set_update_state({"state": "idle", "version": None, "percent": 0, "checked": False})

        channel_row = QHBoxLayout()
        channel_row.setSpacing(14)

        self._group_update_channel = QButtonGroup(self)
        self._radio_update_stable = self._make_radio(self.tr("Solo releases oficiales"), "stable")
        self._radio_update_stable.setToolTip(self.tr("Solo versiones estables, ya probadas"))
        self._radio_update_beta = self._make_radio(self.tr("Todas (incluye experimentales)"), "beta")
        self._radio_update_beta.setToolTip(self.tr("También compilaciones de prueba, antes de que salgan como estables"))
        self._group_update_channel.addButton(self._radio_update_stable, 0)
        self._group_update_channel.addButton(self._radio_update_beta, 1)
        self._group_update_channel.idClicked.connect(self._on_update_channel_radio_changed)

        channel_row.addWidget(self._radio_update_stable)
        channel_row.addWidget(self._radio_update_beta)
        channel_row.addStretch()
        card_layout.addLayout(channel_row)

        self.content_layout.addWidget(self.update_channel_card)

        # --- SECCIÓN: ASPECTO ---
        self.aspecto_label = QLabel(self.tr("Idioma"))
        self.aspecto_label.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(self.aspecto_label)

        # 1. Idioma
        self.lang_row = QHBoxLayout()
        self.lang_label = QLabel(self.tr("Idioma de la aplicación"))
        self.lang_label.setObjectName("settingsLabel")
        
        self.lang_combo = AutoPopupComboBox()
        self.lang_combo.setFixedWidth(180)
        self.lang_combo.addItem("Español", "es")
        self.lang_combo.addItem("English", "en")
        self.lang_combo.addItem("Português (Brasil)", "pt_BR")
        
        self.lang_row.addWidget(self.lang_label)
        self.lang_row.addStretch()
        self.lang_row.addWidget(self.lang_combo)
        self.content_layout.addLayout(self.lang_row)

        self._build_launcher_section()

        # --- SECCIÓN: COMPORTAMIENTO ---
        self.comp_label = QLabel(self.tr("Comportamiento"))
        self.comp_label.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(self.comp_label)

        # 3. Switch: Análisis automático
        self.auto_row = QHBoxLayout()
        self.auto_label = QLabel(self.tr("Analizar automáticamente al pegar URL"))
        self.auto_label.setObjectName("settingsLabel")
        
        self.auto_switch = ToggleSwitch()
        self.auto_row.addWidget(self.auto_label)
        self.auto_row.addStretch()
        self.auto_row.addWidget(self.auto_switch)
        self.content_layout.addLayout(self.auto_row)

        # 4. Switch: Auto-pegar URL del portapapeles
        self.paste_row = QHBoxLayout()
        self.paste_vbox = QVBoxLayout()
        
        self.paste_label = QLabel(self.tr("Auto-pegar URL del portapapeles"))
        self.paste_label.setObjectName("settingsLabel")
        
        self.paste_desc = QLabel(self.tr("Al volver a la ventana, pega automáticamente la URL copiada en el campo de análisis."))
        set_themed_style(self.paste_desc, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")
        self.paste_desc.setWordWrap(True)
        
        self.paste_vbox.addWidget(self.paste_label)
        self.paste_vbox.addWidget(self.paste_desc)
        
        self.paste_switch = ToggleSwitch()
        
        self.paste_row.addLayout(self.paste_vbox, 1)
        self.paste_row.addWidget(self.paste_switch)
        self.content_layout.addLayout(self.paste_row)

        # 5. Switch: Compatibilidad Adobe (Selección predeterminada)
        self.adobe_row = QHBoxLayout()
        self.adobe_vbox = QVBoxLayout()
        
        self.adobe_label = QLabel(self.tr("Selección predeterminada para Adobe"))
        self.adobe_label.setObjectName("settingsLabel")
        
        self.adobe_desc = QLabel(self.tr("Si está activo, preseleccionará el formato más compatible (✨). Si no, la mejor calidad absoluta."))
        self.adobe_desc.setWordWrap(True)
        set_themed_style(self.adobe_desc, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;") # Compact description
        
        self.adobe_vbox.addWidget(self.adobe_label)
        self.adobe_vbox.addWidget(self.adobe_desc)
        
        self.adobe_switch = ToggleSwitch()
        
        self.adobe_row.addLayout(self.adobe_vbox, 1)
        self.adobe_row.addWidget(self.adobe_switch)
        self.content_layout.addLayout(self.adobe_row)

        # 5b. Switch: Desplazamiento con rueda en menús desplegables
        self.combo_wheel_row = QHBoxLayout()
        self.combo_wheel_vbox = QVBoxLayout()

        self.combo_wheel_label = QLabel(self.tr("Cambiar opción con la rueda en menús"))
        self.combo_wheel_label.setObjectName("settingsLabel")

        self.combo_wheel_desc = QLabel(self.tr("Permite cambiar la opción seleccionada al pasar la rueda del ratón sobre un menú cerrado. Si está desactivado (recomendado), la rueda desplazará la página normalmente."))
        self.combo_wheel_desc.setWordWrap(True)
        set_themed_style(self.combo_wheel_desc, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")

        self.combo_wheel_vbox.addWidget(self.combo_wheel_label)
        self.combo_wheel_vbox.addWidget(self.combo_wheel_desc)

        self.combo_wheel_switch = ToggleSwitch()

        self.combo_wheel_row.addLayout(self.combo_wheel_vbox, 1)
        self.combo_wheel_row.addWidget(self.combo_wheel_switch)
        self.content_layout.addLayout(self.combo_wheel_row)

        # 6. Botón: Restablecer Tutoriales
        self.tutorials_row = QHBoxLayout()
        self.tutorials_vbox = QVBoxLayout()
        
        self.tutorials_label = QLabel(self.tr("Tutoriales interactivos"))
        self.tutorials_label.setObjectName("settingsLabel")
        
        self.tutorials_desc = QLabel(self.tr("Si deseas volver a ver los tutoriales iniciales de cada pestaña, puedes restablecerlos aquí."))
        set_themed_style(self.tutorials_desc, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")
        self.tutorials_desc.setWordWrap(True)
        
        self.tutorials_vbox.addWidget(self.tutorials_label)
        self.tutorials_vbox.addWidget(self.tutorials_desc)
        
        self.btn_reset_tutorials = QPushButton(self.tr("Restablecer"))
        self.btn_reset_tutorials.setCursor(Qt.PointingHandCursor)
        self.btn_reset_tutorials.setFixedWidth(120)
        self.btn_reset_tutorials.setProperty("variant", "secondary")
        self.btn_reset_tutorials.clicked.connect(self._on_reset_tutorials_clicked)
        
        self.tutorials_row.addLayout(self.tutorials_vbox, 1)
        self.tutorials_row.addWidget(self.btn_reset_tutorials)
        self.content_layout.addLayout(self.tutorials_row)

        self._build_sounds_section()

        # Finalizar setup del scroll area
        self.scroll_area.setWidget(self.scroll_content)
        self.main_layout.addWidget(self.scroll_area)

        # Configuración de colores del switch (basado en tema)
        self.update_switch_colors()
        from gui.theme_manager import get_theme_manager
        get_theme_manager().theme_changed.connect(lambda _tokens: self.update_switch_colors())

        # Connections
        self.lang_combo.currentIndexChanged.connect(self.on_language_selection)
        self.auto_switch.toggled.connect(self.on_auto_analyze_toggled)
        self.paste_switch.toggled.connect(self.on_auto_paste_toggled)
        self.adobe_switch.toggled.connect(self.on_adobe_compat_toggled)
        self.combo_wheel_switch.toggled.connect(self.on_combo_wheel_toggled)


    # ── SECCIÓN: DOWP QUICK (ver core/quick_launcher/startup.py) ─────────────
    def _build_launcher_section(self):
        from core.quick_launcher import hotkeys, settings, startup
        self.launcher_switch = self.launcher_system_switch = None
        if not startup.available():
            return
        title = QLabel(self.tr("DowP Quick"))
        title.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(title)
        rows = []
        for name, text in (
            (self.tr("Lanzador rápido"), self.tr("Una barra que se abre con {0} encima de cualquier programa para descargar, recortar o convertir. El atajo se cambia en Atajos de teclado.").format(hotkeys.label(settings.load_hotkey()))),
            (self.tr("Iniciar con el sistema"), self.tr("Queda listo al encender el equipo, junto al reloj. Si lo apagas, se abre junto con DowP.")),
        ):
            row, column = QHBoxLayout(), QVBoxLayout()
            label, description, switch = QLabel(name), QLabel(text), ToggleSwitch()
            label.setObjectName("settingsLabel")
            description.setWordWrap(True)
            set_themed_style(description, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")
            column.addWidget(label)
            column.addWidget(description)
            row.addLayout(column, 1)
            row.addWidget(switch)
            self.content_layout.addLayout(row)
            rows.append((label, description, switch))
        self.launcher_switch = rows[0][2]
        self._launcher_system_row = rows[1]
        self.launcher_system_switch = rows[1][2]
        self.launcher_switch.toggled.connect(self._on_launcher_toggled)
        self.launcher_system_switch.toggled.connect(self._on_launcher_system_toggled)
        # El lanzador tiene su propia ventana para cambiarlo.
        QGuiApplication.instance().applicationStateChanged.connect(self._on_app_state)

    def _on_app_state(self, state):
        if state == Qt.ApplicationActive and self.isVisible():
            self._load_launcher_settings()

    def _load_launcher_settings(self):
        """Se relee al mostrarse: también se cambia en el aviso y en el Administrador de tareas."""
        if not self.launcher_switch:
            return
        from core.quick_launcher import startup
        on = startup.enabled()
        for switch, value in ((self.launcher_switch, on), (self.launcher_system_switch, on and startup.with_system())):
            if switch.isChecked() != value:
                loading, self._is_loading = self._is_loading, True
                switch.setChecked(value)
                self._is_loading = loading
        for widget in self._launcher_system_row:
            widget.setEnabled(on)

    def showEvent(self, event):
        super().showEvent(event)
        self._load_launcher_settings()

    def _on_launcher_toggled(self, checked):
        if self._is_loading: return
        from core.quick_launcher import control, startup
        if checked:
            if not startup.enable(True):
                startup.disable()
                QMessageBox.warning(self, self.tr("DowP Quick"), self.tr("No se pudo abrir el lanzador."))
        elif not control.active_downloads() or QMessageBox.question(
                self, self.tr("DowP Quick"),
                self.tr("El lanzador está descargando. Si lo apagas, se cancela lo que tiene en curso. ¿Apagarlo?")) == QMessageBox.StandardButton.Yes:
            startup.disable()
        self._load_launcher_settings()

    def _on_launcher_system_toggled(self, checked):
        if self._is_loading: return
        from core.quick_launcher import startup
        startup.set_with_system(checked)
        self._load_launcher_settings()

    # ── SECCIÓN: SONIDOS (ver core/utils/sound_notifier.py) ──────────────────
    def _build_sounds_section(self):
        from core.utils import sound_notifier as sn

        self.sounds_label = QLabel(self.tr("Sonidos"))
        self.sounds_label.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(self.sounds_label)

        # Activar / desactivar
        enable_row = QHBoxLayout()
        enable_vbox = QVBoxLayout()
        enable_label = QLabel(self.tr("Sonido al terminar un proceso"))
        enable_label.setObjectName("settingsLabel")
        enable_desc = QLabel(self.tr(
            "Suena al terminar en Modo Rápido, Proceso Avanzado, Herramientas Multimedia "
            "y Herramientas de Imagen. Un sonido para cuando todo sale bien y otro si algo falla."))
        set_themed_style(enable_desc, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")
        enable_desc.setWordWrap(True)
        enable_vbox.addWidget(enable_label)
        enable_vbox.addWidget(enable_desc)
        self.sound_switch = ToggleSwitch()
        enable_row.addLayout(enable_vbox, 1)
        enable_row.addWidget(self.sound_switch)
        self.content_layout.addLayout(enable_row)

        # Cuándo sonar
        when_row = QHBoxLayout()
        self.sound_when_label = QLabel(self.tr("Cuándo sonar"))
        self.sound_when_label.setObjectName("settingsLabel")
        self.sound_when_combo = AutoPopupComboBox()
        self.sound_when_combo.setFixedWidth(220)
        self.sound_when_combo.addItem(self.tr("Al terminar todo"), sn.WHEN_GROUP)
        self.sound_when_combo.addItem(self.tr("Al terminar cada elemento"), sn.WHEN_ITEM)
        self.sound_when_combo.addItem(self.tr("Ambos"), sn.WHEN_BOTH)
        self.sound_when_combo.setToolTip(self.tr(
            "Al terminar todo: un solo sonido cuando acaba toda la tanda (de error si algo falló).\n"
            "Al terminar cada elemento: un sonido por cada descarga, archivo o imagen.\n"
            "Ambos: por cada elemento y también al final."))
        when_row.addWidget(self.sound_when_label)
        when_row.addStretch()
        when_row.addWidget(self.sound_when_combo)
        self.content_layout.addLayout(when_row)

        # Sonido de éxito / de error
        self._sound_name_labels = {}
        self._sound_reset_buttons = {}
        self._sound_rows_widgets = [self.sound_when_label, self.sound_when_combo]
        for kind, title in ((sn.KIND_SUCCESS, self.tr("Sonido de éxito")),
                            (sn.KIND_ERROR, self.tr("Sonido de error"))):
            row = QHBoxLayout()
            vbox = QVBoxLayout()
            label = QLabel(title)
            label.setObjectName("settingsLabel")
            name_label = QLabel()
            set_themed_style(name_label, lambda: f"color: {get_theme_token('texto_tenue', '#888888')}; font-size: 11px;")
            vbox.addWidget(label)
            vbox.addWidget(name_label)

            btn_test = QPushButton(self.tr("Probar"))
            btn_test.setProperty("variant", "secondary")
            btn_test.setCursor(Qt.PointingHandCursor)
            btn_test.setFixedWidth(80)
            btn_test.clicked.connect(lambda _=False, k=kind: sn.get_sound_notifier().play(k, force=True))

            btn_choose = QPushButton(self.tr("Elegir..."))
            btn_choose.setProperty("variant", "secondary")
            btn_choose.setCursor(Qt.PointingHandCursor)
            btn_choose.setFixedWidth(90)
            btn_choose.setToolTip(self.tr("WAV, MP3 u OGG, de hasta 10 segundos y 2 MB."))
            btn_choose.clicked.connect(lambda _=False, k=kind: self._on_choose_sound(k))

            btn_reset = QPushButton(self.tr("Restablecer"))
            btn_reset.setProperty("variant", "secondary")
            btn_reset.setCursor(Qt.PointingHandCursor)
            btn_reset.setFixedWidth(120)
            btn_reset.setToolTip(self.tr("Volver al sonido predeterminado de DowP"))
            btn_reset.clicked.connect(lambda _=False, k=kind: self._on_reset_sound(k))

            row.addLayout(vbox, 1)
            row.addWidget(btn_test)
            row.addWidget(btn_choose)
            row.addWidget(btn_reset)
            self.content_layout.addLayout(row)

            self._sound_name_labels[kind] = name_label
            self._sound_reset_buttons[kind] = btn_reset
            self._sound_rows_widgets += [label, name_label, btn_test, btn_choose, btn_reset]

        # Volumen
        from PySide6.QtWidgets import QSlider
        volume_row = QHBoxLayout()
        self.sound_volume_label = QLabel(self.tr("Volumen"))
        self.sound_volume_label.setObjectName("settingsLabel")
        self.sound_volume_slider = QSlider(Qt.Horizontal)
        self.sound_volume_slider.setRange(0, 100)
        self.sound_volume_slider.setFixedWidth(180)
        self.sound_volume_value = QLabel()
        self.sound_volume_value.setFixedWidth(40)
        volume_row.addWidget(self.sound_volume_label)
        volume_row.addStretch()
        volume_row.addWidget(self.sound_volume_slider)
        volume_row.addWidget(self.sound_volume_value)
        self.content_layout.addLayout(volume_row)
        self._sound_rows_widgets += [self.sound_volume_label, self.sound_volume_slider, self.sound_volume_value]

        self.sound_switch.toggled.connect(self._on_sound_enabled_toggled)
        self.sound_when_combo.currentIndexChanged.connect(self._on_sound_when_changed)
        self.sound_volume_slider.valueChanged.connect(self._on_sound_volume_changed)
        # Se guarda al soltar el control, no en cada paso (cada guardado escribe config.json).
        self.sound_volume_slider.sliderReleased.connect(lambda: save_config(get_config()))

    def _load_sound_settings(self):
        from core.utils import sound_notifier as sn
        config = get_config()
        self.sound_switch.setChecked(bool(config.get(sn.CFG_ENABLED, True)))
        index = self.sound_when_combo.findData(config.get(sn.CFG_WHEN, sn.WHEN_GROUP))
        self.sound_when_combo.setCurrentIndex(index if index >= 0 else 0)
        volume = int(config.get(sn.CFG_VOLUME, 70))
        self.sound_volume_slider.setValue(volume)
        self.sound_volume_value.setText(f"{volume}%")
        self._refresh_sound_names()
        self._update_sound_rows_enabled()

    def _refresh_sound_names(self):
        from core.utils import sound_notifier as sn
        config = get_config()
        for kind, label in self._sound_name_labels.items():
            custom = config.get(sn.CFG_CUSTOM[kind], "")
            has_custom = bool(custom) and os.path.isfile(custom)
            name = config.get(sn.CFG_CUSTOM_NAME[kind], "") if has_custom else ""
            label.setText(name or (self.tr("Personalizado") if has_custom else self.tr("Predeterminado")))
            self._sound_reset_buttons[kind].setEnabled(has_custom and self.sound_switch.isChecked())

    def _update_sound_rows_enabled(self):
        enabled = self.sound_switch.isChecked()
        for widget in self._sound_rows_widgets:
            widget.setEnabled(enabled)
        if enabled:
            self._refresh_sound_names()

    def _on_sound_enabled_toggled(self, checked):
        self._update_sound_rows_enabled()
        if self._is_loading: return
        from core.utils import sound_notifier as sn
        config = get_config()
        config[sn.CFG_ENABLED] = checked
        save_config(config)
        logger.info(f"GeneralPage: Sonido al terminar procesos: {checked}")

    def _on_sound_when_changed(self, index):
        if self._is_loading: return
        from core.utils import sound_notifier as sn
        config = get_config()
        config[sn.CFG_WHEN] = self.sound_when_combo.itemData(index)
        save_config(config)
        logger.info(f"GeneralPage: Cuándo sonar: {config[sn.CFG_WHEN]}")

    def _on_sound_volume_changed(self, value):
        self.sound_volume_value.setText(f"{value}%")
        if self._is_loading: return
        from core.utils import sound_notifier as sn
        get_config()[sn.CFG_VOLUME] = int(value)

    def _on_choose_sound(self, kind):
        from PySide6.QtWidgets import QFileDialog
        from core.utils import sound_notifier as sn
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Elegir sonido"), "", self.tr("Audio (*.wav *.mp3 *.ogg)"))
        if not path:
            return
        ok, reason = sn.import_custom_sound(path, kind)
        if not ok:
            messages = {
                "ext": self.tr("Formato no admitido. Usa un archivo WAV, MP3 u OGG."),
                "size": self.tr("El archivo pesa más de 2 MB."),
                "duration": self.tr("El sonido dura más de 10 segundos."),
                "ffmpeg": self.tr("Hace falta FFmpeg para preparar el sonido. Instálalo desde Ajustes > Dependencias."),
                "convert": self.tr("No se pudo leer el archivo de audio. Prueba con otro."),
            }
            QMessageBox.warning(self, self.tr("No se pudo usar ese sonido"),
                                messages.get(reason, messages["convert"]))
            return
        self._refresh_sound_names()
        sn.get_sound_notifier().play(kind, force=True)

    def _on_reset_sound(self, kind):
        from core.utils import sound_notifier as sn
        sn.reset_custom_sound(kind)
        self._refresh_sound_names()

    def update_switch_colors(self):
        accent = get_theme_token("acento_primario", "#B9E640")
        off = get_theme_token("switch_apagado", "#333333")
        self.auto_switch.setTrackColors(off, accent)
        self.paste_switch.setTrackColors(off, accent)
        self.adobe_switch.setTrackColors(off, accent)
        if hasattr(self, "combo_wheel_switch"):
            self.combo_wheel_switch.setTrackColors(off, accent)
        if getattr(self, "launcher_switch", None):
            self.launcher_switch.setTrackColors(off, accent)
            self.launcher_system_switch.setTrackColors(off, accent)
        if hasattr(self, "sound_switch"):
            self.sound_switch.setTrackColors(off, accent)

    def load_current_settings(self):
        config = get_config()

        # Load Update Channel
        if config.get("update_channel", "stable") == "beta":
            self._radio_update_beta.setChecked(True)
        else:
            self._radio_update_stable.setChecked(True)

        # Load Language
        lang = config.get("language", "es")
        index = self.lang_combo.findData(lang)
        if index >= 0:
            self.lang_combo.setCurrentIndex(index)
            
        # Load Switches
        self.auto_switch.setChecked(config.get("auto_analyze", True))
        self.paste_switch.setChecked(config.get("auto_paste_url", True))
        self.adobe_switch.setChecked(config.get("adobe_compat_default", True))
        self.combo_wheel_switch.setChecked(config.get("combobox_wheel_scroll", False))
        self._load_sound_settings()
        self._load_launcher_settings()

    def _make_radio(self, text, code):
        rb = QRadioButton(text)
        rb.setProperty("code", code)
        return rb

    def set_update_state(self, snapshot: dict):
        """snapshot: SettingsTab.update_snapshot()."""
        state, version = snapshot["state"], snapshot["version"]
        installed = self.tr("Versión instalada: {0}").format(APP_VERSION)
        button = self.tr("Buscar actualizaciones")
        if state == "checking":
            text = self.tr("Buscando actualizaciones…")
        elif state in ("available", "full_install"):
            text = self.tr("Nueva versión {0} disponible.").format(version) + " " + installed
            button = self.tr("Actualizar") if state == "available" else self.tr("Descargar instalador")
        elif state == "downloading":
            text = self.tr("Descargando la versión {0}…").format(version)
            button = f"{snapshot['percent']} %"
        elif state in ("ready", "applying"):
            text = self.tr("La versión {0} está lista: reinicia DowP para aplicarla.").format(version)
            button = self.tr("Reiniciar") if state == "ready" else self.tr("Reiniciando…")
        else:
            # Sin conexión tampoco hay resultado: no se afirma que sea la última.
            text = installed + ". " + self.tr("No se encontraron versiones nuevas.") if snapshot["checked"] else installed
        self.update_status_label.setText(text)
        self.update_action_button.setText(button)
        self.update_action_button.setEnabled(state not in ("checking", "downloading", "applying"))
        variant = "primary" if state in ("available", "full_install", "ready") else "secondary"
        if self.update_action_button.property("variant") != variant:
            set_button_variant(self.update_action_button, variant)

    def _on_update_channel_radio_changed(self, btn_id):
        if self._is_loading:
            return
        channel = "beta" if btn_id == 1 else "stable"
        config = get_config()
        if config.get("update_channel") != channel or not config.get("update_channel_user_set"):
            config["update_channel"] = channel
            # Elegido a mano: la migración de config_manager ya no lo toca.
            config["update_channel_user_set"] = True
            save_config(config)
            logger.info(f"GeneralPage: Canal de actualizaciones cambiado a '{channel.upper()}'.")
            self.update_channel_changed.emit(channel)

    def on_language_selection(self, index):
        if self._is_loading: return
        lang_code = self.lang_combo.itemData(index)
        config = get_config()
        if config.get("language") != lang_code:
            config["language"] = lang_code
            save_config(config)
            logger.info(f"GeneralPage: Idioma guardado: {lang_code}. Reinicio requerido.")
            self.language_changed.emit(lang_code)
            self._prompt_language_restart()

    def _prompt_language_restart(self):
        """El idioma solo se aplica entero al arrancar: el .qm se instala una vez
        (core/utils/i18n.py) y muchos textos son constantes de módulo ya resueltas
        en el import, así que sin reiniciar la UI quedaría mitad en un idioma y
        mitad en el otro. Se ofrece reiniciar en el momento."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(self.tr("Reinicio necesario"))
        box.setText(self.tr("El idioma cambia al reiniciar DowP."))
        box.setInformativeText(self.tr(
            "La preferencia ya quedó guardada. Si sigues sin reiniciar, la interfaz "
            "se queda en el idioma actual hasta la próxima vez que abras la aplicación."
        ))
        btn_restart = box.addButton(self.tr("Reiniciar ahora"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("Más tarde"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_restart)
        try:
            from gui.dialogs.dialogs import _apply_dialog_styles
            _apply_dialog_styles(box)
        except Exception as e:
            logger.error(f"GeneralPage: no se pudieron aplicar estilos al diálogo de reinicio: {e}")
        box.exec()

        if box.clickedButton() is not btn_restart:
            logger.info("GeneralPage: reinicio pospuesto por el usuario tras cambiar de idioma.")
            return

        from core.utils.app_restart import restart_app
        if restart_app():
            from PySide6.QtWidgets import QApplication
            QApplication.instance().quit()
        else:
            QMessageBox.warning(
                self,
                self.tr("No se pudo reiniciar"),
                self.tr("Cierra y vuelve a abrir DowP a mano para aplicar el idioma nuevo."),
            )

    def on_auto_analyze_toggled(self, checked):
        if self._is_loading: return
        config = get_config()
        config["auto_analyze"] = checked
        save_config(config)
        logger.info(f"GeneralPage: Auto-análisis cambiado a: {checked}")

    def on_auto_paste_toggled(self, checked):
        if self._is_loading: return
        config = get_config()
        config["auto_paste_url"] = checked
        save_config(config)
        # Actualizar el monitor en tiempo real
        from core.utils.clipboard_monitor import ClipboardURLMonitor
        ClipboardURLMonitor.instance().set_enabled(checked)
        logger.info(f"GeneralPage: Auto-pegar URL cambiado a: {checked}")

    def on_adobe_compat_toggled(self, checked):
        if self._is_loading: return
        config = get_config()
        config["adobe_compat_default"] = checked
        save_config(config)
        logger.info(f"GeneralPage: Selección Adobe por defecto cambiada a: {checked}")

    def on_combo_wheel_toggled(self, checked):
        if self._is_loading: return
        config = get_config()
        config["combobox_wheel_scroll"] = checked
        save_config(config)
        logger.info(f"GeneralPage: Scroll de rueda en menús cambiado a: {checked}")

    def _on_reset_tutorials_clicked(self):
        config = get_config()
        config["tutorial_quick_mode_seen"] = False
        config["tutorial_advanced_process_seen"] = False
        config["tutorial_image_tools_seen"] = False
        config["tutorial_video_tools_seen"] = False
        config["tutorial_editing_media_seen"] = False
        config["tutorial_subclip_seen"] = False
        save_config(config)
        
        QMessageBox.information(
            self,
            self.tr("Tutoriales restablecidos"),
            self.tr("Los tutoriales interactivos volverán a mostrarse la próxima vez que abras sus respectivas pestañas.")
        )
        logger.info("GeneralPage: Tutoriales interactivos restablecidos.")

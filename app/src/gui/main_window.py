# src/gui/main_window.py
import sys
import os
import time
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QTabWidget,
                             QApplication, QHBoxLayout, QPushButton, QFrame, QLabel)
from PySide6.QtCore import Qt, QPoint, QSize
from PySide6.QtGui import QIcon
from core.logger.logger_manager import logger
from core.utils.paths import get_src_dir
from gui.theme_manager import get_theme_manager
from gui.styles import get_theme_token, generate_tinted_svg, register_theme_callback
from gui.widgets.title_bar import CustomTitleBar
from gui.widgets.tab_drag_hover import TabBarDragHoverSwitcher
from gui.widgets.update_hint import UpdateHint
from gui.widgets.animated_tab_indicator import AnimatedTabIndicator
from core.utils.i18n import load_language
from core.utils.config_manager import get_config
from core.utils import startup_timer
from gui.app_event_filters import seconds_since_user_input
from gui.widgets.lazy_tab_widget import LazyTabWidget

# Import Tab Views
from gui.tabs.advanced_process.advanced_process_view import AdvancedProcessTab
from gui.tabs.quick_mode.quick_mode_view import QuickModeTab
from gui.tabs.image_tools.image_tools_view import ImageToolsTab
from gui.tabs.video_tools.video_tools_view import VideoToolsTab
from gui.tabs.ai_tools.ai_tools_view import AIToolsTab
from gui.tabs.editing_media.editing_media_view import EditingMediaTab
from gui.tabs.settings.settings_view import SettingsTab

from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QRadialGradient, QCursor
from PySide6.QtCore import Qt, QPointF, QSize, QTimer

# ── Estructuras/constantes Win32 para el chrome nativo sin bordes (ver nativeEvent
# de MainWindow) -- definidas una sola vez a nivel de módulo, no en cada evento de
# mouse durante drag/resize. Windows-only a propósito: en Mac/Linux el snap de
# ventana ya se resuelve con QWindow.startSystemMove() (ver title_bar.py).
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long), ("top", ctypes.c_long),
            ("right", ctypes.c_long), ("bottom", ctypes.c_long),
        ]

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [
            ("rgrc", _RECT * 3),
            ("lppos", ctypes.c_void_p),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    _user32 = ctypes.windll.user32
    _user32.MonitorFromWindow.restype = ctypes.c_void_p
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromRect.restype = ctypes.c_void_p
    _user32.MonitorFromRect.argtypes = [ctypes.POINTER(_RECT), wintypes.DWORD]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]

    _WM_NCCALCSIZE = 0x0083
    _WM_NCHITTEST = 0x0084
    _HTCLIENT = 1
    _HTCAPTION = 2
    _MONITOR_DEFAULTTONEAREST = 2
    _WVR_REDRAW = 0x0300


def make_led_icon(color_hex: str, size: int = 32, glow: bool = True) -> QIcon:
    """Genera un ícono de luz LED circular nítido con resplandor suave y reflejo especular."""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)

    center = QPointF(size / 2.0, size / 2.0)
    base_color = QColor(color_hex)

    if glow:
        # Halo de resplandor difuso
        gradient = QRadialGradient(center, size / 2.0)
        c_glow = QColor(base_color)
        c_glow.setAlpha(95)
        c_transparent = QColor(base_color)
        c_transparent.setAlpha(0)
        gradient.setColorAt(0.0, c_glow)
        gradient.setColorAt(0.65, c_glow)
        gradient.setColorAt(1.0, c_transparent)
        painter.setBrush(gradient)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(center, size / 2.0 - 1, size / 2.0 - 1)

    # Núcleo sólido del LED
    core_radius = size * 0.28
    painter.setBrush(base_color)
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(center, core_radius, core_radius)

    # Reflejo especular (punto de luz 3D)
    specular_radius = core_radius * 0.35
    specular_offset = core_radius * 0.3
    spec_center = QPointF(center.x() - specular_offset, center.y() - specular_offset)
    spec_color = QColor(255, 255, 255, 170)
    painter.setBrush(spec_color)
    painter.drawEllipse(spec_center, specular_radius, specular_radius)

    painter.end()
    return QIcon(pix)


class HoverIconButton(QPushButton):
    """Botón totalmente transparente que agranda su ícono en hover sin recuadro de fondo."""
    def __init__(self, normal_size=(22, 22), hover_size=(26, 26), parent=None):
        super().__init__(parent)
        self.normal_icon_size = QSize(*normal_size)
        self.hover_icon_size = QSize(*hover_size)
        self.setIconSize(self.normal_icon_size)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QPushButton {
                background: transparent !important;
                background-color: transparent !important;
                border: none !important;
                padding: 0px !important;
                outline: none !important;
            }
            QPushButton:hover {
                background: transparent !important;
                background-color: transparent !important;
                border: none !important;
            }
            QPushButton:pressed {
                background: transparent !important;
                background-color: transparent !important;
                border: none !important;
            }
        """)

    def enterEvent(self, event):
        self.setIconSize(self.hover_icon_size)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setIconSize(self.normal_icon_size)
        super().leaveEvent(event)


from PySide6.QtCore import Qt, QPointF, QSize, QThread, QTimer, QRectF, QVariantAnimation, QEasingCurve, Signal
from gui.styles import apply_shapes


class _LocateEditorsThread(QThread):
    """Busca en segundo plano los editores activados: recorre carpetas, el registro o Spotlight."""
    located = Signal(dict)

    def __init__(self, saved_paths, parent=None):
        super().__init__(parent)
        self._saved_paths = saved_paths

    def run(self):
        from core.setup.editor_detection import locate_editors
        try:
            self.located.emit(locate_editors(self._saved_paths))
        except Exception as e:
            from core.logger.logger_manager import logger
            logger.warning(f"No se pudo comprobar qué editores están instalados: {e}")


class EditorAppWidget(QWidget):
    """Widget de editor NLE con icono nítido, animación de respiración al iniciar y línea verde cuando está conectado."""
    def __init__(self, app_id, svg_name, app_name, exe_path, icons_dir, parent_corner, parent=None):
        super().__init__(parent)
        self.app_id = app_id
        self.svg_name = svg_name
        self.app_name = app_name
        self.exe_path = exe_path
        self.icons_dir = icons_dir
        self.parent_corner = parent_corner
        self.icon_path = os.path.join(icons_dir, svg_name)

        self.setFixedSize(30, 38)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("background: transparent !important; border: none !important;")

        self._state = 1  # 1=Cerrado, 2=Abierto, 3=Conectado
        self._is_active = False
        self._is_running = False
        self._is_hovered = False
        self._is_launching = False
        self._pulse_opacity = 0.35

        # Animación de respiración suave (pulso de opacidad)
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.30)
        self._pulse_anim.setKeyValueAt(0.5, 1.0)
        self._pulse_anim.setEndValue(0.30)
        self._pulse_anim.setDuration(1200)
        self._pulse_anim.setEasingCurve(QEasingCurve.InOutSine)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse_value)

        self._update_tooltip()

    def _on_pulse_value(self, val):
        self._pulse_opacity = float(val)
        self.update()

    def start_launching_animation(self):
        """Inicia el efecto de respiración al lanzar la app."""
        self._is_launching = True
        self._pulse_anim.start()
        self._update_tooltip()
        # Timeout de seguridad de 60s
        QTimer.singleShot(60000, self.stop_launching_animation)

    def stop_launching_animation(self):
        """Detiene el efecto de respiración una vez abierta o por timeout."""
        if self._is_launching:
            self._is_launching = False
            self._pulse_anim.stop()
            self._update_tooltip()
            self.update()

    def set_app_status(self, is_active: bool, is_running: bool):
        if is_running or is_active:
            self.stop_launching_animation()
        self._is_active = is_active
        self._is_running = is_running
        if is_active:
            self._state = 3
        elif is_running:
            self._state = 2
        else:
            if not self._is_launching:
                self._state = 1
        self._update_tooltip()
        self.update()

    def _update_tooltip(self):
        if self._is_launching:
            self.setToolTip(self.tr("{0} (Iniciando...)").format(self.app_name))
        elif self._state == 3:
            self.setToolTip(self.tr("{0} (Conectado y Vinculado)").format(self.app_name))
        elif self._state == 2:
            self.setToolTip(self.tr("{0} (Abierto - Sin vincular)").format(self.app_name))
        else:
            self.setToolTip(self.tr("{0} (Cerrado - Clic para abrir)").format(self.app_name))

    def enterEvent(self, event):
        self._is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.parent_corner._show_app_icon_context_menu(self, event.globalPosition().toPoint())
        else:
            self.parent_corner.on_app_icon_clicked(self)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        # 1. Opacidad según estado
        if self._is_launching:
            opacity = self._pulse_opacity
        elif self._state == 3:
            opacity = 1.0
        elif self._state == 2:
            opacity = 1.0 if self._is_hovered else 0.85
        else:
            opacity = 0.65 if self._is_hovered else 0.35
        painter.setOpacity(opacity)

        # 2. Dibujar Icono SVG (tamaño amplio y nítido)
        icon_size = 30 if self._is_hovered else 27
        if os.path.exists(self.icon_path):
            pix = QPixmap(self.icon_path).scaled(icon_size, icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            x = (self.width() - icon_size) / 2.0
            y = (self.height() - 5 - icon_size) / 2.0
            painter.drawPixmap(int(x), int(y), pix)

        # 3. Línea indicadora verde brillante en la parte inferior si está conectado
        if self._is_active:
            painter.setOpacity(1.0)
            painter.setBrush(QColor("#00e676"))
            painter.setPen(Qt.NoPen)
            line_w = 20
            line_h = 2.5
            line_x = (self.width() - line_w) / 2.0
            line_y = self.height() - line_h - 1
            painter.drawRoundedRect(QRectF(line_x, line_y, line_w, line_h), 1.25, 1.25)

        painter.end()


class EditorStatusCornerWidget(QWidget):
    """Widget de la esquina superior derecha para el control global de NLEs y acceso a Ajustes."""
    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        
        self.icons_dir = os.path.join(get_src_dir(), "assets", "icons", "svg")

        # Layout principal de la esquina
        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(6, 0, 10, 0)
        self.layout.setSpacing(16)  # Separación generosa entre el bloque de editores y Ajustes
        self.layout.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
        
        # Subcontenedor para el grupo de Editores (Luz indicadora + Íconos de programas juntos y compactos)
        self.editors_container = QWidget()
        self.editors_layout = QHBoxLayout(self.editors_container)
        self.editors_layout.setContentsMargins(0, 0, 0, 0)
        self.editors_layout.setSpacing(1)  # Íconos muy juntos
        self.editors_layout.setAlignment(Qt.AlignVCenter | Qt.AlignRight)

        # 1. Luz LED / Indicador compacto
        self.btn_toggle = HoverIconButton(normal_size=(14, 14), hover_size=(16, 16))
        self.btn_toggle.setCheckable(True)
        self.btn_toggle.setChecked(True)
        self.btn_toggle.setFixedSize(QSize(20, 20))
        self.btn_toggle.setToolTip(self.tr("Auto-enviar"))

        # 2. Botón de Ajustes (más grande, separado a la derecha)
        self.btn_settings = HoverIconButton(normal_size=(25, 25), hover_size=(29, 29))
        self.btn_settings.setFixedSize(QSize(38, 38))
        self._apply_settings_icon()
        register_theme_callback(self.btn_settings, "icono_tema", self._apply_settings_icon)
        self.btn_settings.setToolTip(self.tr("Ajustes"))

        # Punto rojo de "hay una actualización" -- hijo del propio botón para no
        # necesitar reposicionarlo si el layout cambia; oculto hasta que
        # set_update_badge_visible(True) diga lo contrario (ver
        # SettingsTab.update_status_changed, conectado desde MainWindow).
        self.update_badge = QLabel(self.btn_settings)
        self.update_badge.setFixedSize(10, 10)
        self._apply_badge_style()
        register_theme_callback(self.update_badge, "punto_tema", self._apply_badge_style)
        self.update_badge.move(26, 0)
        self.update_badge.hide()

        # Íconos LED cacheados
        self._led_green = make_led_icon("#00e676", size=32, glow=True)   # Verde: conectado
        self._led_yellow = make_led_icon("#f1c40f", size=32, glow=True)  # Amarillo: abierto sin vincular
        self._led_gray = make_led_icon("#707070", size=32, glow=False)   # Gris: ningún editor abierto
        self._led_red = make_led_icon("#ff4d4d", size=32, glow=True)     # Rojo: pausado

        self.btn_toggle.toggled.connect(self.on_toggle)
        self.btn_settings.clicked.connect(self.on_settings_clicked)

        # Añadir Luz al subcontenedor de editores
        self.editors_layout.addWidget(self.btn_toggle)

        # Añadir subcontenedor de editores y botón de Ajustes al layout principal
        self.layout.addWidget(self.editors_container)
        self.layout.addWidget(self.btn_settings)

        self.app_icons = {}
        self._active_editor = None
        self._process_status = {}
        self._locate_thread = None
        self._build_app_icons()
        self.update_ui_state()

    def _is_app_visible(self, app_id, integrations):
        # La configuración puede venir de otro sistema: Adobe no existe en Linux, y VEGAS solo en Windows.
        if app_id != "davinci" and (sys.platform.startswith("linux") or (app_id == "vegas" and sys.platform != "win32")):
            return False
        from core.setup.editor_detection import is_editor_present
        return is_editor_present(app_id, integrations, self._process_status, self._active_editor)

    def _locate_editors(self):
        """Ruta que ya no existe: el programa se actualizó (se guarda la nueva) o se desinstaló
        (se oculta el ícono, sin desactivarlo: si se reinstala, vuelve solo)."""
        if self._locate_thread is not None:
            return
        integrations = get_config().get('integrations', {})
        lost = {}
        for app_id in ("premiere", "aftereffects", "photoshop", "davinci", "vegas"):
            path = integrations.get(f"{app_id}_path", "")
            if integrations.get(f"{app_id}_enabled", False) and not (path and os.path.exists(path)):
                lost[app_id] = path
        if not lost:
            return
        self._locate_thread = _LocateEditorsThread(lost, self)
        self._locate_thread.located.connect(self._on_editors_located)
        self._locate_thread.finished.connect(self._on_locate_finished)
        self._locate_thread.start()

    def _on_editors_located(self, paths):
        from core.logger.logger_manager import logger
        config = get_config()
        integrations = config.setdefault('integrations', {})
        changed = False
        for app_id, path in paths.items():
            saved = integrations.get(f"{app_id}_path", "")
            if path and not (saved and os.path.exists(saved)):  # pudo elegirse otra mientras tanto
                logger.info(f"[Editores] {app_id}: ruta actualizada a {path}")
                integrations[f"{app_id}_path"] = path
                changed = True
            elif not path:
                logger.info(f"[Editores] {app_id}: no se encuentra en el equipo.")
        if changed:
            from core.utils.config_manager import save_config
            save_config(config)
        self._build_app_icons()
        self.update_ui_state()

    def _on_locate_finished(self):
        self._locate_thread.deleteLater()
        self._locate_thread = None

    def _build_app_icons(self):
        """Crea (o recrea) los íconos de apps habilitadas en Integraciones."""
        config = get_config()
        integrations = config.get('integrations', {})

        from core.setup.vegas_setup import get_vegas_version_icon
        import platform
        sys_os = platform.system()
        
        apps = []
        if sys_os != "Linux":
            apps.extend([
                ("premiere", "premiere pro.svg", "Adobe Premiere Pro"),
                ("aftereffects", "after effects.svg", "Adobe After Effects"),
                ("photoshop", "photoshop.svg", "Adobe Photoshop"),
            ])
        apps.append(("davinci", "davinci resolve.svg", "DaVinci Resolve"))
        if sys_os == "Windows":
            apps.append(("vegas", get_vegas_version_icon(), "VEGAS Pro"))

        for app_id, svg_name, app_name in apps:
            is_enabled = self._is_app_visible(app_id, integrations)
            exe_path = integrations.get(f"{app_id}_path", "")
            existing_widget = self.app_icons.get(app_id)

            if is_enabled and existing_widget is None:
                widget = EditorAppWidget(
                    app_id=app_id,
                    svg_name=svg_name,
                    app_name=app_name,
                    exe_path=exe_path,
                    icons_dir=self.icons_dir,
                    parent_corner=self
                )
                # En su sitio de siempre aunque aparezca después que los demás.
                order = [a[0] for a in apps]
                before = sum(1 for a in self.app_icons if order.index(a) < order.index(app_id))
                first = self.editors_layout.indexOf(self.btn_toggle) + 1
                self.editors_layout.insertWidget(first + before, widget)
                self.app_icons[app_id] = widget
            elif is_enabled and existing_widget is not None:
                existing_widget.exe_path = exe_path
            elif not is_enabled and existing_widget is not None:
                self.editors_layout.removeWidget(existing_widget)
                existing_widget.deleteLater()
                del self.app_icons[app_id]

        # Visibilidad condicional: ocultar todo el contenedor de editores si no hay programas
        has_apps = len(self.app_icons) > 0
        self.editors_container.setVisible(has_apps)

    def refresh_app_icons(self):
        """Se llama cuando el usuario activa/desactiva una integración en Ajustes."""
        self._build_app_icons()
        self.update_ui_state()
        self._locate_editors()

    def late_init(self):
        """Llamado después de que EditorIntegrationManager se inicializa en main.py"""
        from core.services.editor_integration_manager import EditorIntegrationManager
        self.editor_manager = EditorIntegrationManager.get_instance()
        if self.editor_manager:
            self.editor_manager.active_editor_changed.connect(self.on_editor_changed)
            self.editor_manager.process_status_changed.connect(self.on_process_changed)
            self.editor_manager.auto_send_changed.connect(self.btn_toggle.setChecked)
            
            self._active_editor = self.editor_manager.active_editor
            self._process_status = self.editor_manager.process_status
            self.btn_toggle.setChecked(self.editor_manager.is_auto_send_enabled)
        self._refresh_visible_apps()
        self.update_ui_state()
        self._locate_editors()

    def _refresh_visible_apps(self):
        """Muestra u oculta los que solo se ven mientras están abiertos."""
        integrations = get_config().get('integrations', {})
        known = ("premiere", "aftereffects", "photoshop", "davinci", "vegas")
        if {a for a in known if self._is_app_visible(a, integrations)} != set(self.app_icons):
            self._build_app_icons()

    def on_editor_changed(self, editor_name):
        self._active_editor = editor_name
        self._refresh_visible_apps()
        self.update_ui_state()

    def on_process_changed(self, status_dict):
        self._process_status = status_dict
        self._refresh_visible_apps()
        self.update_ui_state()

    def on_toggle(self, checked):
        if hasattr(self, 'editor_manager') and self.editor_manager:
            self.editor_manager.set_auto_send(checked)
        self.update_ui_state()

    def update_ui_state(self):
        # 1. Visibilidad condicional del grupo de editores
        has_apps = len(self.app_icons) > 0
        self.editors_container.setVisible(has_apps)

        # 2. Actualizar estado de la luz LED
        is_on = self.btn_toggle.isChecked()
        if not is_on:
            self.btn_toggle.setIcon(self._led_red)
            self.btn_toggle.setToolTip(self.tr("Auto-enviar: DESACTIVADO / PAUSADO (Clic para activar)"))
        else:
            if self._active_editor:
                self.btn_toggle.setIcon(self._led_green)
                self.btn_toggle.setToolTip(self.tr("Auto-enviar a {0}: ACTIVO Y CONECTADO").format(self._active_editor))
            elif any(self._process_status.values()):
                self.btn_toggle.setIcon(self._led_yellow)
                self.btn_toggle.setToolTip(self.tr("Auto-enviar: Editor detectado (sin vincular)"))
            else:
                self.btn_toggle.setIcon(self._led_gray)
                self.btn_toggle.setToolTip(self.tr("Auto-enviar: Ningún editor abierto (En espera)"))

        # 3. Actualizar estado de los widgets de apps
        for app_id, widget in self.app_icons.items():
            is_running = self._process_status.get(app_id, False)
            is_active = (self._active_editor == app_id)
            widget.set_app_status(is_active=is_active, is_running=is_running)

    def _show_app_icon_context_menu(self, widget, global_pos):
        from PySide6.QtWidgets import QMenu, QWidgetAction, QLabel
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtGui import QDesktopServices
        from core.utils.config_manager import get_config, save_config
        from gui.styles import get_theme_token
        from gui.dialogs.dialogs import show_info, show_warning, show_warning_confirm
        
        menu = QMenu(self)
        app_id = widget.app_id
        
        # 1. Título
        title_action = QWidgetAction(menu)
        title_label = QLabel(widget.app_name)
        title_label.setContentsMargins(10, 5, 10, 5)
        title_label.setStyleSheet(f"color: {get_theme_token('texto_gris', '#aaaaaa')}; font-weight: bold;")
        title_action.setDefaultWidget(title_label)
        menu.addAction(title_action)
        
        # 2. Estado
        state_action = QWidgetAction(menu)
        state_label = QLabel()
        state_label.setContentsMargins(10, 0, 10, 5)
        
        state_text = {
            3: self.tr("Estado: Conectado"),
            2: self.tr("Estado: Abierto (sin vincular)"),
            1: self.tr("Estado: Desconectado")
        }.get(widget._state, self.tr("Estado: Desconocido"))
        
        state_color = {
            3: get_theme_token('estado_exito', '#55d17c'),
            2: get_theme_token('estado_alerta', '#ffa500'),
            1: get_theme_token('estado_error', '#ff5555')
        }.get(widget._state, get_theme_token('texto_gris', '#aaaaaa'))
        
        state_label.setText(state_text)
        state_label.setStyleSheet(f"color: {state_color}; font-size: 11px;")
        state_action.setDefaultWidget(state_label)
        menu.addAction(state_action)
        menu.addSeparator()
        
        # 3. Acciones Específicas
        config = get_config()
        integrations = config.setdefault('integrations', {})
        
        def toggle_setting(key, default_val):
            val = not integrations.get(key, default_val)
            integrations[key] = val
            save_config(config)
            
        def do_install(module, name):
            ok, msg = module.install() if hasattr(module, 'install') else module.install_vegas_extension()
            (show_info if ok else show_warning)(self, self.tr("Instalación"), msg)
            
        def do_uninstall(module, name):
            if not show_warning_confirm(self, self.tr("Desinstalar extensión"), self.tr("¿Seguro que deseas desinstalar la extensión de {0}?\nPodrás volver a instalarla luego.").format(name)):
                return
            ok, msg = module.uninstall() if hasattr(module, 'uninstall') else module.uninstall_vegas_extension()
            (show_info if ok else show_warning)(self, self.tr("Desinstalación"), msg)
            
        def open_location(module):
            path = module.get_install_dir() if hasattr(module, 'get_install_dir') else module.get_vegas_extensions_dir()
            if path and __import__("os").path.exists(path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

        if app_id == "vegas":
            act_tl = menu.addAction(self.tr("Importar a la línea de tiempo"))
            act_tl.setCheckable(True)
            act_tl.setChecked(integrations.get('vegas_import_timeline', True))
            act_tl.triggered.connect(lambda checked=False: toggle_setting('vegas_import_timeline', True))
            
            act_img = menu.addAction(self.tr("Importar también imágenes"))
            act_img.setCheckable(True)
            act_img.setChecked(integrations.get('vegas_import_images_timeline', True))
            act_img.triggered.connect(lambda checked=False: toggle_setting('vegas_import_images_timeline', True))
            
            act_bin = menu.addAction(self.tr("Organizar en bin 'DowP'"))
            act_bin.setCheckable(True)
            act_bin.setChecked(integrations.get('vegas_organize_bin', True))
            act_bin.triggered.connect(lambda checked=False: toggle_setting('vegas_organize_bin', True))
            menu.addSeparator()
            
            import core.setup.vegas_setup as vegas_setup
            menu.addAction(self.tr("Reinstalar extensión")).triggered.connect(lambda checked=False: do_install(vegas_setup, "VEGAS"))
            menu.addAction(self.tr("Desinstalar extensión")).triggered.connect(lambda checked=False: do_uninstall(vegas_setup, "VEGAS"))
            menu.addAction(self.tr("Abrir ubicación")).triggered.connect(lambda checked=False: open_location(vegas_setup))
            menu.addSeparator()
            
        elif app_id == "davinci":
            act_tl = menu.addAction(self.tr("Importar a la línea de tiempo"))
            act_tl.setCheckable(True)
            act_tl.setChecked(integrations.get('davinci_import_timeline', True))
            act_tl.triggered.connect(lambda checked=False: toggle_setting('davinci_import_timeline', True))
            
            act_img = menu.addAction(self.tr("Importar también imágenes"))
            act_img.setCheckable(True)
            act_img.setChecked(integrations.get('davinci_import_images_timeline', False))
            act_img.triggered.connect(lambda checked=False: toggle_setting('davinci_import_images_timeline', False))
            
            act_bin = menu.addAction(self.tr("Crear estructura de carpetas"))
            act_bin.setCheckable(True)
            act_bin.setChecked(integrations.get('davinci_create_folders', True))
            act_bin.triggered.connect(lambda checked=False: toggle_setting('davinci_create_folders', True))
            menu.addSeparator()
            
        elif app_id in ["premiere", "aftereffects", "photoshop"]:
            import core.setup.importer_setup as adobe_setup
            menu.addAction(self.tr("Reinstalar extensión")).triggered.connect(lambda checked=False: do_install(adobe_setup, "Adobe"))
            menu.addAction(self.tr("Desinstalar extensión")).triggered.connect(lambda checked=False: do_uninstall(adobe_setup, "Adobe"))
            menu.addAction(self.tr("Abrir ubicación")).triggered.connect(lambda checked=False: open_location(adobe_setup))
            menu.addSeparator()
            
        # 4. Ajustes
        act_configure = menu.addAction(self.tr("Ir a más ajustes..."))
        act_configure.triggered.connect(lambda checked=False: self._open_integration_settings())
        menu.exec(global_pos)

    def _open_integration_settings(self):
        self.main_window.settings_overlay.open_page(6)

    def on_app_icon_clicked(self, widget):
        state = widget._state
        app_id = widget.app_id
        exe_path = widget.exe_path

        if state == 1:
            if exe_path and os.path.exists(exe_path):
                widget.start_launching_animation()
                from core.logger.logger_manager import logger
                from core.setup.editor_detection import launch_editor
                logger.info(f"Lanzando editor (modo desvinculado): {exe_path}")
                try:
                    launch_editor(exe_path)
                except Exception as e:
                    logger.error(f"Error lanzando {app_id}: {e}")
                    widget.stop_launching_animation()
            else:
                from gui.dialogs.dialogs import show_warning
                show_warning(self.main_window, self.tr("Ruta no encontrada"), self.tr("No se encontró el ejecutable en:\n{0}\nConfigura la ruta en Ajustes -> Integraciones.").format(exe_path))
        elif state == 2:
            if hasattr(self, 'editor_manager') and self.editor_manager:
                success = self.editor_manager.force_adobe_target(app_id)
                if not success:
                    from gui.dialogs.dialogs import show_info
                    if app_id == "davinci":
                        show_info(self.main_window, "DaVinci Resolve", self.tr("DaVinci no deja conectar. Actívalo en Preferencias -> Sistema -> General -> External scripting = Local. Desde la versión 21.1 solo funciona con DaVinci Resolve Studio."))
                        return
                    show_info(self.main_window, "DowP Importer", self.tr("La extensión no está respondiendo. Abre el panel de DowP en tu editor para conectar."))
        elif state == 3:
            if hasattr(self, 'editor_manager') and self.editor_manager:
                self.editor_manager.force_adobe_target(None)

    def _apply_badge_style(self):
        # Sin apply_shapes: es un círculo, no una esquina. Con la redondez de un tema de
        # esquinas rectas quedaba cuadrado.
        self.update_badge.setStyleSheet(f"""
            background-color: {get_theme_token("etiqueta_peligro", "#e74c3c")};
            border-radius: 5px;
            border: 1.5px solid {get_theme_token("fondo_principal", "#1a1a1a")};
        """)

    def _apply_settings_icon(self):
        tinted = generate_tinted_svg("settings.svg", get_theme_token("icono_principal", "#e3e3e3"))
        self.btn_settings.setIcon(QIcon(tinted or os.path.join(self.icons_dir, "settings.svg")))

    def on_settings_clicked(self):
        self.main_window.settings_overlay.open_page(0)

    def set_update_badge_visible(self, visible: bool):
        self.update_badge.setVisible(visible)


class SettingsModalOverlay(QWidget):
    """Capa modal superpuesta con fondo oscurecido para los Ajustes."""
    def __init__(self, main_window, settings_tab, parent=None):
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.settings_tab = settings_tab
        
        self.setObjectName("settingsModalOverlay")
        self.setAttribute(Qt.WA_StyledBackground, True)

        # Layout del overlay (centrado)
        overlay_layout = QVBoxLayout(self)
        overlay_layout.setContentsMargins(24, 16, 24, 16)
        overlay_layout.setAlignment(Qt.AlignCenter)

        # Tarjeta modal central (compacta y elegante)
        self.card = QFrame()
        self.card.setObjectName("settingsModalCard")
        self.card.setMinimumSize(740, 480)

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Barra de cabecera con botón de cerrar "X"
        header = QWidget()
        header.setObjectName("settingsModalHeader")
        header.setFixedHeight(38)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 2, 10, 2)
        
        title_lbl = QLabel(self.tr("Ajustes"))
        title_lbl.setObjectName("settingsModalTitle")
        header_layout.addWidget(title_lbl)
        header_layout.addStretch()

        close_icon_path = os.path.join(get_src_dir(), "assets", "icons", "svg", "close.svg")
        self.btn_close = QPushButton()
        self.btn_close.setObjectName("modalCloseBtn")
        self.btn_close.setIcon(QIcon(close_icon_path))
        self.btn_close.setIconSize(QSize(14, 14))
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setToolTip(self.tr("Cerrar (Esc)"))
        self.btn_close.clicked.connect(self.close_overlay)
        header_layout.addWidget(self.btn_close)

        card_layout.addWidget(header)
        card_layout.addWidget(self.settings_tab, 1)

        overlay_layout.addWidget(self.card)
        self.hide()

    # Hasta acá la tarjeta mide lo de siempre; en una ventana grande crece, sin llenarla.
    CARD_BASE = (980, 660)
    CARD_LIMIT = (1500, 1100)
    CARD_SHARE = (0.72, 0.8)

    def card_size_for(self, width: int, height: int) -> tuple:
        margins = self.layout().contentsMargins()
        room = (width - margins.left() - margins.right(), height - margins.top() - margins.bottom())
        size = (width, height)
        return tuple(max(low, min(room[i], limit, max(base, int(size[i] * share))))
                     for i, (low, limit, base, share) in enumerate(zip((740, 480), self.CARD_LIMIT, self.CARD_BASE, self.CARD_SHARE)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.card.setFixedSize(*self.card_size_for(self.width(), self.height()))

    def open_page(self, page_index: int = 0):
        # Seleccionar subpestaña correspondiente
        button = self.settings_tab.btn_group.button(page_index)
        if button is not None:
            button.click()

        if self.parent():
            self.setGeometry(0, 0, self.parent().width(), self.parent().height())
        self.raise_()
        self.show()
        self.setFocus()

    def close_overlay(self):
        self.hide()

    def mousePressEvent(self, event):
        # Clic en el backdrop oscuro exterior cierra el modal
        if not self.card.geometry().contains(event.pos()):
            self.close_overlay()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close_overlay()
        else:
            super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        logger.debug("MainWindow: Inicializando sistema de pestañas")

        # Puente para el diálogo modal de conflicto de archivo (modo SOLO): debe
        # crearse aquí, en el hilo principal, antes de que pueda arrancar cualquier
        # descarga que lo necesite (ver gui/dialogs/conflict_bridge.py).
        from gui.dialogs.conflict_bridge import ConflictDialogBridge
        self._conflict_bridge = ConflictDialogBridge()

        # ── Barra de título personalizada ─────────────────────────────────────
        if sys.platform == "win32":
            # Sin Qt.FramelessWindowHint a propósito, solo en Windows: se necesita el
            # frame nativo real (WS_CAPTION | WS_THICKFRAME, lo que Qt crea por
            # defecto sin este flag) para que Windows ofrezca snap de bordes, Aero
            # Shake y sombra DWM -- sin esos estilos nativos, Windows nunca ofrece
            # snap sin importar cómo se mueva la ventana (confirmado: QTBUG-84466).
            # El aspecto sin bordes se logra interceptando WM_NCCALCSIZE en
            # nativeEvent() más abajo, no quitando el frame a nivel de Qt.
            pass
        else:
            # Mac/Linux: aquí el frame sí se saca a nivel de Qt (como siempre) --
            # WM_NCCALCSIZE es Windows-only, así que sin este flag quedaría el título
            # nativo del sistema apilado encima del CustomTitleBar propio. El snap de
            # bordes en estas plataformas ya se resuelve en title_bar.py con
            # QWindow.startSystemMove(), que no depende de tener el frame nativo.
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, False)

        version = QApplication.instance().applicationVersion()
        self.setWindowTitle(f"DowP {version}")
        self.setMinimumSize(800, 600)
        self.resize(1100, 750)
        # Tema inicial: la hoja de estilos va en esta ventana (ver ThemeManager) y la
        # paleta a nivel de aplicación.
        get_theme_manager().set_style_target(self)
        get_theme_manager().apply()

        # ── Layout principal ──────────────────────────────────────────────────
        # El widget central dibuja la imagen de fondo del usuario, si eligió una (sin
        # imagen no pinta nada). Su nombre es el que usan los paneles translúcidos.
        from gui.styles import GLASS_CANVAS_NAME
        from gui.widgets.background_canvas import BackgroundCanvas
        central_widget = BackgroundCanvas()
        central_widget.setObjectName(GLASS_CANVAS_NAME)
        self.setCentralWidget(central_widget)
        self.main_layout = QVBoxLayout(central_widget)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        # Barra de título arriba del todo
        self.title_bar = CustomTitleBar(self, title=self.windowTitle())
        self.main_layout.addWidget(self.title_bar)

        # ── Pestañas ──────────────────────────────────────────────────────────
        self.tabs = LazyTabWidget()
        self.tabs.setObjectName("mainTabs")

        # 1. Modo Rápido
        self.tab_quick = QuickModeTab()
        self.tabs.addTab(self.tab_quick, self.tr("Modo Rápido"))
        startup_timer.mark("pestaña construida: Modo Rápido")

        # 2. Proceso Avanzado
        self.tab_single = AdvancedProcessTab()
        self.tabs.addTab(self.tab_single, self.tr("Proceso Avanzado"))
        startup_timer.mark("pestaña construida: Proceso Avanzado")

        # 3-5. Las pesadas se construyen después de mostrar la ventana (ver
        # LazyTabWidget y _build_next_deferred), o antes si alguien las pide:
        # self.tab_image/tab_video/tab_editing son propiedades que las construyen.
        # El Gestor se construye ya con su marcador como padre (ahorra re-aplicar los
        # estilos a todo su árbol al meterlo); las otras dos no ganan nada con eso.
        self._page_image = self.tabs.add_lazy_tab(
            lambda _parent: ImageToolsTab(), self.tr("Herramientas de Imagen"), "Herramientas de Imagen")
        self._page_video = self.tabs.add_lazy_tab(
            lambda _parent: self._wire_send_targets(VideoToolsTab()), self.tr("Herramientas Multimedia"), "Herramientas Multimedia")
        self._page_ai = self.tabs.add_lazy_tab(
            lambda _parent: self._wire_send_targets(AIToolsTab()), self.tr("Herramientas IA"), "Herramientas IA")
        self._page_editing = self.tabs.add_lazy_tab(
            EditingMediaTab, self.tr("Gestor de Medios"), "Gestor de Medios")

        # Permite que arrastrar archivos desde Gestor de Medios y sostenerlos sobre la
        # cabecera de Editor de Imagen / Herramientas Multimedia cambie de pestaña solo,
        # ya que un QTabWidget solo muestra una pestaña a la vez (ver tab_drag_hover.py).
        self._tab_drag_hover = TabBarDragHoverSwitcher(
            self.tabs,
            hoverable_indices={self.tabs.indexOf(self._page_image), self.tabs.indexOf(self._page_video),
                               self.tabs.indexOf(self._page_ai)},
        )

        # Corner Widget (Editor Status & Ajustes)
        self.editor_status_widget = EditorStatusCornerWidget(self)
        self.tabs.setCornerWidget(self.editor_status_widget, Qt.TopRightCorner)

        self.main_layout.addWidget(self.tabs)

        # Imagen de fondo: la franja de arriba (barra de título y pestañas) va esmerilada,
        # hasta donde empieza el contenido de las pestañas (ver BackgroundCanvas).
        def _header_bottom():
            from PySide6.QtCore import QPoint
            from PySide6.QtWidgets import QStackedWidget
            stack = self.tabs.findChild(QStackedWidget, "qt_tabwidget_stackedwidget")
            return stack.mapTo(central_widget, QPoint(0, 0)).y() if stack is not None else 0
        central_widget.set_frosted_header(_header_bottom)

        self._main_tabs_indicator = AnimatedTabIndicator(self.tabs)

        # ── Modal Overlay de Ajustes ──────────────────────────────────────────
        self.tab_settings = SettingsTab()
        startup_timer.mark("Ajustes construidos (solo el armazón)")
        self.settings_overlay = SettingsModalOverlay(self, self.tab_settings, parent=central_widget)

        # ── Conexiones ────────────────────────────────────────────────────────
        self.tab_settings.theme_changed.connect(self.update_theme)
        self.tab_settings.font_changed.connect(self.update_font)
        self.tab_settings.integrations_changed.connect(self.editor_status_widget.refresh_app_icons)
        self.tab_settings.labels_changed.connect(self.refresh_labels)
        # Punto rojo fijo en el engranaje + cartel que aparece un momento (ver UpdateHint).
        self.update_hint = UpdateHint(central_widget, self.editor_status_widget, self.tabs.tabBar(),
                                      can_show=self._can_show_update_hint)
        self.update_hint.clicked.connect(self._on_update_hint_clicked)
        self.tab_settings.update_status_changed.connect(self.editor_status_widget.set_update_badge_visible)
        self.tab_settings.update_state_changed.connect(
            lambda: self.update_hint.set_state(self.tab_settings.update_snapshot()))
        self.tabs.currentChanged.connect(self.on_tab_changed)
        self._deferred_builds_started = False

        # Chequeo de actualizaciones: diferido al siguiente ciclo del event loop
        # (no bloquea, y evita competir con el resto de la construccion de la
        # ventana). No-op en modo fuente -- ver SettingsTab.start_update_check().
        QTimer.singleShot(0, self.tab_settings.start_update_check)

        # Con imagen de fondo: los paneles se estilaron antes de entrar en la ventana
        # (fuera del lienzo); ahora que están adentro toman su transparencia. Sin imagen
        # no cambia nada y no cuesta nada.
        from gui.styles import refresh_glass
        refresh_glass(central_widget)

        logger.info("MainWindow: Sistema de pestañas inicializado")

    def say(self, text):
        """Un aviso de unos segundos, sin ventana."""
        if not hasattr(self, "_temp_notice"):
            from gui.widgets.temp_notice import TempNotice
            self._temp_notice = TempNotice(self.centralWidget())
        self._temp_notice.say(text)

    def _can_show_update_hint(self) -> bool:
        # Debajo de Ajustes o del tutorial nadie lo vería.
        tutorial = self.findChild(QWidget, "tutorialOverlay", Qt.FindDirectChildrenOnly)
        return not self.settings_overlay.isVisible() and not (tutorial and tutorial.isVisible())

    def _on_update_hint_clicked(self):
        state = self.tab_settings.update_snapshot()["state"]
        if state == "available":
            self.tab_settings.start_update_download()
        elif state == "ready":
            self.tab_settings.ask_restart()
        elif state != "applying":
            # Descargando, o hace falta el instalador: los detalles están en Ajustes.
            self.editor_status_widget.on_settings_clicked()

    # ── Pestañas diferidas ────────────────────────────────────────────────────
    # Pedirlas por aquí las construye si todavía no existen, así que todo el código que
    # ya hacía main_win.tab_image.image_queue... sigue funcionando. Para solo avisarle
    # algo a una pestaña SI existe (sin construirla) está _built_tab().

    @property
    def tab_image(self):
        return self.tabs.ensure_built(self._page_image)

    @property
    def tab_video(self):
        return self.tabs.ensure_built(self._page_video)

    @property
    def tab_ai(self):
        return self.tabs.ensure_built(self._page_ai)

    @property
    def tab_editing(self):
        return self.tabs.ensure_built(self._page_editing)

    def _built_tab(self, name: str):
        page = {"image": self._page_image, "video": self._page_video, "ai": self._page_ai,
                "editing": self._page_editing}[name]
        return self.tabs.built_tab(page)

    def _wire_send_targets(self, tab):
        """"Enviar a Herramientas IA" / "Enviar a Herramientas Multimedia" en el menú
        contextual de la cola de cada una: pasa las filas (con su recorte) a la otra
        pestaña, construyéndola si hace falta, y la muestra."""
        if isinstance(tab, AIToolsTab):
            text, target = self.tr("Enviar a Herramientas Multimedia"), lambda: self.tab_video
        else:
            text, target = self.tr("Enviar a Herramientas IA"), lambda: self.tab_ai

        def send(entry_keys):
            items = tab.queue_items_for(entry_keys)
            if not items:
                return
            destination = target()
            self.tabs.setCurrentWidget(destination)
            added = destination.receive_media_from_editor(items)
            logger.info(f"MainWindow: {added} archivo(s) enviados de {type(tab).__name__} a {type(destination).__name__}.")

        tab.queue_widget.set_send_targets([(text, send)])
        return tab

    # Cuánto tiempo sin tocar la app (mouse, teclado) hace falta antes de construir la
    # siguiente pieza diferida. Cada construcción congela la interfaz entre 0,1 y ~1 s:
    # así ocurre cuando el usuario no está haciendo nada, no en medio de un clic.
    _DEFERRED_IDLE_SECONDS = 1.5

    def _start_deferred_builds(self):
        if self._deferred_builds_started:
            return
        self._deferred_builds_started = True
        self._idle_cursor_pos = QCursor.pos()
        self._idle_cursor_moved_at = time.monotonic()
        # Margen para que la ventana termine de pintarse y quede usable antes de
        # empezar; después, una pieza por vuelta del bucle de eventos para que entre
        # una y otra la app siga respondiendo.
        QTimer.singleShot(1500, self._build_next_deferred)

    def _user_is_idle(self) -> bool:
        # Ventana sin foco (minimizada, o el usuario está en otro programa): nadie está
        # mirando DowP, se puede construir aunque el mouse se mueva en otra parte.
        if QApplication.activeWindow() is None:
            return True
        # El cursor quieto también cuenta: pasar el mouse por encima de la ventana sin
        # clics no siempre genera eventos que vea el filtro global.
        pos = QCursor.pos()
        if pos != self._idle_cursor_pos:
            self._idle_cursor_pos = pos
            self._idle_cursor_moved_at = time.monotonic()
        idle = min(seconds_since_user_input(), time.monotonic() - self._idle_cursor_moved_at)
        return idle >= self._DEFERRED_IDLE_SECONDS

    def _build_next_deferred(self):
        if not self._user_is_idle():
            # El usuario está usando la app: volver a mirar en un rato. Si mientras
            # tanto abre una pestaña sin construir, se construye en ese momento igual.
            QTimer.singleShot(400, self._build_next_deferred)
            return
        # Solo las pestañas: las páginas de Ajustes se construyen recién al abrirlas
        # (ver SettingsTab._ensure_page). Pre-construirlas eran ~3 s de pequeños
        # congelones para un panel que casi nunca se abre justo al arrancar.
        pending_tabs = self.tabs.pending_tabs()
        if not pending_tabs:
            startup_timer.mark("pestañas diferidas construidas")
            return
        self.tabs.ensure_built(pending_tabs[0])
        QTimer.singleShot(50, self._build_next_deferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'settings_overlay') and self.settings_overlay:
            self.settings_overlay.setGeometry(0, 0, self.centralWidget().width(), self.centralWidget().height())

    def on_tab_changed(self, index):
        """Se ejecuta al cambiar de pestaña. Para entonces la pestaña elegida ya está
        construida (LazyTabWidget lo hace antes); las demás diferidas se miran con
        _built_tab() para no construirlas solo por comparar."""
        tab_editing = self._built_tab("editing")
        if tab_editing is not None and hasattr(tab_editing, "pause_playback"):
            tab_editing.pause_playback()

        current = self.tabs.widget(index)
        if current is self.tab_single:
            logger.info("MainWindow: Recargando etiquetas en Proceso Avanzado")
            self.tab_single.video_details.load_labels()

        if current is self.tab_quick and hasattr(self.tab_quick, "load_labels"):
            logger.info("MainWindow: Recargando etiquetas en Modo Rápido")
            self.tab_quick.load_labels()

        tab_video = self._built_tab("video")
        if tab_video is not None and current is tab_video and hasattr(tab_video, "load_labels"):
            logger.info("MainWindow: Recargando etiquetas en Herramientas Multimedia")
            tab_video.load_labels()

        tab_ai = self._built_tab("ai")
        if tab_ai is not None and current is tab_ai:
            logger.info("MainWindow: Recargando etiquetas en Herramientas IA")
            tab_ai.load_labels()

        tab_image = self._built_tab("image")
        if tab_image is not None and current is tab_image and hasattr(tab_image, "load_labels"):
            logger.info("MainWindow: Recargando etiquetas en Herramientas de Imagen")
            tab_image.load_labels()

        from core.utils.clipboard_monitor import ClipboardURLMonitor
        ClipboardURLMonitor.instance().check_clipboard(force=True)

    def showEvent(self, event):
        super().showEvent(event)
        self._start_deferred_builds()
        from core.utils.clipboard_monitor import ClipboardURLMonitor
        ClipboardURLMonitor.instance().check_clipboard(force=True)
        # Conectar el corner widget al EditorManager (que ya fue inicializado en main.py)
        if hasattr(self, 'editor_status_widget') and not getattr(self, '_editor_status_initialized', False):
            self.editor_status_widget.late_init()
            self._editor_status_initialized = True
        # Recepcion de medios desde el editor (boton "Enviar a DowP" del panel). Se
        # conecta aca por lo mismo que el corner widget: EditorIntegrationManager se
        # crea en main.py despues de construir la ventana.
        if not getattr(self, '_editor_push_connected', False):
            from core.services.editor_integration_manager import EditorIntegrationManager
            editor_mgr = EditorIntegrationManager.get_instance()
            if editor_mgr:
                editor_mgr.media_pushed_from_editor.connect(self._on_media_pushed_from_editor)
                self._editor_push_connected = True
                # Lo que se envió con DowP cerrado o arrancando.
                from core.quick_launcher.editor_link import take_pushed
                for items, app_id in take_pushed():
                    QTimer.singleShot(0, lambda i=items, a=app_id: self._on_media_pushed_from_editor(i, a))

    def _on_media_pushed_from_editor(self, items: list, app_id: str):
        """Reparte lo que el usuario mando desde Premiere/After Effects: audio y video a
        Herramientas Multimedia (con su recorte, si el clip venia cortado en la linea de
        tiempo) e imagenes al Editor de Imagen. Se salta a la pestana que mas elementos
        recibio y se trae la ventana al frente, porque el gesto arranco en OTRA app."""
        from core.utils.media_extensions import is_accepted_media
        from gui.tabs.image_tools.image_queue_widget import SUPPORTED_EXTENSIONS as IMAGE_EXTS

        media_items, image_items, unsupported = [], [], []
        for item in items or []:
            ext = os.path.splitext(item.get("path", ""))[1].lower()
            # Imagen primero: GIF/APNG/WebP son válidos en ambas pestañas y desde el editor
            # siempre fueron al Editor de Imagen.
            if ext in IMAGE_EXTS:
                image_items.append(item)
            elif is_accepted_media(item.get("path", "")):
                media_items.append(item)
            else:
                unsupported.append(item.get("path", ""))

        added_media = self.tab_video.receive_media_from_editor(media_items) if media_items else 0
        added_images = self.tab_image.receive_media_from_editor(image_items) if image_items else 0

        if unsupported:
            logger.warning(
                f"MainWindow: {len(unsupported)} elemento(s) de {app_id} no son medios "
                f"compatibles y se ignoraron: {unsupported}"
            )
        logger.info(
            f"MainWindow: Recibidos de {app_id} -> {added_media} a Herramientas Multimedia, "
            f"{added_images} a Herramientas de Imagen."
        )

        if added_media or added_images:
            target = self.tab_video if added_media >= added_images else self.tab_image
            self.tabs.setCurrentWidget(target)
            if self.isMinimized():
                self.showNormal()
            self.show()
            self.raise_()
            self.activateWindow()

    def update_theme(self, theme_name):
        # Tema y modo ya quedaron guardados por Ajustes (ver GeneralPage): solo reaplicar.
        logger.info(f"MainWindow: Cambiando tema a {theme_name}")
        get_theme_manager().apply()

    def update_font(self, font_name):
        logger.info(f"MainWindow: Cambiando tipografía activa a {font_name}")
        get_theme_manager().apply()

    def open_preset_creator(self, kind: str):
        """Desde "+ Crear preajuste..." de Posprocesar (Modo Rápido / Proceso Avanzado):
        abre la pestaña donde se crea ese tipo de preajuste -- "recode" -> Herramientas
        Multimedia, subpestaña Avanzado; "ia" -> la pestaña Herramientas IA;
        "transcription" (Subtítulos > Crear con IA) -> Herramientas IA, en Transcripción."""
        tab = self.tab_ai if kind in ("ia", "transcription") else self.tab_video
        self.tabs.setCurrentWidget(tab)
        options = getattr(tab, "options_widget", None)
        if options is None:
            return
        if kind == "transcription":
            page = getattr(options, "pages", {}).get("transcription")
            for index in range(options.tabs.count()):
                widget = options.tabs.widget(index)
                if page is not None and (widget is page or widget.isAncestorOf(page)):
                    options.tabs.setCurrentIndex(index)
                    break
        elif kind != "ia":
            options.tabs.setCurrentWidget(options.tab_advanced)
        # En ventanas no muy anchas el panel de Opciones vive plegado como overlay (ver
        # VideoToolsTab.right_panel): sin abrirlo, el usuario veía la pestaña pero no las
        # opciones. Diferido para que la pestaña ya tenga su tamaño definitivo al abrirlo;
        # open_overlay() no hace nada si el panel está acoplado o ya abierto.
        panel = getattr(tab, "right_panel", None)
        if panel is not None:
            QTimer.singleShot(0, panel.open_overlay)
        logger.info(f"MainWindow: abriendo {type(tab).__name__} para crear un preajuste ({kind}).")

    def refresh_labels(self):
        """Fuerza la recarga de las etiquetas en todas las pestañas relevantes."""
        logger.info("MainWindow: Recargando etiquetas globalmente por cambio en Ajustes")
        if hasattr(self, "tab_single") and self.tab_single and hasattr(self.tab_single, "video_details"):
            self.tab_single.video_details.load_labels()
        if hasattr(self, "tab_quick") and self.tab_quick and hasattr(self.tab_quick, "load_labels"):
            self.tab_quick.load_labels()
        # Las diferidas que todavía no existen cargan las etiquetas al construirse.
        tab_video = self._built_tab("video")
        if tab_video is not None and hasattr(tab_video, "load_labels"):
            tab_video.load_labels()
        tab_image = self._built_tab("image")
        if tab_image is not None and hasattr(tab_image, "load_labels"):
            tab_image.load_labels()
        tab_ai = self._built_tab("ai")
        if tab_ai is not None:
            tab_ai.load_labels()

    def _handle_nccalcsize(self, msg):
        """WM_NCCALCSIZE: el área de cliente pasa a ocupar toda la ventana (si no,
        Windows reserva espacio para el título/bordes nativos que no dibujamos).
        Estando maximizada hay que recortar al área de trabajo del monitor (rcWork,
        sin la taskbar) -- si no se hace esto, la ventana maximizada queda ~7-8px más
        grande que el monitor y tapa la taskbar o invade el monitor vecino (bug
        clásico de este patrón)."""
        if msg.wParam == 0:
            # FALSE: lParam apunta directo a un RECT, no a NCCALCSIZE_PARAMS -- no
            # hace falta tocar nada, el cliente ya queda igual a lo propuesto.
            return True, 0
        params = _NCCALCSIZE_PARAMS.from_address(msg.lParam)
        # IsZoomed(hWnd) en vez de self.isMaximized(): este mensaje nativo llega
        # DURANTE la transición maximizada<->normal, y el estado que Qt cree tener
        # (isMaximized()) puede no estar actualizado todavía en ese instante --
        # usarlo aquí hacía que, al restaurar, siguiéramos recortando al área del
        # monitor (pensado solo para maximizada) sobre el tamaño ya restaurado,
        # rompiendo visualmente toda la UI hasta minimizar/restaurar de nuevo.
        # IsZoomed() consulta el estado nativo real en el momento exacto del mensaje.
        if _user32.IsZoomed(msg.hWnd):
            # En configuraciones multimonitor (en especial al arrastrar para maximizar con
            # Aero Snap), MonitorFromWindow(msg.hWnd) devuelve el monitor donde estaba la
            # ventana ANTES de arrastrar porque el HWND aún no ha completado el movimiento.
            # Por eso se usa MonitorFromRect sobre params.rgrc[0] (el rectángulo propuesto
            # hacia donde Windows está colocando la ventana maximizada).
            hmonitor = _user32.MonitorFromRect(ctypes.byref(params.rgrc[0]), _MONITOR_DEFAULTTONEAREST)
            if not hmonitor:
                hmonitor = _user32.MonitorFromWindow(msg.hWnd, _MONITOR_DEFAULTTONEAREST)
            if hmonitor:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if _user32.GetMonitorInfoW(hmonitor, ctypes.byref(mi)):
                    params.rgrc[0] = mi.rcWork
            return True, _WVR_REDRAW
        return True, 0

    def nativeEvent(self, eventType, message):
        """Maneja eventos nativos de Windows para: 1) dibujar la ventana sin bordes
        pese a tener el frame nativo real (WM_NCCALCSIZE, ver _handle_nccalcsize) y
        2) redimensionar desde los bordes + que la barra de título custom se
        comporte como una caption nativa de verdad -- arrastre, snap de bordes,
        doble-clic para maximizar y Aero Shake los maneja Windows solo
        (WM_NCHITTEST devolviendo HTCAPTION), sin código Python adicional."""
        if sys.platform == "win32":
            try:
                msg = wintypes.MSG.from_address(int(message))

                if msg.message == _WM_NCCALCSIZE:
                    return self._handle_nccalcsize(msg)

                if msg.message == _WM_NCHITTEST:
                    # Usa QCursor.pos() porque Qt ya se encarga de normalizar las
                    # coordenadas a nivel lógico para todos los monitores
                    # independientemente de su DPI.
                    from PySide6.QtGui import QCursor
                    local_pos = self.mapFromGlobal(QCursor.pos())
                    x, y = local_pos.x(), local_pos.y()
                    is_maximized = bool(_user32.IsZoomed(msg.hWnd))

                    if not is_maximized:
                        w, h = self.width(), self.height()
                        border = 6  # Grosor del borde para redimensionar
                        left = x < border
                        right = x >= w - border
                        top = y < border
                        bottom = y >= h - border
                        if left and top: return True, 13  # HTTOPLEFT
                        if right and top: return True, 14  # HTTOPRIGHT
                        if left and bottom: return True, 16  # HTBOTTOMLEFT
                        if right and bottom: return True, 17  # HTBOTTOMRIGHT
                        if left: return True, 10  # HTLEFT
                        if right: return True, 11  # HTRIGHT
                        if top: return True, 12  # HTTOP
                        if bottom: return True, 15  # HTBOTTOM

                    # Franja de la barra de título custom: se devuelve como caption
                    # nativa salvo sobre los botones minimizar/maximizar/cerrar, que
                    # deben seguir recibiendo clics normales de Qt. childAt() ya
                    # recorre title_bar recursivamente y respeta
                    # WA_TransparentForMouseEvents del title_label.
                    if y < self.title_bar.height():
                        child = self.childAt(x, y)
                        if isinstance(child, QPushButton):
                            return True, _HTCLIENT
                        return True, _HTCAPTION
            except Exception as e:
                logger.debug(f"MainWindow.nativeEvent error: {e}")

        return super().nativeEvent(eventType, message)


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

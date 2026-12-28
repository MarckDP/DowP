# src/core/utils/shortcuts.py
"""Registro central de atajos de teclado.

Cada acción tiene un id estable, un nombre visible, su(s) tecla(s) por defecto y la
sección donde vive (hoy solo el Editor de Imagen). Quien use un atajo no crea
QShortcuts a mano: llama a ShortcutBinder.bind(), que los arma desde este registro y
los rehace solos cuando el usuario cambia la tecla en Ajustes > Atajos de teclado.

En la configuración solo se guardan las acciones que el usuario cambió
("shortcuts": {id: ["Ctrl+Z", ...]}), así un cambio futuro de los valores por
defecto no pisa lo personalizado. Las del lanzador van en su propio archivo (ver
core/quick_launcher/settings.py), y se le avisa para que las use al momento. Las teclas se guardan en PortableText
("Ctrl+Shift+Z"): Qt las traduce a Cmd en macOS."""
import sys
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, Signal, QT_TRANSLATE_NOOP, QCoreApplication
from PySide6.QtGui import QKeySequence, QShortcut

from core.quick_launcher import control, hotkeys, settings as launcher_settings
from core.utils.config_manager import get_config, save_config

CONFIG_KEY = "shortcuts"
_CTX = "Shortcuts"

SECTION_IMAGE_EDITOR = "image_editor"
SECTION_LAUNCHER = "launcher"
SECTIONS = {
    SECTION_LAUNCHER: QT_TRANSLATE_NOOP("Shortcuts", "Lanzador"),
    SECTION_IMAGE_EDITOR: QT_TRANSLATE_NOOP("Shortcuts", "Herramientas de Imagen"),
}


@dataclass(frozen=True)
class ShortcutAction:
    id: str
    section: str
    name: str                      # sin traducir (QT_TRANSLATE_NOOP); ver display_name()
    defaults: tuple = field(default_factory=tuple)
    editable: bool = True
    is_global: bool = False        # funciona con cualquier programa delante: lo registra el sistema

    @property
    def max_keys(self) -> int:
        return 1 if self.is_global else MAX_KEYS_PER_ACTION

    def display_name(self) -> str:
        return QCoreApplication.translate(_CTX, self.name)


MAX_KEYS_PER_ACTION = 2  # tecla principal + alternativa

ACTIONS = [
    ShortcutAction("launcher.open", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Abrir el lanzador (desde cualquier programa)"),
                   is_global=True),
    ShortcutAction("launcher.cut", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Recortar un fragmento"), ("Ctrl+1",)),
    ShortcutAction("launcher.audio", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Solo audio"), ("Ctrl+2",)),
    ShortcutAction("launcher.thumb", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Solo la miniatura"), ("Ctrl+3",)),
    ShortcutAction("launcher.analyze", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Analizar calidades"), ("Ctrl+4",)),
    ShortcutAction("launcher.only", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Desde Premiere: todo, efectos o medios"), ("Ctrl+E",)),
    ShortcutAction("launcher.alone", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Transición a un solo lado: cruzar o no"), ("Ctrl+L",)),
    ShortcutAction("launcher.actions", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Menú con todo lo que se puede hacer"), ("Ctrl+K",)),
    ShortcutAction("launcher.settings", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Configuración del lanzador"), ("Ctrl+,",)),
    ShortcutAction("launcher.download", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Descargar"), ("Return",), editable=False),
    ShortcutAction("launcher.options", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Opciones y calidades"), ("Tab",), editable=False),
    ShortcutAction("launcher.languages", SECTION_LAUNCHER,
                   QT_TRANSLATE_NOOP("Shortcuts", "En las opciones: idiomas de la calidad marcada"), ("Right",), editable=False),
    ShortcutAction("launcher.convert", SECTION_LAUNCHER,
                   QT_TRANSLATE_NOOP("Shortcuts", "En las opciones: convertir a otro formato"), ("Left",), editable=False),
    ShortcutAction("launcher.play", SECTION_LAUNCHER,
                   QT_TRANSLATE_NOOP("Shortcuts", "Reproducir el recorte (o solo su final)"), ("Space", "Shift+Space"), editable=False),
    ShortcutAction("launcher.back", SECTION_LAUNCHER, QT_TRANSLATE_NOOP("Shortcuts", "Volver / cerrar"), ("Esc",), editable=False),
    ShortcutAction("editor.tool.select", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Seleccionar"), ("V",)),
    ShortcutAction("editor.tool.shapes_cycle", SECTION_IMAGE_EDITOR,
                   QT_TRANSLATE_NOOP("Shortcuts", "Herramientas de forma (cambia entre Rectángulo, Elipse y Línea)"), ("U",)),
    ShortcutAction("editor.tool.rect", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Rectángulo")),
    ShortcutAction("editor.tool.ellipse", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Elipse")),
    ShortcutAction("editor.tool.line", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Línea")),
    ShortcutAction("editor.tool.brush", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Pincel"), ("B",)),
    ShortcutAction("editor.tool.eraser", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Borrador"), ("E",)),
    ShortcutAction("editor.tool.text", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Texto"), ("T",)),
    ShortcutAction("editor.tool.canvas", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Canvas"), ("C",)),
    ShortcutAction("editor.layers_panel", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mostrar u ocultar Capas"), ("F7",)),
    ShortcutAction("editor.size_down", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Achicar herramienta"), ("[",)),
    ShortcutAction("editor.size_up", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Agrandar herramienta"), ("]",)),
    ShortcutAction("editor.nudge_left", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección a la izquierda (1 px)"), ("Left",)),
    ShortcutAction("editor.nudge_right", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección a la derecha (1 px)"), ("Right",)),
    ShortcutAction("editor.nudge_up", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección arriba (1 px)"), ("Up",)),
    ShortcutAction("editor.nudge_down", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección abajo (1 px)"), ("Down",)),
    ShortcutAction("editor.nudge_left_10", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección a la izquierda (10 px)"), ("Shift+Left",)),
    ShortcutAction("editor.nudge_right_10", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección a la derecha (10 px)"), ("Shift+Right",)),
    ShortcutAction("editor.nudge_up_10", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección arriba (10 px)"), ("Shift+Up",)),
    ShortcutAction("editor.nudge_down_10", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Mover selección abajo (10 px)"), ("Shift+Down",)),
    ShortcutAction("editor.duplicate", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Duplicar capa seleccionada"), ("Ctrl+D",)),
    ShortcutAction("editor.undo", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Deshacer"), ("Ctrl+Z",)),
    ShortcutAction("editor.redo", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Rehacer"), ("Ctrl+Shift+Z", "Ctrl+Y")),
    ShortcutAction("editor.delete_layer", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Borrar capa"),
                   ("Del", "Backspace"), editable=False),
    ShortcutAction("editor.cancel", SECTION_IMAGE_EDITOR, QT_TRANSLATE_NOOP("Shortcuts", "Cancelar / cerrar panel"),
                   ("Esc",), editable=False),
]
_BY_ID = {a.id: a for a in ACTIONS}


def action(action_id: str) -> ShortcutAction:
    return _BY_ID[action_id]


def tell_launcher():
    """Que use ya lo que se acaba de guardar. El lanzador la cambia por la suya: no se escribe a sí mismo."""
    control.tell({"reload": True})


def _overrides(section: str) -> dict:
    saved = launcher_settings.load().get("atajos") if section == SECTION_LAUNCHER else get_config().get(CONFIG_KEY)
    return dict(saved) if isinstance(saved, dict) else {}


def _save_overrides(section: str, overrides: dict):
    if section == SECTION_LAUNCHER:
        launcher_settings.save("atajos", overrides or None)
        tell_launcher()
    else:
        config = get_config()
        config[CONFIG_KEY] = overrides
        save_config(config)


def get_keys(action_id: str) -> list[str]:
    """Teclas actuales (PortableText) de la acción: las del usuario o las de fábrica."""
    act = _BY_ID[action_id]
    if act.is_global:
        return [hotkeys.portable(launcher_settings.load_hotkey())]
    if act.editable:
        custom = _overrides(act.section).get(action_id)
        if custom is not None:
            return [k for k in custom if k][:MAX_KEYS_PER_ACTION]
    return list(act.defaults)


def get_sequences(action_id: str) -> list[QKeySequence]:
    return [QKeySequence(k, QKeySequence.PortableText) for k in get_keys(action_id)]


# Nombres de teclas para mostrar: Qt los da en inglés ("Del", "Backspace", "Left")
# porque la app no carga las traducciones propias de Qt. Las flechas van como símbolos,
# que se entienden en cualquier idioma.
_KEY_NAMES = {
    "Left": "←", "Right": "→", "Up": "↑", "Down": "↓",
    "Del": QT_TRANSLATE_NOOP("Shortcuts", "Supr"),
    "Backspace": QT_TRANSLATE_NOOP("Shortcuts", "Retroceso"),
    "Space": QT_TRANSLATE_NOOP("Shortcuts", "Espacio"),
    "Ins": QT_TRANSLATE_NOOP("Shortcuts", "Insert"),
    "PgUp": QT_TRANSLATE_NOOP("Shortcuts", "RePág"),
    "PgDown": QT_TRANSLATE_NOOP("Shortcuts", "AvPág"),
    "Home": QT_TRANSLATE_NOOP("Shortcuts", "Inicio"),
    "End": QT_TRANSLATE_NOOP("Shortcuts", "Fin"),
    "Return": "Enter",
}


def _split_portable(key: str) -> list[str]:
    # "Ctrl++" es Ctrl y la tecla "+": no se puede partir a ciegas por "+".
    if key == "+":
        return ["+"]
    if key.endswith("++"):
        return key[:-2].split("+") + ["+"]
    return key.split("+")


def native_text(key: str) -> str:
    """Tecla tal como se muestra al usuario: símbolos del sistema en macOS (⌘ ⇧),
    y en el resto "Ctrl+Shift+Z" con los nombres de teclas traducidos."""
    if sys.platform == "darwin":
        return QKeySequence(key, QKeySequence.PortableText).toString(QKeySequence.NativeText)
    parts = _split_portable(key)
    shown = []
    for part in parts:
        name = _KEY_NAMES.get(part)
        shown.append(QCoreApplication.translate(_CTX, name) if name else part)
    return "+".join(shown)


def display_keys(action_id: str) -> str:
    return " / ".join(native_text(k) for k in get_keys(action_id))


def is_customized(action_id: str) -> bool:
    act = _BY_ID[action_id]
    if act.is_global:
        return hotkeys.portable(launcher_settings.load_hotkey()) != hotkeys.portable(hotkeys.DEFAULT)
    return action_id in _overrides(act.section)


def key_problem(action_id: str, key: str) -> str:
    """Por qué esa tecla no sirve para la acción, o "" si vale. El lanzador es un campo de texto: ahí una
    letra suelta o las de copiar y pegar dejarían de escribir o de editar."""
    if _BY_ID[action_id].section != SECTION_LAUNCHER or not key:
        return ""
    combo = QKeySequence(key, QKeySequence.PortableText)[0]
    if not combo.keyboardModifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier) \
            and not Qt.Key_F1 <= combo.key() <= Qt.Key_F24:
        return QCoreApplication.translate(_CTX, "En el lanzador los atajos llevan Ctrl o Alt, para no estorbar al escribir.")
    sequence = QKeySequence(combo)
    if any(sequence in QKeySequence.keyBindings(standard) for standard in (
            QKeySequence.Copy, QKeySequence.Cut, QKeySequence.Paste, QKeySequence.SelectAll, QKeySequence.Undo, QKeySequence.Redo)):
        return QCoreApplication.translate(_CTX, "Esa combinación ya sirve para editar el texto del lanzador.")
    return ""


def set_hotkey(spec: dict) -> str:
    """Cambia el atajo global del lanzador. Devuelve el motivo si no se puede, o ""."""
    current = launcher_settings.load_hotkey()
    if hotkeys.portable(spec) != hotkeys.portable(current):
        reason = hotkeys.how_by_hand() if hotkeys.by_hand() else hotkeys.problem(spec)
        if reason:
            return reason
        if not hotkeys.is_free(spec):
            return QCoreApplication.translate(_CTX, "«{0}» ya lo usa otro programa. Prueba otro.").format(
                native_text(hotkeys.portable(spec)))
        launcher_settings.save("atajo", None if hotkeys.portable(spec) == hotkeys.portable(hotkeys.DEFAULT) else spec)
        tell_launcher()
        registry.changed.emit("launcher.open")
    return ""


def applies(action_id: str) -> bool:
    """Si esa acción sirve en este sistema: las de Premiere, en Linux no."""
    from core.quick_launcher import selection
    return selection.ADOBE or action_id not in ("launcher.only", "launcher.alone")


def find_conflict(section: str, key: str, exclude_id: str | None = None) -> str | None:
    """Id de otra acción de la misma sección que ya usa `key`, o None."""
    target = QKeySequence(key, QKeySequence.PortableText)
    for act in ACTIONS:
        if act.section != section or act.id == exclude_id:
            continue
        if any(QKeySequence(k, QKeySequence.PortableText) == target for k in get_keys(act.id)):
            return act.id
    return None


class _Registry(QObject):
    """Avisa de cambios para que los atajos vivos se rehagan sin reiniciar."""
    changed = Signal(str)   # id de la acción ("" = todas)


registry = _Registry()


def set_keys(action_id: str, keys: list[str]):
    act = _BY_ID[action_id]
    if not act.editable or act.is_global:
        return
    keys = [k for k in keys if k][:MAX_KEYS_PER_ACTION]
    overrides = _overrides(act.section)
    if keys == list(act.defaults):
        overrides.pop(action_id, None)
    else:
        overrides[action_id] = keys
    _save_overrides(act.section, overrides)
    registry.changed.emit(action_id)


def reset(action_id: str) -> str:
    """Devuelve el motivo si no se pudo (solo le pasa al atajo global), o ""."""
    if _BY_ID[action_id].is_global:
        return set_hotkey(hotkeys.DEFAULT)
    set_keys(action_id, list(_BY_ID[action_id].defaults))
    return ""


def reset_section(section: str) -> str:
    if _overrides(section):
        _save_overrides(section, {})
    problem = set_hotkey(hotkeys.DEFAULT) if section == SECTION_LAUNCHER else ""
    registry.changed.emit("")
    return problem


def reset_all() -> str:
    return "".join([reset_section(section) for section in SECTIONS])


class ShortcutBinder(QObject):
    """Crea los QShortcut de un widget desde el registro y los mantiene al día.

    bind(action_id, owners, slot): un QShortcut por (owner, tecla), con contexto
    WidgetWithChildrenShortcut -- solo responden con el foco dentro de `owner`, y
    los campos de texto se quedan con las teclas que usan (ShortcutOverride).
    set_enabled(False) los apaga todos a la vez (ej. mientras se escribe texto
    sobre la imagen)."""

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._bindings = []  # [action_id, owners, slot, auto_repeat, [QShortcut]]
        self._enabled = True
        registry.changed.connect(self._on_registry_changed)

    def bind(self, action_id: str, owners, slot, auto_repeat: bool = True):
        if not isinstance(owners, (list, tuple)):
            owners = [owners]
        entry = [action_id, list(owners), slot, auto_repeat, []]
        self._bindings.append(entry)
        self._build(entry)

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        for entry in self._bindings:
            for sc in entry[4]:
                sc.setEnabled(enabled)

    def _build(self, entry):
        action_id, owners, slot, auto_repeat, shortcuts = entry
        for sc in shortcuts:
            sc.setEnabled(False)
            sc.deleteLater()
        shortcuts.clear()
        for owner in owners:
            for seq in get_sequences(action_id):
                if seq.isEmpty():
                    continue
                sc = QShortcut(seq, owner)
                sc.setContext(Qt.WidgetWithChildrenShortcut)
                sc.setAutoRepeat(auto_repeat)
                sc.setEnabled(self._enabled)
                sc.activated.connect(slot)
                shortcuts.append(sc)

    def _on_registry_changed(self, action_id: str):
        for entry in self._bindings:
            if not action_id or entry[0] == action_id:
                self._build(entry)

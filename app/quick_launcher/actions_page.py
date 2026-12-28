"""La pestaña Acciones de la configuración: la lista, y el editor de una con sus pasos y su atajo.
Todo se guarda al momento. Los pasos se buscan en la misma lista de efectos que usa la barra."""
import copy

from PySide6.QtCore import QCoreApplication, QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from core.quick_launcher import hotkeys, premiere_keys
from core.quick_launcher.action_keys import AVAILABLE
from core.quick_launcher.actions import CURVES, effect_step, is_single
from core.quick_launcher.effects import OLD, group_of
from media import ALONE, SIDES, TITLES

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
ROW = Qt.ItemDataRole.UserRole
ICONS = {"efectos": "magic_button.svg", "transiciones": "transition.svg", "presets": "tune.svg", "fabrica": "tune.svg"}


def icon_of(step) -> str:
    if step["do"] != "effect":
        return "error.svg"
    if step["kind"] == CURVES:
        return "curve.svg"
    return "music_note.svg" if step["kind"].startswith("audio") else ICONS[group_of(step["kind"])]


def kind_name(step) -> str:
    if step["do"] != "effect":
        return translate("Launcher", "De un DowP más nuevo")
    if step["kind"] == CURVES:
        return translate("Launcher", "Ventana")
    return {"efectos": translate("Launcher", "Efecto"), "transiciones": translate("Launcher", "Transición")}.get(
        group_of(step["kind"]), translate("Launcher", "Preset"))


def side_name(side, alone) -> str:
    text = translate("Launcher", (alone and ALONE.get(side)) or SIDES[side])
    return text[0].upper() + text[1:]


class Rows(QListWidget):
    """Filas pintadas: icono, nombre y detalle; a la derecha un valor, y una equis al pasar el mouse.
    Con numbers son los pasos de una acción: se arrastran para ordenarlos y su valor se puede pulsar."""
    valued, removed, moved = Signal(int), Signal(int), Signal()

    def __init__(self, tinted, height=29, numbers=False):
        """tinted(svg, color, tamaño)"""
        super().__init__()
        self.tinted, self.numbers, self.tall, self.over, self.colors = tinted, numbers, height, (-1, ""), {}
        self.setMouseTracking(True)
        self.setItemDelegate(RowPainter(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        if numbers:
            self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
            self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def put(self, icon, text, detail="", value="", ref=None, removable=False):
        item = QListWidgetItem(self)
        item.setData(ROW, (icon, text, detail, value, ref, removable))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, " · ".join(filter(None, (text, detail, value))))
        item.setSizeHint(QSize(10, self.tall))
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | (Qt.ItemFlag.ItemIsDragEnabled if self.numbers else Qt.ItemFlag.NoItemFlags))

    def put_title(self, text):
        item = QListWidgetItem(self)
        item.setData(ROW, ("", text, "", "", None, False))
        item.setSizeHint(QSize(10, 24))
        item.setFlags(Qt.ItemFlag.NoItemFlags)

    def ref(self, item=None):
        item = item or self.currentItem()
        return item.data(ROW)[4] if item else None

    def zones(self, rect, value, removable) -> tuple:
        """Dónde van la equis y el valor."""
        cross = QRect(rect.right() - 27, rect.center().y() - 11, 22, 22) if removable else QRect()
        if not value:
            return cross, QRect()
        wide = self.fontMetrics().horizontalAdvance(value) + 14
        return cross, QRect((cross.left() if removable else rect.right() - 2) - wide - 4, rect.center().y() - 10, wide, 21)

    def _at(self, position) -> tuple:
        """(fila, "x", "value" o nada)"""
        item = self.itemAt(position)
        if not item or self.ref(item) is None:
            return -1, ""
        *_, value, _, removable = item.data(ROW)
        cross, box = self.zones(self.visualItemRect(item), value, removable)
        return self.row(item), "x" if cross.contains(position) else "value" if self.numbers and box.contains(position) else ""

    def mouseMoveEvent(self, event):
        self.over = row, where = self._at(event.position().toPoint())
        shape = Qt.CursorShape
        self.viewport().setCursor(shape.ArrowCursor if row < 0 else shape.PointingHandCursor if where or not self.numbers else shape.SizeVerCursor)
        self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.over = -1, ""
        self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        row, where = self._at(event.position().toPoint())
        if where and event.button() == Qt.MouseButton.LeftButton:
            signal = self.removed if where == "x" else self.valued
            QTimer.singleShot(0, lambda: signal.emit(row))  # la lista se rehace: no a mitad del clic
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._at(event.position().toPoint())[1]:
            super().mouseReleaseEvent(event)

    def dropEvent(self, event):
        super().dropEvent(event)
        QTimer.singleShot(0, self.moved.emit)


class RowPainter(QStyledItemDelegate):
    def paint(self, painter, option, index):
        rows, rect = self.parent(), option.rect
        c = rows.colors
        icon, text, detail, value, ref, removable = index.data(ROW)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font, muted = painter.font(), QColor(c["texto_medio"])
        if ref is None:
            font.setPixelSize(10)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(muted)
            painter.drawText(rect.adjusted(8, 4, 0, 0), Qt.AlignmentFlag.AlignVCenter, text.upper())
            painter.restore()
            return
        over, where = rows.over[0] == index.row(), rows.over[1]
        chosen = bool(option.state & QStyle.StateFlag.State_Selected) and not rows.numbers
        if chosen or over:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["seleccion_fondo"] if chosen else c["fondo_elemento"]))
            painter.drawRoundedRect(rect, 5, 5)
        left = rect.left() + 8
        if rows.numbers:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(muted)
            for x in range(2):
                for y in range(3):
                    painter.drawEllipse(QRectF(left + x * 5, rect.center().y() - 5 + y * 5, 2, 2))
            painter.setPen(muted)
            painter.drawText(QRect(left + 12, rect.top(), 20, rect.height()), Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))
            left += 38
        painter.drawPixmap(left, rect.center().y() - 7, rows.tinted(icon, c["texto_medio"], 16))
        left += 25
        cross, box = rows.zones(rect, value, removable)
        right = (box.left() if value else cross.left() if removable else rect.right()) - 8
        two = bool(detail) and rows.tall > 34  # el detalle va debajo
        line = QRect(left, rect.top() + (6 if two else 0), right - left, 18 if two else rect.height())
        painter.setPen(QColor(c["texto_activo"] if chosen or over else c["texto_principal"]))
        painter.drawText(line, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, line.width()))
        used = painter.fontMetrics().horizontalAdvance(text) + 10
        font.setPixelSize(11)
        if value:
            hot = over and where == "value"
            if rows.numbers:
                painter.setPen(QColor(c["acento_primario"] if hot else c["borde_normal"]))
                painter.setBrush(QColor(c["fondo_elemento"]))
                painter.drawRoundedRect(box, 4, 4)
            painter.setFont(font)
            painter.setPen(QColor(c["texto_activo"]) if hot else muted)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, value)
        if detail:
            painter.setFont(font)
            painter.setPen(muted)
            below = QRect(left, rect.top() + 23, right - left, 16) if two else QRect(left + used, rect.top(), max(0, right - left - used), rect.height())
            painter.drawText(below, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, below.width()))
        if removable and over:
            painter.drawPixmap(cross.left() + 4, cross.top() + 4, rows.tinted("close.svg", c["texto_activo" if where == "x" else "texto_medio"], 14))
        painter.restore()


class ActionsPage(QStackedWidget):
    def __init__(self, bar, key, button, icon, tinted):
        """bar: la barra, con sus acciones y sus efectos. key: el botón que captura el atajo. button(texto, función) e
        icon(svg): como los de la ventana."""
        super().__init__()
        self._bar, self._actions, self._now, self._gone = bar, bar.actions, None, None
        self._before = None  # cómo estaba la que se edita; None si es nueva
        self._saved_off = QTimer(self, singleShot=True, interval=1800)
        self.key = key
        self.addWidget(self._make_list(button, tinted))
        self.addWidget(self._make_editor(button, icon, tinted))
        for rows in (self.list, self.steps, self.found):
            rows.colors = bar.colors
        self.show_list()

    # --- la lista ---

    def _make_list(self, button, tinted):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 4, 0, 0)
        top = QHBoxLayout()
        self._about = QLabel(translate("Launcher", "Varios efectos o presets de Premiere en uno."), objectName="hint")
        new = QPushButton(translate("Launcher", "Nueva acción"), objectName="go")
        new.setStyleSheet("padding: 0 14px; font-weight: bold;")
        new.setFixedHeight(28)
        new.setCursor(Qt.CursorShape.PointingHandCursor)
        new.clicked.connect(lambda: self.create())
        top.addWidget(self._about, 1)
        top.addWidget(new)
        box.addLayout(top)
        self.list = Rows(tinted, 46)
        self.list.itemClicked.connect(lambda item: self.edit(self._actions.get(self.list.ref(item))))
        self.list.removed.connect(self._remove)
        box.addWidget(self.list, 1)
        self._undo_row = QWidget()
        undo = QHBoxLayout(self._undo_row)
        undo.setContentsMargins(0, 0, 0, 0)
        self._undo_text = QLabel(objectName="hint")
        undo.addWidget(self._undo_text, 1)
        undo.addWidget(button(translate("Launcher", "Deshacer"), self._undo))
        box.addWidget(self._undo_row)
        self._undo_row.hide()
        return page

    def show_list(self):
        """Marca la que se estaba editando."""
        last = self._now
        self._now = None  # la que se quedó sin nada que guardar no existe
        self.key.stop()
        self.list.clear()
        for action in self._actions.all:
            steps, single = action["steps"], is_single(action)
            self.list.put(icon_of(steps[0]) if single else "stacks.svg", action["name"],
                          kind_name(steps[0]) if single else " · ".join(step.get("name", "?") for step in steps) or translate("Launcher", "Sin pasos"),
                          hotkeys.label(action["hotkey"]) if action["hotkey"] else "", action["id"], removable=True)
            if action is last:
                self.list.setCurrentRow(self.list.count() - 1)
        self.setCurrentIndex(0)
        self.list.scrollToItem(self.list.currentItem())

    def _remove(self, row):
        action = self._actions.all[row]
        self._gone = action, self._actions.remove(action)
        self._bar.load_action_keys()
        self._undo_text.setText(translate("Launcher", "«{}» eliminada").format(action["name"]))
        self._undo_row.show()
        self.show_list()

    def _undo(self):
        self._actions.put(*self._gone)
        self._bar.load_action_keys()
        self._undo_row.hide()
        self.show_list()

    # --- el editor ---

    def _make_editor(self, button, icon, tinted):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        top = QHBoxLayout()
        back = QPushButton(objectName="tool")
        back.setFixedSize(28, 28)
        back.setIcon(icon("arrow_back.svg"))
        back.setIconSize(QSize(17, 17))
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setToolTip(translate("Launcher", "Volver"))
        back.setAccessibleName(translate("Launcher", "Volver"))
        back.clicked.connect(self.show_list)
        self.name = QLineEdit(objectName="field")
        self.name.setPlaceholderText(translate("Launcher", "Nombre"))
        self.name.textEdited.connect(self._rename)
        self.key.setFixedHeight(29)
        self.key.setToolTip(translate("Launcher", "Atajo, solo con Premiere delante. Retroceso lo quita"))
        self.key.captured.connect(self._on_key)
        self.key.setVisible(AVAILABLE)
        top.addWidget(back)
        top.addWidget(self.name, 1)
        top.addWidget(self.key)
        box.addLayout(top)
        self.steps = Rows(tinted, 32, numbers=True)
        self.steps.moved.connect(self._reorder)
        self.steps.valued.connect(self._choose_side)
        self.steps.removed.connect(self._drop)
        box.addWidget(self.steps, 3)
        self._empty = QLabel(translate("Launcher", "Busca abajo lo primero que hará"), self.steps, objectName="hint")
        self._empty.move(8, 8)
        self.find = QLineEdit(objectName="field")
        self.find.setPlaceholderText(translate("Launcher", "Agregar paso: efecto, transición o preset"))
        self.find.textChanged.connect(self._search)
        self.find.returnPressed.connect(lambda: self._add(self.found.ref()))
        self.find.installEventFilter(self)
        box.addWidget(self.find)
        self.found = Rows(tinted)
        self.found.itemClicked.connect(lambda item: self._add(self.found.ref(item)))
        box.addWidget(self.found, 4)
        low = QHBoxLayout()
        self._note = QLabel(objectName="hint", wordWrap=True)
        self._saved = QLabel(translate("Launcher", "Guardado"), objectName="hint")
        self._saved_off.timeout.connect(self._saved.hide)
        self._discard = QPushButton(objectName="tool")
        self._discard.setFixedSize(26, 26)
        self._discard.setIcon(icon("undo.svg"))
        self._discard.setIconSize(QSize(16, 16))
        self._discard.setCursor(Qt.CursorShape.PointingHandCursor)
        self._discard.setToolTip(translate("Launcher", "Descartar cambios"))
        self._discard.setAccessibleName(translate("Launcher", "Descartar cambios"))
        self._discard.clicked.connect(self._restore)
        low.addWidget(self._note, 1)
        low.addWidget(self._saved, 0, Qt.AlignmentFlag.AlignVCenter)
        low.addWidget(self._discard, 0, Qt.AlignmentFlag.AlignBottom)
        self._try = button(translate("Launcher", "Probar en Premiere"), lambda: self._bar.run_action(self._now, confirm=True))
        self._try.setToolTip(translate("Launcher", "La aplica a los clips seleccionados"))
        low.addWidget(self._try, 0, Qt.AlignmentFlag.AlignBottom)
        self._done = QPushButton(translate("Launcher", "Listo"), objectName="go")
        self._done.setStyleSheet("padding: 0 16px; font-weight: bold;")
        self._done.setFixedHeight(26)
        self._done.setCursor(Qt.CursorShape.PointingHandCursor)
        self._done.clicked.connect(self.show_list)
        low.addWidget(self._done, 0, Qt.AlignmentFlag.AlignBottom)
        box.addLayout(low)
        return page

    def edit(self, action, step=None):
        """step: uno que se le agrega."""
        self._now, new = action, not self._actions.get(action["id"])
        self._before = None if new else copy.deepcopy(action)
        self._undo_row.hide()
        self._saved.hide()
        self._discard.hide()
        self._done.setDisabled(new)  # aún no hay nada guardado
        self.name.setText(action["name"])
        self._note.setText("")
        self._show_key()
        if step:
            action["steps"].append(step)
            self._save()
        self._fill()
        self.find.clear()
        self._search("")
        self.setCurrentIndex(1)
        self.find.setFocus()

    def create(self, step=None):
        """No se guarda hasta que tenga algo: un paso, un nombre o un atajo."""
        names, number = {action["name"] for action in self._actions.all}, 1
        while translate("Launcher", "Acción {}").format(number) in names:
            number += 1
        self.edit(self._actions.new(translate("Launcher", "Acción {}").format(number)), step)
        self.name.setFocus()
        self.name.selectAll()

    def assign(self, step):
        """El atajo de un efecto suelto. Si no se llega a elegir, no queda nada."""
        self.edit(self._actions.single(step["name"], step["kind"]) or self._actions.new(step["name"], [step]))
        self.key.click()

    def _save(self):
        self._actions.put(self._now)
        self._bar.load_action_keys()
        self._saved.show()
        self._saved_off.start()
        self._discard.setVisible(self._now != self._before)
        self._done.setEnabled(True)

    def _restore(self):
        """Como estaba al abrirla. Una nueva desaparece."""
        if self._before is None:
            self._actions.remove(self._now)
            self._bar.load_action_keys()
            self.show_list()
            return
        self._now.clear()
        self._now.update(copy.deepcopy(self._before))
        self._save()
        self.edit(self._now)

    def _rename(self, text):
        if text.strip():
            self._now["name"] = text.strip()
            self._save()

    def _show_key(self):
        spec = self._now["hotkey"]
        self.key.set_key(hotkeys.portable(spec) if spec else "")

    def _on_key(self, key):
        if not self._now:
            return
        spec = self.key.spec if key else None
        problem = spec and self._key_problem(spec)
        if problem:
            self._note.setText(problem)
            return
        self._now["hotkey"] = spec
        self._show_key()
        self._save()
        self._note.setText(translate("Launcher", "Premiere ya usaba esa combinación: ahora hará esto")
                           if spec and premiere_keys.taken(spec, *self._bar.effects().premiere()) else "")

    def _key_problem(self, spec) -> str:
        other = self._actions.with_key(spec, but=self._now)
        if other:
            return translate("Launcher", "{0} ya es «{1}»").format(hotkeys.label(spec), other["name"])
        problem = hotkeys.problem(spec)
        if not problem and not hotkeys.is_free(spec):
            problem = translate("Launcher", "{} ya la usa otro programa").format(hotkeys.label(spec))
        return problem

    # --- sus pasos ---

    def _fill(self):
        self.steps.clear()
        for number, step in enumerate(self._now["steps"]):
            value = side_name(step.get("side", "both"), step.get("alone")) if step["do"] == "effect" and group_of(step["kind"]) == "transiciones" else ""
            self.steps.put(icon_of(step), step.get("name", "?"), kind_name(step), value, number, removable=True)
        self._empty.setVisible(not self._now["steps"])
        self._try.setEnabled(bool(self._now["steps"]))

    def _changed(self):
        self._save()
        self._fill()

    def _reorder(self):
        order = [self.steps.ref(self.steps.item(row)) for row in range(self.steps.count())]
        if sorted(order) == list(range(len(self._now["steps"]))):
            self._now["steps"][:] = [self._now["steps"][number] for number in order]
        self._changed()

    def _drop(self, row):
        del self._now["steps"][row]
        self._changed()

    def _choose_side(self, row):
        step, menu = self._now["steps"][row], QMenu(self)
        for side, alone in (("both", False), ("start", False), ("end", False), ("start", True), ("end", True)):
            action = menu.addAction(side_name(side, alone))
            action.setCheckable(True)
            action.setChecked((step.get("side", "both"), bool(step.get("alone"))) == (side, alone))
            action.triggered.connect(lambda _=False, side=side, alone=alone: (step.update(side=side, alone=alone), self._changed()))
        menu.exec(QCursor.pos())
        menu.deleteLater()

    def _search(self, text):
        effects, words = self._bar.effects(), text.strip()
        self.found.clear()
        for group in ("efectos", "transiciones", "presets", "fabrica"):
            rows = (effects.search(text, group) if words
                    else [] if group == "fabrica" else [(name, kind, kind.partition("|")[2]) for name, kind, _ in effects.of(group)])
            if rows:
                self.found.put_title(translate("Launcher", "Presets de fábrica") if group == "fabrica" else translate("Launcher", TITLES[group]))
            for name, kind, other in rows:
                self.found.put("music_note.svg" if kind.startswith("audio") else ICONS[group], name,
                               translate("Launcher", "obsoleto") if other == OLD else other, ref=(name, kind))
        if not effects.rows:
            self.found.put_title(translate("Launcher", "Abre la barra una vez desde Premiere para ver sus efectos"))
        first = next((row for row in range(self.found.count()) if self.found.ref(self.found.item(row))), -1)
        if words and first >= 0:
            self.found.setCurrentRow(first)

    def _add(self, chosen):
        if not chosen:
            return
        name, kind = chosen
        self._now["steps"].append(effect_step(name, kind, self._bar.effects().others(name, kind)))
        self._changed()
        self.steps.scrollToBottom()
        self.find.selectAll()
        self.find.setFocus()

    def eventFilter(self, watched, event):
        """Las flechas de la caja mueven la lista."""
        if watched is self.find and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            rows = [row for row in range(self.found.count()) if self.found.ref(self.found.item(row))]
            if rows:
                at = rows.index(self.found.currentRow()) if self.found.currentRow() in rows else -1
                self.found.setCurrentRow(rows[(at + (1 if event.key() == Qt.Key.Key_Down else -1)) % len(rows)])
            return True
        return super().eventFilter(watched, event)

# src/gui/widgets/reorderable_queue.py
"""Reordenar arrastrando las colas de Herramientas de Imagen, Multimedia e IA.

El mismo arrastre sirve para dos cosas: soltado en su propia lista mueve las filas, y
soltado fuera lleva los resultados ya convertidos (si los hay). La acción sigue siendo
Copiar a propósito: con Mover, soltar en el Explorador movería el archivo de salida y Qt
borraría la fila por su cuenta.

También vive aquí el orden de lo que entra desde fuera. Windows no entrega los archivos
arrastrados en el orden de la carpeta: con Shift+clic de 0 a 6 llegan 0, 6, 5, 4, 3, 2
(medido 2026-11-13). Por eso un lote cuyos nombres siguen un patrón (capturas, fotos de
cámara, páginas escaneadas...) se ordena con orden natural, y el contenido de una carpeta
se recorre siempre así. Nada de esto toca las filas que ya estaban en la lista: lo nuevo
se agrega al final.
"""
import json
import os
import re
from collections import Counter

from PySide6.QtCore import QCoreApplication, QMimeData, QModelIndex, Qt, QUrl
from PySide6.QtWidgets import QAbstractItemView, QTreeView

QUEUE_ROWS_MIME = "application/x-dowp-queue-rows"

_DIGITS_RE = re.compile(r"(\d+)")
# Lo que se descarta para comparar dos nombres: números, espacios, paréntesis y
# separadores. "Escáner_20261113.png" y "Escáner_20261113 (2).png" quedan ambos en
# "escáner", igual que "IMG_0012"/"IMG_0013" en "img".
_SKELETON_RE = re.compile(r"[\d\s()\[\]{}_\-.,#]+")


def natural_name_key(path: str):
    """Clave de orden natural por nombre, como la del Explorador: "x (2)" antes que
    "x (10)". Se compara el nombre SIN extensión, para que "x.png" quede antes que
    "x (2).png"; la extensión y la ruta completa solo desempatan."""
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    parts = []
    for i, part in enumerate(_DIGITS_RE.split(stem.casefold())):
        # Los trozos impares son los números (split con grupo). Cada elemento lleva el
        # mismo tipo en la misma posición, así la tupla siempre se puede comparar.
        parts.append((0, int(part), "") if i % 2 else (1, 0, part))
    return (parts, ext.casefold(), path.casefold())


def _skeleton(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0].casefold()
    return _SKELETON_RE.sub("", stem)


def names_follow_pattern(paths: list) -> bool:
    """True si la mayoría de los nombres son iguales salvo por números y separadores
    (fechas, contadores, copias "(2)"). Con nombres sin relación entre sí no hay ningún
    orden "correcto" que deducir, así que el lote se deja como llegó."""
    if len(paths) < 2:
        return False
    _skeleton_value, count = Counter(_skeleton(p) for p in paths).most_common(1)[0]
    return count * 2 > len(paths)


def order_incoming(paths: list) -> list:
    """El lote que entra desde fuera, ordenado si sus nombres siguen un patrón."""
    if names_follow_pattern(paths):
        return sorted(paths, key=natural_name_key)
    return list(paths)


def iter_folder_sorted(folder: str):
    """Los archivos de una carpeta y sus subcarpetas, en orden natural: primero los de la
    carpeta y luego cada subcarpeta, también en orden. os.walk() solo no garantiza
    ningún orden (en Mac y Linux depende del sistema de archivos)."""
    for root, dirs, files in os.walk(folder):
        dirs.sort(key=natural_name_key)
        for name in sorted(files, key=natural_name_key):
            yield os.path.join(root, name)


def scan_paths(paths: list, accept, sort_incoming: bool = True) -> list:
    """Archivos aceptados de una mezcla de archivos y carpetas. Los archivos sueltos van
    primero (ordenados si sort_incoming y siguen un patrón) y después el contenido de
    cada carpeta. sort_incoming=False es para lo que llega desde otra lista de DowP,
    donde el orden sí lo eligió el usuario."""
    files = [p for p in paths if not os.path.isdir(p) and accept(p)]
    if sort_incoming:
        files = order_incoming(files)
    folders = [p for p in paths if os.path.isdir(p)]
    if sort_incoming:
        folders.sort(key=natural_name_key)
    for folder in folders:
        files.extend(p for p in iter_folder_sorted(folder) if accept(p))
    return files


def move_items(items: list, rows, target: int) -> list:
    """Devuelve `items` con esas filas juntas delante de la posición `target`, conservando
    su orden relativo. target < 0 significa al final."""
    moving = sorted({row for row in rows if 0 <= row < len(items)})
    if target < 0 or target > len(items):
        target = len(items)
    chosen = set(moving)
    rest = [item for row, item in enumerate(items) if row not in chosen]
    position = target - sum(row < target for row in moving)
    return rest[:position] + [items[row] for row in moving] + rest[position:]


# Criterios del menú "Ordenar". Cada uno recibe la ruta real en disco.
SORT_NAME, SORT_DATE, SORT_SIZE, SORT_TYPE = "name", "date", "size", "type"


def _stat_or_zero(fn, path):
    try:
        return fn(path)
    except OSError:
        return 0


def _sort_key_factory(criterion: str):
    if criterion == SORT_DATE:
        return lambda path: (_stat_or_zero(os.path.getmtime, path), natural_name_key(path))
    if criterion == SORT_SIZE:
        return lambda path: (_stat_or_zero(os.path.getsize, path), natural_name_key(path))
    if criterion == SORT_TYPE:
        return lambda path: (os.path.splitext(path)[1].casefold(), natural_name_key(path))
    return natural_name_key


def sort_items_in_place(items: list, rows, key) -> list:
    """Ordena solo esas filas, dejándolas en los mismos huecos que ocupaban: el resto de
    la lista (lo que el usuario acomodó a mano) no se mueve. rows=None ordena todo."""
    if rows is None:
        return sorted(items, key=key)
    slots = sorted({row for row in rows if 0 <= row < len(items)})
    chosen = sorted((items[row] for row in slots), key=key)
    result = list(items)
    for slot, item in zip(slots, chosen):
        result[slot] = item
    return result


def reverse_items_in_place(items: list, rows) -> list:
    if rows is None:
        return list(reversed(items))
    slots = sorted({row for row in rows if 0 <= row < len(items)})
    chosen = [items[row] for row in reversed(slots)]
    result = list(items)
    for slot, item in zip(slots, chosen):
        result[slot] = item
    return result


class ReorderableRowsMixin:
    """Para los modelos de cola, que guardan sus filas en _paths y _path_to_row. La clase
    concreta define la señal rows_reordered."""

    def disk_path(self, key: str) -> str:
        """Ruta real de una fila. Multimedia la sobrescribe: ahí una fila puede ser una
        repetición del mismo archivo con su propia clave."""
        return key

    def mimeTypes(self):
        return [QUEUE_ROWS_MIME]

    def build_drag_mime(self, indexes, output_lookup):
        rows = sorted({index.row() for index in indexes})
        mime = QMimeData()
        mime.setData(QUEUE_ROWS_MIME, json.dumps(rows).encode("ascii"))
        if output_lookup:
            outputs = (output_lookup(self._paths[row]) for row in rows)
            urls = [QUrl.fromLocalFile(output) for output in outputs if output]
            if urls:
                mime.setUrls(urls)
        return mime

    def dropMimeData(self, data, action, row, column, parent):
        if not data.hasFormat(QUEUE_ROWS_MIME):
            return False
        rows = json.loads(bytes(data.data(QUEUE_ROWS_MIME)).decode("ascii"))
        self.move_rows(rows, row)
        # Las filas ya se movieron aquí: Qt no debe hacer nada más con ellas.
        return True

    def move_rows(self, rows, target: int) -> bool:
        return self.apply_order(move_items(self._paths, rows, target))

    def sort_rows(self, criterion: str, rows=None) -> bool:
        """Ordena por nombre, fecha, tamaño o tipo; rows=None ordena toda la lista."""
        key_for_path = _sort_key_factory(criterion)
        # Una sola consulta al disco por fila, no una por comparación.
        keys = {key: key_for_path(self.disk_path(key)) for key in self._paths}
        return self.apply_order(sort_items_in_place(self._paths, rows, keys.__getitem__))

    def reverse_rows(self, rows=None) -> bool:
        return self.apply_order(reverse_items_in_place(self._paths, rows))

    def apply_order(self, new_paths: list) -> bool:
        if new_paths == self._paths:
            return False
        # Sin reset: la selección y la fila actual siguen a sus archivos, así que la vista
        # previa no se recarga.
        self.layoutAboutToBeChanged.emit()
        old_indexes = self.persistentIndexList()
        tracked = [(self._paths[index.row()], index.column()) for index in old_indexes]
        self._paths = list(new_paths)
        self._path_to_row = {path: row for row, path in enumerate(self._paths)}
        new_indexes = [self.index(self._path_to_row[path], column) for path, column in tracked]
        self.changePersistentIndexList(old_indexes, new_indexes)
        self.layoutChanged.emit()
        self.rows_reordered.emit(list(self._paths))
        return True


def add_sort_menu(menu, model, selected_rows: list):
    """Agrega el submenú "Ordenar" al menú contextual de una cola. Con varias filas
    seleccionadas ordena solo esas (en sus mismos huecos); si no, toda la lista."""
    rows = sorted(set(selected_rows)) if len(set(selected_rows)) > 1 else None
    title = (QCoreApplication.translate("ReorderableQueue", "Ordenar la selección") if rows
             else QCoreApplication.translate("ReorderableQueue", "Ordenar la lista"))
    sub = menu.addMenu(title)
    sub.setEnabled(model.rowCount() > 1)
    entries = (
        (QCoreApplication.translate("ReorderableQueue", "Por nombre"), SORT_NAME),
        (QCoreApplication.translate("ReorderableQueue", "Por fecha de modificación"), SORT_DATE),
        (QCoreApplication.translate("ReorderableQueue", "Por tamaño"), SORT_SIZE),
        (QCoreApplication.translate("ReorderableQueue", "Por tipo"), SORT_TYPE),
    )
    for text, criterion in entries:
        sub.addAction(text, lambda c=criterion: model.sort_rows(c, rows))
    sub.addSeparator()
    sub.addAction(QCoreApplication.translate("ReorderableQueue", "Invertir orden"),
                  lambda: model.reverse_rows(rows))
    return sub


def queue_row_flags(base, index):
    """Toda fila se puede arrastrar. Las filas no aceptan que les suelten nada encima,
    así el indicador cae siempre entre dos filas; el fondo sí, para soltar al final."""
    if index.isValid():
        return base | Qt.ItemIsDragEnabled
    return base | Qt.ItemIsDropEnabled


def drop_comes_from_outside(event) -> bool:
    """Qt solo informa el widget de origen si el arrastre empezó dentro de DowP. Lo que
    llega del Explorador/Finder no tiene origen, y es lo único que se ordena solo."""
    return event.source() is None


class ReorderableQueueTree(QTreeView):
    """Las filas de esta misma vista se mueven. Los archivos que llegan de fuera (del
    sistema o de otra cola) se le pasan a on_external_paths(paths, sort_incoming)."""

    def __init__(self, on_external_paths, parent=None):
        super().__init__(parent)
        self._on_external_paths = on_external_paths
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)

    def _is_own_drag(self, event) -> bool:
        return event.source() is self

    def dragEnterEvent(self, event):
        if self._is_own_drag(event):
            super().dragEnterEvent(event)
        elif event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._is_own_drag(event):
            super().dragMoveEvent(event)
        elif event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if self._is_own_drag(event):
            super().dropEvent(event)
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self._on_external_paths(paths, drop_comes_from_outside(event))
        else:
            event.ignore()

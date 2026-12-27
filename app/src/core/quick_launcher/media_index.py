"""El índice de los medios del usuario para buscar desde el lanzador: las carpetas y colecciones del
Gestor de Medios de DowP, y lo descargado. Solo lee los datos de DowP; el índice es del lanzador, así
que contesta igual con DowP cerrado. Sin Qt: se usa desde hilos."""
import os
import sqlite3
import unicodedata

from core.logger.logger_manager import logger
from core.quick_launcher import media_groups as groups
from core.utils.media_files import VALID_EXTS, get_media_type, is_system_dir, is_system_file
from core.utils.paths import get_app_data_dir, get_cache_dir

VERSION = 2  # del índice: otra lo rehace
# En qué se separan los resultados, por orden: cada archivo sale una vez, en el primero que le toque.
GROUPS = ("favoritos", "subclips", "colecciones", "carpetas", "descargas")


def plain(text: str) -> str:
    """Sin tildes, mayúsculas ni signos: "Lo-Fi_Música" -> "lo fi musica"."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c if c.isalnum() else " " for c in text if not unicodedata.combining(c)).split())


class MediaIndex:
    def __init__(self, path=""):
        self.path = path or os.path.join(get_cache_dir(), "quick_media.db")

    def _open(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
                with db:
                    db.execute("DROP TABLE IF EXISTS media")
                    db.execute("CREATE TABLE media (path TEXT PRIMARY KEY, words TEXT, place TEXT, kind TEXT, mtime REAL, key TEXT, source TEXT)")
                    db.execute(f"PRAGMA user_version={VERSION}")
        except sqlite3.DatabaseError:
            db.close()
            raise
        return db

    def _connect(self):
        try:
            return self._open()
        except sqlite3.OperationalError:
            raise  # ocupado o sin permiso: borrarlo no lo arregla
        except sqlite3.DatabaseError as e:
            logger.warning(f"El índice de medios estaba dañado, se rehace: {e}")
            for end in ("", "-wal", "-shm"):
                if os.path.exists(self.path + end):
                    os.remove(self.path + end)
            return self._open()

    # --- leer el disco ---

    @staticmethod
    def _sources():
        """(carpetas, [(archivo, colección)])"""
        folders, files = [], []
        try:
            data = groups.load()
            folders = [os.path.normpath(p) for p in data.get("indexed_folders") or [] if isinstance(p, str) and p]
            for name, entries in (data.get("collections") or {}).items():
                for entry in entries:
                    path = groups.local_path(entry)
                    if path:
                        files.append((path, name))
        except (OSError, ValueError, AttributeError, TypeError) as e:
            logger.warning(f"No se pudieron leer las carpetas del Gestor de Medios: {e}")
        history = os.path.join(get_app_data_dir(), "download_history.db")
        if os.path.isfile(history):
            db = None
            try:
                db = sqlite3.connect(history, timeout=2)
                for path, main in db.execute("SELECT path, is_stem FROM entry_files"):
                    # Las miniaturas que acompañan a un video no: saldrían repetidas con su nombre.
                    if main or get_media_type(os.path.splitext(path)[1].lower()) != "imagen":
                        files.append((os.path.normpath(path), ""))
            except sqlite3.Error as e:
                logger.warning(f"No se pudo leer el historial de descargas: {e}")
            finally:
                if db:
                    db.close()
        return folders, files

    def refresh(self, stop=lambda: False) -> bool:
        """Pone el índice al día. -> si cambió algo"""
        found, seen = {}, set()  # ruta sin distinguir mayúsculas -> fila
        folders, files = self._sources()

        def add(path, place, stat, source):
            name, key = os.path.basename(path), os.path.normcase(path)
            stem, ext = os.path.splitext(name)
            found[key] = (path, plain(stem), plain(place), get_media_type(ext.lower()), stat.st_mtime, key, source)

        for root in folders:
            pending, top = [root], os.path.dirname(root)
            while pending:
                if stop():
                    return False
                folder = pending.pop()
                if os.path.normcase(folder) in seen:
                    continue  # una carpeta dentro de otra ya leída
                seen.add(os.path.normcase(folder))
                try:
                    with os.scandir(folder) as entries:
                        for entry in entries:
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    if not is_system_dir(entry.name):
                                        pending.append(entry.path)
                                elif (os.path.splitext(entry.name)[1].lower() in VALID_EXTS and entry.is_file(follow_symlinks=False)
                                      and not is_system_file(entry.name, entry.path)):
                                    add(entry.path, os.path.relpath(folder, top) if top != root else folder, entry.stat(), "c")
                            except (OSError, ValueError):
                                continue
                except OSError:
                    continue  # un disco desconectado: vuelve en la próxima lectura
        for path, collection in files:
            if stop():
                return False
            key = os.path.normcase(path)
            source = "d" if collection in ("", "Descargados") else "c" if collection == "Default" else ""
            if key in found:
                row = found[key]
                found[key] = (*row[:2], f"{row[2]} {plain(collection)}".strip(), *row[3:6],
                              row[6] + (source if source not in row[6] else ""))
            elif os.path.splitext(path)[1].lower() in VALID_EXTS:
                try:
                    add(path, f"{os.path.basename(os.path.dirname(path))} {collection}", os.stat(path), source)
                except OSError:
                    continue
        db = self._connect()
        try:
            new = set(found.values())
            old = set(db.execute("SELECT path, words, place, kind, mtime, key, source FROM media"))
            if new == old:
                return False
            with db:
                db.executemany("DELETE FROM media WHERE path = ?", [(row[0],) for row in old - new])
                db.executemany("INSERT OR REPLACE INTO media VALUES (?, ?, ?, ?, ?, ?, ?)", new - old)
            return True
        finally:
            db.close()

    # --- buscar ---

    def count(self) -> int:
        db = self._connect()
        try:
            return db.execute("SELECT COUNT(*) FROM media").fetchone()[0]
        finally:
            db.close()

    @staticmethod
    def _sort(rows, limit, order=GROUPS) -> list:
        """[(grupo, [(ruta, tipo, [en qué más está])])], sin los grupos vacíos. rows: (ruta, tipo, clave, de dónde)."""
        try:
            members = groups.members()
        except (OSError, ValueError):
            members = {}
        found = {name: [] for name in order}
        for path, kind, key, source in rows:
            # Las colecciones del usuario se nombran con "=" delante: su nombre no se traduce.
            tags = [{"Favoritos": "favoritos", "Subclips": "subclips"}.get(name, "=" + name) for name in members.get(key, ())]
            tags += [name for letter, name in (("c", "carpetas"), ("d", "descargas")) if letter in source]
            group = next((name for name in order if name in tags or name == "colecciones" and any(t[0] == "=" for t in tags)), "")
            if not group or len(found[group]) == limit:
                continue
            if os.path.isfile(path):  # pudo borrarse desde la última lectura
                # De "carpetas" no se avisa: la ruta ya se ve debajo del nombre.
                found[group].append((path, kind, [t for t in tags if t not in (group, "carpetas")]))
                if all(len(rows) == limit for rows in found.values()):
                    break
        return [(name, rows) for name, rows in found.items() if rows]

    def search(self, text: str, limit=30) -> list:
        """Todas las palabras, en el nombre o en su carpeta; primero las del nombre. Por grupos (ver _sort)."""
        words = plain(text).split()
        if not words:
            return []
        whole = " ".join(words)
        where = " AND ".join(["(instr(words, ?) OR instr(place, ?))"] * len(words))
        named = " AND ".join(["instr(words, ?)"] * len(words))
        order = f"({named}) > 0 DESC, instr(words, ?) = 1 DESC, instr(' ' || words, ?) > 0 DESC, mtime DESC, path"
        values = [w for word in words for w in (word, word)] + words + [whole, " " + whole]
        db = self._connect()
        try:
            return self._sort(db.execute(f"SELECT path, kind, key, source FROM media WHERE {where} ORDER BY {order}", values), limit)
        finally:
            db.close()

    def home(self, limit=30) -> list:
        """Sin escribir nada: los favoritos y lo último descargado."""
        db = self._connect()
        try:
            rows = db.execute("SELECT path, kind, key, source FROM media ORDER BY mtime DESC, path")
            return self._sort(rows, limit, ("favoritos", "descargas"))
        finally:
            db.close()

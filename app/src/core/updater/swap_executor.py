# src/core/updater/swap_executor.py
"""Aplica y deshace un journal (core/updater/journal.py) sobre la instalacion
real. Solo stdlib + hash_tree -- este modulo lo ejecuta el helper de swap
(app/updater_helper.py), que no lleva ni requests ni zstandard ni
pycryptodomex: para cuando llega aqui, los objetos ya estan descargados,
descomprimidos y verificados en staging (pieza 2); esto solo los MUEVE.

El journal se persiste al empezar, cada JOURNAL_SAVE_SECONDS y al terminar, no tras
cada operacion: reescribirlo entero (cientos de KB con fsync) por cada archivo era
casi todo el tiempo del swap -- de 46 a 61 s con DowP cerrado en actualizaciones
reales. Reanudar (llamar apply_journal otra vez sobre un journal a medias) sigue siendo
seguro aunque falten marcas "done": lo que hizo cada operacion se deduce del disco
(hash del destino, si hay backup) y de op["existed"], anotado antes de tocar nada.
"""
import os
import shutil
import time

from core.updater.hash_tree import hash_file
from core.updater.journal import STATUS_DONE, STATUS_ROLLED_BACK, STATUS_SWAPPING, write_journal


class SwapError(Exception):
    """Una operacion se aplico pero el resultado no coincide con lo esperado.
    Quien llama a apply_journal debe atrapar esto y llamar a
    rollback_journal -- nunca dejar la instalacion en un estado a medias."""


# Que hizo cada operacion sobre la instalacion, guardado en op["result"] -- es lo
# unico que rollback_journal usa para deshacer. Sin esto el rollback borraba el
# destino de TODA operacion "done" y solo restauraba si habia backup: los archivos
# que ya coincidian (noop, sin backup) desaparecian. En un diff por chunks son la
# mayoria -- verificado: un rollback real dejo 113 archivos borrados, Cryptodome
# incluido, y la instalacion inservible.
RESULT_NOOP = "noop"          # ya estaba correcto: no se toco nada
RESULT_CREATED = "created"    # no existia: se coloco uno nuevo (deshacer = quitarlo)
RESULT_REPLACED = "replaced"  # existia: el original quedo en backup (deshacer = restaurarlo)
RESULT_DELETED = "deleted"    # existia y se quito: el original quedo en backup


JOURNAL_SAVE_SECONDS = 1.0

# Un antivirus o el indexador puede tener abierto el archivo justo en ese instante
# (WinError 32, visto en una actualizacion real): sin reintento se deshacia todo.
_MOVE_RETRY_DELAYS = (0.1, 0.2, 0.4, 0.8, 1.5, 2.0)


def _move(source: str, dest: str) -> None:
    for delay in _MOVE_RETRY_DELAYS:
        try:
            shutil.move(source, dest)
            return
        except PermissionError:
            time.sleep(delay)
    shutil.move(source, dest)  # ultimo intento: si sigue bloqueado, que llegue a quien llama


def _make_executable(path: str) -> None:
    """El staging se escribe sin permiso de ejecucion: en Linux, DowP no podria abrirse tras actualizar."""
    if os.name == "nt":
        return
    with open(path, "rb") as f:
        start = f.read(4)
    if start == b"\x7fELF" or start[:2] == b"#!":
        os.chmod(path, 0o755)


def _move_to_backup(dest: str, backup: str) -> None:
    os.makedirs(os.path.dirname(backup), exist_ok=True)
    if os.path.lexists(backup):
        os.remove(backup)  # backup de un intento anterior a medias
    _move(dest, backup)


def _apply_one(op: dict, install_dir: str) -> None:
    """Aplica una operacion y anota en op["result"] lo que hizo EN CUANTO lo hace,
    antes del paso siguiente: si esta misma operacion falla a mitad (colocar el
    archivo nuevo, hash que no coincide), rollback_journal igual sabe que el
    original quedo en backup y lo restaura."""
    dest = os.path.join(install_dir, op["relpath"].replace("/", os.sep))
    has_backup = os.path.lexists(op["backup"])  # lexists: en Linux puede ser un enlace, que aqui no apunta a nada

    if op["action"] == "replace":
        if os.path.exists(dest) and hash_file(dest) == op["hash"]:
            # Ya esta correcto. Con backup presente es una reanudacion: un intento
            # anterior ya movio el original y coloco este -- hay que poder restaurarlo.
            # Sin backup pero no existia al empezar: lo coloco ese intento anterior.
            if has_backup:
                op["result"] = RESULT_REPLACED
            else:
                op["result"] = RESULT_NOOP if op.get("existed", True) else RESULT_CREATED
            return
        if os.path.lexists(dest):
            _move_to_backup(dest, op["backup"])
            op["result"] = RESULT_REPLACED
        elif has_backup:
            op["result"] = RESULT_REPLACED  # reanudacion: el original ya estaba en backup
        else:
            op["result"] = RESULT_CREATED
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        _make_executable(op["source"])
        _move(op["source"], dest)
        if hash_file(dest) != op["hash"]:
            raise SwapError(f"Hash no coincide tras colocar {op['relpath']}")
        return

    # action == "delete"
    if os.path.lexists(dest):
        _move_to_backup(dest, op["backup"])
        op["result"] = RESULT_DELETED
    elif has_backup:
        op["result"] = RESULT_DELETED  # reanudacion: ya se habia movido a backup
    else:
        op["result"] = RESULT_NOOP


def apply_journal(journal: dict, state_dir: str, progress=None) -> None:
    """`progress(hechas, total)` se llama tras cada operacion. Lanza SwapError (o cualquier excepcion de E/S) si algo falla -- quien
    llama debe capturarla y ejecutar rollback_journal sobre el mismo journal."""
    install_dir = journal["install_dir"]
    for op in journal["operations"]:
        if not op["done"] and "existed" not in op:
            dest = os.path.join(install_dir, op["relpath"].replace("/", os.sep))
            op["existed"] = os.path.lexists(dest) or os.path.lexists(op["backup"])

    journal["status"] = STATUS_SWAPPING
    write_journal(journal, state_dir)
    saved = time.monotonic()

    total = len(journal["operations"])
    for number, op in enumerate(journal["operations"], 1):
        if op["done"]:
            continue
        _apply_one(op, install_dir)
        op["done"] = True
        if progress:
            progress(number, total)
        if time.monotonic() - saved >= JOURNAL_SAVE_SECONDS:
            write_journal(journal, state_dir)
            saved = time.monotonic()

    journal["status"] = STATUS_DONE
    write_journal(journal, state_dir)


def _rollback_one(op: dict, install_dir: str) -> None:
    dest = os.path.join(install_dir, op["relpath"].replace("/", os.sep))
    result = op.get("result")

    if result == RESULT_NOOP:
        return
    if result is None:
        # Journal escrito por una version que no guardaba "result": no se sabe si el
        # archivo existia antes. Regla segura -- nunca borrar sin tener con que
        # reponerlo: solo se deshace si hay backup.
        if not os.path.lexists(op["backup"]):
            return
        result = RESULT_REPLACED

    if result in (RESULT_CREATED, RESULT_REPLACED) and os.path.lexists(dest):
        os.remove(dest)
    if result in (RESULT_REPLACED, RESULT_DELETED) and os.path.lexists(op["backup"]):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.lexists(dest):
            os.remove(dest)
        shutil.move(op["backup"], dest)


def rollback_journal(journal: dict, state_dir: str) -> None:
    """Deshace, en orden inverso, exactamente lo que registro op["result"]. Cubre
    tambien la operacion que fallo a mitad (tiene "result" pero no "done").
    Idempotente: una operacion ya deshecha pierde "done" y "result" y se salta."""
    install_dir = journal["install_dir"]
    for op in reversed(journal["operations"]):
        if not op["done"] and "result" not in op:
            continue  # nunca llego a tocarse
        _rollback_one(op, install_dir)
        op["done"] = False
        op.pop("result", None)

    journal["status"] = STATUS_ROLLED_BACK
    write_journal(journal, state_dir)


def purge_backups(state_dir: str) -> None:
    """Confirma un swap exitoso: borra los backups, ya no hacen falta."""
    backups_dir = os.path.join(state_dir, "backups")
    if os.path.exists(backups_dir):
        shutil.rmtree(backups_dir, ignore_errors=True)


def purge_staging(journal: dict) -> None:
    """Confirma un swap exitoso: vacia el staging de descarga. Ahi quedaban los
    archivos que se bajaron por venir en un chunk "sucio" pero que ya coincidian con
    la instalacion (_apply_one no los mueve) -- medido: 923 archivos, 84 MB tras una
    sola actualizacion, acumulandose en cada una.

    Solo borra una carpeta llamada exactamente "update_staging" (la de
    core.utils.paths.get_update_staging_dir): un journal sin esa clave, o con una
    ruta inesperada, no borra nada."""
    staging_dir = journal.get("staging_dir")
    if not staging_dir or os.path.basename(os.path.normpath(staging_dir)) != "update_staging":
        return
    if os.path.isdir(staging_dir):
        shutil.rmtree(staging_dir, ignore_errors=True)

"""Prueba un DowP recien compilado en Windows, Mac o Linux. No publica nada.

    python tools/ci/probar_compilado.py EJECUTABLE_DOWP CARPETA_RESULTADOS

Usa un perfil vacio dentro de CARPETA_RESULTADOS: no toca el del usuario. Hay que cerrar antes DowP y DowP Quick.
Premiere no existe en GitHub: se comprueba que DowP instala su panel, que habla con el (con uno simulado) y que escribe
bien los proyectos temporales. Que Premiere los acepte solo se puede ver en Premiere."""
import asyncio
import gzip
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET

WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
dowp, results = map(os.path.abspath, sys.argv[1:3])
profile = os.path.join(results, "perfil")
shutil.rmtree(profile, ignore_errors=True)
os.makedirs(os.path.join(profile, "Documents"))
# Antes de importar nada de DowP: de aqui salen todas sus carpetas, aqui y en lo que se lance.
os.environ.update(HOME=profile, USERPROFILE=profile, APPDATA=os.path.join(profile, "AppData", "Roaming"),
                  LOCALAPPDATA=os.path.join(profile, "AppData", "Local"), DOWP_QUICK_INSTANCIA="com.dowp.quick.prueba",
                  DOWP_EDITOR_LINK="com.dowp.prueba.editor_link", PYTHONIOENCODING="utf-8")
for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ.pop(name, None)
sys.path.insert(0, os.path.join(REPO, "app", "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
from PySide6.QtNetwork import QLocalSocket  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.quick_launcher import control, hotkeys, startup  # noqa: E402
from core.setup import importer_setup, presets_setup  # noqa: E402
from core.utils.paths import get_app_data_dir  # noqa: E402

app = QApplication([])
if WINDOWS:
    launcher = os.path.join(os.path.dirname(dowp), "DowP_Quick.exe")
elif MAC:
    launcher = os.path.join(os.path.dirname(os.path.dirname(dowp)), "Helpers", "DowP Quick.app", "Contents", "MacOS", "DowP_Quick")
else:
    launcher = os.path.join(os.path.dirname(dowp), "DowP_Quick")
failed = []


def check(name, ok, detail=""):
    print(f"{'OK   ' if ok else 'FALLA'} {name} {detail}", flush=True)
    if not ok:
        failed.append(name)


def shot(name):
    path = os.path.join(results, name + ".png")
    try:
        if MAC:
            subprocess.run(["screencapture", "-x", path], check=False, timeout=30)
        elif WINDOWS:
            from PIL import ImageGrab
            ImageGrab.grab().save(path)
        else:
            subprocess.run(["import", "-window", "root", path], check=False, timeout=30)
    except Exception as e:
        print("sin captura:", repr(e), flush=True)


def start(command, log, **options):
    return subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **options)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(15)


def prepare():
    """Un perfil con Premiere 27 y con el Importer puesto, que es cuando DowP agrega el panel de presets."""
    os.makedirs(get_app_data_dir(), exist_ok=True)
    year = "Adobe Premiere Pro 2027"
    with open(os.path.join(get_app_data_dir(), "config.json"), "w", encoding="utf-8") as f:
        json.dump({"language": "es", "quick_launcher_notice_seen": True, "integrations": {
            "premiere_enabled": True, "premiere_path": os.path.join(profile, year, year + (".app" if MAC else ".exe"))}}, f)
    if importer_setup.is_supported():
        shutil.copytree(os.path.join(REPO, "importer_adobe", "src"), importer_setup.get_install_dir())


def opens():
    path = os.path.join(results, "arranque.log")
    with open(path, "wb") as log:
        process = start([dowp], log)
        try:
            text, limit = "", time.monotonic() + 300  # la primera vez descarga sus dependencias
            while time.monotonic() < limit and process.poll() is None and "Application main window shown" not in text:
                time.sleep(1)
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            time.sleep(6)
            shot("dowp")
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            shown, alive = "Application main window shown" in text, process.poll() is None
            check("DowP: muestra su ventana", shown and alive, f"codigo {process.poll()}")
            check("DowP: sin errores no capturados", "Error no capturado" not in text)
            if failed:
                print(text[-6000:], flush=True)
            if importer_setup.is_supported():
                check("DowP: instala el panel de presets y lo apunta en la lista de Premiere", presets_setup.is_current(),
                      os.path.join(presets_setup._plugins(), presets_setup._folder()))
        finally:
            stop(process)


def engine():
    """El motor que usan Quick y los paneles: convierte sin abrir ventana."""
    from core.setup.ffmpeg_setup import get_ffmpeg_path
    ffmpeg = get_ffmpeg_path()
    if not ffmpeg or not os.path.isfile(ffmpeg):  # desde el codigo mira en la carpeta del repo
        name = "ffmpeg.exe" if WINDOWS else "ffmpeg"
        ffmpeg = next(os.path.join(folder, name) for folder, _, files in os.walk(profile) if name in files)
    source = os.path.join(results, "origen.mkv")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", "mpeg4", "-c:a", "aac", source], check=True)
    for preset in ("h264", "prores_lt"):
        # La entrada sigue abierta hasta el final, como en el lanzador: si se corta, DowP cancela.
        with open(os.path.join(results, f"motor_{preset}.log"), "w+", encoding="utf-8") as log:
            worker = subprocess.Popen([dowp, "--quick-worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8")
            limit = threading.Timer(180, worker.kill)
            limit.start()
            worker.stdin.write(json.dumps({"url": source, "file": source, "convert": preset, "mode": "video+audio"}) + "\n")
            worker.stdin.flush()
            events = [json.loads(line) for line in worker.stdout if line.startswith("{")]
            worker.wait()
            limit.cancel()
            log.seek(0)
            errors = log.read()
        last = events[-1] if events else {}
        check(f"motor: convertir a {preset}", last.get("event") == "done" and os.path.isfile(last.get("path") or ""),
              json.dumps(last, ensure_ascii=False) if events else errors[-1500:])


def window():
    with open(os.path.join(results, "lanzador.log"), "wb") as log:
        process = start([launcher], log)
        try:
            answer = None
            for _ in range(120):
                answer = control.ask({"status": True})
                if answer or process.poll() is not None:
                    break
                time.sleep(0.5)
            check("lanzador: arranca y contesta", bool(answer), str(answer or f"codigo {process.poll()}"))
            if not answer:
                return
            if WINDOWS or MAC:
                check("lanzador: orden de mostrarse", control.tell({"show": True}))
            else:  # aqui se puede pulsar de verdad, con xdotool
                other = hotkeys.GlobalHotkey()
                check("atajo global: se nota que ya lo tiene otro", not other.set(hotkeys.DEFAULT))
                other.stop()
                subprocess.run(["xdotool", "key", "ctrl+alt+d"], check=True)
            time.sleep(4)
            shot("lanzador")
            state = control.ask({"status": True}) or {}
            check("lanzador: la barra esta a la vista", process.poll() is None and state.get("visible") is True, str(state))
            check("lanzador: se cierra al pedirselo", bool(control.ask({"quit": True})))
            process.wait(20)
            check("lanzador: sale sin error", process.returncode == 0, f"codigo {process.returncode}")
        finally:
            stop(process)


def hotkey():
    key = hotkeys.GlobalHotkey()
    check("atajo global: el sistema acepta registrarlo", key.set(hotkeys.DEFAULT), hotkeys.label(hotkeys.DEFAULT))
    key.stop()


def with_system():
    """El inicio con el sistema en Mac y Linux, con el archivo que escribiria el DowP compilado."""
    before, sys.executable = sys.executable, dowp
    try:
        check("inicio: DowP encuentra su lanzador", control._exe() == launcher and os.path.isfile(launcher), control._exe())
        startup.set_with_system(True)
        lint = subprocess.run([*(["plutil", "-lint"] if MAC else ["desktop-file-validate"]), startup._agent()], capture_output=True, text=True)
        check("inicio: el archivo que lo abre es valido", lint.returncode == 0 and startup._agent_exe() == launcher, lint.stdout.strip())
        startup.set_with_system(False)
        check("inicio: se quita", not startup.with_system() and not os.path.exists(startup._agent()))
    finally:
        sys.executable = before


SECOND = 254016000000


def library(path):
    """Una biblioteca de Premiere con un preset de video y uno de audio, guardado tres veces como hace el."""
    out = []

    def add(tag, body):
        out.append(f'<{tag} ObjectID="{len(out) + 10}" ClassID="x" Version="1">{body}</{tag}>')
        return len(out) + 9

    def named(name, data=""):
        return f'<TreeItemBase Version="4"><Name>{name}</Name>{data}</TreeItemBase>'

    def items(refs):
        return '<Items Version="1">' + "".join(f'<Item Index="{i}" ObjectRef="{ref}"/>' for i, ref in enumerate(refs)) + "</Items>"

    keys = "".join(f"{at},5.,0,5,0.,0.166,0.,0.166;" for at in (0, SECOND))
    where = f"<Type>0</Type><AnchorInPoint>0</AnchorInPoint><AnchorOutPoint>{SECOND}</AnchorOutPoint>"
    params = '<Component Version="7"><Params Version="1"><Param Index="0" ObjectRef="{}"/></Params><DisplayName>{}</DisplayName></Component>'
    video = add("VideoFilterComponent", params.format(add("VideoComponentParam", f"<Name>Valor</Name><Keyframes>{keys}</Keyframes>"), "Desenfoque")
                + "<MatchName>AE.ADBE Blur</MatchName>")
    sounds = [add("AudioFilterComponent", "<FilterMatchName>eco</FilterMatchName><AudioComponent Version=\"3\">"
                  + params.format(add("AudioComponentParam", f"<Name>Nivel</Name><Keyframes>{text}</Keyframes>"), "Eco")
                  + f"<ChannelType>{number}</ChannelType></AudioComponent>") for number, text in (("1", keys), ("0", ""), ("2", ""))]
    presets = []
    for name, parts in (("Mi desenfoque", [video]), ("Mi eco", sounds)):
        refs = [add("FilterPreset", f'<Component ObjectRef="{part}"/>{where}') for part in parts]
        data = add("FilterPresetItem", '<FilterPresets Version="1">' + "".join(
            f'<FilterPreset Index="{i}" ObjectRef="{ref}"/>' for i, ref in enumerate(refs)) + "</FilterPresets>")
        presets.append(add("TreeItem", named(name, f'<Data ObjectRef="{data}"/>')))
    root = add("BinTreeItem", items([add("BinTreeItem", items(presets) + named("Ajustes preestablecidos"))]) + named("Root"))
    os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'<PremiereData Version="3"><Tree ObjectRef="1"/><Tree ObjectID="1" Version="1"><RootBin ObjectRef="{root}"/></Tree>{"".join(out)}</PremiereData>')


def presets():
    documents = os.path.join(profile, "Documents")
    library(os.path.join(documents, "Adobe", "Premiere Pro", "27.0", "Profile-Prueba", "Effect Presets and Custom Items.prfpset"))
    with open(os.path.join(results, "presets.log"), "wb") as log:
        done = subprocess.run([launcher, "--test-presets", documents, results], stdout=log, stderr=subprocess.STDOUT, timeout=90)
    with open(os.path.join(results, "presets.json"), encoding="utf-8") as f:
        found = json.load(f)
    check("presets: el compilado los encuentra", done.returncode == 0 and sorted(found) == ["Mi desenfoque", "Mi eco"], str(sorted(found)))
    for name, effect, tag, clips in (("Mi desenfoque", "AE.ADBE Blur", "VideoFilterComponent", 1), ("Mi eco", "eco", "AudioFilterComponent", 2)):
        with gzip.open(found[name]["archivo"]) as f:
            root = ET.fromstring(f.read())
        own = {node.get("ObjectID") for node in root}
        lost = [node.get("ObjectRef") for node in root.iter() if node.get("ObjectRef") and node.get("ObjectRef") not in own]
        effects = [part for part in root.iter(tag) if effect in (part.findtext("MatchName"), part.findtext("FilterMatchName"))]
        check(f"presets: proyecto temporal de «{name}»", len(effects) == clips and not lost and found[name]["efectos"][0][0] == effect)


async def panel(orders, ready):
    """Un DowP Presets simulado, conectado al DowP compilado."""
    import socketio
    client = socketio.AsyncClient()

    @client.on("presets")
    async def _(ask):
        orders.append(ask)
        await client.emit("effects_answer", {"number": ask["number"], "targets": [["0", str(SECOND)]], "sound": []})
    for _ in range(60):
        try:
            await client.connect("http://127.0.0.1:7788", transports=["websocket"])
            break
        except socketio.exceptions.ConnectionError:
            await asyncio.sleep(0.5)
    await client.emit("register_presets", {"host": "27.0.0", "panel": "prueba"})
    ready.set()
    await client.wait()


def link():
    """lanzador -> DowP sin ventana -> panel, y vuelta."""
    orders, ready, lines = [], threading.Event(), []
    with open(os.path.join(results, "editores.log"), "wb") as log:
        process = start([dowp, "--quick-editors"], log)
        try:
            socket = QLocalSocket()
            for _ in range(120):
                socket.connectToServer(os.environ["DOWP_EDITOR_LINK"])
                if socket.waitForConnected(300) or process.poll() is not None:
                    break
                time.sleep(0.5)
            threading.Thread(target=lambda: asyncio.run(panel(orders, ready)), daemon=True).start()
            check("paneles: DowP acepta la conexion", ready.wait(40))

            def until(test):
                data, limit = b"", time.monotonic() + 15
                while time.monotonic() < limit:
                    socket.waitForReadyRead(300)
                    data += socket.readAll().data()
                    *full, data = data.split(b"\n")
                    lines.extend(json.loads(line) for line in full)
                    if any(test(line) for line in lines):
                        return True
                return False
            check("paneles: el lanzador ve el de presets", until(lambda line: line.get("presets") is True))
            socket.write(b'{"effects": "targets", "id": 7}\n')
            socket.flush()
            check("paneles: el pedido llega y vuelve", until(lambda line: line.get("answer") == 7 and line.get("targets")) and orders[0]["do"] == "targets",
                  str(lines[-1:]))
        finally:
            stop(process)


def updates():
    """Una actualizacion por partes de verdad, sobre una copia: con la version buena, y con una que no abre."""
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from types import SimpleNamespace
    sys.path.insert(0, os.path.join(REPO, "tools", "updater"))
    import objectstore
    from core.updater import downloader, journal, launcher as swap
    from core.updater.hash_tree import hash_file
    folder = os.path.join(results, "actualizar")
    installed, state, staging, chunks = (os.path.join(folder, n) for n in ("DowP", "estado", "update_staging", "partes"))
    shutil.copytree(os.path.dirname(dowp), installed, symlinks=True)
    exe, quick = os.path.join(installed, os.path.basename(dowp)), os.path.join(installed, os.path.basename(launcher))
    with open(exe, "ab") as f:  # la version instalada es otra, y aun no trae el lanzador
        f.write(b"\0")
    old = hash_file(exe)
    os.remove(quick)
    os.makedirs(chunks)

    class Quiet(SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=chunks)

        def log_message(self, *args):
            pass

    def running():
        if WINDOWS:
            return [pid for pid, path in swap._processes_in(installed) if path.lower() == exe.lower()]
        found = []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                if os.readlink(f"/proc/{pid}/exe") == exe:
                    found.append(int(pid))
            except OSError:
                pass
        return found

    def stop():
        for pid in running():
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        time.sleep(1)

    def update(number, files):
        """files: {ruta en la instalacion: archivo nuevo}. -> como quedo el journal (None = confirmado)"""
        hashes = {rel: hash_file(path) for rel, path in files.items()}
        path, size = objectstore.stage_chunk({hashes[rel]: files[rel] for rel in files}, str(number) * 64, chunks)
        info = SimpleNamespace(
            files_to_download={rel: {"hash": hashes[rel], "size": 0, "chunk": "a"} for rel in files},
            chunks_to_download={"a": {"url": f"http://127.0.0.1:{server.server_port}/{os.path.basename(path)}", "compressed_size": size}},
            extra_local_files=[], remote_version="99.0.0")
        check("actualizar: descarga las partes", downloader.download_update(info, staging).ok)
        journal.write_journal(journal.build_journal(info, installed, staging, state, exe), state)
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        swap.hand_off_to_helper(state, installed, ended.pid, exe)
        end = time.monotonic() + 90
        while time.monotonic() < end:
            time.sleep(1)
            try:
                left = journal.read_journal(state)
            except (OSError, ValueError):
                continue
            if left is None or left["status"] == journal.STATUS_ROLLED_BACK:
                break
        time.sleep(5)
        return left and left["status"]

    server = ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        good = {os.path.basename(dowp): dowp, os.path.basename(launcher): launcher}
        status = update(1, good)
        check("actualizar: la version nueva se confirma", status is None, status)
        check("actualizar: queda la nueva, y se puede abrir",
              all(hash_file(p) == hash_file(o) and os.access(p, os.X_OK) for p, o in ((exe, dowp), (quick, launcher))))
        check("actualizar: DowP se abre solo", bool(running()))
        stop()
        broken = os.path.join(folder, "roto")
        with open(broken, "wb") as f:
            f.write(b"roto" if WINDOWS else b"#!/bin/sh\nexit 1\n")
        status = update(2, {os.path.basename(dowp): broken})
        check("actualizar: si la nueva no abre, vuelve la anterior", status == journal.STATUS_ROLLED_BACK
              and hash_file(exe) == hash_file(dowp) != old and os.access(exe, os.X_OK), status)
        check("actualizar: y la anterior se abre", bool(running()))
    finally:
        stop()
        server.shutdown()
        shutil.rmtree(folder, ignore_errors=True)


steps = [prepare, opens, engine, window, hotkey]
if not MAC:  # en Mac se actualiza con el .dmg
    steps += [updates]
if WINDOWS or MAC:  # en Linux no hay Premiere
    steps += [presets, link]
if not WINDOWS:
    steps += [with_system]
for step in steps:
    try:
        step()
    except Exception as e:  # que un fallo no esconda el resto
        check(step.__name__, False, repr(e))
try:
    shutil.copytree(os.path.join(get_app_data_dir(), "logs"), os.path.join(results, "logs"), dirs_exist_ok=True)
except OSError:
    pass
shutil.rmtree(profile, ignore_errors=True)  # lleva FFmpeg y yt-dlp: no se guarda con los resultados
print("Fallos:", ", ".join(failed) or "ninguno", flush=True)
os._exit(bool(failed))

"""Prueba en GitHub del lanzador en macOS, con el DowP recien compilado. No publica nada.

    python tools/ci/probar_lanzador_mac.py EJECUTABLE_DOWP EJECUTABLE_LANZADOR CARPETA_CAPTURAS

DowP tiene que haber arrancado antes una vez: instala ffmpeg, que aqui hace falta."""
import json
import os
import subprocess
import sys
import threading
import time

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(REPO, "app", "src"))
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.quick_launcher import control, hotkeys  # noqa: E402

# El que instalo DowP: desde el codigo, get_ffmpeg_path() mira en la carpeta del repo.
FFMPEG = os.path.expanduser("~/Library/Application Support/DowP2/bin/dependences/ffmpeg/ffmpeg")
dowp, launcher, shots = map(os.path.abspath, sys.argv[1:4])
os.makedirs(shots, exist_ok=True)
app = QApplication([])
failed = []


def check(name, ok, detail=""):
    print(f"{'OK   ' if ok else 'FALLA'} {name} {detail}", flush=True)
    if not ok:
        failed.append(name)


def shot(name):
    subprocess.run(["screencapture", "-x", os.path.join(shots, name + ".png")], check=False)


def engine():
    source = os.path.join(shots, "origen.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", "mpeg4", "-c:a", "aac", source], check=True)
    for preset in ("h264", "prores_lt"):
        # La entrada sigue abierta hasta el final, como en el lanzador: si se corta, DowP cancela.
        with open(os.path.join(shots, f"motor_{preset}.log"), "w+", encoding="utf-8") as log:
            worker = subprocess.Popen([dowp, "--quick-worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8")
            limit = threading.Timer(120, worker.kill)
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
    process = subprocess.Popen([launcher])
    try:
        answer = None
        for _ in range(60):
            answer = control.ask({"status": True})
            if answer or process.poll() is not None:
                break
            time.sleep(0.5)
        check("lanzador: arranca y contesta", bool(answer), str(answer or f"codigo {process.poll()}"))
        if not answer:
            return
        check("lanzador: orden de mostrarse", control.tell({"show": True}))
        time.sleep(4)
        shot("lanzador")
        check("lanzador: sigue abierto", process.poll() is None)
        check("lanzador: se cierra al pedirselo", bool(control.ask({"quit": True})))
        process.wait(20)
        check("lanzador: sale sin error", process.returncode == 0, f"codigo {process.returncode}")
    finally:
        if process.poll() is None:
            process.kill()


hotkey = hotkeys.GlobalHotkey()
check("atajo global: macOS acepta registrarlo", hotkey.set(hotkeys.DEFAULT), hotkeys.label(hotkeys.DEFAULT))
hotkey.stop()
for step in (engine, window):
    try:
        step()
    except Exception as e:  # que un fallo no esconda el resto
        check(step.__name__, False, repr(e))
print("Fallos:", ", ".join(failed) or "ninguno")
sys.exit(bool(failed))

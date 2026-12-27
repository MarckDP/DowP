"""La captura de DowP Quick que enseña su presentación (gui/dialogs/quick_launcher_dialog.py), en cada idioma.
Repetir si cambia la barra. Desde app/:  python ../tools/capturar_quick.py CARPETA_DE_PERFIL
El perfil necesita FFmpeg y yt-dlp instalados. Usa Big Buck Bunny, (c) Blender Foundation, CC BY 3.0."""
import json
import os
import sys

PROFILE, APP = os.path.abspath(sys.argv[1]), os.getcwd()
os.environ.update(USERPROFILE=PROFILE, HOME=PROFILE, APPDATA=PROFILE + "/AppData/Roaming", LOCALAPPDATA=PROFILE + "/AppData/Local",
                  QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="2", DOWP_NO_FILE_LOG="1",
                  DOWP_EDITOR_LINK="dowp.captura", DOWP_QUICK_INSTANCIA="dowp.captura")
sys.path[:0] = [os.path.join(APP, d) for d in ("quick_launcher", "src")]
import dowp_quick as q  # noqa: E402
import editors  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

editors.start_editors = lambda log: None
config = os.path.join(PROFILE, "AppData/Roaming/DowP2/config.json")
before = open(config, encoding="utf-8").read()


class NoHotkey(q.QWidget):
    pressed = q.Signal(float)
    set = lambda self, spec: True


app = q.QApplication([])
from core.utils.font_manager import init_fonts  # noqa: E402
init_fonts()
try:
    for code in ("es", "en", "pt_BR"):
        with open(config, "w", encoding="utf-8") as f:
            json.dump({**json.loads(before), "language": code, "theme_id": "dowp", "theme_mode": "dark"}, f)
        q.speak()
        w = q.QuickWindow(NoHotkey(), q.hotkeys.DEFAULT, hide_on_blur=False)
        w.open_at(0)
        w.input.setText("https://www.youtube.com/watch?v=aqz-KE-bpKQ")
        w.toggle_cut()
        for _ in range(300):
            QTest.qWait(100)
            if w.clip.duration:
                break
        QTest.qWait(6000)
        w.clip.range.setText("1:52 - 2:10")
        w.clip.range.textEdited.emit(w.clip.range.text())
        QTest.qWait(9000)
        w.input.setCursorPosition(0)
        image = w.grab().toImage()
        image.setDevicePixelRatio(1)
        out = os.path.join(APP, "src/assets/images/quick", f"corte_{code}.png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        image.save(out)
        print(out, image.size().toTuple(), flush=True)
        w.shutdown()
        w.hide()
finally:
    with open(config, "w", encoding="utf-8", newline="") as f:
        f.write(before)
os._exit(0)

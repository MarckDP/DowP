"""Modo sin ventana de DowP (DowP --quick-worker): lo lanza el lanzador, hace una descarga con
el motor de siempre y termina.

Entrada (stdin, una línea JSON): {"url", "mode", "quality", "output"?, "thumbnail"?, "fragment"?: [s, s],
"format"?, "fragment_format"?: una calidad concreta, tal como la dio "info" (ver qualities.py),
"convert"?: una conversión de convert.py; queda solo el archivo convertido}
{"file": ruta, "url": ruta, "convert": clave} convierte un archivo del usuario y lo deja a su lado.
Después: "cancel" cancela. Si el lanzador se cierra, stdin se corta y también cancela.
{"file": ruta, "url": ruta, "fragment": [s, s]} corta un archivo del usuario y deja el tramo en la carpeta de subclips.
Otras entradas: {"look": ruta, "wave": color} es "info" para un archivo del usuario: fotogramas repartidos, o la onda (wave);
{"probe": ruta} manda sus datos (probe); {"info": url} manda datos, calidades y fotogramas para el recorte (info, sheet..., end);
{"editor": url, "stream", "fps", "duration"} abre la ventana de recorte de DowP (clips | cancelled);
{"player": url o ruta, "source": url, "size": [ancho, alto], "volume"?: 0-1} reproduce tramos y saca fotogramas exactos: luego,
por línea, {"open": otra url o ruta, "source", "size"}, {"play": [inicio, fin]} (fin null: hasta el final), {"frame": [lado, segundo]}, {"volume": 0-1}, "stop" o "cancel" (loading, playing con
"at" y "of", la duración; stopped, frame con "side" = lado o "play").
Salida (stdout, una línea JSON por evento): start | progress | clipping | processing | converting | done | error | cancelled
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

# stdout queda solo para los eventos: el log de DowP y los subprocesos van a stderr.
_events = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
os.dup2(2, 1)
sys.stdout = sys.stderr
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
_lock = threading.Lock()


def send(event, **data):
    with _lock:
        try:
            _events.write(json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")
        except OSError:
            pass  # el lanzador ya no está; la cancelación llega por stdin


from PySide6.QtCore import QCoreApplication  # noqa: E402

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
os.environ["DOWP_NO_FILE_LOG"] = "1"  # dowp.log es de DowP: rota, y dos procesos se estorban

from core.logger.logger_manager import logger  # noqa: E402
from core.utils import config_manager  # noqa: E402
# DowP puede estar abierto con su propia copia de la configuración: aquí solo se lee.
# Antes de importar el resto, que se queda con la referencia.
config_manager.save_config = lambda config: None

from core.tabs.quick_mode.quick_mode_logic import build_quick_request_data  # noqa: E402
from core.tabs.advanced_process.fragment_logic import FragmentState  # noqa: E402
from core.utils.file_conflict_manager import resolve_conflict  # noqa: E402
from core.ytdlp_logic.analyzer import strip_ansi_codes  # noqa: E402
from core.ytdlp_logic.downloader_master import DownloaderMaster  # noqa: E402
from core.ytdlp_logic.format_selectors import quick_fragment_format_selector  # noqa: E402

MEDIA = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".mp3", ".m4a", ".opus", ".ogg", ".wav", ".flac", ".aac"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp"}


def output_dir(requested):
    if requested:
        return requested
    saved = config_manager.get_config().get("quick_output_path")
    return saved if saved and os.path.isdir(saved) else config_manager.get_default_web_download_dir()


def time_label(seconds) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}m{rest:g}s"


def keep_stdin():
    """La entrada, solo para este proceso. Si la hereda un ffmpeg, en Windows se queda colgado al abrirla: aquí hay
    siempre un hilo esperando el "cancel"."""
    try:
        if sys.stdin.fileno() != 0:
            return
    except (OSError, ValueError, AttributeError):
        return
    sys.stdin = os.fdopen(os.dup(0), encoding="utf-8", errors="replace")
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    if os.name == "nt":
        import ctypes
        import msvcrt
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        kernel.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE: el que heredan los hijos


def speak(app):
    """Los avisos que llegan al lanzador, en el idioma de DowP. Sin una aplicación de Qt no se traduciría nada."""
    from core.utils.i18n import load_language
    language = config_manager.get_config().get("language") or "es"
    if language != "es":
        load_language(app, language)


def main() -> int:
    keep_stdin()
    request = json.loads(sys.stdin.readline())
    if not ("player" in request or "editor" in request):  # esos crean la suya, con pantalla
        app = QCoreApplication(sys.argv[:1])
        speak(app)
    from core.setup import components
    if "setup" in request:
        return run_setup(components)
    if not components.ready():
        send("missing")  # el lanzador lo pone en espera y pide instalarlos
        return 1
    if "probe" in request:
        return run_probe(request["probe"])
    if "look" in request:
        return run_look(request)
    if "file" in request:
        return run_file(request)
    # macOS: certificados para el ffmpeg de los recortes, igual que main.py.
    from core.utils.tls_certs import ensure_ssl_cert_file
    ensure_ssl_cert_file()
    if "info" in request:
        return run_info(request["info"])
    if "player" in request:
        return run_player(request)
    if "editor" in request:
        return run_editor(request)
    with tempfile.TemporaryDirectory(prefix="dowp_quick_", ignore_cleanup_errors=True) as temp:
        return run(request, temp)


def run_setup(components) -> int:
    """Instala lo que falte y, una vez al día, pone yt-dlp al día. A propósito no atiende al cierre del
    lanzador: una instalación empezada se termina."""
    last = []

    def progress(name, percent):
        if last != [name, int(percent)]:
            last[:] = name, int(percent)
            send("setup", name=name, percent=int(percent))

    failed = components.install_missing(progress, lambda: send("setup", name="", percent=0))
    if failed:
        send("error", name=failed[0], message=strip_ansi_codes(failed[1]))
        return 1
    checked = True
    if components.ytdlp_check_due():
        look_for_dowp()
        checked = update_ytdlp(components, progress)
    send("ready", checked=checked)
    return 0


def look_for_dowp():
    """Quien solo usa el lanzador no abre DowP, y es DowP quien avisa de sus versiones nuevas."""
    from core.updater.manifest_client import fetch_and_verify_manifest
    from core.updater.platform_key import get_platform_key
    from core.updater.update_checker import version_key
    from core.version import APP_VERSION, UPDATE_REPO
    if not getattr(sys, "frozen", False):
        return
    try:
        manifest = fetch_and_verify_manifest(UPDATE_REPO, channel=config_manager.get_config().get("update_channel", "stable"))
    except Exception as e:
        logger.info(f"No se pudo mirar si hay un DowP nuevo ({e}).")
        return
    version = manifest.get("app_version", "")
    if version_key(version) > version_key(APP_VERSION) and get_platform_key() in manifest.get("platforms", {}):
        send("app_update", version=version)


def update_ytdlp(components, progress) -> bool:
    """-> False si hay que volver a mirarlo más tarde"""
    from PySide6.QtNetwork import QLocalSocket
    from core.setup import ytdlp_setup
    dowp = QLocalSocket()
    dowp.connectToServer("com.dowp.app.single_instance")
    if dowp.waitForConnected(300):
        return False  # DowP está abierto y lo tiene en uso: lo actualiza él al arrancar
    remote = ytdlp_setup.get_latest_remote_version()
    if not remote:
        return False
    if ytdlp_setup.is_newer(remote, ytdlp_setup.get_local_version()):
        # Otro proceso puede estar leyendo el .zip: solo con permiso del lanzador, que entonces no empieza nada.
        send("update", version=remote)
        if sys.stdin.readline().strip() != "go":
            return False
        with components.install_lock():
            ok, message = ytdlp_setup.download_ytdlp(progress_callback=lambda p: progress("yt-dlp", p))
        if not ok:
            print(f"yt-dlp: {message}", file=sys.stderr)
            return False
    components.mark_ytdlp_checked()
    return True


def exit_with_launcher():
    """Vista previa y editor no tienen nada que limpiar: al cancelar o cerrarse el lanzador, fuera."""
    def listen():
        for line in sys.stdin:
            if line.strip() == "cancel":
                break
        os._exit(0)
    threading.Thread(target=listen, daemon=True).start()


def pick_storyboard(formats):
    """Las hojas de miniaturas que YouTube usa en su barra de tiempo. La más cercana a 160 px
    de ancho sin pasar de 12 hojas; en videos muy largos, la que menos tenga."""
    boards = [f for f in formats or [] if f.get("ext") == "mhtml" and f.get("fragments")
              and f.get("rows") and f.get("columns") and f.get("fps") and f.get("width")]
    if not boards:
        return None
    light = [f for f in boards if len(f["fragments"]) <= 12]
    if light:
        return min(light, key=lambda f: abs(f["width"] - 160))
    return min(boards, key=lambda f: len(f["fragments"]))


def pick_player(formats):
    """Lo que suena y se ve en el recorte: video y audio juntos, cerca de 360p, que basta para un
    panel pequeño. Si el sitio solo los da por separado, el audio solo. -> (url, tiene video)"""
    usable = [f for f in formats or [] if f.get("url") and not f["url"].startswith("rtmp")
              and f.get("acodec") != "none"]
    # Algunos sitios no dicen qué códecs trae su único archivo: se toma por video con sonido.
    both = [f for f in usable if f.get("vcodec") != "none" and f.get("ext") != "mhtml"]
    if both:
        return min(both, key=lambda f: ("m3u8" in (f.get("protocol") or ""),
                                        abs((f.get("height") or 720) - 360)))["url"], True
    if not usable:
        return "", False
    # Idioma original antes que doblajes; https directo antes que por trozos; y cerca de 128 kbps.
    return min(usable, key=lambda f: (-(f.get("language_preference") or 0), "m3u8" in (f.get("protocol") or ""),
                                      abs((f.get("abr") or f.get("tbr") or 128) - 128)))["url"], False


def run_info(url) -> int:
    import base64
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import requests
    from core.utils.preview_stream import pick_preview_stream_url
    from core.quick_launcher.qualities import find_qualities
    from core.ytdlp_logic.analyzer import get_video_info

    exit_with_launcher()
    info, problem = get_video_info(url, extra_opts={"noplaylist": True, "playlist_items": "1"})
    if info and info.get("entries"):
        info = next((e for e in info["entries"] if e), None)
    if not info:
        send("error", message=strip_ansi_codes(problem or translate("Launcher", "No se pudo leer el video.")))
        return 1
    board = pick_storyboard(info.get("formats"))
    player, has_video = pick_player(info.get("formats"))
    send("info", title=info.get("title") or "", duration=info.get("duration"),
         stream=pick_preview_stream_url(info.get("formats")), player=player, video=has_video, fps=info.get("fps") or 30,
         qualities=find_qualities(info),
         frames=board and {"width": board["width"], "height": board["height"], "rows": board["rows"],
                           "columns": board["columns"], "fps": board["fps"]})
    sheets = board["fragments"][:40] if board else []
    with ThreadPoolExecutor(6) as pool:
        jobs = {pool.submit(requests.get, s["url"], timeout=10): i for i, s in enumerate(sheets)}
        for job in as_completed(jobs):
            try:
                response = job.result()
                response.raise_for_status()
            except requests.RequestException as e:
                print(f"Hoja {jobs[job]}: {e}", file=sys.stderr)
                continue  # queda un hueco en la tira; los tiempos siguen sirviendo
            send("sheet", index=jobs[job], data=base64.b64encode(response.content).decode("ascii"))
    send("end")
    return 0


def run_look(request) -> int:
    """Como run_info, con un archivo del usuario."""
    import base64
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from core.quick_launcher.convert import probe
    from core.setup.ffmpeg_setup import get_ffmpeg_path

    exit_with_launcher()
    path = request["look"]
    try:
        meta = probe(path)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        send("error", message=str(e))
        return 1
    count, duration = 12, meta["duration"]
    height = 90
    width = max(2, round(height * meta["width"] / meta["height"] / 2) * 2) if meta["video"] and meta["height"] else 0
    strip = bool(width and duration)
    send("info", title=os.path.basename(path), duration=duration, stream="", player=path, video=bool(meta["video"]),
         fps=meta["fps"] or 30, qualities={},
         frames={"width": width, "height": height, "rows": 1, "columns": 1, "fps": count / duration} if strip else None)

    def grab(*args):
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        done = subprocess.run([get_ffmpeg_path(), "-v", "error", "-nostdin", *args, "-f", "image2pipe", "-"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120, **flags)
        return base64.b64encode(done.stdout).decode("ascii")
    try:
        if strip:
            # El fotograma clave más cercano: para la tira basta, y no hay que descodificar hasta el punto exacto.
            shot = lambda i: grab("-noaccurate_seek", "-ss", f"{(i + 0.5) / count * duration:.3f}", "-i", path,
                                  "-map", "0:v:0", "-frames:v", "1", "-vf", f"scale={width}:{height}", "-c:v", "mjpeg", "-q:v", "4", "-strict", "unofficial")
            with ThreadPoolExecutor(4) as pool:
                jobs = {pool.submit(shot, i): i for i in range(count)}
                for job in as_completed(jobs):
                    if job.result():
                        send("sheet", index=jobs[job], data=job.result())
        elif meta["audio"]:
            send("wave", data=grab("-i", path, "-filter_complex", "[0:a:0]aformat=channel_layouts=mono,compand=gain=4,"
                                   f"showwavespic=s=880x88:colors={request.get('wave') or 'white'}", "-frames:v", "1", "-c:v", "png"))
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Tira de {path}: {e}", file=sys.stderr)  # sin tira; los tiempos siguen sirviendo
    send("end")
    return 0


def run_player(request) -> int:
    import base64
    from PySide6.QtCore import QBuffer, QObject, Qt, QTimer, QUrl, Signal
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
    from core.utils.stream_proxy import build_proxy_url

    app = QGuiApplication(sys.argv[:1])
    speak(app)
    READY = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
             QMediaPlayer.MediaStatus.BufferingMedia, QMediaPlayer.MediaStatus.EndOfMedia)

    class Player(QObject):
        order = Signal(object)

        def __init__(self):
            super().__init__()
            self.span, self.waiting = None, False   # tramo que suena, y si aún no arranca
            self.wanted, self.seeking = {}, None    # fotogramas pedidos por lado, y el que se busca
            self.last_frame = 0.0
            self.output, self.sink, self.player = QAudioOutput(), QVideoSink(), QMediaPlayer()
            self.output.setVolume(request.get("volume", 1))
            self.player.setAudioOutput(self.output)
            self.player.setVideoSink(self.sink)
            self.timer = QTimer(self, interval=30)
            self.timer.timeout.connect(self.tick)
            self.patience = QTimer(self, interval=6000, singleShot=True)
            self.patience.timeout.connect(self.give_up)
            self.order.connect(self.obey)
            self.sink.videoFrameChanged.connect(self.on_frame)
            self.player.mediaStatusChanged.connect(self.on_status)
            self.player.errorOccurred.connect(self.on_error)
            self.open(request["player"], request)

        def open(self, media, order):
            self.timer.stop()
            self.patience.stop()
            self.span, self.waiting, self.wanted, self.seeking = None, False, {}, None
            self.size = order.get("size") or [194, 109]
            self.player.setSource(QUrl.fromLocalFile(media) if os.path.isfile(media)
                                  else QUrl(build_proxy_url(media, order.get("source") or "")))

        def obey(self, order):
            if "volume" in order:
                self.output.setVolume(order["volume"])
                return
            if "open" in order:
                self.open(order["open"], order)
                return
            if "frame" in order:
                side, at = order["frame"]
                self.wanted[side] = at  # si se pide otro antes de sacarlo, vale el último
            else:
                self.timer.stop()
                self.player.pause()
                self.span = order.get("play")
                self.waiting = bool(self.span)
                if self.span:
                    self.wanted, self.seeking = {}, None
                    self.patience.stop()
                    send("loading")
            self.advance()

        def advance(self):
            if self.player.mediaStatus() not in READY:
                return
            if self.waiting:
                self.waiting = False
                self.player.setPosition(int(self.span[0] * 1000))
                self.player.play()
                self.timer.start()
            elif self.wanted and not self.span and not self.seeking:
                side = next(iter(self.wanted))
                at = asked = self.wanted.pop(side)
                if self.player.duration() > 0:  # los datos del sitio suelen redondear hacia arriba
                    at = min(at, max(0, self.player.duration() / 1000 - 0.15))
                self.seeking = (side, at, asked)
                self.patience.start()
                self.player.pause()
                target = int(self.seeking[1] * 1000)
                if self.player.position() == target:  # ya está ahí: sin moverse no avisaría
                    self.player.setPosition(max(0, target - 1000))
                self.player.setPosition(target)

        def give_up(self):
            self.seeking = None
            self.advance()

        def on_status(self, status):
            if status == QMediaPlayer.MediaStatus.EndOfMedia and self.span and not self.waiting:
                self.finish()
            else:
                QTimer.singleShot(0, self.advance)  # dentro del aviso, el reproductor ignora la orden

        def on_error(self, _, text):
            self.timer.stop()
            send("error", message=(translate("Launcher", "No se pudo reproducir.") + f" {text}").strip())
            QTimer.singleShot(0, lambda: app.exit(1))

        def on_frame(self, frame):
            if not frame.isValid():
                return
            at = frame.startTime() / 1e6
            if self.seeking:
                side, wanted, asked = self.seeking
                if abs(at - wanted) > 0.25:
                    return  # uno de antes de moverse
                self.seeking = None
                self.patience.stop()
                self.send_frame(frame, side, asked)
                QTimer.singleShot(0, self.advance)
            elif self.span and not self.waiting and self.span[0] - 0.05 <= at < (self.span[1] or at + 1):
                now = time.monotonic()
                if now - self.last_frame >= 0.028:  # a 60 fps, uno de cada dos
                    self.last_frame = now
                    self.send_frame(frame, "play", at)

        def send_frame(self, frame, side, at):
            image = frame.toImage()
            if image.isNull():
                return
            small, data = image.scaled(*self.size, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation), QBuffer()
            data.open(QBuffer.OpenModeFlag.WriteOnly)
            small.save(data, "JPG", 85)
            send("frame", side=side, at=at, data=base64.b64encode(bytes(data.data())).decode("ascii"))

        def tick(self):
            at = self.player.position() / 1000
            if self.span[1] and at >= self.span[1]:
                self.finish()
            elif self.player.isPlaying():
                send("playing", at=round(at, 2), of=self.player.duration() / 1000)

        def finish(self):
            self.timer.stop()
            self.player.pause()
            self.span = None
            send("stopped")
            self.advance()

    player = Player()

    def listen():
        for line in sys.stdin:
            line = line.strip()
            if line == "cancel":
                break
            player.order.emit({} if line == "stop" else json.loads(line))
        os._exit(0)
    threading.Thread(target=listen, daemon=True).start()
    return app.exec()


def run_probe(path) -> int:
    from core.quick_launcher.convert import probe
    exit_with_launcher()
    try:
        send("probe", **probe(path))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        send("error", message=str(e))
        return 1
    send("end")
    return 0


def listen_cancel() -> threading.Event:
    cancelled = threading.Event()

    def listen():
        for line in sys.stdin:
            if line.strip() == "cancel":
                break
        cancelled.set()
    threading.Thread(target=listen, daemon=True).start()
    return cancelled


def report_conversion():
    """-> progress(porcentaje, velocidad) para convert(), sin inundar al lanzador."""
    last = [0.0]
    send("converting", percent=None, speed="")

    def progress(percent, speed):
        if time.monotonic() - last[0] >= 0.25:
            last[0] = time.monotonic()
            send("converting", percent=round(percent, 1), speed=speed if speed[:1].isdigit() else "")
    return progress


def run_file(request) -> int:
    """El original no se toca."""
    from core.quick_launcher.convert import convert, cut, file_stem
    cancelled, source, key = listen_cancel(), request["file"], request.get("convert")
    send("start", title=os.path.basename(source))
    if request.get("fragment"):
        from core.utils.paths import get_subclips_dir
        send("clipping")
        try:
            path = cut(source, *request["fragment"], get_subclips_dir(), cancelled)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            send("error", message=str(e))
            return 1
        send("done", path=path, warning="") if path else send("cancelled")
        return 0
    folder = os.path.dirname(source)
    try:
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError:  # un CD, una carpeta de solo lectura...
        folder = output_dir(request.get("output"))
    try:
        path = convert(key, source, folder, file_stem(key, source), cancelled, report_conversion())
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        send("error", message=str(e))
        return 1
    if path:
        send("done", path=path, warning="")
    else:
        send("cancelled")
    return 0


def run_editor(request) -> int:
    from core.utils.scaling import apply_ui_scaling
    apply_ui_scaling()  # antes de QApplication, como main.py
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from core.utils.font_manager import init_fonts
    from core.utils.paths import get_src_dir
    from gui.dialogs.fragment_dialog import FragmentDialog
    from gui.theme_manager import get_theme_manager

    exit_with_launcher()
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(os.path.join(get_src_dir(), "assets", "icons", "app", "DowP_Logo.svg")))
    init_fonts()
    speak(app)

    class Editor(FragmentDialog):
        def paintEvent(self, event):
            pass  # sin DowP detrás no hay ventana que oscurecer

        def done(self, result):
            if sys.platform == "win32":
                import ctypes
                # Windows solo deja traer una ventana al frente a quien ya está ahí: cede el turno.
                ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_uint32(-1))
            super().done(result)

    dialog = Editor(None, stream_url=request.get("stream") or "", duration=request.get("duration") or 0,
                    fps=request.get("fps") or 30, source_url=request["editor"])
    for option in (dialog.rb_precise, dialog.rb_download, dialog.rb_keep):
        option.hide()  # el lanzador siempre corta con precisión
    get_theme_manager().set_style_target(dialog)
    get_theme_manager().apply()
    area = app.primaryScreen().availableGeometry()
    dialog.resize(min(1010, area.width()), min(650, area.height()))
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    if dialog.exec():
        send("clips", fragments=[[start / 1000, end / 1000] for start, end, *_ in dialog.get_fragments_data()["fragments"]])
    else:
        send("cancelled")
    return 0


def run(request, temp) -> int:
    cancelled = listen_cancel()
    last = [0.0]
    title, details = [""], {}

    def on_progress(d):
        status, info = d.get("status"), d.get("info_dict") or {}
        if info.get("webpage_url") and not details:
            details.update({k: info.get(k) for k in ("title", "webpage_url", "duration", "thumbnail", "thumbnails")})
        if info.get("title") and not title[0]:
            title[0] = info["title"]
            send("start", title=title[0])
        if status == "fragment_progress":
            send("clipping")
        elif status == "finished":
            send("processing")
        elif status == "downloading" and time.monotonic() - last[0] >= 0.25:
            last[0] = time.monotonic()
            done, total = d.get("downloaded_bytes") or 0, d.get("total_bytes") or d.get("total_bytes_estimate")
            if d.get("fragment_count"):
                # Por fragmentos el tamaño es una estimación que al principio da 100 %.
                done, total = d.get("fragment_index") or 0, d["fragment_count"]
            part = "Audio" if info.get("vcodec") == "none" else "Video" if info.get("acodec") == "none" else ""
            send("progress", part=part, speed=strip_ansi_codes(d.get("_speed_str") or "").strip(),
                 percent=round(min(100, done / total * 100), 1) if total else None)

    folder = output_dir(request.get("output"))
    thumbnail, fragment = bool(request.get("thumbnail")), request.get("fragment")
    # El motor solo evita pisar archivos en descargas completas: miniaturas y recortes se
    # hacen en una carpeta temporal y se mueven al final con un nombre libre.
    # Lo que se va a convertir también: en la carpeta del usuario solo queda el resultado.
    conversion = request.get("convert") if not thumbnail else None
    detour = thumbnail or bool(fragment or conversion)
    data = build_quick_request_data(
        url=request["url"], title="", mode=request["mode"], quality=request["quality"],
        output_path=temp if detour else folder,
        chk_thumb_file_checked=False, chk_thumb_only_checked=thumbnail, conflict_policy="conservar")
    if fragment:
        start, end = fragment
        # Igual que Modo Rápido. Preciso: sin él, el corte empieza en el fotograma clave anterior.
        data["selected_fragments"] = [(int(start * 1000), int(end * 1000), f"{time_label(start)}-{time_label(end)}")]
        data["fragment_mode"] = FragmentState.PRECISE
        if conversion:
            from core.quick_launcher.convert import cut_quality
            data["cut_quality"] = cut_quality(conversion)
        data["format_selector"], data["format_sort"] = quick_fragment_format_selector(
            request["mode"], request["quality"], url=request["url"])
    if request.get("format"):
        data["format_selector"], data["format_sort"] = (
            request.get("fragment_format") if fragment else "") or request["format"], None
    if request["mode"] == "audio_only" and request["quality"] == "best_compatible":
        data["audio_for_editors"] = True
        data["wav_for_editor"] = bool(request.get("wav"))
        if not request.get("format"):  # que un códec que abre en los editores gane a uno que habría que convertir
            data["format_selector"] = "bestaudio[acodec~='^(aac|mp4a|mp3|pcm_s)']/" + data["format_selector"]
    master = DownloaderMaster()
    ok, message = master.download(data, on_progress, cancelled)

    files = [p for p in master.produced_files()
             if os.path.isfile(p) and os.path.splitext(p)[1].lower() in (IMAGES if thumbnail else MEDIA)]
    if ok and files:
        path, warning = max(files, key=os.path.getsize), ""
        if detour:
            os.makedirs(folder, exist_ok=True)
            # Sin título propio, yt-dlp pone guiones bajos en vez de espacios.
            stem, ext = os.path.splitext(os.path.basename(path))
            if title[0]:
                stem = master._sanitize_filename(title[0]) + (f" {data['selected_fragments'][0][2]}" if fragment else "")
            converted = ""
            if conversion:
                from core.quick_launcher.convert import convert
                try:
                    converted = convert(conversion, path, folder, stem, cancelled, report_conversion())
                except (OSError, ValueError, subprocess.SubprocessError) as e:
                    logger.error(f"No se pudo convertir a {conversion}: {e}")
                    warning = translate("Launcher", "Sin convertir.") + f" {e}"  # lo descargado no se pierde
                if cancelled.is_set() and not converted:
                    send("cancelled")
                    return 0
            if converted:
                path = converted
            else:
                final, _ = resolve_conflict(os.path.join(folder, stem + ext), "conservar")
                path = shutil.move(path, final)
        prefix = DownloaderMaster.POSTPROCESS_WARNING_PREFIX
        send("done", path=path,
             warning=warning or (message[len(prefix):] if message.startswith(prefix) else ""))
        record(request["url"], details, path)
        return 0
    if cancelled.is_set():
        send("cancelled")
        return 0
    if request.get("format") and "requested format is not available" in (message or "").lower():
        send("error", message=translate("Launcher", "Esa calidad ya no está disponible. Vuelve a analizar el enlace."))
        return 1
    send("error", message=strip_ansi_codes(message) if not ok else translate("Launcher", "DowP terminó, pero no se encontró el archivo."))
    return 1


def record(url, info, path):
    """La descarga, en el historial de DowP. Que falle no estropea la descarga."""
    try:
        from core.quick_launcher.editor_link import tell_downloaded
        from core.utils.download_history import download_history
        history = download_history()
        key = history.record_analysis(info or {"title": os.path.splitext(os.path.basename(path))[0], "webpage_url": url},
                                      url, as_playlist=False, source="launcher")
        if key:
            history.mark_downloaded(key, path)
            tell_downloaded()
    except Exception as e:
        logger.warning(f"No se pudo guardar en el historial: {e}")


def run_worker():
    from core.quick_launcher.log import attach
    attach()
    try:
        code = main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        logger.error(f"Error no capturado: {e}", exc_info=True)
        send("error", message=str(e))
        code = 1
    sys.stderr.flush()
    os._exit(code)  # el hilo que lee stdin sigue bloqueado: una salida normal podría colgarse

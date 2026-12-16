"""Motor whisper.cpp opcional y descargas GGML verificadas, fuera del paquete de la app."""
import hashlib
import os
import platform
import re
from functools import lru_cache
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path
import requests

from core.utils.paths import get_bin_root_dir, get_models_dir
from core.utils.http_download import download_file
from core.utils.github_releases import asset_size, github_get_json
from core.whisper_catalog import WHISPER_MODELS, VAD_MODEL

VERSION = "v1.9.5"
BUILD = "b5454"  # Binarios nativos que enlaza la publicación oficial v1.9.5.
ENGINE_INFO = {"folder": "whisper.cpp-runtime", "file": "", "name": "whisper.cpp"}
_OFFICIAL_URL = f"https://github.com/ggml-org/whisper.cpp/releases/download/{BUILD}/"

# Compilaciones propias (repositorio aparte MarckDP/dowp-runtimes): código oficial sin
# modificar, compilado en GitHub Actions para lo que no cubren los paquetes oficiales.
# Fijadas aquí con su SHA-256 (se instalan sin consultar nada); "Buscar actualizaciones"
# descubre compilaciones nuevas en el manifest.json de su última publicación.
RUNTIMES_REPO = "MarckDP/dowp-runtimes"
RUNTIMES_RELEASE = "whisper-v1.9.5-r2"
_RUNTIMES_URL = f"https://github.com/{RUNTIMES_REPO}/releases/download/{RUNTIMES_RELEASE}/"
_RUNTIMES = {
    ("Windows", "x64", "vulkan"): ("whisper-v1.9.5-windows-x64-vulkan.zip", 14819345,
                                   "9117805af18c58097460385885ff60b88114198056022c4f1990027e6ed70d6e"),
    ("Linux", "x64", "vulkan"): ("whisper-v1.9.5-linux-x64-vulkan.tar.gz", 15482514,
                                 "513e7a53ae66ad6d5a1f95154e6c3510e69efe06c219fa7ba5e0b309da9187ab"),
    ("Darwin", "arm64", "metal"): ("whisper-v1.9.5-macos-arm64-metal.tar.gz", 2085776,
                                   "3951cc7d7d6187f70f4d01e90ac1b0d3d8b2c6a1b540c9644929a8649e2766aa"),
    ("Darwin", "x64", "cpu"): ("whisper-v1.9.5-macos-x64-cpu.tar.gz", 1306571,
                               "f7d1c872ba63220dc0c08067596b6aa15fb7ef55582b9eb2263f8b51b5368463"),
}

# Motor base, el que siempre debe estar (y el respaldo de la aceleración): el oficial de
# CPU en Windows y Linux; en macOS no hay CLI oficial, así que es el de dowp-runtimes, que
# ya acelera (Metal en Apple Silicon, Accelerate en Intel). Los de macOS son "beta": nadie
# los probó todavía en una Mac real.
_OFFICIAL_BASE = {
    ("Windows", "x64"): ("whisper-bin-x64.zip", 8928640, "6ba69e3482d7826214f90a6a9c84ca07782aec1e1d0c6a7c30c994fd5d816ccb"),
    ("Windows", "arm64"): ("whisper-bin-win-cpu-arm64.zip", 4371193, "28c37e7b598c3d9bbfef94f3bd67f2ee6f12b7c86f3da5edcf5e4308d615ff6d"),
    ("Linux", "x64"): ("whisper-bin-ubuntu-x64.tar.gz", 10364195, "a72becf15d7917f990f6313867a52638b82b7f9ef237fb0c980dac56a135781c"),
    ("Linux", "arm64"): ("whisper-bin-ubuntu-arm64.tar.gz", 4608377, "6b95ebfc60447df48e70ef00a73bdc3f41679ed2d01ef465827206a2ff325149"),
}
_RUNTIMES_BASE = {("Darwin", "arm64"): "metal", ("Darwin", "x64"): "cpu"}

# Aceleración por GPU: una sola a la vez, instalada aparte (accel_dir) junto al motor base.
# - Vulkan (dowp-runtimes): cualquier GPU (NVIDIA, AMD, Intel) en Windows y Linux, ~15 MB.
#   Recomendada: en una RTX 3060 rindió igual que CUDA. La primera vez el driver compila
#   los shaders (~40 s); después ya no. Beta salvo con NVIDIA, la única probada.
# - CUDA (oficial, solo Windows x64 y NVIDIA): alternativa, pesa cientos de MB porque trae
#   cuBLAS. Driver mínimo 551.61 para CUDA 12.4 y 522.06 para 11.8 (requisitos de NVIDIA).
ACCEL_VARIANTS = {
    "vulkan": {"label": "Vulkan"},
    "cuda12": {"label": "CUDA 12", "min_driver": (551, 61), "pattern": r"whisper-bin-win-cuda-12\.[\d.]+-x64\.zip",
               "asset": ("whisper-bin-win-cuda-12.4.0-x64.zip", 684913404,
                         "afef0b881c500958921c3f5523b50e59ee2ec9b6f5cbd25b324c51ed308a957a")},
    "cuda11": {"label": "CUDA 11.8", "min_driver": (522, 6), "pattern": r"whisper-bin-win-cuda-11\.[\d.]+-x64\.zip",
               "asset": ("whisper-bin-win-cuda-11.8.0-x64.zip", 284761231,
                         "e81c86c542be6e3d7b7245392d4e1c52ab6e5c61dbe38721754bc0ab59d4d027")},
}
CUDA_KEYS = ("cuda12", "cuda11")


def _platform_key():
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64" if machine in ("amd64", "x86_64") else machine
    return platform.system(), arch


def _asset(name, size, sha, base_url, beta=False):
    return {"name": name, "size": size, "sha256": sha, "url": base_url + name, "beta": beta}


def runtime_asset():
    """{"name", "size", "sha256", "url", "beta"} del motor base para este sistema, o None."""
    key = _platform_key()
    if key in _OFFICIAL_BASE:
        return _asset(*_OFFICIAL_BASE[key], _OFFICIAL_URL)
    backend = _RUNTIMES_BASE.get(key)
    if backend and (*key, backend) in _RUNTIMES:
        return _asset(*_RUNTIMES[(*key, backend)], _RUNTIMES_URL, beta=True)
    return None


def runtime_dir():
    return Path(get_bin_root_dir()) / "bin" / "dependences" / "whisper.cpp"


def accel_dir():
    return Path(get_bin_root_dir()) / "bin" / "dependences" / "whisper.cpp-gpu"


def _find_cli(root):
    name = "whisper-cli.exe" if os.name == "nt" else "whisper-cli"
    root = Path(root)
    return next((str(p) for p in sorted(root.rglob(name)) if p.is_file()), "") if root.exists() else ""


def homebrew_cli():
    """whisper-cli de Homebrew (macOS y Linux), si está. Las apps de macOS no heredan el
    PATH de la terminal: se buscan las rutas de Homebrew directamente."""
    if os.name == "nt":
        return ""
    for candidate in ("/opt/homebrew/bin/whisper-cli", "/usr/local/bin/whisper-cli",
                      "/home/linuxbrew/.linuxbrew/bin/whisper-cli"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return ""


def runtime_path():
    """El motor base: el que instala DowP o, como respaldo, el de Homebrew."""
    return _find_cli(runtime_dir()) or homebrew_cli()


def runtime_is_homebrew():
    return bool(runtime_path()) and runtime_path() == homebrew_cli()


def accel_runtime_path():
    return _find_cli(accel_dir())


def accel_variant():
    """"vulkan", "cuda12" o "cuda11" según la aceleración instalada, o None."""
    try:
        value = (accel_dir() / "variant.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if value in ACCEL_VARIANTS and accel_runtime_path() else None


def runtime_ready():
    return bool(runtime_path() or accel_runtime_path())


def select_binary(prefer_gpu=True):
    """El whisper-cli a usar: el de la aceleración si está instalada y se quiere GPU
    ("Aceleración de Hardware" marcada); si no, el base. Si solo hay uno, ese."""
    accel = accel_runtime_path()
    base = runtime_path()
    if prefer_gpu and accel:
        return accel
    return base or accel


def _nvidia_smi():
    if platform.system() != "Windows":
        return None
    candidates = [shutil.which("nvidia-smi"), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")]
    executable = next((c for c in candidates if c and os.path.isfile(c)), None)
    if not executable:
        return None
    try:
        result = subprocess.run([executable, "--query-gpu=name,driver_version,memory.total",
                                 "--format=csv,noheader,nounits"], capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        line = result.stdout.decode("utf-8", "replace").strip().splitlines()[0]
        name, driver, vram = [part.strip() for part in line.split(",")[:3]]
        driver_parts = tuple(int(p) for p in re.findall(r"\d+", driver)[:2])
    except Exception:
        return None
    cuda = next((key for key in CUDA_KEYS if driver_parts >= ACCEL_VARIANTS[key]["min_driver"]), None)
    return {"name": name, "driver": driver, "vram_mb": int(vram) if vram.isdigit() else 0, "cuda": cuda}


@lru_cache(maxsize=1)
def detect_gpu():
    """La GPU para acelerar la transcripción, o None:
    {"name", "vendor", "vram_mb", "driver", "vulkan", "cuda", "options", "recommended"}.
    "vulkan": hay paquete Vulkan para este sistema y Vulkan ve una GPU (la dedicada si hay
    dos). "cuda": variante CUDA que admite el driver de la NVIDIA (None si es viejo).
    "options": las aceleraciones que se pueden ofrecer, la recomendada primero (Vulkan)."""
    system, arch = _platform_key()
    from core.utils.vulkan_devices import preferred_gpu
    has_vulkan_package = (system, arch, "vulkan") in _RUNTIMES
    gpu = preferred_gpu() if has_vulkan_package else None
    nvidia = _nvidia_smi() if (system, arch) == ("Windows", "x64") else None
    if gpu is None and nvidia is None:
        return None
    vendor = gpu.vendor if gpu else "NVIDIA"
    options = (["vulkan"] if gpu else []) + ([nvidia["cuda"]] if nvidia and nvidia["cuda"] else [])
    return {
        "name": gpu.name if gpu else nvidia["name"],
        "vendor": vendor,
        "vram_mb": nvidia["vram_mb"] if nvidia else 0,
        "driver": nvidia["driver"] if nvidia else "",
        "vulkan": bool(gpu),
        "cuda": nvidia["cuda"] if nvidia else None,
        "options": options,
        "recommended": options[0] if options else None,
    }


def accel_is_beta(variant, gpu=None):
    """Sin probar en equipos reales: Vulkan con AMD o Intel (o en Linux). Vulkan con NVIDIA
    se probó en una RTX 3060; CUDA es el paquete oficial."""
    if variant != "vulkan":
        return False
    gpu = gpu if gpu is not None else detect_gpu()
    return platform.system() != "Windows" or not gpu or gpu.get("vendor") != "NVIDIA"


def accel_asset(variant, release=None):
    """{"name", "size", "sha256", "url", "beta"} del paquete de aceleración: el de la
    publicación consultada (si la búsqueda de actualizaciones lo encontró) o el fijado."""
    found = ((release or {}).get("accel_assets") or {}).get(variant)
    if found:
        return found
    if variant == "vulkan":
        key = (*_platform_key(), "vulkan")
        return _asset(*_RUNTIMES[key], _RUNTIMES_URL, beta=accel_is_beta("vulkan")) if key in _RUNTIMES else None
    return _asset(*ACCEL_VARIANTS[variant]["asset"], _OFFICIAL_URL)


@lru_cache(maxsize=8)
def _binary_version(binary, modified, size):
    result = subprocess.run([binary, "--version"], capture_output=True, timeout=10,
                            env=runtime_environment(binary),
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    match = re.search(r"whisper\.cpp version:\s*(\d+\.\d+\.\d+)", output)
    return match.group(1) if match else None


def get_local_version():
    try:
        binary = runtime_path() or accel_runtime_path()
        if binary:
            info = Path(binary).stat()
            return _binary_version(binary, info.st_mtime_ns, info.st_size)
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def is_newer_version(remote, local):
    def parts(value):
        match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", value or "")
        return tuple(map(int, match.groups())) if match else None
    remote, local = parts(remote), parts(local)
    return bool(remote and local and remote > local)


def _verified_asset(asset, url_prefix):
    """Un asset de GitHub con su SHA-256 publicado por GitHub (campo "digest")."""
    digest = asset.get("digest") or ""
    url = asset.get("browser_download_url", "")
    if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) and url.startswith(url_prefix):
        # Sin "size" si la release se leyó de la página web (API limitada): se pide
        # con un HEAD a la descarga, que no cuenta contra el límite.
        return {"name": asset["name"], "size": asset_size(asset), "sha256": digest[7:].lower(), "url": url}
    return None


def _latest_runtimes():
    """Los paquetes de la última publicación de dowp-runtimes: {(sistema, arq, backend): asset}
    y su versión de whisper.cpp. Solo cuentan los que figuran en manifest.json con el MISMO
    SHA-256 que publica GitHub para el archivo."""
    release = github_get_json(f"https://api.github.com/repos/{RUNTIMES_REPO}/releases/latest", timeout=20)
    assets = {a.get("name"): a for a in release.get("assets", [])}
    manifest_asset = assets.get("manifest.json")
    if not manifest_asset:
        return {}, None
    manifest = requests.get(manifest_asset["browser_download_url"], timeout=20).json()
    systems = {"windows": "Windows", "linux": "Linux", "macos": "Darwin"}
    found = {}
    prefix = f"https://github.com/{RUNTIMES_REPO}/releases/download/"
    for package in manifest.get("packages", []):
        asset = assets.get(package.get("file"))
        verified = _verified_asset(asset, prefix) if asset else None
        if verified and verified["sha256"] == str(package.get("sha256", "")).lower():
            key = (systems.get(package.get("platform")), package.get("arch"), package.get("backend"))
            found[key] = verified
    return found, manifest.get("whisper_version")


def get_latest_release():
    """Lo más nuevo para este sistema: el motor base (oficial, o de dowp-runtimes en macOS)
    y las aceleraciones (CUDA oficial, Vulkan de dowp-runtimes). Las versiones estables
    oficiales pueden enlazar otra publicación aparte con los binarios nativos."""
    key = _platform_key()
    result = {"version": None, "asset": None, "accel_assets": {}}
    runtimes, runtimes_version = ({}, None)
    if key in _RUNTIMES_BASE or (*key, "vulkan") in _RUNTIMES:
        try:
            runtimes, runtimes_version = _latest_runtimes()
        except Exception:
            runtimes, runtimes_version = {}, None
    if key in _RUNTIMES_BASE:
        result["version"] = runtimes_version
        found = runtimes.get((*key, _RUNTIMES_BASE[key]))
        if found:
            result["asset"] = dict(found, beta=True)
        return result
    vulkan = runtimes.get((*key, "vulkan"))
    if vulkan:
        result["accel_assets"]["vulkan"] = dict(vulkan, beta=accel_is_beta("vulkan"))

    base = "https://api.github.com/repos/ggml-org/whisper.cpp/releases"
    def fetch(endpoint):
        # Con alternativa web si la API responde por límite (ver core/utils/github_releases.py).
        return github_get_json(base + endpoint, timeout=20)
    release = fetch("/latest")
    version = release["tag_name"]
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
        raise ValueError("La publicación estable de whisper.cpp no tiene una versión reconocible.")
    result["version"] = version
    native = runtime_asset()
    if not native:
        return result
    assets = release.get("assets", [])
    if not any(a.get("name") == native["name"] for a in assets):
        # "body_html": la release vino de la página web (sin el markdown de la API);
        # el enlace a la publicación con los binarios aparece igual en su HTML.
        notes = release.get("body") or release.get("body_html", "")
        match = re.search(r"https://github\.com/ggml-org/whisper\.cpp/releases/tag/(b\d+)\b", notes)
        if match:
            assets = fetch("/tags/" + match.group(1)).get("assets", [])
    prefix = "https://github.com/ggml-org/whisper.cpp/releases/download/"
    for asset in assets:
        if asset.get("name") == native["name"]:
            result["asset"] = _verified_asset(asset, prefix)
        # Los paquetes CUDA de la misma publicación (su versión de CUDA puede cambiar:
        # se busca por la versión mayor).
        for cuda in CUDA_KEYS:
            if native["name"] == "whisper-bin-x64.zip" and re.fullmatch(ACCEL_VARIANTS[cuda]["pattern"], asset.get("name", "")):
                found = _verified_asset(asset, prefix)
                if found:
                    result["accel_assets"][cuda] = found
    return result


def model_path(info):
    return str(Path(get_models_dir()) / "whisper" / info["file"])


def model_ready(info):
    return bool(info) and os.path.isfile(model_path(info)) and os.path.getsize(model_path(info)) == info["size_bytes"]


def verify_file(path, size, sha):
    if os.path.getsize(path) != size:
        raise ValueError("El archivo descargado está incompleto.")
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != sha:
        raise ValueError("El archivo no coincide con el SHA-256 publicado.")


def download_model(info, progress_callback=None):
    target = Path(model_path(info))
    target.parent.mkdir(parents=True, exist_ok=True)
    part = str(target) + ".part"
    try:
        download_file(info["url"], part, progress_callback=progress_callback, progress_range=(0, 95))
        verify_file(part, info["size_bytes"], info["sha256"])
        os.replace(part, target)
        if progress_callback:
            progress_callback(100)
        return True, "Modelo descargado y verificado."
    except Exception as exc:
        return False, str(exc)
    finally:
        if os.path.exists(part):
            os.remove(part)


def default_model_id():
    """Modelo para un preajuste que no trae el suyo (los de subtítulos de fábrica):
    large-v3-turbo si está descargado; si no, el primero descargado del catálogo; None
    si no hay ninguno."""
    installed = [ident for ident, info in WHISPER_MODELS.items() if model_ready(info)]
    return "large-v3-turbo" if "large-v3-turbo" in installed else (installed[0] if installed else None)


def delete_model(info):
    try:
        Path(model_path(info)).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _extract(archive, destination):
    """Extrae solo archivos que quedan dentro del destino; los enlaces internos a bibliotecas del tar se
    materializan como copias."""
    destination = Path(destination).resolve()
    def safe(name):
        path = (destination / name.replace("\\", "/")).resolve()
        if not path.is_relative_to(destination):
            raise ValueError("Ruta no válida dentro del paquete.")
        return path
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as package:
            for entry in package.infolist():
                target = safe(entry.filename)
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError("Enlace no permitido dentro del paquete.")
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(entry) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive) as package:
            links = []
            for entry in package:
                target = safe(entry.name)
                if entry.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif entry.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with package.extractfile(entry) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    target.chmod(entry.mode & 0o777)
                elif entry.issym() or entry.islnk():
                    source = safe(str(Path(entry.name).parent / entry.linkname) if entry.issym() else entry.linkname)
                    links.append((target, source))
                else:
                    raise ValueError("Tipo de archivo no permitido dentro del paquete.")
            # Los enlaces .so con versión pueden apuntar a otro enlace que aparece más adelante.
            while links:
                pending = []
                for target, source in links:
                    if source.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, target)
                    else:
                        pending.append((target, source))
                if len(pending) == len(links):
                    raise ValueError("Enlace sin archivo de destino dentro del paquete.")
                links = pending


def runtime_environment(binary):
    env = os.environ.copy()
    if platform.system() == "Linux":
        folder = str(Path(binary).parent)
        env["LD_LIBRARY_PATH"] = folder + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    if binary and binary == accel_runtime_path() and accel_variant() == "vulkan":
        # whisper.cpp toma la primera GPU que lista Vulkan, que en un portátil con dos puede
        # ser la integrada: se le indica la dedicada (ver vulkan_devices.gpu_env).
        from core.utils.vulkan_devices import gpu_env
        env = gpu_env(env)
    return env


def _validate_runtime(folder):
    name = "whisper-cli.exe" if os.name == "nt" else "whisper-cli"
    binary = next(Path(folder).rglob(name), None)
    if binary is None:
        raise ValueError("El paquete no contiene whisper-cli para este sistema.")
    if os.name != "nt":
        binary.chmod(binary.stat().st_mode | 0o111)
    result = subprocess.run([str(binary), "--help"], capture_output=True, timeout=30,
                            env=runtime_environment(binary),
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    if "--output-srt" not in output or "--model" not in output:
        raise ValueError("whisper-cli no pudo ejecutarse. Comprueba arquitectura y bibliotecas del paquete.")


def install_archive(archive, root=None):
    root = Path(root) if root else runtime_dir()
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="whisper-install-", dir=root.parent) as temporary:
        staged = Path(temporary) / "runtime"
        staged.mkdir()
        _extract(archive, staged)
        _validate_runtime(staged)
        backup = Path(temporary) / "previous"
        if root.exists():
            root.rename(backup)
        try:
            staged.rename(root)
        except Exception:
            if backup.exists():
                backup.rename(root)
            raise


def _base_asset(release=None):
    asset = release.get("asset") if release else None
    return asset or runtime_asset()


def _install_from(asset, root, progress_callback, progress_range):
    low, high = progress_range
    with tempfile.TemporaryDirectory(prefix="dowp-whisper-") as temporary:
        archive = Path(temporary) / asset["name"]
        download_file(asset["url"], str(archive), progress_callback=progress_callback,
                      progress_range=(low, low + (high - low) * 0.9))
        verify_file(archive, asset["size"], asset["sha256"])
        install_archive(archive, root)


def download_runtime(_info=None, progress_callback=None):
    """Instala el motor. `_info["variants"]`: "cpu" (el motor base) y/o una aceleración
    ("vulkan", "cuda12", "cuda11"), en ese orden; sin "variants", solo el base.
    `_info["release"]` (de la búsqueda de actualizaciones) da las URL más nuevas."""
    info = _info or {}
    release = info.get("release")
    variants = list(info.get("variants") or ["cpu"])
    steps = []
    for variant in variants:
        if variant == "cpu":
            asset = _base_asset(release)
            if not asset:
                return False, "No hay un CLI descargable para este sistema. Importa un paquete nativo de whisper.cpp."
            steps.append((variant, asset, runtime_dir()))
        elif variant in ACCEL_VARIANTS:
            asset = accel_asset(variant, release)
            if not asset:
                return False, "No hay un paquete de aceleración para este sistema."
            steps.append((variant, asset, accel_dir()))
    # El progreso se reparte según el tamaño de cada paquete.
    total = sum(asset["size"] for _v, asset, _r in steps) or 1
    done = 0
    try:
        for variant, asset, root in steps:
            start = done / total * 100
            done += asset["size"]
            _install_from(asset, root, progress_callback, (start, done / total * 100))
            if variant in ACCEL_VARIANTS:
                (accel_dir() / "variant.txt").write_text(variant, encoding="utf-8")
        if progress_callback:
            progress_callback(100)
        return True, "whisper.cpp instalado."
    except Exception as exc:
        return False, str(exc)


def uninstall_accel(_info=None, progress_callback=None):
    """Desinstala solo la aceleración por GPU; el motor base y los modelos se conservan."""
    root = accel_dir()
    expected_parent = (Path(get_bin_root_dir()) / "bin" / "dependences").resolve()
    try:
        if root.is_symlink() or root.resolve() != expected_parent / "whisper.cpp-gpu":
            raise ValueError("La ruta de la aceleración no está dentro de la carpeta de dependencias.")
        if root.exists():
            shutil.rmtree(root)
        if progress_callback:
            progress_callback(100)
        return True, "Aceleración por GPU desinstalada. El motor base se conservó."
    except Exception as exc:
        return False, str(exc)


def uninstall_runtime(_info=None, progress_callback=None):
    """Quita solo el motor que administra DowP; los modelos, que viven en otra carpeta, se conservan."""
    root = runtime_dir()
    expected_parent = (Path(get_bin_root_dir()) / "bin" / "dependences").resolve()
    try:
        if root.is_symlink() or root.resolve() != expected_parent / "whisper.cpp":
            raise ValueError("La ruta del motor no está dentro de la carpeta de dependencias.")
        if root.exists():
            shutil.rmtree(root)
        ok, message = uninstall_accel()
        if not ok:
            return False, message
        if progress_callback:
            progress_callback(100)
        return True, "Motor desinstalado. Los modelos se conservaron."
    except Exception as exc:
        return False, str(exc)


# ── Detector de voz (VAD, Silero) ────────────────────────────────────────────────
# Complemento de whisper.cpp para "Saltar silencios". Se guarda en la carpeta de modelos
# (models/whisper) con la versión en el nombre; solo se conserva una. VAD_MODEL es la
# versión probada: la que se instala sin consultar la red.
_VAD_REPO = "ggml-org/whisper-vad"
_VAD_FILE = re.compile(r"ggml-silero-v(\d+(?:\.\d+)*)\.bin")


def _version_tuple(version):
    return tuple(int(part) for part in str(version).lstrip("v").split("."))


def installed_vad():
    """(versión, ruta) del VAD instalado, o None. Si hubiera varios, el más nuevo."""
    folder = Path(get_models_dir()) / "whisper"
    found = []
    if folder.is_dir():
        for path in folder.iterdir():
            match = _VAD_FILE.fullmatch(path.name)
            if match and path.is_file() and path.stat().st_size > 0:
                # La versión probada tiene tamaño conocido: si no coincide, está incompleta.
                if path.name == VAD_MODEL["file"] and path.stat().st_size != VAD_MODEL["size_bytes"]:
                    continue
                found.append((_version_tuple(match.group(1)), match.group(1), str(path)))
    if not found:
        return None
    _, version, path = max(found)
    return version, path


def vad_ready():
    """El modelo de detección de voz ("Saltar silencios") está en disco."""
    return installed_vad() is not None


def vad_path():
    installed = installed_vad()
    return installed[1] if installed else None


def vad_local_version():
    installed = installed_vad()
    return installed[0] if installed else None


def vad_is_newer(remote_info, local_version):
    try:
        return bool(remote_info and local_version and
                    _version_tuple(remote_info["variant"]) > _version_tuple(local_version))
    except (ValueError, KeyError):
        return False


def get_latest_vad():
    """La versión más reciente de Silero publicada en el repositorio oficial, con su tamaño
    y SHA-256, fijada a la revisión consultada (el archivo no puede cambiar entre la
    consulta y la descarga). Mismo formato que VAD_MODEL."""
    response = requests.get(f"https://huggingface.co/api/models/{_VAD_REPO}", params={"blobs": "true"}, timeout=20)
    response.raise_for_status()
    data = response.json()
    revision = data.get("sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("El repositorio del detector de voz no tiene una revisión reconocible.")
    best = None
    for sibling in data.get("siblings", []):
        match = _VAD_FILE.fullmatch(sibling.get("rfilename", ""))
        lfs = sibling.get("lfs") or {}
        if not match or not re.fullmatch(r"[0-9a-f]{64}", lfs.get("sha256", "")) or not lfs.get("size"):
            continue
        if best is None or _version_tuple(match.group(1)) > _version_tuple(best[0]):
            best = (match.group(1), sibling["rfilename"], int(lfs["size"]), lfs["sha256"])
    if best is None:
        raise ValueError("No se encontró ningún detector de voz publicado.")
    version, name, size, sha = best
    return dict(VAD_MODEL, id=f"silero-v{version}", variant=f"v{version}", file=name,
                url=f"https://huggingface.co/{_VAD_REPO}/resolve/{revision}/{name}",
                size_bytes=size, sha256=sha)


def download_vad(info=None, progress_callback=None):
    """Descarga y verifica el VAD (por defecto la versión probada) y borra las demás."""
    info = info or VAD_MODEL
    ok, message = download_model(info, progress_callback)
    if ok:
        for path in (Path(get_models_dir()) / "whisper").iterdir():
            if _VAD_FILE.fullmatch(path.name) and path.name != info["file"]:
                path.unlink(missing_ok=True)
        message = "Detector de voz descargado y verificado."
    return ok, message


def delete_vad():
    try:
        folder = Path(get_models_dir()) / "whisper"
        if folder.is_dir():
            for path in folder.iterdir():
                if _VAD_FILE.fullmatch(path.name):
                    path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def settings_ready(settings):
    settings = settings or {}
    info = WHISPER_MODELS.get(settings.get("transcription_model"))
    if settings.get("transcription_vad") and not vad_ready():
        return False
    return runtime_ready() and model_ready(info)

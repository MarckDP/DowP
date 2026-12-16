# src/core/utils/github_releases.py
"""Consulta de releases de GitHub con alternativa sin API.

La API de GitHub (api.github.com) limita a 60 peticiones por hora por IP a los
clientes sin token. En el primer arranque DowP consulta varias releases seguidas
(yt-dlp, FFmpeg, Deno, PO Provider, WPC), y detrás de una IP compartida (oficina,
universidad, VPN, CGNAT) el límite ya puede estar agotado por otros: la API
responde 403 "rate limit exceeded" y la instalación de dependencias falla entera.

github_get_json() recibe la MISMA URL de la API que usaban los instaladores y
devuelve el mismo JSON. Si la API no responde por límite (403/429), por error del
servidor (5xx) o por fallo de red, reconstruye los campos que DowP usa (tag_name,
name, prerelease, assets[].name, assets[].browser_download_url, assets[].digest) desde las
páginas públicas de github.com, que no cuentan contra ese límite:

  - /releases/latest          -> redirige a /releases/tag/<tag> (excluye
                                 prereleases, igual que la API); el <title> trae
                                 el nombre del release.
  - /releases/expanded_assets/<tag> -> lista de assets con su SHA-256.
  - /releases                 -> lista de tags en el mismo orden que la API
                                 (los assets de cada uno se piden solo si se usan).

Campos que NO se reconstruyen (id, size, body, published_at...); en lugar de body,
"body_html" trae la página completa de la release (las notas van renderizadas ahí). Para el tamaño de
un asset está asset_size(), que lo pide con un HEAD a su URL de descarga (tampoco
cuenta contra el límite). Los parámetros de la URL de la API (?per_page=...) se
ignoran en la alternativa web: la página de releases trae las 10 más recientes.
"""
import html
import re
from urllib.parse import quote, unquote

import requests

from core.logger.logger_manager import logger

_API_RE = re.compile(
    r"^https://api\.github\.com/repos/(?P<owner>[^/]+)/(?P<repo>[^/]+)/releases"
    r"(?:/(?P<latest>latest)|/tags/(?P<tag>[^/?#]+))?/?(?:\?[^#]*)?$"
)
_WEB = "https://github.com"
_HEADERS = {"User-Agent": "DowP2"}
# Estados de la API que justifican probar la web: límite de peticiones y caídas.
_FALLBACK_STATUS = {403, 429, 500, 502, 503, 504}


def github_get_json(api_url: str, timeout: float = 15, headers: dict | None = None):
    """GET a un endpoint de releases de la API de GitHub, con alternativa web.

    Lanza la excepción original de la API si el error no es de límite/red (p. ej.
    404) o si la alternativa web también falla."""
    try:
        response = requests.get(api_url, headers=headers or _HEADERS, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else None
        if status not in _FALLBACK_STATUS:
            raise
        api_error = e
    except (requests.ConnectionError, requests.Timeout) as e:
        api_error = e

    match = _API_RE.match(api_url)
    if not match:
        raise api_error
    owner, repo = match.group("owner"), match.group("repo")
    logger.warning(f"GitHub API no disponible para {owner}/{repo} ({api_error}); usando las páginas públicas de releases.")
    try:
        if match.group("latest"):
            return _web_latest(owner, repo, timeout)
        if match.group("tag"):
            return _web_release(owner, repo, unquote(match.group("tag")), timeout)
        return _web_list(owner, repo, timeout)
    except Exception as web_error:
        logger.error(f"GitHub: tampoco se pudo leer la página de releases de {owner}/{repo}: {web_error}")
        raise api_error from web_error


def asset_size(asset: dict, timeout: float = 15) -> int:
    """Tamaño en bytes de un asset: el de la API si lo trae; si no (release leída de
    la web), el Content-Length de un HEAD a su URL de descarga, que redirige al CDN
    de GitHub y no cuenta contra el límite de la API."""
    size = asset.get("size")
    if isinstance(size, int) and size > 0:
        return size
    response = requests.head(asset["browser_download_url"], headers=_HEADERS,
                             allow_redirects=True, timeout=timeout)
    response.raise_for_status()
    size = int(response.headers.get("Content-Length") or 0)
    if size <= 0:
        raise ValueError(f"GitHub no informó el tamaño de {asset.get('name')}")
    return size


def _get(url: str, timeout: float) -> requests.Response:
    response = requests.get(url, headers=_HEADERS, timeout=timeout)
    response.raise_for_status()
    return response


def _canonical(response: requests.Response, owner: str, repo: str) -> tuple[str, str]:
    """Dueño/repo reales tras las redirecciones: un repo transferido o renombrado
    (BtbN/FFmpeg-Builds -> FFmpeg-Builds/FFmpeg-Builds) redirige, y su HTML ya enlaza
    con el nombre nuevo."""
    m = re.match(r"https://github\.com/([^/]+)/([^/]+)/", response.url)
    return (m.group(1), m.group(2)) if m else (owner, repo)


def _title_name(page_html: str, owner: str, repo: str) -> str:
    """Nombre del release desde '<title>Release NOMBRE · owner/repo · GitHub</title>'.
    Si el release no tiene nombre, GitHub muestra el tag (igual que su interfaz)."""
    m = re.search(r"<title>Release (.*?) · " + re.escape(f"{owner}/{repo}"), page_html, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def _web_assets(owner: str, repo: str, tag: str, timeout: float) -> list[dict]:
    response = _get(f"{_WEB}/{owner}/{repo}/releases/expanded_assets/{quote(tag, safe='')}", timeout)
    owner, repo = _canonical(response, owner, repo)
    page = response.text
    prefix = f"/{owner}/{repo}/releases/download/"
    digests = {
        html.unescape(name): value
        for name, value in re.findall(
            r'aria-label="Copy to clipboard digest for ([^"]+)"[^>]*value="(sha256:[0-9a-fA-F]{64})"', page)
    }
    assets, seen = [], set()
    for href in re.findall(r'href="(' + re.escape(prefix) + r'[^"]+)"', page):
        href = html.unescape(href)
        if href in seen:
            continue
        seen.add(href)
        name = unquote(href.rsplit("/", 1)[-1])
        asset = {"name": name, "browser_download_url": _WEB + href}
        if name in digests:
            asset["digest"] = digests[name]
        assets.append(asset)
    return assets


def _is_prerelease_page(page_html: str) -> bool:
    """La página de una release marca las pre-releases con la etiqueta
    <span class="Label Label--warning ...">Pre-release</span> (la estable más
    reciente lleva "Latest" en Label--success)."""
    return re.search(r'class="Label Label--warning[^"]*"[^>]*>\s*Pre-release\s*<', page_html) is not None


def _web_release(owner: str, repo: str, tag: str, timeout: float) -> dict:
    response = _get(f"{_WEB}/{owner}/{repo}/releases/tag/{quote(tag, safe='')}", timeout)
    owner, repo = _canonical(response, owner, repo)
    return {
        "tag_name": tag,
        "name": _title_name(response.text, owner, repo),
        "prerelease": _is_prerelease_page(response.text),
        "body_html": response.text,
        "assets": _web_assets(owner, repo, tag, timeout),
    }


def _web_latest(owner: str, repo: str, timeout: float) -> dict:
    response = _get(f"{_WEB}/{owner}/{repo}/releases/latest", timeout)
    if "/releases/tag/" not in response.url:
        raise ValueError(f"{owner}/{repo} no tiene una release publicada")
    tag = unquote(response.url.rstrip("/").split("/releases/tag/", 1)[1])
    owner, repo = _canonical(response, owner, repo)
    return {
        "tag_name": tag,
        "name": _title_name(response.text, owner, repo),
        "prerelease": False,  # /releases/latest nunca apunta a una pre-release
        "body_html": response.text,
        "assets": _web_assets(owner, repo, tag, timeout),
    }


class _LazyRelease(dict):
    """Release de la lista web: el tag se conoce de entrada; nombre y assets se
    piden a GitHub la primera vez que alguien los lee (quien recorre la lista suele
    quedarse en la primera o segunda release, no vale la pena pedirlas todas)."""

    def __init__(self, owner, repo, tag, timeout):
        super().__init__(tag_name=tag)
        self._src = (owner, repo, tag, timeout)
        self._loaded = False

    def _load(self):
        if not self._loaded:
            self._loaded = True
            self.update(_web_release(*self._src))

    def __getitem__(self, key):
        if key != "tag_name":
            self._load()
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key != "tag_name":
            self._load()
        return super().get(key, default)


def _web_list(owner: str, repo: str, timeout: float) -> list[dict]:
    response = _get(f"{_WEB}/{owner}/{repo}/releases", timeout)
    owner, repo = _canonical(response, owner, repo)
    page = response.text
    tags = []
    for href in re.findall(r'href="/' + re.escape(f"{owner}/{repo}") + r'/releases/tag/([^"]+)"', page):
        tag = unquote(html.unescape(href))
        if tag not in tags:
            tags.append(tag)
    if not tags:
        raise ValueError(f"no se encontraron releases en la página de {owner}/{repo}")
    return [_LazyRelease(owner, repo, tag, timeout) for tag in tags]


def github_release_assets(repo: str, release: dict, timeout: float = 30) -> list[dict]:
    """TODOS los assets de una release ("owner/nombre", release ya obtenida con
    github_get_json). Por la API pagina de a 100 con el id de la release: el campo
    "assets" embebido en la respuesta de /releases no demostró ser confiable en una
    release con cientos de assets (ver core/updater/manifest_client.py). Si la release
    vino de la web (sin id), o la API no responde por límite/caída, usa la página
    /releases/expanded_assets/<tag>, que trae la lista completa con su SHA-256."""
    owner, name = repo.split("/", 1)
    release_id = release.get("id")
    if release_id is not None:
        assets, page = [], 1
        try:
            while True:
                response = requests.get(
                    f"https://api.github.com/repos/{repo}/releases/{release_id}/assets",
                    params={"per_page": 100, "page": page}, headers=_HEADERS, timeout=timeout,
                )
                response.raise_for_status()
                batch = response.json()
                if not batch:
                    return assets
                assets.extend(batch)
                page += 1
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status not in _FALLBACK_STATUS:
                raise
            logger.warning(f"GitHub API no disponible para los assets de {repo} ({e}); usando la página pública.")
        except (requests.ConnectionError, requests.Timeout) as e:
            logger.warning(f"GitHub API no disponible para los assets de {repo} ({e}); usando la página pública.")
        return _web_assets(owner, name, release["tag_name"], timeout)
    return list(release.get("assets") or [])

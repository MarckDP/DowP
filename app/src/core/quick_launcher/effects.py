"""Los efectos de Premiere para buscarlos desde el lanzador. La lista la da el panel DowP Importer, con los nombres del
idioma de ese Premiere, que son los únicos con los que se pueden aplicar. Aquí se guarda, se le quita lo que no es un
efecto y se le añaden los nombres en inglés y en el idioma de DowP, para encontrarlos con cualquiera. Sin Qt."""
import json
import os
import re
import time

from core.logger.logger_manager import logger
from core.quick_launcher.actions import KIND as ACTION, Actions
from core.quick_launcher.media_index import plain
from core.quick_launcher.presets import FACTORY, OWN, Presets, is_camera_look, resource
from core.utils.paths import get_app_data_dir, get_cache_dir

VERSION = 3  # del archivo guardado
LOCALES = {"es": "es_ES", "en": "en_US", "pt": "pt_BR"}
LINE = re.compile(r'"\$\$\$/([^=\r\n]+)=([^\r\n]*?)"\r?\n')
# De los textos de Premiere, los que son nombres de efectos.
NAMES = re.compile(r"^(MediaCore/(AE|Premiere)Filters/.+/(Name\w*|DisplayName|\w+Legacy)|(AE|PremierePro/AEEffect|PPro)/(Effect/)?Name/.+"
                   r"|AE/Effect/Name/.+|MediaCore/MediaLayer/Filter/AudioFilterName.+|MediaCore/Transitions/.+/Name\w*"
                   r"|MediaCore/MediaLayer/Transition/.+|FilmImpact/Plugin/\w+|dva/Plugin/Keywords/.+)$")
# Premiere los da en su lista, pero no están en su panel Efectos: son partes fijas del clip o de los gráficos.
HIDDEN = re.compile(r"^MediaCore/AEFilters/((Motion|Opacity|AEMask2?|AEHSLMask|\w+SourceSettings(Effect)?"
                    r"|Graphics/(AEText|AEShape|AEVectorMotion))/Name|Graphics/AEFilterGraphicSubGroup/DisplayName)$")

# Los que Premiere no trae en sus textos (los de audio van dentro de cada plugin) o deja en inglés en todos los idiomas.
PAIRS = [pair.split("=") for pair in """Adaptive Noise Reduction=Reducción de ruido adaptable
Amplify=Amplificar
Automatic Click Remover=Eliminador automático de clics
Balance=Equilibrio
Bandpass=Pase de banda
Bass=Graves
Bevel & Emboss=Bisel y relieve
Brightness & Contrast=Brillo y contraste
Channel Mixer=Mezclador de canales
Channel Volume=Volumen del canal
Chorus/Flanger=Coro/Flanger
Convolution Reverb=Reverberación de circunvolución
DeNoise=Eliminar ruido
DeReverb=Cancelar reverberación
Delay=Retardo
Dynamics Processing=Procesamiento de dinámica
Fill Left with Right=Rellenar izquierda con derecha
Fill Right with Left=Rellenar derecha con izquierda
Flanger=Bordeador
Graphic Equalizer (10 Bands)=Ecualizador gráfico (10 bandas)
Graphic Equalizer (20 Bands)=Ecualizador gráfico (20 bandas)
Graphic Equalizer (30 Bands)=Ecualizador gráfico (30 bandas)
Guitar Suite=Suite de guitarra
Hard Limiter=Limitador forzado
Highpass=Pase alto
Loudness Meter=Medidor de volumen
Lowpass=Pase bajo
Motion Tile=Mosaico de movimiento
Multitap Delay=Retardo de punteo múltiple
Mute=Silencio
Notch Filter=Filtro de rechazo de banda
Parametric Equalizer=Ecualizador paramétrico
Scientific Filter=Filtro científico
Simple Notch Filter=Filtro de rechazo simple
Simple Parametric EQ=Ecualizador paramétrico simple
Single-band Compressor=Compresor de banda única
Stereo Expander=Expansor de estéreo
Studio Reverb=Reverberación de estudio
Surround Reverb=Reverberación envolvente
Treble=Agudos
Tube-modeled Compressor=Compresor en forma de tubo
Vocal Enhancer=Mejorador de voz
Volume=Volumen""".splitlines()]
OLD = "!obsoleto"  # en lugar del otro nombre
KINDS = {"video": "video", "audio": "audio", "video-transition": "videoTransitions", "audio-transition": "audioTransitions"}
OBSOLETE = {"adaptive noise reduction"}  # al aplicarlo, Premiere pregunta si pone el nuevo. Los de video lo dicen en su nombre
HALF_LIFE = 30 * 86400  # un uso de hace un mes cuenta la mitad que uno de hoy


def group_of(kind) -> str:
    """En qué grupo de la lista va: "acciones", "efectos", "transiciones", "presets" o "fabrica"."""
    return ("acciones" if kind.startswith(ACTION) else "fabrica" if kind.startswith(FACTORY) else "presets" if kind.startswith(OWN)
            else "transiciones" if kind.endswith("-transition") else "efectos")


def _used_path() -> str:
    return os.path.join(get_app_data_dir(), "quick_effects_used.json")  # no en la caché: vaciarla no debe olvidarlo


def _path() -> str:
    return os.path.join(get_cache_dir(), "quick_effects.json")


def _texts(folder, locale) -> dict:
    """{clave: texto} de los nombres de efectos de Premiere en ese idioma. Vacío si esa versión los guarda de otra forma."""
    texts = {}
    for part in ("PPRO", "FI"):  # los de Film Impact, desde la 2025
        try:
            with open(os.path.join(resource(folder, "Dictionaries"), locale, f"zdictionary_{part}_{locale}.dat"), encoding="utf-8", errors="replace", newline="") as f:
                texts.update((key, text.strip()) for key, text in LINE.findall(f.read()) if NAMES.match(key))
        except OSError:
            pass
    return texts


def prepare(raw, language="es") -> list:
    """raw: lo que devuelve listEffectsForDowP(). -> [[nombre, clase de KINDS, [otros nombres]]]"""
    own = _texts(raw.get("path") or "", raw.get("locale") or "")
    keys = {}
    for key, text in own.items():
        keys.setdefault(text.casefold(), []).append(key)
    others = [_texts(raw["path"], locale) for locale in dict.fromkeys(("en_US", LOCALES.get(language, ""))) if own and locale and locale != raw["locale"]]
    pairs = {}
    for pair in PAIRS:
        for name, other in (pair, pair[::-1]):
            pairs[plain(name)] = other
    rows, seen = [], set()
    for kind, listed in KINDS.items():
        for name in raw.get(listed) or []:
            mine = keys.get(name.strip().casefold(), [])
            if (kind, name) in seen or not name.strip() or kind == "video" and any(HIDDEN.match(key) for key in mine):
                continue  # repetido: Premiere siempre aplica el primero
            seen.add((kind, name))
            # Las palabras clave están escritas de otra forma ("Vr Sharpen"): solo si no hay nombre de verdad.
            mine = [key for key in mine if not key.startswith("dva/")] or mine
            more = {plain(texts[key]): texts[key] for texts in others for key in mine if key in texts}
            more.pop(plain(name), None)
            if not more and plain(name) in pairs:
                more = {"": pairs[plain(name)]}
            rows.append([name, kind, list(more.values())])
    return rows


def _folder(kind) -> str:
    return kind.partition("|")[2]


class Effects:
    def __init__(self, actions=None):
        self.rows, self._key, self._used = [], None, {}
        self.actions = actions or Actions()
        self.presets = Presets()
        try:
            with open(_used_path(), encoding="utf-8") as f:
                self._used = {key: (float(count), float(at)) for key, (count, at) in json.load(f).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        try:
            with open(_path(), encoding="utf-8") as f:
                data = json.load(f)
            if data["version"] == VERSION:
                self._key, self.rows = data["key"], data["rows"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def update(self, raw, language) -> bool:
        """La lista recién leída. -> si cambió"""
        key = [language, raw.get("version"), raw.get("locale"), raw.get("path"), *(raw.get(listed) for listed in KINDS.values())]
        if key == self._key:
            return False
        self.rows, self._key = prepare(raw, language), key
        try:
            os.makedirs(get_cache_dir(), exist_ok=True)
            with open(_path() + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "key": key, "rows": self.rows}, f, ensure_ascii=False)
            os.replace(_path() + ".tmp", _path())
        except OSError as e:
            logger.warning(f"No se pudo guardar la lista de efectos: {e}")
        return True

    def premiere(self) -> tuple:
        """(versión, carpeta) del último Premiere que dio su lista."""
        _, version, _, folder, *_ = self._key or [None] * 4
        return version, folder

    def others(self, name, kind) -> list:
        """Sus nombres en otros idiomas."""
        return next((others for row, of, others in self.rows if (row, of) == (name, kind)), [])

    def named(self, name, kind, others=()) -> str:
        """Cómo se llama en este Premiere un efecto que se guardó quizá con otro idioma."""
        if any((row, of) == (name, kind) for row, of, _ in self.rows):
            return name
        wanted = {plain(option) for option in (name, *others)}
        return next((row for row, of, more in self.rows if of == kind and wanted & {plain(option) for option in (row, *more)}), name)

    def update_presets(self) -> bool:
        """-> si cambiaron. Necesita saber qué Premiere es: después de update(), o con lo guardado."""
        _, version, locale, folder, *_ = self._key or [None] * 4
        return self.presets.update(version, folder, locale)

    def _score(self, name, kind, others, now=None) -> float:
        """Cuánto se usa, contando más lo reciente. Con cualquiera de sus nombres: Premiere puede cambiar de idioma."""
        now, best = now or time.time(), 0
        for option in (name, *others):
            count, at = self._used.get(f"{kind}:{plain(option)}", (0, now))
            best = max(best, count * .5 ** (max(0, now - at) / HALF_LIFE))
        return best

    def use(self, name, kind):
        """Se acaba de aplicar."""
        self._used[f"{kind}:{plain(name)}"] = (self._score(name, kind, self.others(name, kind)) + 1, time.time())
        try:
            with open(_used_path() + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self._used, f, ensure_ascii=False)
            os.replace(_used_path() + ".tmp", _used_path())
        except OSError as e:
            logger.warning(f"No se pudo guardar el uso de los efectos: {e}")

    def of(self, *groups) -> list:
        return self._of(groups)

    def _of(self, groups) -> list:
        return [row for row in (*self.actions.rows(), *self.rows, *self.presets.rows) if group_of(row[1]) in groups]

    def most_used(self, *groups, most=8) -> list:
        """Como search(), sin escribir nada."""
        scored = [(self._score(*row), row) for row in self._of(groups)]
        return [(row[0], row[1], _folder(row[1])) for score, row in sorted((r for r in scored if r[0]), key=lambda r: -r[0])[:most]]

    def search(self, text, *groups) -> list:
        """[(nombre, tipo, el otro nombre si fue ese el que coincidió, o la carpeta de un preset)]. Todas las palabras; primero lo más usado y lo
        que empieza así, y al final los obsoletos."""
        words, found = plain(text).split(), []
        if not words:
            return []
        whole = " ".join(words)
        for name, kind, others in self._of(groups):
            for at, option in enumerate([name, *others]):
                words_of = plain(option)
                if all(word in words_of for word in words):
                    names = [other.casefold() for other in (name, *others)]
                    old = any("(legacy)" in other or other in OBSOLETE for other in names)
                    inside = not re.search(rf"(?<!\w){re.escape(words[0])}", words_of)  # "lumetri" en "volumétricos"
                    found.append(((inside, -self._score(name, kind, others), old, is_camera_look(kind), not words_of.startswith(whole), at > 0, plain(name)),
                                  (name, kind, OLD if any(other in OBSOLETE for other in names) else option if at else _folder(kind))))
                    break
        return [row for _, row in sorted(found)]

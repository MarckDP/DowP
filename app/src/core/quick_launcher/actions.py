"""Las acciones del usuario: varios pasos con un nombre, que se buscan en el lanzador y pueden tener un atajo. Van en
actions.json, que solo escribe el lanzador:

    {"id", "name", "hotkey": atajo de hotkeys.py o null, "where": "premiere", "steps": [...]}

Un paso dice qué hace en "do". Hoy solo hay "effect" (efectos, transiciones y presets de Premiere): {"do", "kind", "name",
"others", "side", "alone"}, con "kind" como en effects.py. Para otra clase de paso basta otro "do": uno que esta versión no
conozca se conserva, pero su acción no se ejecuta."""
import json
import os
import uuid

from core.logger.logger_manager import logger
from core.quick_launcher import hotkeys
from core.utils.paths import get_app_data_dir

VERSION = 1
KIND = "action|"  # la clase de sus filas en el lanzador, con su id detrás
CURVES = "curves"  # la de la ventana de curvas: no se aplica, se abre. Solo puede ir suelta, para tener un atajo


def path() -> str:
    return os.path.join(get_app_data_dir(), "actions.json")


def effect_step(name, kind, others=(), side="both", alone=False) -> dict:
    step = {"do": "effect", "kind": kind, "name": name}
    if others:
        step["others"] = list(others)  # sus nombres en otros idiomas: Premiere puede cambiar de idioma
    if kind.endswith("-transition"):
        step.update(side=side, alone=bool(alone) and side != "both")
    return step


def is_single(action) -> bool:
    """Un efecto suelto con su atajo: se enseña como ese efecto, no como una acción."""
    steps = action["steps"]
    return len(steps) == 1 and steps[0]["do"] == "effect" and steps[0].get("name") == action["name"]


def _valid(action) -> bool:
    return (isinstance(action, dict) and isinstance(action.get("id"), str) and isinstance(action.get("name"), str)
            and isinstance(action.get("steps"), list)
            and all(isinstance(step, dict) and isinstance(step.get("do"), str) for step in action["steps"])
            and all(isinstance(step.get("name"), str) and isinstance(step.get("kind"), str) for step in action["steps"] if step["do"] == "effect"))


class Actions:
    def __init__(self):
        self.all = []
        try:
            with open(path(), encoding="utf-8") as f:
                self.all = [action for action in json.load(f)["actions"] if _valid(action)]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"No se pudieron leer las acciones: {e}")
            try:
                os.replace(path(), path() + ".roto")  # que guardar otra no borre las que hubiera
            except OSError:
                pass
        for action in self.all:
            if not hotkeys.is_valid(action.get("hotkey")):
                action["hotkey"] = None

    @staticmethod
    def new(name, steps=()) -> dict:
        """Aún sin guardar: ver put()."""
        return {"id": uuid.uuid4().hex[:12], "name": name, "hotkey": None, "where": "premiere", "steps": list(steps)}

    def get(self, number):
        return next((action for action in self.all if action["id"] == number), None)

    def single(self, name, kind):
        """La de ese efecto suelto, si tiene."""
        return next((action for action in self.all if is_single(action) and action["steps"][0]["kind"] == kind
                     and (action["name"] == name or kind == CURVES)), None)

    def with_key(self, spec, but=None):
        return next((action for action in self.all if action is not but and action["hotkey"]
                     and (set(action["hotkey"]["mods"]), action["hotkey"]["code"]) == (set(spec["mods"]), spec["code"])), None)

    def keys(self) -> dict:
        """{id: atajo} de las que ya hacen algo."""
        return {action["id"]: action["hotkey"] for action in self.all if action["hotkey"] and action["steps"]}

    def rows(self) -> list:
        """Como las de Effects. Los efectos sueltos no: ya salen con los demás."""
        return [[action["name"], KIND + action["id"], []] for action in self.all if action["steps"] and not is_single(action)]

    def put(self, action, at=None):
        """La guarda; si es nueva, al final o en `at`."""
        if not any(one is action for one in self.all):
            self.all.insert(len(self.all) if at is None else at, action)
        self._save()

    def remove(self, action) -> int:
        """-> dónde estaba"""
        at = self.all.index(action)
        del self.all[at]
        self._save()
        return at

    def _save(self):
        try:
            os.makedirs(os.path.dirname(path()), exist_ok=True)
            with open(path() + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "actions": self.all}, f, ensure_ascii=False, indent=2)
            os.replace(path() + ".tmp", path())
        except OSError as e:
            logger.error(f"No se pudieron guardar las acciones: {e}")

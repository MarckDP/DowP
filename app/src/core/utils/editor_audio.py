"""El audio de "Mejor compatible" según el editor conectado: VEGAS no abre todos los M4A, y WAV sí."""
import sys


def vegas_linked() -> bool:
    # Sin importarlo: el proceso de descarga del lanzador no tiene editores y no debe cargar su servidor.
    module = sys.modules.get("core.services.editor_integration_manager")
    manager = module and module.EditorIntegrationManager.get_instance()
    return bool(manager and manager.active_editor == "vegas")


def adapt_audio(data: dict) -> None:
    """Pide WAV en `data` si toca. Solo con "Mejor compatible": cualquier otra calidad se baja tal cual.
    Se llama al empezar cada descarga, y deshace lo anterior por si al reintentar ya no hay VEGAS."""
    before = data.pop("_before_wav", None)
    if before:
        data.update(before)
    if not (data.get("audio_best_compatible") and data.get("mode") == "audio_only"):
        return
    if data.get("recode_enabled") or not (data.get("wav_for_editor") or vegas_linked()):
        return  # al recodificar, el formato final lo decide el usuario
    data["_before_wav"] = {k: data.get(k) for k in ("audio_ext", "force_audio_extract", "audio_for_editors")}
    data.update(audio_ext="wav", force_audio_extract=True, audio_for_editors=False)

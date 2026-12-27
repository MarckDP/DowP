"""Mantiene al día DowP Importer (Adobe y VEGAS) para quien ya lo tiene instalado, y con él DowP Presets, que va aparte
porque Premiere solo admite presets en otro tipo de panel. No instala el Importer por su cuenta."""
from PySide6.QtCore import QCoreApplication, QObject, QTimer

from core.logger.logger_manager import logger
from core.setup import importer_setup, presets_setup, vegas_setup


class PanelSync(QObject):
    """Al arrancar; y si un editor abierto no deja cambiar su panel, otra vez cada minuto hasta que se cierre."""
    RETRY_MS = 60_000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._say, self._pending = None, []  # los avisos esperan a que haya ventana
        self._waiting = {"adobe": importer_setup.sync_if_installed, "vegas": vegas_setup.sync_if_installed,
                         "presets": self._sync_presets}
        self._told = set()
        self._timer = QTimer(self, interval=self.RETRY_MS)
        self._timer.timeout.connect(self.run)

    def run(self):
        for name, sync in list(self._waiting.items()):
            try:
                result = sync()
            except Exception as e:
                logger.error(f"No se pudo actualizar DowP Importer ({name}): {e}")
                result = "failed"
            if result != "failed":
                del self._waiting[name]
            if result and (name, result) not in self._told:
                self._told.add((name, result))
                self._tell(self._text(name, result))
        self._timer.start() if self._waiting else self._timer.stop()

    @staticmethod
    def _sync_presets():
        return presets_setup.sync() if importer_setup.get_status()["user_install"] else ""

    @staticmethod
    def _text(name, result):
        translate = QCoreApplication.translate
        if name == "presets":
            return (translate("PanelSync", "DowP Quick ya puede aplicar tus presets en Premiere. Si lo tienes abierto, reinícialo.") if result == "updated"
                    else translate("PanelSync", "No se pudo preparar Premiere para los presets: DowP lo volverá a intentar."))
        if result == "updated":
            if name == "vegas":
                return translate("PanelSync", "DowP Importer se actualizó en VEGAS Pro.")
            return translate("PanelSync", "DowP Importer se actualizó. Si tienes Adobe abierto, cierra el panel y vuelve a abrirlo.")
        if name == "vegas":
            return translate("PanelSync", "Hay un DowP Importer nuevo: se instalará cuando cierres VEGAS Pro.")
        return translate("PanelSync", "No se pudo actualizar DowP Importer. Cierra tus programas de Adobe: DowP lo volverá a intentar.")

    def _tell(self, text):
        self._say(text) if self._say else self._pending.append(text)

    def show_in(self, say):
        """say(texto) enseña un aviso. Los que ya había salen juntos, para que uno no tape al otro."""
        self._say = say
        if self._pending:
            say(" ".join(self._pending))
            self._pending = []

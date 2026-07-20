import logging
_LOGGER = logging.getLogger(__name__)

import os
import webbrowser

from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QIcon, QDesktopServices
from qgis.PyQt.QtWidgets import QAction

from .main_dialog import MainDialog


FEEDBACK_URL = "https://forms.gle/nBuAhNMWT19BcQnT8"


class CadastreZipEditor:
    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.action = None
        self.feedback_action = None
        self.toolbar = None
        self.dialog = None

    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, "icon.png")

        self.toolbar = self.iface.addToolBar("Cadastre ZIP Editor")
        self.toolbar.setObjectName("CadastreZipEditorToolbar")

        self.action = QAction(
            QIcon(icon_path),
            "Cadastre ZIP Editor",
            self.iface.mainWindow()
        )
        self.action.setObjectName("CadastreZipEditorAction")
        self.action.setToolTip("Cadastre ZIP Editor")
        self.action.triggered.connect(self.run)

        self.feedback_action = QAction(
            QIcon(icon_path),
            "Feedback / Report Issue / Feature Request",
            self.iface.mainWindow()
        )
        self.feedback_action.setObjectName("CadastreZipEditorFeedbackAction")
        self.feedback_action.setToolTip("Send feedback, report an issue or request a feature")
        self.feedback_action.triggered.connect(self.open_feedback_form)

        self.toolbar.addAction(self.action)
        self.iface.addPluginToMenu("Cadastre ZIP Editor", self.action)
        self.iface.addPluginToMenu("Cadastre ZIP Editor", self.feedback_action)

    def unload(self):
        if self.action:
            self.iface.removePluginMenu("Cadastre ZIP Editor", self.action)

        if self.feedback_action:
            self.iface.removePluginMenu("Cadastre ZIP Editor", self.feedback_action)

        if self.toolbar and self.action:
            self.toolbar.removeAction(self.action)

        if self.action:
            try:
                self.action.deleteLater()
            except Exception:
                _LOGGER.debug("Non-critical operation failed", exc_info=True)
        if self.feedback_action:
            try:
                self.feedback_action.deleteLater()
            except Exception:
                _LOGGER.debug("Non-critical operation failed", exc_info=True)
        self.action = None
        self.feedback_action = None
        self.toolbar = None

    def open_feedback_form(self):
        try:
            opened = QDesktopServices.openUrl(QUrl(FEEDBACK_URL))
            if not opened:
                webbrowser.open(FEEDBACK_URL)
        except Exception:
            webbrowser.open(FEEDBACK_URL)

    def run(self):
        if self.dialog is None:
            self.dialog = MainDialog(self.plugin_dir)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
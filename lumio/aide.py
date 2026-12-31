"""Fenêtre d'aide de Lumio (hors ligne, fichiers dans le dossier « aide »)."""
from pathlib import Path

from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout
from .langue import ecouter, langue, retraduire, tr, trf, trl

DOSSIER = Path(__file__).parent / 'aide'
_fenetre = None


class AideDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Lumio — aide'))
        self.resize(780, 720)
        box = QVBoxLayout(self)
        self.page = QTextBrowser()
        self.page.setOpenExternalLinks(True)
        self.page.setSearchPaths([str(DOSSIER)])
        box.addWidget(self.page)
        row = QHBoxLayout()
        top = QPushButton(tr('Sommaire'))
        top.clicked.connect(lambda: self.page.verticalScrollBar().setValue(0))
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        row.addWidget(top)
        row.addStretch()
        row.addWidget(close)
        box.addLayout(row)
        self.charger()
        ecouter(self.changer_langue)

    def charger(self):
        nom = 'aide_en.html' if langue() == 'en' and (DOSSIER / 'aide_en.html').is_file() else 'aide_fr.html'
        from .theme import couleurs, sombre
        if not sombre():
            self.page.setSource(QUrl.fromLocalFile(str(DOSSIER / nom)))
            return
        c = couleurs()
        html = (DOSSIER / nom).read_text(encoding='utf-8')
        for old, new in (('#1d3a55', c['titre']), ('#e6edf3', c['tableau']), ('#555', c['legende'])):
            html = html.replace(old, new)
        self.page.document().setBaseUrl(QUrl.fromLocalFile(str(DOSSIER) + '/'))
        self.page.setHtml(html)

    def changer_langue(self):
        self.charger()
        retraduire(self)

    def go(self, anchor=None):
        if anchor:
            self.page.scrollToAnchor(anchor)
        else:
            self.page.verticalScrollBar().setValue(0)


def show_help(parent=None, anchor=None):
    """Ouvre (ou ramène devant) la fenêtre d'aide, à la section voulue."""
    global _fenetre
    if _fenetre is None or _fenetre.parent() is not parent:
        _fenetre = AideDialog(parent)
    _fenetre.show()
    _fenetre.raise_()
    _fenetre.go(anchor)
    return _fenetre


def help_button(parent, anchor=None, label='Aide'):
    """Petit bouton « Aide » qui ouvre l'aide à la bonne section."""
    btn = QPushButton(tr(label))
    btn.setToolTip(tr('Ouvrir le mode d’emploi de Lumio'))
    btn.clicked.connect(lambda: show_help(parent.window() if hasattr(parent, 'window') else parent, anchor))
    return btn

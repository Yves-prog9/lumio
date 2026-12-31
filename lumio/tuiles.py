"""Boutons-tuiles du panneau Lumio : icône, nom court, chiffre éventuel."""
from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .langue import tr
from .theme import couleurs

COLONNES = 3


def icone(nom):
    return QgsApplication.getThemeIcon('/' + nom + '.svg')


class Tuile(QPushButton):
    """Bouton compact : icône, nom court sur une ligne, chiffre éventuel à droite ; nom complet en infobulle."""

    def __init__(self, nom, icon, aide='', chiffre=False, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(28)
        self.setMaximumHeight(30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(tr(aide or nom))
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 0, 6, 0)
        h.setSpacing(5)
        img = QLabel()
        img.setPixmap(icone(icon).pixmap(16, 16))
        h.addWidget(img)
        self.nom = QLabel(tr(nom))
        h.addWidget(self.nom, 1)
        self.chiffre = None
        if chiffre:
            self.chiffre = QLabel('—')
            self.chiffre.setStyleSheet(f"color: {couleurs()['rouge']}; font-weight: bold;")
            h.addWidget(self.chiffre)
        for w in (img, self.nom) + ((self.chiffre,) if self.chiffre else ()):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class Grille(QWidget):
    """Boutons rangés en colonnes selon la largeur du panneau : 1 à 4 colonnes (environ 150 px chacune)."""

    def __init__(self, tuiles, colonnes=None):
        super().__init__()
        self.tuiles = list(tuiles)
        self.fixe = colonnes
        self.g = QGridLayout(self)
        self.g.setContentsMargins(0, 0, 0, 0)
        self.g.setSpacing(4)
        self.n = 0
        self.ranger(colonnes or COLONNES)

    def ranger(self, n):
        n = max(1, n)
        if n == self.n:
            return
        self.n = n
        for t in self.tuiles:
            self.g.removeWidget(t)
        for c in range(4):
            self.g.setColumnStretch(c, 0)
        for i, t in enumerate(self.tuiles):
            self.g.addWidget(t, i // n, i % n)
        for c in range(n):
            self.g.setColumnStretch(c, 1)

    def resizeEvent(self, event):
        if not self.fixe:
            self.ranger(min(4, max(1, event.size().width() // 140)))
        super().resizeEvent(event)


def grille(tuiles, colonnes=None):
    return Grille(tuiles, colonnes)


def titre(texte, numero=None):
    """Titre de section, précédé d'un numéro d'étape dans un rond."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 8, 0, 2)
    h.setSpacing(6)
    if numero:
        n = QLabel(str(numero))
        n.setAlignment(Qt.AlignmentFlag.AlignCenter)
        n.setFixedSize(18, 18)
        c = couleurs()
        n.setStyleSheet(f"background: {c['accent']}; color: {c['accent_texte']}; border-radius: 9px; font-weight: bold; font-size: 11px;")
        h.addWidget(n)
    lab = QLabel(tr(texte))
    lab.setStyleSheet('font-weight: bold;')
    h.addWidget(lab, 1)
    return w

"""Langue de Lumio : français (texte source) ou anglais (fichier i18n/en.json)."""
import json
from pathlib import Path

from qgis.core import QgsSettings

CLE = 'AtlasSante/langue'
LANGUES = [('fr', 'FR'), ('en', 'EN')]
_EN = None
_REV = None
_ECOUTEURS = []


def _charger():
    global _EN, _REV
    if _EN is None:
        _EN = {}
        for path in sorted((Path(__file__).parent / 'i18n').glob('en*.json')):
            try:
                _EN.update(json.loads(path.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                pass
        _REV = {v: k for k, v in _EN.items()}
    return _EN


def langue():
    v = QgsSettings().value(CLE, '')
    if v in ('fr', 'en'):
        return v
    loc = str(QgsSettings().value('locale/userLocale', 'fr') or 'fr')
    return 'fr' if loc.lower().startswith('fr') else 'en'


def tr(s):
    """Texte traduit dans la langue choisie ; tout ce qui n'est pas un texte connu reste tel quel."""
    if not isinstance(s, str) or langue() == 'fr':
        return s
    return _charger().get(s, s)


def trf(modele, *args):
    t = tr(modele)
    args = [tr(a) if isinstance(a, str) else a for a in args]
    try:
        return t.format(*args)
    except (IndexError, KeyError, ValueError):
        return modele.format(*args)


def trl(items):
    return [tr(x) for x in items]


def vers(s, cible):
    """Ramène un texte affiché (FR ou EN) à la langue cible ; None si inconnu."""
    en = _charger()
    fr = s if s in en else _REV.get(s)
    if fr is None:
        return None
    return fr if cible == 'fr' else en.get(fr, fr)


def retraduire(widget):
    """Repasse les textes fixes d'une fenêtre (et de ses enfants) dans la langue choisie."""
    from qgis.PyQt.QtWidgets import (QAbstractButton, QComboBox, QDockWidget, QGroupBox, QLabel, QMenu,
                                     QTableWidget, QWidget, QDoubleSpinBox, QSpinBox)
    cible = langue()

    def conv(t):
        if not t:
            return None
        r = vers(t, cible)
        return r if r is not None and r != t else None

    ws = [widget] + widget.findChildren(QWidget)
    for w in ws:
        for get, put in (('windowTitle', 'setWindowTitle'), ('toolTip', 'setToolTip')):
            r = conv(getattr(w, get)())
            if r:
                getattr(w, put)(r)
        if isinstance(w, (QLabel, QAbstractButton)):
            r = conv(w.text())
            if r:
                w.setText(r)
        if isinstance(w, QGroupBox):
            r = conv(w.title())
            if r:
                w.setTitle(r)
        if isinstance(w, QComboBox):
            for i in range(w.count()):
                r = conv(w.itemText(i))
                if r:
                    w.setItemText(i, r)
        if isinstance(w, (QDoubleSpinBox, QSpinBox)):
            r = conv(w.suffix())
            if r:
                w.setSuffix(r)
        if isinstance(w, QMenu):
            for a in w.actions():
                r = conv(a.text())
                if r:
                    a.setText(r)
        if isinstance(w, QTableWidget):
            for i in range(w.columnCount()):
                it = w.horizontalHeaderItem(i)
                r = it and conv(it.text())
                if r:
                    it.setText(r)


def ecouter(fn):
    _ECOUTEURS.append(fn)


def choisir(code):
    QgsSettings().setValue(CLE, code)
    for fn in list(_ECOUTEURS):
        try:
            fn()
        except RuntimeError:
            _ECOUTEURS.remove(fn)


def selecteur(parent=None):
    """Petit choix FR | EN, synchronisé avec les autres fenêtres de Lumio."""
    from qgis.PyQt.QtWidgets import QComboBox
    combo = QComboBox(parent)
    for code, label in LANGUES:
        combo.addItem(label, code)
    combo.setToolTip('Langue / Language')
    combo.setCurrentIndex(combo.findData(langue()))
    combo.currentIndexChanged.connect(lambda i: choisir(combo.itemData(i)) if combo.itemData(i) != langue() else None)

    def sync():
        i = combo.findData(langue())
        if combo.currentIndex() != i:
            combo.blockSignals(True)
            combo.setCurrentIndex(i)
            combo.blockSignals(False)
    ecouter(sync)
    return combo

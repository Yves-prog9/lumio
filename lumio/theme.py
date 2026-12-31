"""Couleurs de l'interface qui suivent le thème de QGIS (clair ou sombre)."""
from qgis.PyQt.QtWidgets import QApplication


def sombre():
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().window().color().lightness() < 128


def couleurs():
    if sombre():
        return {'rouge': '#ef8a8a', 'vert': '#8fcf7a', 'accent': '#5aa6d8', 'accent_texte': '#0f1e2b',
                'attenue': '#a8b0b8', 'alerte_fond': '#7a3b2e', 'ligne': '#4a525a', 'titre': '#8fb8de',
                'tableau': '#2b3a48', 'legende': '#bbbbbb'}
    return {'rouge': '#a32d2d', 'vert': '#3b6d11', 'accent': '#1d3a55', 'accent_texte': '#ffffff',
            'attenue': '#6b7280', 'alerte_fond': '#f8cbad', 'ligne': '#cfd4da', 'titre': '#1d3a55',
            'tableau': '#e6edf3', 'legende': '#555555'}

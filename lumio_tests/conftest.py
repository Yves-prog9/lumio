# -*- coding: utf-8 -*-
"""Configuration commune de la suite de tests de Lumio.

Deux modes d'exécution :
1. Dans QGIS (module ``qgis`` importable) : les vraies classes QGIS sont utilisées.
2. Hors QGIS (poste de développement, CI) : ``qgis`` et ``osgeo`` sont simulés par
   des classes automatiques (sous-classeables, attributs infinis). Seule la logique
   pure — qui n'appelle pas l'API QGIS au moment du test — est exécutée pour de vrai.

La détection du paquet ``lumio`` se fait dans cet ordre :
  1. variable d'environnement LUMIO_PLUGIN_DIR
  2. dossier parent de ce fichier (tests/ déposé à côté du paquet lumio/)
  3. dossier courant
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))


def _trouver_plugin():
    candidats = [os.environ.get("LUMIO_PLUGIN_DIR", ""),
                 os.path.join(HERE, ".."),
                 os.getcwd()]
    for c in candidats:
        if c and os.path.isfile(os.path.join(c, "lumio", "metadata.txt")):
            return os.path.abspath(c)
    raise RuntimeError(
        "Paquet lumio introuvable. Définissez LUMIO_PLUGIN_DIR vers le dossier "
        "qui contient lumio/metadata.txt.")


PLUGIN_DIR = _trouver_plugin()
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)


def _installer_stubs_qgis():
    """Installe des modules qgis/osgeo factices si QGIS n'est pas disponible."""

    class _MetaStubs(type):
        """Méta-classe : tout attribut manquant renvoie une nouvelle classe-stub.

        Permet à la fois de sous-classer (class MonDialogue(QDialog)) et les
        accès de type QgsWkbTypes.PolygonGeometry au moment de l'import.
        """
        def __getattr__(cls, nom):
            return _stub_class(f"{cls.__name__}.{nom}")

    def _stub_class(nom):
        return _MetaStubs(nom, (object,), {})

    class QgsSettings:
        """Stockage en mémoire : la langue choisie persiste entre les appels."""
        _store = {}

        def value(self, cle, defaut=None):
            return self._store.get(cle, defaut)

        def setValue(self, cle, valeur):
            self._store[cle] = valeur

    def _module(nom):
        mod = types.ModuleType(nom)
        mod.__path__ = []  # se comporte comme un paquet
        mod.__getattr__ = lambda attr, _n=nom: _stub_class(f"{_n}.{attr}")
        sys.modules[nom] = mod
        return mod

    qgis = _module("qgis")
    for sous in ("core", "gui", "PyQt", "PyQt.QtCore", "PyQt.QtGui", "PyQt.QtWidgets", "PyQt.uic"):
        _module(f"qgis.{sous}")
    sys.modules["qgis"].core = sys.modules["qgis.core"]
    sys.modules["qgis"].PyQt = sys.modules["qgis.PyQt"]
    # QgsSettings réel (en mémoire) : la détection de langue de langue.py fonctionne
    sys.modules["qgis.core"].QgsSettings = QgsSettings

    osgeo = _module("osgeo")
    for sous in ("gdal", "ogr", "osr"):
        _module(f"osgeo.{sous}")
    osgeo.gdal = sys.modules["osgeo.gdal"]
    osgeo.ogr = sys.modules["osgeo.ogr"]

    return True


try:
    import qgis  # noqa: F401  (dans QGIS, aucun stub)
    QGIS_REEL = True
except ImportError:
    _installer_stubs_qgis()
    QGIS_REEL = False

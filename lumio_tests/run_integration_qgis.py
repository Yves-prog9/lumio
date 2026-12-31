# -*- coding: utf-8 -*-
"""Lanceur d'intégration Lumio — à exécuter DANS la console Python de QGIS.

Installation : copier le dossier `lumio_tests/` à côté du paquet `lumio/`
(le dossier du plugin qui contient metadata.txt).

Puis, dans QGIS : Extensions > Console Python, et coller :

    exec(open(r'C:\\chemin\\vers\\lumio_tests\\run_integration_qgis.py', encoding='utf-8').read())

Si le paquet lumio/ n'est pas à côté du script, définir d'abord :
    import os ; os.environ['LUMIO_PLUGIN_DIR'] = r'C:\\chemin\\vers\\le\\dossier\\du\\plugin'

Les fonctions test_* de integration/ sont exécutées une par une ;
chaque échec affiche sa trace. Aucune dépendance (ni pytest) nécessaire.
"""
import inspect
import os
import sys
import traceback
from pathlib import Path


def _dossier_script():
    # __file__ n'existe pas quand le script est exec() dans la console QGIS
    if '__file__' in globals():
        return Path(__file__).resolve().parent
    if '__file__' in locals():
        return Path(locals()['__file__']).resolve().parent
    return Path(os.environ.get('LUMIO_TESTS_DIR', os.getcwd()))


def _trouver_plugin(racine):
    env = os.environ.get('LUMIO_PLUGIN_DIR')
    candidats = [env, str(racine.parent), str(racine)]
    for c in candidats:
        if c and os.path.isfile(os.path.join(c, 'lumio', 'metadata.txt')):
            return c
    raise RuntimeError(
        "Paquet lumio introuvable. Définissez LUMIO_PLUGIN_DIR vers le dossier "
        "contenant lumio/metadata.txt, puis relancez.")


def main():
    racine = _dossier_script()
    plugin_dir = _trouver_plugin(racine)
    if plugin_dir not in sys.path:
        sys.path.insert(0, plugin_dir)

    # hors console QGIS (CI, python headless) : initialiser l'application si besoin
    from qgis.core import QgsApplication
    if QgsApplication.instance() is None:
        app = QgsApplication([], False)
        app.initQgis()

    import importlib.util
    modules = []
    for cible in sorted((racine / 'integration').glob('test_*.py')):
        spec = importlib.util.spec_from_file_location('lumio_integration_' + cible.stem, str(cible))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)      # qgis est réel ici : pas de skip
        modules.append(module)
    if not modules:
        raise RuntimeError(f"Aucun test trouvé dans {racine / 'integration'}")

    reussis, echecs = [], []
    for module in modules:
        for nom, fn in inspect.getmembers(module, inspect.isfunction):
            if not nom.startswith('test_'):
                continue
            try:
                fn()
                reussis.append(nom)
                print(f"  OK      {nom}")
            except Exception:
                echecs.append(nom)
                print(f"  ÉCHEC   {nom}")
                traceback.print_exc()
    print(f"\nIntégration Lumio : {len(reussis)} réussis, {len(echecs)} échecs.")
    return len(echecs)


_nb_echecs = main()

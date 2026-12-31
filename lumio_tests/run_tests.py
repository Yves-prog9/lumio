# -*- coding: utf-8 -*-
"""Mini-lanceur de la suite sans pytest :  python run_tests.py"""
import importlib
import importlib.util
import inspect
import re
import sys
import tempfile
import traceback
import types
from pathlib import Path

RACINE = Path(__file__).resolve().parent
sys.path.insert(0, str(RACINE))


class SautTest(Exception):
    pass


# --- mini-stub de pytest (importorskip / raises) -------------------------
_pytest_stub = types.ModuleType("pytest")


def _importorskip(nom):
    try:
        return importlib.import_module(nom)
    except ImportError:
        raise SautTest(f"{nom} non installé")


class _RaisesContext:
    def __init__(self, attendue, match=None):
        self.attendue, self.match = attendue, match

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"{self.attendue.__name__} attendue, rien n'a ete leve")
        if not issubclass(exc_type, self.attendue):
            return False
        if self.match and not re.search(self.match, str(exc)):
            raise AssertionError(f"message {self.match!r} introuvable dans : {exc}")
        return True


_pytest_stub.importorskip = _importorskip
_pytest_stub.raises = lambda exc, match=None: _RaisesContext(exc, match)
sys.modules.setdefault("pytest", _pytest_stub)

try:
    import openpyxl  # noqa: F401
except ImportError:
    sys.modules["openpyxl"] = types.ModuleType("openpyxl")

import conftest  # noqa: F401  E401  (localise lumio, installe les stubs qgis)

DOSSIER = Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE / "tests"
reussis, echecs, ignores = [], [], []


def _importer(chemin):
    nom = "lumio_tests_" + chemin.stem
    spec = importlib.util.spec_from_file_location(nom, str(chemin))
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom] = module
    spec.loader.exec_module(module)
    return module


for fichier in sorted(DOSSIER.glob("test_*.py")):
    try:
        module = _importer(fichier)
    except Exception:
        echecs.append((f"{fichier.name} (import)", traceback.format_exc()))
        continue
    for nom, fn in inspect.getmembers(module, inspect.isfunction):
        if not nom.startswith("test_"):
            continue
        etiquette = f"{fichier.name}::{nom}"
        try:
            kwargs = {}
            if "tmp_path" in inspect.signature(fn).parameters:
                kwargs["tmp_path"] = Path(tempfile.mkdtemp(prefix="lumio_test_"))
            def _xunit(nom):
                cible = getattr(module, nom, None)
                if cible is None:
                    return
                if len(inspect.signature(cible).parameters) >= 1:
                    cible(fn)
                else:
                    cible()
            try:
                _xunit("setup_function")
                fn(**kwargs)
            finally:
                _xunit("teardown_function")
            reussis.append(etiquette)
        except SautTest as saut:
            ignores.append(f"{etiquette} ({saut})")
        except Exception:
            echecs.append((etiquette, traceback.format_exc()))

print(f"\n{len(reussis)} reussis, {len(echecs)} echecs, {len(ignores)} ignores")
for t in ignores:
    print("  IGNORE  ", t)
for t, tb in echecs:
    print("  ECHEC   ", t)
    print("".join("    " + ligne for ligne in tb.splitlines(True)))
sys.exit(1 if echecs else 0)

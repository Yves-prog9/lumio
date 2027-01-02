# -*- coding: utf-8 -*-
"""Tests de lumio.langue : traduction FR/EN à chaud."""
import pytest

from lumio import langue


def setup_function():
    langue.choisir("fr")


def teardown_function():
    langue.choisir("fr")


def test_langue_par_defaut_fr():
    assert langue.langue() == "fr"


def test_tr_renvoie_le_texte_source_en_francais():
    assert langue.tr("Aires de vaccination") == "Aires de vaccination"
    assert langue.tr("Texte qui n'existe pas en.json") == "Texte qui n'existe pas en.json"


def test_traduction_vers_anglais():
    langue.choisir("en")
    assert langue.langue() == "en"
    assert langue.tr("Aires de vaccination") == "Vaccination areas"
    assert langue.tr("Ouvrir le contrôle") == "Open the check"
    assert langue.tr("Connexion GTS…") == "Connect to GTS…"


def test_tr_ignore_les_non_chaines():
    assert langue.tr(None) is None
    assert langue.tr(42) == 42


def test_trf_formate_apres_traduction():
    langue.choisir("en")
    assert langue.trf("Aire redécoupée en {0} équipes selon le microplan", 4) == "Area re-split into 4 teams following the microplan"
    assert langue.trf("Il y a {0} aires et {1} equipes", 3, 7) == "Il y a 3 aires et 7 equipes"


def test_vers_ramene_un_texte_affiche_vers_la_cible():
    langue.choisir("en")
    assert langue.vers("Vaccination areas", "fr") == "Aires de vaccination"
    assert langue.vers("Aires de vaccination", "en") == "Vaccination areas"
    assert langue.vers("Texte totalement inconnu", "fr") is None


def test_en_json_complet_pour_les_cles_utilisees():
    """Chaque clé attendue par l'interface doit exister (régression i18n)."""
    cles = ["Aires de vaccination", "Ouvrir le contrôle", "Sources…", "Lumio — aires de vaccination"]
    langue.choisir("en")
    for c in cles:
        assert langue.tr(c) != c or c == "Sources…"

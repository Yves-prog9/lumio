# -*- coding: utf-8 -*-
"""Tests de lumio.listes : liste « localite -> equipe »."""
from lumio import listes


def test_resolve_team_code_complet_connu():
    codes = {"Kinkondja 001", "Kinkondja 002", "Kinkondja 007"}
    assert listes.resolve_team("Kinkondja 007", codes, "Kinkondja") == "Kinkondja 007"


def test_resolve_team_numero_seul_avec_zeros():
    codes = {"Kinkondja 001", "Kinkondja 007"}
    assert listes.resolve_team("7", codes, "Kinkondja") == "Kinkondja 007"


def test_resolve_team_nouveau_numero_complete_la_largeur():
    codes = {"Kinkondja 001", "Kinkondja 007"}
    assert listes.resolve_team("9", codes, "Kinkondja") == "Kinkondja 009"


def test_resolve_team_texte_inconnu_inchange():
    codes = {"Kinkondja 001"}
    assert listes.resolve_team("mobilisateur", codes, "Kinkondja") == "mobilisateur"


def test_read_list_detecte_localite_et_equipe(tmp_path):
    p = tmp_path / "liste.csv"
    p.write_text("localité,équipe\nKilu,1\nMbuyi,2\n", encoding="utf-8-sig")
    assert listes.read_list(str(p)) == [("", "Kilu", "1"), ("", "Mbuyi", "2")]

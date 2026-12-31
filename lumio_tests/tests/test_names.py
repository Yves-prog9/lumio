# -*- coding: utf-8 -*-
"""Tests de la logique de noms et d'identifiants de lumio.native."""
from lumio import native
from lumio.supervision import key


def test_fix_unique_id_remplace_espaces_et_trime():
    assert native.fix_unique_id("  Kinkondja A ") == "Kinkondja_A"
    assert native.fix_unique_id("Dipeta") == "Dipeta"


def test_build_unique_id_concatene_aire_et_fin_de_code():
    assert native.build_unique_id("Kinkondja", "Kinkondja 007") == "Kinkondja_007"
    assert native.build_unique_id("Kilusonsa", "KILUS0NSA 001") == "Kilusonsa_001"


def test_last3_prend_les_trois_derniers_caracteres():
    assert native.last3("Kinkondja 007") == "007"
    assert native.last3("  abc  ") == "abc"


def test_number_lit_les_entiers_positifs_uniquement():
    assert native.number("1 234") == 1234
    assert native.number("12.0") == 12
    assert native.number("12,5") is None          # pas un entier
    assert native.number("0") is None             # pas strictement positif
    assert native.number("-3") is None
    assert native.number("abc") is None


def test_classify_name_conforme():
    classe, n = native.classify_name("KINKONDJA 001", "Kinkondja")
    assert classe == "conforme"
    assert n == 1


def test_classify_name_variante_zero_confondu_avec_o():
    """KILUS0NSA se lit KILUSONSA grâce à la table CONFUSABLE."""
    classe, _ = native.classify_name("KILUS0NSA 001", "Kilusonsa")
    assert classe == "variante"


def test_classify_name_incoherence_nom_different():
    classe, _ = native.classify_name("MUTSHATSHA 001", "Kilusonsa")
    assert classe == "incoherence"


def test_classify_name_incoherence_si_numero_d_aire_different():
    """« Dipeta 2 » dans airesante mais « DIPETA » dans le code -> 0 (numéros différents)."""
    classe, _ = native.classify_name("DIPETA 001", "Dipeta 2")
    assert classe == "incoherence"


def test_classify_name_variante_simple_faute_de_frappe():
    classe, _ = native.classify_name("KINKONDJA 001", "Kinkondja")
    assert classe == "conforme"
    classe, _ = native.classify_name("KINKONJA 001", "Kinkondja")   # un 'd' manquant
    assert classe == "variante"


def test_name_matches_et_renamed():
    assert native.name_matches("KINKONDJA 001", "Kinkondja")
    assert not native.name_matches("KITWA 001", "Kinkondja")
    # le numéro d'équipe (3 derniers caractères) est toujours conservé
    assert native.renamed("DIPETA X 001", "Dipeta") == "DIPETA DIPETA 001"


def test_key_normalise_accents_casse_espaces():
    assert key("  aire de santé  ") == "AIRE DE SANTE"
    assert key(None) == "NONE"           # str(None) normalisé : comportement documenté par l'usage

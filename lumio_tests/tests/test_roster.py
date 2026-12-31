# -*- coding: utf-8 -*-
"""Tests de lumio.native.read_roster : liste officielle des équipes (CSV/Excel)."""
import pytest

from lumio import native


def test_roster_csv_utf8_virgule(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("airesante,équipes\nKinkondja,4\nDipeta,2\n", encoding="utf-8-sig")
    assert native.read_roster(str(p)) == {"Kinkondja": 4, "Dipeta": 2}


def test_roster_csv_cp1252_point_virgule_et_doublons_sommes(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_bytes("aire;nb équipes\r\nKinkondja;3\r\nKinkondja;1\r\nDipeta;2\r\n".encode("cp1252"))
    assert native.read_roster(str(p)) == {"Kinkondja": 4, "Dipeta": 2}


def test_roster_colonne_numerique_detectee_par_son_contenu(tmp_path):
    """Sans mot « équipe » dans l'en-tête, la colonne des nombres est reconnue à ses valeurs."""
    p = tmp_path / "roster.csv"
    p.write_text("airesante,nb\nKinkondja,4\nDipeta,2\n", encoding="utf-8")
    assert native.read_roster(str(p)) == {"Kinkondja": 4, "Dipeta": 2}


def test_roster_sans_colonne_numerique_leve_une_erreur(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("airesante,commentaires\nKinkondja,ok\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nombre d’équipes introuvable"):
        native.read_roster(str(p))


def test_roster_sans_ligne_exploitable_leve_une_erreur(tmp_path):
    p = tmp_path / "roster.csv"
    p.write_text("airesante,équipes\nKinkondja,\n,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Aucune ligne exploitable"):
        native.read_roster(str(p))


def test_roster_excel_si_openpyxl_disponible(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    p = tmp_path / "roster.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["airesante", "équipes"])
    ws.append(["Kinkondja", 4])
    ws.append(["Dipeta", 2])
    wb.save(str(p))
    assert native.read_roster(str(p)) == {"Kinkondja": 4, "Dipeta": 2}

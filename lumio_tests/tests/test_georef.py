# -*- coding: utf-8 -*-
"""Tests de lumio.georef.solve_affine : moindres carrés, sans appel QGIS."""
import pytest

from lumio import georef

# Transformation connue : X = 100 + 0,5·px + 0,1·py ; Y = 200 - 0,2·px + 0,7·py
A = (100.0, 0.5, 0.1)
B = (200.0, -0.2, 0.7)


def _gcp(px, py):
    x = A[0] + A[1] * px + A[2] * py
    y = B[0] + B[1] * px + B[2] * py
    return (px, py, x, y)


def test_affine_retrouve_les_coefficients_exacts():
    gcps = [_gcp(0, 0), _gcp(100, 0), _gcp(0, 100), _gcp(100, 100), _gcp(50, 25)]
    a, b = georef.solve_affine(gcps)
    for attendu, calcule in zip(A, a):
        assert abs(calcule - attendu) < 1e-9
    for attendu, calcule in zip(B, b):
        assert abs(calcule - attendu) < 1e-9


def test_affine_sur_determine_lisse_le_bruit():
    """8 points dont un bruité : la solution reste proche de la transformation vraie."""
    gcps = [_gcp(px, py) for px, py in
            ((0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75), (75, 25))]
    px, py, x, y = gcps[-1]
    gcps[-1] = (px, py, x + 2.0, y - 2.0)          # petite erreur de pointage
    a, b = georef.solve_affine(gcps)
    assert abs(a[0] - A[0]) < 1.0 and abs(b[0] - B[0]) < 1.0


def test_affine_refuse_moins_de_3_points():
    with pytest.raises(ValueError, match="au moins 3 points"):
        georef.solve_affine([_gcp(0, 0), _gcp(10, 10)])


def test_affine_refuse_les_points_alignes():
    gcps = [_gcp(px, 0.0) for px in (0, 10, 20, 30)]   # tous sur une ligne
    with pytest.raises(ValueError, match="alignés"):
        georef.solve_affine(gcps)

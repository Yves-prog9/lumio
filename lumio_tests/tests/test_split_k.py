# -*- coding: utf-8 -*-
"""Tests de lumio.adapt.split_k : partage d'une aire en equipes de charge proche."""
import pytest

from lumio import adapt


class _Pt:
    """Imite QgsPointXY : coordonnees via methodes."""
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class _Geom:
    """Geometrie minimale : seul centroid() est utilise par split_k (>= 2 morceaux)."""
    def __init__(self, xy):
        self._xy = xy

    def centroid(self):
        xs = [p[0] for p in self._xy]
        ys = [p[1] for p in self._xy]
        x, y = sum(xs) / len(xs), sum(ys) / len(ys)

        class _C:
            def asPoint(self_):
                return _Pt(x, y)
        return _C()


def _item(x, pop):
    xy = [(x - 0.1, -0.1), (x - 0.1, 0.1), (x + 0.1, 0.1), (x + 0.1, -0.1)]
    return {"pop": pop, "xy": xy, "geom": _Geom(xy), "code": f"E{x}"}


def _pops(groupes):
    return sorted(sum(i["pop"] for i in g) for g in groupes)


def test_split_k_partage_equitable_quand_c_est_possible():
    items = [_item(0, 25), _item(1, 25), _item(2, 25), _item(3, 25)]
    groupes = adapt.split_k(items, 2, None)
    assert len(groupes) == 2
    assert _pops(groupes) == [50, 50]


def test_split_k_morceaux_entiers_pas_de_coupe_forcee():
    items = [_item(0, 60), _item(1, 40)]
    groupes = adapt.split_k(items, 2, None)
    assert _pops(groupes) == [40, 60]


def test_split_k_choisit_la_meilleure_coupure_possible():
    items = [_item(0, 30), _item(1, 30), _item(2, 40)]
    groupes = adapt.split_k(items, 2, None)
    assert _pops(groupes) == [40, 60]      # 60|40 mieux que 30|70


def test_split_k_refuse_plus_d_equipes_que_de_morceaux():
    items = [_item(0, 60), _item(1, 40)]
    with pytest.raises(ValueError, match="Pas assez de morceaux"):
        adapt.split_k(items, 3, None)


def test_heavy_pieces_signale_les_morceaux_trop_lourds():
    items = [_item(0, 160), _item(1, 150), _item(2, 50)]
    lourds = adapt.heavy_pieces(items, 100)
    assert set(lourds) == {"E0"}           # > 1,5 x cible ; 150 = 1,5 x 100 : juste assez
    assert abs(lourds["E0"] - 1.6) < 1e-9

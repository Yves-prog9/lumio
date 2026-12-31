# -*- coding: utf-8 -*-
"""Tests d'intégration de Lumio avec un QGIS réel (géométries GEOS, UTM).

Exécution :
  - console Python de QGIS : exec(open('.../run_integration_qgis.py', encoding='utf-8').read())
  - ou, dans un environnement QGIS avec pytest : pytest integration/ -v

Sans QGIS installé, le module entier est ignoré (pytest) ou lève ImportError.
"""
try:
    from qgis.core import (QgsCoordinateReferenceSystem, QgsFeature, QgsFields, QgsGeometry,
                           QgsProject, QgsVectorLayer)
except ImportError:
    import pytest
    pytest.skip("QGIS requis pour les tests d'intégration", allow_module_level=True)

from lumio import native
from lumio import pieces
from lumio import terrain as T

CARRE_A = "Polygon ((0 0, 10 0, 10 10, 0 10, 0 0))"
CARRE_B_ADJ = "Polygon ((10 0, 20 0, 20 10, 10 10, 10 0))"
CARRE_B_OVER = "Polygon ((5 0, 15 0, 15 10, 5 10, 5 0))"
NOEUD_PAPILLON = "Polygon ((0 0, 10 10, 10 0, 0 10, 0 0))"   # auto-intersectant


def _features(wkts):
    """{fid: QgsFeature} avec des identifiants cohérents (scan utilise l'index spatial)."""
    out = {}
    for n, wkt in enumerate(wkts, 1):
        f = QgsFeature()
        f.setId(n)
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        out[n] = f
    return out


def _types(findings):
    return [k[0] for k in findings]


# ---------- topologie : native.scan / find_gaps ----------

def test_deux_carres_adjacents_sans_aucune_anomalie():
    """Une frontière partagée n'est PAS un chevauchement (touches vs intersects)."""
    findings = native.scan(_features([CARRE_A, CARRE_B_ADJ]), {})
    assert not findings, findings


def test_chevauchement_detecte_avec_sa_geometrie():
    findings = native.scan(_features([CARRE_A, CARRE_B_OVER]), {}, tolerance=1.0)
    over = [k for k in findings if k[0] == native.OVER]
    assert len(over) == 1
    assert set(over[0][1:]) == {1, 2}
    assert abs(findings[over[0]].area() - 50.0) < 1e-9     # 5 m x 10 m


def test_chevauchement_sous_la_tolerance_est_ignore():
    findings = native.scan(_features([CARRE_A, CARRE_B_OVER]), {}, tolerance=100.0)
    assert native.OVER not in _types(findings)


def test_contours_identiques_signales():
    findings = native.scan(_features([CARRE_A, CARRE_A]), {})
    assert native.EQUAL in _types(findings)
    assert native.OVER not in _types(findings)


def test_geometrie_invalide_signalee_et_ecartee_des_chevauchements():
    findings = native.scan(_features([NOEUD_PAPILLON, CARRE_B_OVER]), {})
    geom = [k for k in findings if k[0] == native.GEOM]
    assert [k[1] for k in geom] == [1]
    assert native.OVER not in _types(findings)


def test_trou_central_detecte_et_rattache_a_un_voisin():
    """4 carrés autour d'un vide de 100 m² : un trou, une aire voisine."""
    ouest = "Polygon ((0 0, 10 0, 10 30, 0 30, 0 0))"
    est = "Polygon ((20 0, 30 0, 30 30, 20 30, 20 0))"
    nord = "Polygon ((10 20, 20 20, 20 30, 10 30, 10 20))"
    sud = "Polygon ((10 0, 20 0, 20 10, 10 10, 10 0))"
    findings = native.scan(_features([ouest, est, nord, sud]), {})
    trous = [k for k in findings if k[0] == native.GAP]
    assert len(trous) == 1
    voisin = trous[0][1]
    assert voisin in (1, 2, 3, 4)                      # frontières égales : l'un des 4
    assert abs(findings[trous[0]].area() - 100.0) < 1e-9
    assert native.OVER not in _types(findings)         # les 4 se touchent sans se couvrir


def test_trou_inferieur_a_la_tolerance_ignore():
    ouest = "Polygon ((0 0, 10 0, 10 30, 0 30, 0 0))"
    est = "Polygon ((20 0, 30 0, 30 30, 20 30, 20 0))"
    nord = "Polygon ((10 20, 20 20, 20 30, 10 30, 10 20))"
    sud = "Polygon ((10 0, 20 0, 20 10, 10 10, 10 0))"
    findings = native.scan(_features([ouest, est, nord, sud]), {}, tolerance=200.0)
    assert native.GAP not in _types(findings)


# ---------- attributs : native.scan avec mapping complet ----------

def _features_microplan():
    """Deux polygones de l'équipe KINKONDJA 001 (doublons volontaires)."""
    champs = QgsFields()
    for nom in ('zonesante', 'airesante', 'team_code', 'unique_id', 'ea_id_as', 'equipes'):
        champs.append(native.QgsField(nom))
    mapping = {'zs': 'zonesante', 'as': 'airesante', 'tc': 'team_code',
               'id': 'unique_id', 'code': 'ea_id_as', 'eq': 'equipes'}
    out = {}
    for n, wkt in enumerate((CARRE_A, CARRE_B_ADJ), 1):
        f = QgsFeature(champs)
        f.setId(n)
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        f['zonesante'] = 'Lualaba'
        f['airesante'] = 'Kinkondja'
        f['team_code'] = 'KINKONDJA 001'
        f['unique_id'] = 'Kinkondja_001'
        f['ea_id_as'] = '001'
        f['equipes'] = 1
        out[n] = f
    return out, mapping


def test_doublons_team_code_et_unique_id_signales():
    feats, mapping = _features_microplan()
    types_ = _types(native.scan(feats, mapping))
    assert native.REPEAT in types_
    assert native.DUPID in types_
    assert native.CODE not in types_                    # team_code présent : pas de faux positif
    assert native.NAMEAFF not in types_                 # nom d'aire cohérent
    assert native.EADIFF not in types_                  # 001 = fin de unique_id


def test_allow_multi_ne_signale_pas_les_doublons():
    feats, mapping = _features_microplan()
    types_ = _types(native.scan(feats, mapping, allow_multi=True))
    assert native.REPEAT not in types_
    assert native.DUPID not in types_


# ---------- projection : terrain.utm_for / metric_geometries ----------

def _couche_kinkondja():
    """Carré de 0,001° à Kinkondja (Lualaba, RDC) : zone UTM 35 sud attendue."""
    couche = QgsVectorLayer("Polygon?crs=EPSG:4326", "kinkondja", "memory")
    f = QgsFeature(couche.fields())
    f.setGeometry(QgsGeometry.fromWkt(
        "Polygon ((25.70 -8.98, 25.701 -8.98, 25.701 -8.979, 25.70 -8.979, 25.70 -8.98))"))
    couche.dataProvider().addFeature(f)
    couche.updateExtents()
    return couche, next(couche.getFeatures())


def test_utm_for_trouve_la_zone_35_sud():
    couche, _ = _couche_kinkondja()
    utm = T.utm_for(couche)
    assert utm.authid() == "EPSG:32735", utm.authid()
    assert utm.isValid()


def test_metric_geometries_produit_des_metres():
    couche, f = _couche_kinkondja()
    metric, utm = T.metric_geometries(couche, {f.id(): f})
    aire = metric[f.id()].area()
    assert 5000.0 < aire < 20000.0                      # ~12000 m² pour 0,001° à 9° sud


# ---------- helpers géométriques : polygons / parts_of / _shape ----------

def test_parts_of_compte_les_morceaux_d_un_multipolygone():
    multi = QgsGeometry.fromWkt(
        "MultiPolygon (((0 0, 1 0, 1 1, 0 1, 0 0)), ((5 5, 6 5, 6 6, 5 6, 5 5)))")
    assert len(T.parts_of(multi)) == 2


def test_polygons_ignore_les_points_d_une_collection():
    poly = QgsGeometry.fromWkt(CARRE_A)
    point = QgsGeometry.fromWkt("Point (5 5)")
    collection = QgsGeometry.collectGeometry([poly, point])
    parties = native.polygons(collection)
    assert len(parties) == 1
    assert parties[0].area() == 100.0


def test_shape_convertit_en_multipartie_sur_couche_multi():
    couche = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", "m", "memory")
    resultat = pieces._shape(QgsGeometry.fromWkt(CARRE_A), couche)
    assert resultat.isMultipart()
    assert not resultat.isEmpty()


def test_shape_refuse_plusieurs_morceaux_sur_couche_simple():
    couche = QgsVectorLayer("Polygon?crs=EPSG:4326", "s", "memory")
    multi = QgsGeometry.fromWkt(
        "MultiPolygon (((0 0, 1 0, 1 1, 0 1, 0 0)), ((5 5, 6 5, 6 6, 5 6, 5 5)))")
    assert pieces._shape(multi, couche).isEmpty()       # volontairement vide : l'appelant tranche


if __name__ == "__main__":
    print("Utiliser run_integration_qgis.py dans la console Python de QGIS.")

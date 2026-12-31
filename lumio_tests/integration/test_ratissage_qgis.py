# -*- coding: utf-8 -*-
"""Intégration du plan de ratissage avec un QGIS réel (couches mémoire, UTM réel).

Exécution : via run_integration_qgis.py (console Python de QGIS) ou pytest integration/.
"""
try:
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsVectorLayer
except ImportError:
    import pytest
    pytest.skip("QGIS requis pour les tests d'intégration", allow_module_level=True)

from lumio import ratissage as R

# Kinkondja (Lualaba) : repères métriques approchés à 9° sud
LON0, LAT0 = 25.70, -8.98
M_PAR_DEG_LON = 111320.0 * 0.988      # cos(9°) ~ 0,988
M_PAR_DEG_LAT = 110600.0


def _ajouter(couche, x, y, valeurs):
    f = QgsFeature(couche.fields())
    f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    for k, v in valeurs.items():
        f[k] = v
    couche.dataProvider().addFeature(f)


def _couches():
    """GPS : l'équipe KINKONDJA 001 reste 20 min à l'origine. Localités : A sur place,
    B à 300 m (frôlée), C à 2 km (jamais approchée)."""
    gps = QgsVectorLayer("Point?crs=EPSG:4326&field=team_code:string&field=time:string", "gps", "memory")
    for i in range(5):                                   # 0, 5, 10, 15, 20 min immobile
        _ajouter(gps, LON0, LAT0,
                 {'team_code': 'KINKONDJA 001', 'time': f'2026-11-03 08:{i * 5:02d}:00'})

    locs = QgsVectorLayer(
        "Point?crs=EPSG:4326&field=nom:string&field=airesante:string&field=population:integer",
        "localites", "memory")
    _ajouter(locs, LON0, LAT0, {'nom': 'Visitee', 'airesante': 'Kinkondja', 'population': 500})
    _ajouter(locs, LON0 + 300 / M_PAR_DEG_LON, LAT0,
             {'nom': 'Frolee', 'airesante': 'Kinkondja', 'population': 800})
    _ajouter(locs, LON0, LAT0 + 2000 / M_PAR_DEG_LAT,
             {'nom': 'Lointaine', 'airesante': 'Dipeta', 'population': 300})
    return gps, locs


def test_analyser_chaine_complete_utm_reel():
    gps, locs = _couches()
    plan = R.analyser(gps, 'team_code', 'time', locs, 'nom', 'airesante', 'population')
    par_nom = {s['nom']: s for s in plan['localites']}
    assert par_nom['Visitee']['statut'] == 'visitée'
    assert par_nom['Frolee']['statut'] == 'frôlée'
    assert par_nom['Lointaine']['statut'] == 'jamais approchée'
    assert 250 < par_nom['Frolee']['distance'] < 350     # 300 m ± projection
    assert plan['utm'] == 'EPSG:32735'
    assert plan['arrets']['travail'] == 1                # un seul arrêt de travail
    assert plan['total']['a_reprendre'] == 2
    # priorité : Frolee (800 hab) avant Lointaine (300 hab)
    assert [s['nom'] for s in plan['a_reprendre']] == ['Frolee', 'Lointaine']


def test_analyser_sans_positions_gps_leve_une_erreur():
    gps, locs = _couches()
    idx = gps.fields().indexOf('team_code')
    for f in gps.getFeatures():
        gps.dataProvider().changeAttributeValues({f.id(): {idx: ''}})   # équipe vide -> rejetée
    try:
        R.analyser(gps, 'team_code', 'time', locs, 'nom')
    except ValueError as e:
        assert 'position GPS' in str(e)
    else:
        raise AssertionError("une ValueError était attendue")


if __name__ == "__main__":
    print("Utiliser run_integration_qgis.py dans la console Python de QGIS.")


def test_localites_polygones_prises_par_centroide():
    gps, _ = _couches()
    polys = QgsVectorLayer(
        "Polygon?crs=EPSG:4326&field=nom:string&field=airesante:string&field=population:integer",
        "villages", "memory")

    def carre(cx, cy, demi_m):
        dx, dy = demi_m / M_PAR_DEG_LON, demi_m / M_PAR_DEG_LAT
        return (f"Polygon (({cx - dx} {cy - dy}, {cx + dx} {cy - dy}, {cx + dx} {cy + dy}, "
                f"{cx - dx} {cy + dy}, {cx - dx} {cy - dy}))")

    for nom, cx, cy in (('SurPlace', LON0, LAT0), ('Loin', LON0 + 2000 / M_PAR_DEG_LON, LAT0)):
        f = QgsFeature(polys.fields())
        f.setGeometry(QgsGeometry.fromWkt(carre(cx, cy, 50)))
        f['nom'] = nom
        f['airesante'] = 'Kinkondja'
        f['population'] = 100
        polys.dataProvider().addFeature(f)
    plan = R.analyser(gps, 'team_code', 'time', polys, 'nom', 'airesante', 'population')
    par_nom = {s['nom']: s for s in plan['localites']}
    assert par_nom['SurPlace']['statut'] == 'visitée'       # centroïde pile sur l'arrêt
    assert par_nom['Loin']['statut'] == 'jamais approchée'

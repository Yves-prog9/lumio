# -*- coding: utf-8 -*-
"""Création d’une couche GTS avec les vraies classes QGIS, sans connexion réseau."""
try:
    from qgis.core import QgsProject
except ImportError:
    import pytest
    pytest.skip("QGIS requis pour les tests d'intégration", allow_module_level=True)

from lumio import traces as TR
from lumio.gts import row_to_point
from lumio.gts_ui import append_points, new_layer


def test_couche_gts_wgs84_champs_et_geometrie():
    layer = new_layer(42)
    point = row_to_point({
        'id': 9, 'Team_Code': 'KINKONDJA 001', 'GPS_Timestamp_UTC': '2026-11-03T08:15:20Z',
        'Lat': -8.98, 'Lon': 25.70, 'Accuracy': 6.2, 'Speed_mps': 0,
        'Username': 'equipier', 'IMEI': '1234', 'Valid': 1, 'temp_c': 4.2,
    })
    assert append_points(layer, [point]) == 1
    assert layer.isValid() and layer.crs().authid() == 'EPSG:4326'
    assert layer.featureCount() == 1
    assert layer.name() == 'GTS – round 42'
    feature = next(layer.getFeatures())
    assert feature['team_code'] == 'KINKONDJA 001'
    assert feature['gps_time'] == '2026-11-03T08:15:20Z'
    assert feature['temp_c'] == 4.2
    assert abs(feature.geometry().asPoint().x() - 25.70) < 1e-9
    assert abs(feature.geometry().asPoint().y() + 8.98) < 1e-9
    assert TR.guess_fields(layer) == ('team_code', 'gps_time')
    assert TR.guess_temp(layer) == 'temp_c'

    QgsProject.instance().addMapLayer(layer)
    assert QgsProject.instance().mapLayer(layer.id()) == layer
    QgsProject.instance().removeMapLayer(layer.id())


if __name__ == '__main__':
    print("Utiliser run_integration_qgis.py dans la console Python de QGIS.")

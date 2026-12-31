# -*- coding: utf-8 -*-
"""Tests de lumio.traces : lecture des traces GPS et temps d'arrêt."""
from datetime import datetime, timedelta

from lumio import traces


def _piste(base, pas_min=5, n=4, x=0.0, y=0.0):
    """Positions immobiles toutes les pas_min minutes à partir de base."""
    return [(base + timedelta(minutes=pas_min * i), x, y) for i in range(n)]


def test_to_float_accepte_virgule_et_rejette_le_reste():
    assert traces.to_float("12,5") == 12.5
    assert traces.to_float("-3.5") == -3.5
    assert traces.to_float("abc") is None
    assert traces.to_float(None) is None
    assert traces.to_float("nan") is None          # non fini
    assert traces.to_float("inf") is None


def test_to_datetime_parse_les_formats_usuels():
    assert traces.to_datetime("2026-11-03 08:30:00") == datetime(2026, 11, 3, 8, 30)
    assert traces.to_datetime("2026-11-03T08:30") == datetime(2026, 11, 3, 8, 30)
    assert traces.to_datetime("03/11/2026 08:30") == datetime(2026, 11, 3, 8, 30)
    assert traces.to_datetime(datetime(2026, 11, 3, 8, 30)) == datetime(2026, 11, 3, 8, 30)
    assert traces.to_datetime(None) is None
    assert traces.to_datetime("NULL") is None
    assert traces.to_datetime("3 novembre") is None


def test_stops_of_recoit_un_arret_long():
    base = datetime(2026, 11, 3, 8, 0)
    arrets = traces.stops_of(_piste(base, pas_min=5, n=4))   # 15 min immobile
    assert len(arrets) == 1
    assert arrets[0]["min"] == 15.0
    assert arrets[0]["x"] == 0.0 and arrets[0]["y"] == 0.0
    assert arrets[0]["day"] == base.date()


def test_stops_of_duree_minimale_incluse():
    base = datetime(2026, 11, 3, 8, 0)
    assert len(traces.stops_of([(base, 0.0, 0.0), (base + timedelta(minutes=10), 0.0, 0.0)])) == 1


def test_stops_of_ignore_les_arrets_trop_courts():
    base = datetime(2026, 11, 3, 8, 0)
    assert traces.stops_of([(base, 0.0, 0.0), (base + timedelta(minutes=5), 0.0, 0.0)]) == []


def test_stops_of_trou_de_signal_coupe_l_arret():
    base = datetime(2026, 11, 3, 8, 0)
    piste = [(base, 0.0, 0.0), (base + timedelta(minutes=30), 0.0, 0.0)]
    assert traces.stops_of(piste) == []


def test_stops_of_deplacement_coupe_l_arret():
    base = datetime(2026, 11, 3, 8, 0)
    piste = _piste(base, n=4) + _piste(base + timedelta(minutes=20), n=4, x=500.0, y=0.0)
    arrets = traces.stops_of(piste)
    assert len(arrets) == 2
    assert {a["x"] for a in arrets} == {0.0, 500.0}


def test_bande_decoupe_les_plages_de_temperature():
    assert traces.bande(1.9) == 0
    assert traces.bande(2.0) == 1 and traces.bande(8.0) == 1
    assert traces.bande(8.1) == 2 and traces.bande(25.0) == 2
    assert traces.bande(25.1) == 3


def test_temperatures_chaine_du_froid():
    base = datetime(2026, 11, 3, 8, 0)
    vals = [6.0, 6.0, 6.0, 26.0, 26.0, 26.0]
    piste = [(base + timedelta(minutes=5 * i), 0.0, 0.0, v) for i, v in enumerate(vals)]
    res = traces.temperatures({"E1": piste})
    t = res["teams"]["E1"]
    assert t["mins"][3] == 12.0        # 5 + 5 + 2 (poids du dernier point)
    assert t["longest_hot"] == 12.0
    assert t["max"] == 26.0
    assert t["n"] == 6
    assert t["hottest_day"] == base.date()


def test_temperatures_ignore_les_mesures_aberrantes():
    base = datetime(2026, 11, 3, 8, 0)
    piste = [(base + timedelta(minutes=10 * i), 0.0, 0.0, v)
             for i, v in enumerate((5.0, 150.0, 6.0))]
    res = traces.temperatures({"E1": piste})
    assert res["aberrant"] == 1       # une mesure aberrante comptee
    t = res["teams"]["E1"]
    assert t["n"] == 2
    assert t["max"] == 6.0

# -*- coding: utf-8 -*-
"""Tests du cœur pur de lumio.ratissage (aucun appel QGIS)."""
from lumio import ratissage as R


def _loc(fid, nom, x, y, pop=0, aire='Kinkondja'):
    return {'fid': fid, 'nom': nom, 'aire': aire, 'x': x, 'y': y, 'pop': pop}


def test_localite_visitee_si_arret_dans_le_rayon():
    stops = [('KINKONDJA 001', 0.0, 0.0, 20.0)]
    res = R.statuts_localites(stops, [_loc(1, 'Kilu', 50.0, 0.0, 300)])
    assert res[0]['statut'] == 'visitée'
    assert res[0]['equipes'] == ['KINKONDJA 001']
    assert res[0]['minutes'] == 20.0
    assert res[0]['distance'] == 50


def test_arret_dans_une_cellule_voisine_de_la_grille():
    """Localité et arrêt de part et d'autre d'une frontière de cellule : détection quand même."""
    stops = [('E1', 95.0, 0.0, 15.0)]
    res = R.statuts_localites(stops, [_loc(1, 'Mbuyi', 100.0, 0.0, 0)])
    assert res[0]['statut'] == 'visitée'
    assert res[0]['distance'] == 5


def test_localite_frolee_puis_jamais_approchee():
    stops = [('E1', 0.0, 0.0, 20.0)]
    res = R.statuts_localites(stops, [_loc(1, 'Frolee', 300.0, 0.0),
                                      _loc(2, 'Loin', 2000.0, 0.0)])
    assert res[0]['statut'] == 'frôlée'
    assert res[0]['equipes'] == [] and res[0]['minutes'] == 0.0
    assert res[0]['distance'] == 300
    assert res[1]['statut'] == 'jamais approchée'


def test_aucun_arret_du_tout():
    res = R.statuts_localites([], [_loc(1, 'Isolee', 0.0, 0.0)])
    assert res[0]['statut'] == 'jamais approchée'
    assert res[0]['distance'] is None


def test_minutes_et_equipes_cumulees_dans_le_rayon():
    stops = [('E1', 0.0, 0.0, 20.0), ('E2', 30.0, 0.0, 15.0), ('E3', 5000.0, 0.0, 60.0)]
    res = R.statuts_localites(stops, [_loc(1, 'Kilu', 0.0, 0.0)])
    assert res[0]['equipes'] == ['E1', 'E2']
    assert res[0]['minutes'] == 35.0          # E3 est trop loin : exclue


def test_plan_trie_par_population_et_prioritise():
    statuts = R.statuts_localites([], [
        _loc(1, 'Petit', 0, 0, pop=100),
        _loc(2, 'Grand', 0, 0, pop=900),
        _loc(3, 'SansPop', 0, 0, pop=0)])
    plan = R.plan_ratissage(statuts)
    assert [s['nom'] for s in plan['a_reprendre']] == ['Grand', 'Petit', 'SansPop']
    assert [s['priorite'] for s in plan['a_reprendre']] == [1, 2, 3]
    assert plan['total'] == {'localites': 3, 'a_reprendre': 3, 'pop_restante': 1000}


def test_bilan_par_aire():
    stops = [('E1', 0.0, 0.0, 20.0)]
    statuts = R.statuts_localites(stops, [
        _loc(1, 'Visitee', 0, 0, 500, aire='Kinkondja'),
        _loc(2, 'AReprendre', 3000, 0, 700, aire='Kinkondja'),
        _loc(3, 'AutreAire', 3000, 0, 200, aire='Dipeta')])
    plan = R.plan_ratissage(statuts)
    k = plan['par_aire']['Kinkondja']
    assert k == {'total': 2, 'visitees': 1, 'a_reprendre': 1, 'pop_restante': 700}
    assert plan['par_aire']['Dipeta']['a_reprendre'] == 1
    assert plan['total']['a_reprendre'] == 2


def test_export_csv_excel_compatible(tmp_path):
    statuts = R.statuts_localites([], [_loc(1, 'Kilu', 0, 0, 400)])
    plan = R.plan_ratissage(statuts)
    chemin = R.export_csv(plan, str(tmp_path / 'ratissage.csv'))
    brut = open(chemin, 'rb').read()
    assert brut.startswith(b'\xef\xbb\xbf')                    # BOM utf-8-sig pour Excel
    texte = brut.decode('utf-8-sig')
    lignes = texte.strip().split('\n')
    assert lignes[0].startswith('priorite;aire;localite;population')
    assert lignes[1].split(';')[:5] == ['1', 'Kinkondja', 'Kilu', '400', 'jamais approchée']

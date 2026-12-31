"""Plan de ratissage : localités à reprendre, priorisées, d'après les traces GPS.

Principe : une localité est « visitée » si au moins un arrêt de travail d'une équipe
(détection identique à Traces GPS : immobile ≤ 50 m pendant ≥ 10 min, hors bases
communes) se trouve à moins de RAYON_VISITE mètres d'elle. Les localités non
visitées sont triées par population décroissante pour préparer la journée de
ratissage ; les distances au plus proche arrêt distinguent les localités « frôlées »
(faciles à reprendre) des localités « jamais approchées ».

Le cœur (statuts, tri, agrégation, CSV) est du calcul pur, sans appel QGIS.
`analyser()` enchaîne la lecture des couches et la projection UTM.

Usage minimal (console Python de QGIS, après avoir choisi les couches) :

    from lumio import ratissage as R
    plan = R.analyser(gps_layer, 'team_code', 'time', localites, 'nom', 'airesante', 'population')
    R.export_csv(plan, '/chemin/ratissage.csv')
"""
import csv
import math
from collections import defaultdict
from pathlib import Path

from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject

from . import terrain as T
from . import traces as TR
from .langue import tr

RAYON_VISITE = 100.0    # m : un arrêt de travail à moins de 100 m de la localité = visitée
RAYON_FROLE = 500.0     # m : au-delà, la localité n'a jamais été approchée


# ---------- cœur pur (aucune dépendance QGIS) ----------

def _cellule(x, y, taille):
    return int(x // taille), int(y // taille)


def statuts_localites(stops, localites, rayon=RAYON_VISITE, frole=RAYON_FROLE):
    """Statut de visite de chaque localité, sans QGIS.

    stops : itérable de (équipe, x, y, minutes) en mètres (arrêts de travail uniquement).
    localites : itérable de dicts {fid, nom, aire, x, y, pop} dans le même système métrique.

    Retourne la liste des localités enrichies : statut ('visitée', 'frôlée',
    'jamais approchée'), equipes (codes ayant travaillé dans le rayon), minutes
    cumulées dans le rayon, distance au plus proche arrêt (None si aucun arrêt).
    """
    # Cellules de la taille du rayon « frôlée » : tout arrêt à moins de `frole` mètres
    # est forcément dans une des 9 cellules voisines (|delta| <= frole => écart <= 1 cellule).
    # Au-delà, la distance affichée est indicative (None possible) : le statut reste exact.
    taille = max(rayon, frole)
    grille = defaultdict(list)
    for team, x, y, minutes in stops:
        grille[_cellule(x, y, taille)].append((team, x, y, minutes))
    out = []
    for loc in localites:
        cx, cy = _cellule(loc['x'], loc['y'], taille)
        equipes, minutes, proche = set(), 0.0, None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for team, sx, sy, smin in grille.get((cx + dx, cy + dy), ()):
                    d = math.hypot(loc['x'] - sx, loc['y'] - sy)
                    proche = d if proche is None else min(proche, d)
                    if d <= rayon:
                        equipes.add(team)
                        minutes += smin
        statut = 'visitée' if equipes else ('frôlée' if proche is not None and proche <= frole
                                            else 'jamais approchée')
        out.append({**loc, 'statut': statut, 'equipes': sorted(equipes),
                    'minutes': round(minutes, 1), 'distance': round(proche) if proche is not None else None})
    return out


def plan_ratissage(statuts):
    """Plan de ratissage : localités à reprendre triées par population décroissante,
    et bilan par aire de santé. Entrée : sortie de statuts_localites()."""
    a_reprendre = sorted((s for s in statuts if s['statut'] != 'visitée'),
                         key=lambda s: (-(s['pop'] or 0), T.nkey(s['nom'])))
    for rang, s in enumerate(a_reprendre, 1):
        s['priorite'] = rang
    par_aire = {}
    for s in statuts:
        aire = s['aire'] or tr('(aire indéterminée)')
        b = par_aire.setdefault(aire, {'total': 0, 'visitees': 0, 'a_reprendre': 0, 'pop_restante': 0})
        b['total'] += 1
        if s['statut'] == 'visitée':
            b['visitees'] += 1
        else:
            b['a_reprendre'] += 1
            b['pop_restante'] += s['pop'] or 0
    return {'localites': list(statuts), 'a_reprendre': a_reprendre, 'par_aire': par_aire,
            'total': {'localites': len(statuts), 'a_reprendre': len(a_reprendre),
                      'pop_restante': sum(s['pop'] or 0 for s in a_reprendre)}}


def export_csv(plan, path):
    """Liste de ratissage en CSV (utf-8-sig, lisible dans Excel), triée par priorité."""
    with Path(path).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(['priorite', 'aire', 'localite', 'population', 'statut',
                    'distance_arret_le_plus_proche_m', 'equipes_dans_le_rayon', 'minutes_dans_le_rayon'])
        for s in plan['a_reprendre']:
            w.writerow([s['priorite'], s['aire'], s['nom'], s['pop'] or '', s['statut'],
                        s['distance'] if s['distance'] is not None else '',
                        ', '.join(s['equipes']), s['minutes']])
    return str(path)


# ---------- lecture des couches (QGIS réel) ----------

def arrets_de_travail(points, f_team, f_time, utm, tick=lambda: None):
    """Arrêts de travail par équipe (hors bases communes), dans l'UTM de la zone.

    Retourne ([(nom d'équipe, x, y, minutes)], nombre d'arrêts écartés comme base)."""
    tracks, names, _ = TR.read_positions(points, f_team, f_time, utm, tick)
    if not tracks:
        raise ValueError(tr('Aucune position GPS utilisable (équipe, heure et position).'))
    stops = {k: TR.stops_of(v) for k, v in tracks.items()}
    chaudes = TR.bases(stops)
    arrets, n_base = [], 0
    for k, ss in stops.items():
        nom = names.get(k, k)
        for s in ss:
            if _cellule(s['x'], s['y'], TR.CELLULE_BASE) in chaudes:
                n_base += 1
                continue
            arrets.append((nom, s['x'], s['y'], s['min']))
    return arrets, n_base


def lire_localites(localites, f_name, f_area=None, f_pop=None, utm=None):
    """Localités en mètres : [{fid, nom, aire, x, y, pop}]. pop vaut 0 si absente ou illisible."""
    utm = utm or T.utm_for(localites)
    xform = QgsCoordinateTransform(localites.crs(), utm, QgsProject.instance())
    out = []
    for f in localites.getFeatures():
        g = f.geometry()
        if g.isEmpty():
            continue
        # points (simples ou multi) ; les polygones de villages sont pris par leur centroïde
        if g.type() == 0:
            p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
        else:
            p = g.centroid().asPoint()
        p = xform.transform(QgsPointXY(p))
        pop = T.num(f[f_pop]) if f_pop else None
        out.append({'fid': f.id(), 'nom': str(f[f_name] or '').strip(),
                    'aire': str(f[f_area] or '').strip() if f_area else '',
                    'x': p.x(), 'y': p.y(), 'pop': pop or 0})
    if not out:
        raise ValueError(tr('Aucune localité lisible dans la couche choisie.'))
    return out, utm


def analyser(points, f_team, f_time, localites, f_name, f_area=None, f_pop=None,
             rayon=RAYON_VISITE, frole=RAYON_FROLE, tick=lambda: None):
    """Chaîne complète : positions GPS + localités → plan de ratissage.

    points : couche des positions GPS ; localites : couche de points des localités.
    f_team/f_time : champs équipe et horodatage des positions ; f_name/f_area/f_pop :
    champs nom, aire de santé (facultatif) et population (facultatif) des localités.
    Le plan contient aussi 'utm' (authid) et 'arrets' (statistiques de lecture)."""
    _, utm = lire_localites(localites, f_name, f_area, f_pop)
    arrets, n_base = arrets_de_travail(points, f_team, f_time, utm, tick)
    locs, _ = lire_localites(localites, f_name, f_area, f_pop, utm)
    statuts = statuts_localites(arrets, locs, rayon, frole)
    plan = plan_ratissage(statuts)
    plan['utm'] = utm.authid()
    plan['arrets'] = {'travail': len(arrets), 'base_exclus': n_base}
    return plan

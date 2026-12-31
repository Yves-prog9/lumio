"""Traces GPS des équipes → quelle équipe a vraiment travaillé dans chaque polygone.

Les polygones ne sont jamais redessinés : chaque morceau (polygone d'une aire de vaccination multipartie) garde sa
forme. On compte seulement le temps d'arrêt de chaque équipe dans chaque morceau, puis on propose de rattacher le
morceau à l'équipe qui y a réellement travaillé. Le résultat est à vérifier par l'IT avant d'être appliqué.
"""
import math
from collections import defaultdict
from datetime import datetime

from qgis.core import (QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsSpatialIndex)
from qgis.PyQt.QtCore import QDateTime

from . import terrain as T
from .langue import tr
from .supervision import key, value

RAYON_ARRET = 50.0      # m : une équipe « arrêtée » reste dans ce rayon
DUREE_ARRET = 10.0      # min : durée minimale d'un arrêt
TROU_MAX = 15.0         # min : au-delà, deux positions ne font pas partie du même arrêt
MARGE = 50.0            # m : marge autour des polygones (erreur GPS)
BASE_EQUIPES = 4        # équipes différentes arrêtées au même endroit → point de départ commun, ignoré
CELLULE_BASE = 100.0    # m
VISITE_MIN = 10.0       # min : en dessous, le polygone est « non visité »
PART_EQUIPE = 0.60      # part du temps pour attribuer un polygone à une équipe
PART_COMMUN = 0.30      # deux équipes au-dessus de cette part → travail en commun

STATUTS = ['confirmé', 'autre équipe', 'autre aire', 'travail en commun', 'indécis', 'non visité']
TIME_HINTS = ('submitted', 'time', 'date', 'heure', 'horodat', 'timestamp', 'created', 'recorded')
TEAM_HINTS = ('team_code', 'teamcode', 'team', 'equipe', 'équipe', 'code_equipe')


def guess_fields(layer):
    """Champ équipe et champ heure les plus probables d'une couche de points."""
    names = layer.fields().names()
    low = {n: n.lower() for n in names}
    team = next((n for h in TEAM_HINTS for n in names if low[n] == h), None) or \
        next((n for h in TEAM_HINTS for n in names if h in low[n]), None)
    time = None
    for h in TIME_HINTS:
        cands = [n for n in names if h in low[n] and 'upload' not in low[n]]
        if cands:
            time = cands[0]
            break
    return team, time


def guess_temp(layer):
    names = layer.fields().names()
    for n in names:
        if n.lower() in ('temp_c', 'temperature_c', 'temp', 'temperature_celsius'):
            return n
    for n in names:
        if 'temp' in n.lower() and 'templ' not in n.lower():
            f = next(layer.getFeatures(), None)
            try:
                float(str(f[n]).replace(',', '.'))
                return n
            except (TypeError, ValueError):
                continue
    return None


def to_float(v):
    try:
        x = float(str(v).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def to_datetime(v):
    if v is None:
        return None
    if isinstance(v, QDateTime):
        return v.toPyDateTime() if v.isValid() else None
    if isinstance(v, datetime):
        return v
    s = str(v).strip()
    if not s or s.upper() == 'NULL':
        return None
    s = s.replace('T', ' ')[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%Y/%m/%d %H:%M:%S'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def read_positions(points, f_team, f_time, utm, tick=lambda: None, f_temp=None):
    """{équipe normalisée: [(datetime, x, y)]} en mètres, sans doublons ; et {clé: code tel qu'écrit}."""
    xform = QgsCoordinateTransform(points.crs(), utm, QgsProject.instance())
    by, names, skipped = defaultdict(set), {}, 0
    for i, f in enumerate(points.getFeatures()):
        if i % 2000 == 0:
            tick()
        code = f[f_team]
        t = to_datetime(f[f_time])
        g = f.geometry()
        if code in (None, '') or str(code).strip() in ('', 'NULL') or t is None or g is None or g.isEmpty():
            skipped += 1
            continue
        try:
            p = xform.transform(g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0])
        except Exception:
            skipped += 1
            continue
        k = T.nkey(code)
        names.setdefault(k, str(code).strip())
        by[k].add((t, round(p.x(), 1), round(p.y(), 1), to_float(f[f_temp]) if f_temp else None))
    return {k: sorted(v) for k, v in by.items()}, names, skipped


def stops_of(track, radius=RAYON_ARRET, minutes=DUREE_ARRET, gap=TROU_MAX):
    """Arrêts d'une trace : positions successives qui restent dans `radius` m pendant au moins `minutes`."""
    out, i, n = [], 0, len(track)
    while i < n:
        t0, x0, y0 = track[i][:3]
        j = i + 1
        while j < n and math.hypot(track[j][1] - x0, track[j][2] - y0) <= radius \
                and (track[j][0] - track[j - 1][0]).total_seconds() <= gap * 60:
            j += 1
        dur = (track[j - 1][0] - t0).total_seconds() / 60
        if dur >= minutes:
            xs = [p[1] for p in track[i:j]]
            ys = [p[2] for p in track[i:j]]
            out.append({'x': sum(xs) / len(xs), 'y': sum(ys) / len(ys), 'min': dur, 'day': t0.date()})
            i = j
        else:
            i += 1
    return out


def bases(stops_by_team, size=CELLULE_BASE, teams_min=BASE_EQUIPES):
    """Points de départ communs : cellules où au moins `teams_min` équipes différentes commencent ou finissent
    leur journée (premier ou dernier arrêt du jour). Les arrêts dans ces cellules ne comptent pas comme travail."""
    cells = defaultdict(set)
    for team, stops in stops_by_team.items():
        by_day = defaultdict(list)
        for s in stops:
            by_day[s['day']].append(s)
        for day, ss in by_day.items():
            for s in (ss[0], ss[-1]):
                cells[(int(s['x'] // size), int(s['y'] // size))].add(team)
    hot = set()
    for (cx, cy) in list(cells):
        around = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                around |= cells.get((cx + dx, cy + dy), set())
        if len(around) >= teams_min:
            hot.add((cx, cy))
    return hot


def analyse(layer, data, mapping, points, f_team, f_time, tick=lambda: None, radius=RAYON_ARRET,
            minutes=DUREE_ARRET, f_temp=None):
    """Analyse complète. Retourne {'pieces': [...], 'stats': {...}}.
    Chaque morceau : fid, index du morceau, aire, équipe actuelle, équipe GPS, part, minutes, jours, statut."""
    feats = {fid: f for fid, f in data.items() if f.hasGeometry() and not f.geometry().isEmpty()}
    metric, utm = T.metric_geometries(layer, feats)
    if not metric:
        raise ValueError(tr('Aucune géométrie valide dans cette aire.'))
    tracks, names, skipped = read_positions(points, f_team, f_time, utm, tick, f_temp)
    if not tracks:
        raise ValueError(tr('Aucune position GPS utilisable (équipe, heure et position).'))
    layer_codes = {}
    pieces, index = [], QgsSpatialIndex()
    for fid, g in metric.items():
        code = value(feats[fid], mapping, 'tc')
        aire = value(feats[fid], mapping, 'as')
        layer_codes[T.nkey(code)] = (code, key(aire))
        for n, p in enumerate(T.parts_of(g)):
            pid = len(pieces)
            buf = p.buffer(MARGE, 6)
            pieces.append({'fid': fid, 'part': n, 'aire': aire, 'code': code, 'g': p, 'buf': buf, 'work': defaultdict(float),
                           'days': defaultdict(set)})
            index.addFeature(pid, buf.boundingBox())
    stops = {}
    for k, tr_ in tracks.items():
        tick()
        stops[k] = stops_of(tr_, radius, minutes)
    hot = bases(stops)
    n_stops = n_base = n_out = 0
    team_info = {}
    for k, tr_ in tracks.items():
        by_day = defaultdict(list)
        for t, *_ in tr_:
            by_day[t.date()].append(t)
        team_info[k] = {'name': names.get(k, k), 'days': {d: (min(v), max(v), len(v)) for d, v in by_day.items()},
                        'own': 0.0, 'same_area': 0.0, 'other_area': 0.0, 'outside': 0.0, 'base': 0.0,
                        'work_by_day': defaultdict(float)}
    for k, ss in stops.items():
        info = team_info[k]
        for s in ss:
            n_stops += 1
            if (int(s['x'] // CELLULE_BASE), int(s['y'] // CELLULE_BASE)) in hot:
                n_base += 1
                info['base'] += s['min']
                continue
            info['work_by_day'][s['day']] += s['min']
            pt = QgsGeometry.fromPointXY(QgsPointXY(s['x'], s['y']))
            cands = [pid for pid in index.intersects(pt.boundingBox()) if pieces[pid]['buf'].contains(pt)]
            if not cands:
                n_out += 1
                info['outside'] += s['min']
                continue
            pid = min(cands, key=lambda c: (pieces[c]['g'].distance(pt), -pieces[c]['g'].area()))
            pieces[pid]['work'][k] += s['min']
            pieces[pid]['days'][k].add(s['day'])
            if T.nkey(pieces[pid]['code']) == k:
                info['own'] += s['min']
            elif same_area(k, pieces[pid], layer_codes, names):
                info['same_area'] += s['min']
            else:
                info['other_area'] += s['min']
    out = []
    for p in pieces:
        w = p['work']
        tot = sum(w.values())
        cur = T.nkey(p['code'])
        row = {'fid': p['fid'], 'part': p['part'], 'aire': p['aire'], 'code': p['code'], 'gps': None, 'share': 0.0,
               'minutes': tot, 'days': 0, 'statut': 'non visité', 'others': '', 'work': dict(w),
               'area_m2': p['g'].area(), 'own_days': sorted(p['days'].get(cur, set())),
               'any_days': sorted(set().union(*p['days'].values())) if p['days'] else []}
        if tot >= VISITE_MIN:
            top = sorted(w.items(), key=lambda kv: -kv[1])
            k1, m1 = top[0]
            s1 = m1 / tot
            s2 = top[1][1] / tot if len(top) > 1 else 0.0
            gps_code = layer_codes.get(k1, (names.get(k1, k1), None))[0]
            row.update(gps=gps_code, share=s1, days=len(p['days'][k1]),
                       others=', '.join(f'{names.get(k, k)[-3:]} {v:.0f} min' for k, v in top[1:4]))
            if s1 >= PART_EQUIPE:
                if k1 == cur:
                    row['statut'] = 'confirmé'
                elif same_area(k1, p, layer_codes, names):
                    row['statut'] = 'autre équipe'
                else:
                    row['statut'] = 'autre aire'
            elif s2 >= PART_COMMUN:
                row['statut'] = 'travail en commun'
            else:
                row['statut'] = 'indécis'
        out.append(row)
    stats = {'teams': len(tracks), 'positions': sum(len(v) for v in tracks.values()), 'skipped': skipped,
             'stops': n_stops, 'base': n_base, 'outside': n_out, 'bases': len(hot)}
    for s in STATUTS:
        stats[s] = sum(1 for r in out if r['statut'] == s)
    temp = temperatures(tracks) if f_temp else None
    all_days = sorted({d for i in team_info.values() for d in i['days']})
    return {'pieces': out, 'stats': stats, 'utm': utm, 'teams': team_info, 'all_days': all_days,
            'piece_area': [p['g'].area() for p in pieces], 'temp': temp}


def _plain(text):
    import re
    import unicodedata
    t = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().upper()
    return re.sub(r'\s+', ' ', re.sub(r'[^A-Z0-9 ]', ' ', t)).strip()


def same_area(k, piece, layer_codes, names):
    """L'équipe GPS est-elle de la même aire de santé que le morceau ?"""
    if k in layer_codes:
        return layer_codes[k][1] == key(piece['aire'])
    # équipe absente de la couche : le code contient-il le nom de l'aire juste avant son numéro ?
    import re
    a = _plain(piece['aire'])
    return bool(a) and re.search(r'(^| )' + re.escape(a) + r' \d+$', _plain(names.get(k, ''))) is not None


# ---------- température (chaîne du froid) ----------
TEMP_MIN, TEMP_MAX = -30.0, 60.0          # au-delà : mesure aberrante, ignorée
BANDES = [('< 2 °C', None, 2.0), ('2–8 °C', 2.0, 8.0), ('8–25 °C', 8.0, 25.0), ('> 25 °C', 25.0, None)]


def bande(v):
    if v < 2:
        return 0
    if v <= 8:
        return 1
    if v <= 25:
        return 2
    return 3


def temperatures(tracks, cap=10.0):
    """Par équipe : temps passé dans chaque plage (chaque mesure vaut le temps jusqu'à la suivante, 10 min au plus),
    maximum, plus long épisode au-dessus de 25 °C ; et la température par heure de la journée."""
    teams, by_hour, aberr = {}, defaultdict(list), 0
    for k, tr_ in tracks.items():
        pts = [(p[0], p[3]) for p in tr_ if p[3] is not None]
        ok = [(t, v) for t, v in pts if TEMP_MIN <= v <= TEMP_MAX]
        aberr += len(pts) - len(ok)
        if not ok:
            continue
        mins = [0.0] * 4
        hot_day = defaultdict(float)
        run = best = 0.0
        for i, (t, v) in enumerate(ok):
            w = min((ok[i + 1][0] - t).total_seconds() / 60, cap) if i + 1 < len(ok) else 2.0
            b = bande(v)
            mins[b] += w
            by_hour[t.hour].append(v)
            if b == 3:
                run += w
                hot_day[t.date()] += w
                best = max(best, run)
            else:
                run = 0.0
        teams[k] = {'mins': mins, 'max': max(v for _, v in ok), 'longest_hot': best,
                    'hottest_day': max(hot_day, key=hot_day.get) if hot_day else None, 'n': len(ok)}
    hours = {}
    for h, vs in by_hour.items():
        vs.sort()
        hours[h] = (vs[len(vs) // 2], vs[min(len(vs) - 1, int(0.9 * len(vs)))], sum(1 for v in vs if v > 25) / len(vs))
    return {'teams': teams, 'hours': hours, 'aberrant': aberr}

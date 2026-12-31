"""« Adapter au microplan » : redécoupe UNE aire de santé en N équipes de charge proche.

Méthode (testée sur Kinkondja, novembre 2026) :
1. la population de chaque morceau d'habitat vient du raster GRID3 (chaque pixel compté au prorata) ;
2. un morceau qui dépasse 1,25 fois la part d'une équipe est coupé en deux (puis recoupé si besoin) ;
3. l'aire est coupée en deux groupes de population proportionnelle au nombre d'équipes de chaque côté,
   puis chaque moitié de la même façon, jusqu'à une zone par équipe. Chaque coupe est une ligne droite
   (deux équipes ne se mélangent jamais), tracée en travers de la longueur du groupe, de préférence dans
   un espace vide ; sinon elle traverse le village au point d'équilibre ;
4. une équipe garde son code si au moins 20 % de sa population reste dans sa nouvelle zone.
Rien n'est écrit ici : le module renvoie une proposition que le panneau affiche puis applique."""
import math

from qgis.core import (QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle,
                       QgsSpatialIndex)

from . import terrain as T
from .langue import tr, trf, trl

TOL = 0.08          # écart toléré sur la part de population à chaque coupe dans le vide
GROS = 1.25         # un morceau au-delà de 1,25 part d'équipe est coupé avant le découpage
GARDE = 0.20        # part de population à garder pour conserver son code
ANGLES = [math.radians(a) for a in range(0, 180, 10)]


class Cells:
    """Pixels du raster autour de l'aire, en mètres, avec leur population."""

    def __init__(self, raster, utm, area_metric):
        self.geoms, self.vals = [], []
        self.index = QgsSpatialIndex()
        to_r = QgsCoordinateTransform(utm, raster.crs(), QgsProject.instance())
        to_m = QgsCoordinateTransform(raster.crs(), utm, QgsProject.instance())
        box = QgsGeometry.fromRect(area_metric.boundingBox().buffered(200))
        box.transform(to_r)
        prov = raster.dataProvider()
        full = raster.extent()
        rx, ry = raster.rasterUnitsPerPixelX(), raster.rasterUnitsPerPixelY()
        bb = box.boundingBox().intersect(full)
        if bb.isEmpty():
            return
        c0 = math.floor((bb.xMinimum() - full.xMinimum()) / rx)
        c1 = math.ceil((bb.xMaximum() - full.xMinimum()) / rx)
        r0 = math.floor((full.yMaximum() - bb.yMaximum()) / ry)
        r1 = math.ceil((full.yMaximum() - bb.yMinimum()) / ry)
        ext = QgsRectangle(full.xMinimum() + c0 * rx, full.yMaximum() - r1 * ry,
                           full.xMinimum() + c1 * rx, full.yMaximum() - r0 * ry)
        cols, rows = max(c1 - c0, 1), max(r1 - r0, 1)
        block = prov.block(1, ext, cols, rows)
        near = QgsGeometry(area_metric).buffer(100, 2)
        for r in range(rows):
            for c in range(cols):
                if block.isNoData(r, c):
                    continue
                v = block.value(r, c)
                if v is None or v != v or v <= 0:
                    continue
                cell = QgsGeometry.fromRect(QgsRectangle(ext.xMinimum() + c * rx, ext.yMaximum() - (r + 1) * ry,
                                                         ext.xMinimum() + (c + 1) * rx, ext.yMaximum() - r * ry))
                cell.transform(to_m)
                if not cell.intersects(near):
                    continue
                i = len(self.geoms)
                self.geoms.append(cell)
                self.vals.append(v)
                self.index.addFeature(i, cell.boundingBox())

    def pop(self, geom):
        total = 0.0
        for i in self.index.intersects(geom.boundingBox()):
            cell = self.geoms[i]
            if cell.intersects(geom):
                total += self.vals[i] * cell.intersection(geom).area() / cell.area()
        return total


def vertices(g):
    return [(p.x(), p.y()) for p in g.vertices()]


def span(item, ux, uy):
    vs = [x * ux + y * uy for x, y in item['xy']]
    return min(vs), max(vs)




def make(geom, cells, src, code, cut=False):
    return {'geom': geom, 'pop': cells.pop(geom), 'src': src, 'code': code, 'cut': cut, 'xy': vertices(geom)}


def long_axis(geom):
    """Direction de la plus grande longueur (rectangle orienté minimal)."""
    res = geom.orientedMinimumBoundingBox()
    box = res[0]
    pts = [QgsPointXY(p) for p in box.vertices()][:4]
    e1 = (pts[1].x() - pts[0].x(), pts[1].y() - pts[0].y())
    e2 = (pts[2].x() - pts[1].x(), pts[2].y() - pts[1].y())
    e = e1 if math.hypot(*e1) >= math.hypot(*e2) else e2
    n = math.hypot(*e) or 1.0
    return e[0] / n, e[1] / n






def heavy_pieces(items, target):
    """Morceaux qui pèsent à eux seuls plus d'une fois et demie la charge d'une équipe : ils ne peuvent pas être
    équilibrés sans être découpés, ce que Lumio ne fait pas (la forme des polygones est respectée)."""
    out = {}
    for i in items:
        if target > 0 and i['pop'] > 1.5 * target:
            out[i['code']] = max(out.get(i['code'], 0), i['pop'] / target)
    return out


def main_direction(items):
    W = [max(i['pop'], 1e-6) for i in items]
    P = [i['geom'].centroid().asPoint() for i in items]
    sw = sum(W)
    mx = sum(w * p.x() for w, p in zip(W, P)) / sw
    my = sum(w * p.y() for w, p in zip(W, P)) / sw
    sxx = sum(w * (p.x() - mx) ** 2 for w, p in zip(W, P))
    syy = sum(w * (p.y() - my) ** 2 for w, p in zip(W, P))
    sxy = sum(w * (p.x() - mx) * (p.y() - my) for w, p in zip(W, P))
    return 0.5 * math.atan2(2 * sxy, sxx - syy), (mx, my)






def snap_together(layer, utm, geoms):
    """Dans le système de la couche, accroche les zones les unes aux autres (sommets partagés ajoutés des deux côtés)
    pour qu'aucun écart d'arrondi n'apparaisse après reprojection, puis retire les trous fins."""
    from qgis.analysis import QgsGeometrySnapperSingleSource
    from qgis.core import QgsFeature, QgsField, QgsVectorLayer
    from qgis.PyQt.QtCore import QVariant
    crs = layer.crs()
    src = QgsVectorLayer(f'MultiPolygon?crs={crs.authid()}', 'zones', 'memory')
    dst = QgsVectorLayer(f'MultiPolygon?crs={crs.authid()}', 'zones', 'memory')
    for lyr in (src, dst):
        lyr.dataProvider().addAttributes([QgsField('n', QVariant.Int)])
        lyr.updateFields()
    feats = []
    for i, g in enumerate(geoms):
        f = QgsFeature(src.fields())
        gg = QgsGeometry(g)
        if not gg.isMultipart():
            gg.convertToMultiType()
        f.setGeometry(gg)
        f.setAttributes([i])
        feats.append(f)
    src.dataProvider().addFeatures(feats)
    from qgis.core import QgsFeedback
    QgsGeometrySnapperSingleSource.run(src, dst.dataProvider(), 1e-7 if crs.isGeographic() else 0.01, QgsFeedback())
    out = {f['n']: f.geometry() for f in dst.getFeatures()}
    to_m = QgsCoordinateTransform(crs, utm, QgsProject.instance())
    result = []
    for i, g0 in enumerate(geoms):
        g = out.get(i, g0)
        if not g.isGeosValid():
            g = QgsGeometry.collectGeometry(T.parts_of(g.makeValid()))
        gm = QgsGeometry(g)
        gm.transform(to_m)
        clean = T.remove_thin_holes(g, gm)
        result.append(clean if not clean.isEmpty() and clean.isGeosValid() else g)
    return result


def clean_union(geoms):
    """Contour de l'aire : union des morceaux, sans les fentes."""
    un = QgsGeometry.unaryUnion(geoms)
    parts = []
    for p in T.parts_of(un):
        rings = p.asPolygon()
        keep = [rings[0]] + [r for r in rings[1:] if not T.thin(QgsGeometry.fromPolygonXY([r]))]
        parts.append(QgsGeometry.fromPolygonXY(keep))
    return QgsGeometry.unaryUnion(parts)




# ---------- à partir de l'existant ----------

def split_k(items, k, cells):
    """Partage les morceaux d'une équipe en k tronçons successifs le long de sa plus grande longueur, de population
    proche. Chaque coupe se cale sur l'espace vide le plus proche du point d'équilibre (à ±10 % près). Un morceau
    n'est coupé que s'il pèse à lui seul plus d'un tronçon (gros village)."""
    tot = sum(i['pop'] for i in items) or 1e-9
    share = tot / k
    items = list(items)
    if len(items) > 1:
        main, _ = main_direction(items)
    else:
        main = math.atan2(*reversed(long_axis(items[0]['geom'])))
    ux, uy = math.cos(main), math.sin(main)
    iv = [span(i, ux, uy) for i in items]
    order = sorted(range(len(items)), key=lambda j: (iv[j][0] + iv[j][1]) / 2)
    if len(order) < k:
        raise ValueError(tr('Pas assez de morceaux pour faire autant d’équipes.'))
    pops = [items[j]['pop'] for j in order]
    cum = [0.0]
    for p in pops:
        cum.append(cum[-1] + p)
    ends = [max(iv[order[n]][1] for n in range(s)) for s in range(1, len(order) + 1)]
    starts = [min(iv[order[n]][0] for n in range(s, len(order))) for s in range(len(order))]
    cuts, prev = [], 0
    for q in range(1, k):
        goal = tot * q / k
        lo = prev + 1
        hi = len(order) - (k - q)
        cands = [s for s in range(lo, hi + 1) if abs(cum[s] - goal) <= 0.15 * share]
        if cands:
            s = max(cands, key=lambda s: (starts[s] - ends[s - 1] if s < len(order) else 0, -abs(cum[s] - goal)))
        else:
            s = min(range(lo, hi + 1), key=lambda s: abs(cum[s] - goal))
        cuts.append(s)
        prev = s
    bounds = [0] + cuts + [len(order)]
    return [[items[order[n]] for n in range(bounds[i], bounds[i + 1])] for i in range(k)]




def propose_existing(layer, fids, codes, n_teams, raster, cible=None, balance=True, limit=0.30):
    """Proposition qui part du découpage existant : seules les équipes nécessaires changent.
    Plus d'équipes : on partage l'équipe la plus chargée (morceaux entiers). Moins d'équipes : on fusionne la moins
    chargée avec sa voisine la plus proche. Équilibrage facultatif : quelques morceaux en bordure passent à la voisine."""
    feats = {f.id(): f for f in layer.getFeatures() if f.id() in set(fids)}
    metric, utm = T.metric_geometries(layer, feats)
    if not metric:
        raise ValueError(tr('Aucune géométrie valide dans cette aire.'))
    cells = Cells(raster, utm, clean_union(list(metric.values())))
    if not cells.geoms:
        raise ValueError(tr('Le raster de population ne couvre pas cette aire.'))
    teams = {}
    for fid, g in metric.items():
        lparts = T.parts_of(feats[fid].geometry())
        for p, lp in zip(T.parts_of(g), lparts):
            it = make(p, cells, fid, codes[fid])
            it['lgeom'] = lp
            teams.setdefault(codes[fid], []).append(it)
    before = {c: sum(i['pop'] for i in v) for c, v in teams.items()}
    total = sum(before.values())
    if total <= 0:
        raise ValueError(tr('Le raster ne donne aucune population dans cette aire.'))
    target = total / n_teams
    pop = lambda its: sum(i['pop'] for i in its)
    geom_of = lambda its: QgsGeometry.unaryUnion([i['geom'] for i in its])
    changed, log, newn = set(), [], 0
    if n_teams > len(teams):
        extra = {c: 1 for c in teams}
        for _ in range(n_teams - len(teams)):
            free = [k for k in teams if extra[k] < len(teams[k])]
            if not free:
                raise ValueError(trf('Les équipes n’ont pas assez de morceaux pour faire {0} équipes sans couper de polygone.', n_teams))
            c = max(free, key=lambda k: pop(teams[k]) / extra[k])
            extra[c] += 1
        for c in sorted(teams):
            k = extra[c]
            if k == 1:
                continue
            groups = split_k(teams[c], k, cells)
            groups.sort(key=lambda g: -sum(i['pop'] for i in g if i['code'] == c))
            teams[c] = groups[0]
            changed.add(c)
            for g in groups[1:]:
                newn += 1
                new = f'__nouvelle_{newn}'
                teams[new] = g
                changed.add(new)
            log.append(trf('{0} partagée en {1}', c[-3:], k))
    while len(teams) > n_teams:
        c = min(teams, key=lambda k: pop(teams[k]))
        gc = geom_of(teams[c])
        k = min((x for x in teams if x != c), key=lambda x: (gc.distance(geom_of(teams[x])), pop(teams[x])))
        keep, drop = (k, c) if pop(teams[k]) >= pop(teams[c]) else (c, k)
        teams[keep] = teams[keep] + teams[drop]
        del teams[drop]
        changed.add(keep)
        changed.discard(drop)
        log.append(trf('{0} fusionnée dans {1}', drop[-3:], keep[-3:]))
    moved = 0
    if balance:
        for _ in range(300):
            loads = {c: pop(v) for c, v in teams.items()}
            hulls = {c: geom_of(v) for c, v in teams.items()}
            best = None
            for a_ in sorted(loads, key=lambda c: -abs(loads[c] - target)):
                if abs(loads[a_] - target) <= limit * target / 2:
                    continue
                for b_ in teams:
                    if b_ == a_:
                        continue
                    if hulls[a_].distance(hulls[b_]) > 500:
                        continue
                    donor, taker = (a_, b_) if loads[a_] > loads[b_] else (b_, a_)
                    if len(teams[donor]) < 2:
                        continue
                    for it in teams[donor]:
                        d = it['geom'].distance(hulls[taker])
                        if d > 300:
                            continue
                        before_gap = max(abs(loads[donor] - target), abs(loads[taker] - target))
                        after_gap = max(abs(loads[donor] - it['pop'] - target), abs(loads[taker] + it['pop'] - target))
                        gain = before_gap - after_gap
                        if gain > 0.02 * target and (best is None or (gain, -d) > best[0]):
                            best = ((gain, -d), it, donor, taker)
                if best:
                    break
            if not best:
                break
            _, it, donor, taker = best
            teams[donor].remove(it)
            teams[taker].append(it)
            changed |= {donor, taker}
            moved += 1
    back = QgsCoordinateTransform(utm, layer.crs(), QgsProject.instance())
    out, any_cut = [], False
    for c, its in teams.items():
        p = pop(its)
        old = None if c.startswith('__nouvelle_') else c
        if c not in changed:
            fid = next(f for f in fids if codes[f] == c)
            out.append({'geometry': QgsGeometry(feats[fid].geometry()), 'pop': p, 'old': old, 'kept': 1.0, 'src': fid,
                        'cut': False, 'area_m2': geom_of(its).area(), 'cible': (cible * p / total) if cible else None,
                        'same': True})
            continue
        parts = []
        for i in its:
            if 'lgeom' in i:
                parts.append(QgsGeometry(i['lgeom']))
            else:
                g = QgsGeometry(i['geom'])
                g.transform(back)
                parts.append(g)
                any_cut = True
        geom = QgsGeometry.unaryUnion(parts)
        if not geom.isGeosValid():
            geom = geom.makeValid()
        geom = QgsGeometry.collectGeometry(T.parts_of(geom))
        kept = (sum(i['pop'] for i in its if i['code'] == old) / p) if old and p else 0.0
        main = max(its, key=lambda i: i['pop'])['src']
        out.append({'geometry': geom, 'pop': p, 'old': old, 'kept': kept, 'src': main,
                    'cut': any(i['cut'] for i in its), 'area_m2': geom_of(its).area(),
                    'cible': (cible * p / total) if cible else None, 'same': False})
    if any_cut:
        for t, g in zip(out, snap_together(layer, utm, [t['geometry'] for t in out])):
            if not t['same']:
                t['geometry'] = g
    removed = [c for c in sorted(set(codes.values())) if c not in teams]
    return {'teams': out, 'removed': removed, 'before': before, 'total': total, 'utm': utm,
            'log': log, 'moved': moved, 'unchanged': sum(1 for t in out if t['same']),
            'heavy': heavy_pieces([i for v in teams.values() for i in v], target)}

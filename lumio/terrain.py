"""Contrôles de terrain de Lumio : fentes, équipes entremêlées, équipes étalées,
rivières, charge de travail (microplan de la zone + population GRID3) et superficie.

Les calculs se font sur des géométries projetées en mètres (UTM de la zone).
Rien n'est modifié ici : les fonctions renvoient des listes ; le panneau décide quoi corriger."""
import csv
import io
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry,
                       QgsProject, QgsRectangle, QgsSpatialIndex, QgsWkbTypes)
from .langue import tr, trf, trl

FENTE_LARGEUR = 1.0      # m : un trou plus étroit que ça (surface / périmètre) est une fente
FENTE_SURFACE = 50.0     # m² : un trou plus petit que ça est aussi traité comme une fente
ECART_VOISINS = 0.5      # m : deux équipes voisines séparées par moins que ça ont une fente entre elles
MELANGE = 0.10           # part de l'enveloppe de la plus petite équipe couverte par l'autre
RAYON_LOCALITE = 1500.0  # m : un morceau plus loin que ça de toute localité reçoit la densité d'un hameau


# ---------- outils ----------

def nkey(text):
    """Clé de comparaison : sans accents, sans casse, sans espaces ni ponctuation."""
    t = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub('[^a-z0-9]', '', t)


def utm_for(layer):
    """Système UTM (WGS84) de la zone couverte par la couche."""
    ext = layer.extent()
    to_geo = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), QgsProject.instance())
    centre = to_geo.transform(ext.center())
    zone = int((centre.x() + 180) // 6) + 1
    return QgsCoordinateReferenceSystem(f'EPSG:{32600 + zone if centre.y() >= 0 else 32700 + zone}')


def metric_geometries(layer, features):
    """{fid: géométrie en mètres} pour les entités valides."""
    utm = utm_for(layer)
    xform = QgsCoordinateTransform(layer.crs(), utm, QgsProject.instance())
    out = {}
    for fid, f in features.items():
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            continue
        g.transform(xform)
        out[fid] = g
    return out, utm


def parts_of(geom):
    return [p for p in geom.asGeometryCollection() if p.type() == QgsWkbTypes.PolygonGeometry and not p.isEmpty()]


def thin(ring_geom):
    a = ring_geom.area()
    return a < FENTE_SURFACE or a / max(ring_geom.length(), 1e-9) < FENTE_LARGEUR


def teams(features, mapping, value):
    """Regroupe les entités par équipe : {(aire, code): [fid,…]}. Le code est unique_id, sinon team_code, sinon l'entité."""
    out = defaultdict(list)
    for fid, f in features.items():
        aire = value(f, mapping, 'as') if 'as' in mapping else ''
        code = (value(f, mapping, 'id') if 'id' in mapping else '') or (value(f, mapping, 'tc') if 'tc' in mapping else '') or f'#{fid}'
        out[(str(aire or ''), str(code))].append(fid)
    return dict(out)


# ---------- 1. fentes ----------

def find_slits(metric):
    """Fentes dans une même équipe (trous très fins) et entre deux équipes voisines (écart de moins de 50 cm).
    Retourne [(type, fid, autre fid ou None, surface m²)]."""
    found = []
    for fid, g in metric.items():
        n, area = 0, 0.0
        for p in parts_of(g):
            for ring in p.asPolygon()[1:]:
                h = QgsGeometry.fromPolygonXY([ring])
                if thin(h):
                    n += 1
                    area += h.area()
        if n:
            found.append(('interne', fid, None, area))
    index = QgsSpatialIndex()
    boxes = {}
    for fid, g in metric.items():
        r = g.boundingBox()
        r.grow(ECART_VOISINS)
        boxes[fid] = r
        index.addFeature(fid, r)
    for fid, g in metric.items():
        for other in index.intersects(boxes[fid]):
            if other <= fid:
                continue
            d = g.distance(metric[other])
            if 0 < d < ECART_VOISINS:
                found.append(('entre équipes', fid, other, 0.0))
    return found


def remove_thin_holes(geom_layer_crs, geom_metric):
    """Retire les trous fins d'une géométrie (dans le système de la couche). Les vrais trous sont gardés."""
    keep_parts = []
    for p_l, p_m in zip(parts_of(geom_layer_crs), parts_of(geom_metric)):
        rings_l = p_l.asPolygon()
        rings_m = p_m.asPolygon()
        kept = [rings_l[0]] + [rl for rl, rm in zip(rings_l[1:], rings_m[1:]) if not thin(QgsGeometry.fromPolygonXY([rm]))]
        keep_parts.append(QgsGeometry.fromPolygonXY(kept))
    return QgsGeometry.collectGeometry(keep_parts)


def close_gap(a, b, neighbours, width=ECART_VOISINS):
    """Bande vide de moins de `width` mètres entre deux équipes voisines (géométries en mètres).
    Elle est prise seulement là où les deux équipes se font face, et jamais sur une troisième équipe."""
    pair = QgsGeometry.unaryUnion([a, b])
    closed = pair.buffer(width, 4).buffer(-width, 4)
    sliver = closed.difference(pair)
    if sliver.isEmpty():
        return QgsGeometry()
    sliver = sliver.intersection(a.buffer(width * 1.5, 4)).intersection(b.buffer(width * 1.5, 4))
    for n in neighbours:
        if not sliver.isEmpty() and sliver.boundingBox().intersects(n.boundingBox()):
            sliver = sliver.difference(n)
    keep = [p for p in parts_of(sliver) if p.area() > 0 and p.area() / max(p.length(), 1e-9) < width]
    return QgsGeometry.unaryUnion(keep) if keep else QgsGeometry()


# ---------- 2. équipes entremêlées ----------

def find_mixed(metric, groups):
    """Paires d'équipes d'une même aire dont les zones s'emboîtent (enveloppes convexes qui se recouvrent de plus de 10 %)."""
    by_area = defaultdict(list)
    for (aire, code), fids in groups.items():
        gs = [metric[f] for f in fids if f in metric]
        if gs:
            by_area[aire].append((code, fids, QgsGeometry.unaryUnion(gs).convexHull()))
    found = []
    for aire, items in by_area.items():
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i][2], items[j][2]
                if not a.boundingBox().intersects(b.boundingBox()):
                    continue
                small = min(a.area(), b.area())
                if small <= 0:
                    continue
                share = a.intersection(b).area() / small
                if share > MELANGE:
                    found.append((aire, items[i][0], items[j][0], items[i][1] + items[j][1], share))
    return found


# ---------- 3. équipe trop étalée ----------

def largest_gap(parts):
    """Plus grand écart à franchir pour relier tous les morceaux (arbre couvrant minimal), en mètres."""
    n = len(parts)
    if n < 2:
        return 0.0
    inside, best = {0}, {j: parts[0].distance(parts[j]) for j in range(1, n)}
    worst = 0.0
    while best:
        j = min(best, key=best.get)
        worst = max(worst, best.pop(j))
        inside.add(j)
        for k in best:
            d = parts[j].distance(parts[k])
            if d < best[k]:
                best[k] = d
    return worst


def find_spread(metric, groups, limit_m):
    """Équipes dont une partie est à plus de `limit_m` du reste de l'équipe."""
    found = []
    for (aire, code), fids in groups.items():
        parts = [p for f in fids if f in metric for p in parts_of(metric[f])]
        gap = largest_gap(parts)
        if gap > limit_m:
            found.append((aire, code, fids, gap))
    return found


# ---------- 4. rivière ----------

def find_river_crossings(metric, groups, rivers_metric):
    """Équipes qui ont des morceaux des deux côtés d'un cours d'eau.
    rivers_metric : liste de géométries linéaires (ou polygonales) en mètres."""
    if not rivers_metric:
        return []
    index = QgsSpatialIndex()
    for i, r in enumerate(rivers_metric):
        index.addFeature(i, r.boundingBox())
    found = []
    for (aire, code), fids in groups.items():
        parts = [p for f in fids if f in metric for p in parts_of(metric[f])]
        if len(parts) < 2:
            continue
        hull = QgsGeometry.unaryUnion(parts).convexHull()
        near = [rivers_metric[i] for i in index.intersects(hull.boundingBox()) if rivers_metric[i].intersects(hull)]
        if not near:
            continue
        cut = hull.difference(QgsGeometry.unaryUnion([r.buffer(1.0, 4) for r in near]))
        sides = 0
        for piece in parts_of(cut):
            if any(piece.intersects(p) for p in parts):
                sides += 1
        if sides >= 2:
            found.append((aire, code, fids, sides))
    return found


# ---------- 5. charge de travail ----------

def read_rows(path, sheet=None):
    """Toutes les lignes d'un CSV ou des feuilles d'un Excel : {nom de feuille: [[cellules]]}."""
    path = str(path)
    if path.lower().endswith(('.xlsx', '.xlsm')):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
        except ImportError:
            from osgeo import gdal, ogr
            gdal.SetConfigOption('OGR_XLSX_HEADERS', 'DISABLE')
            gdal.SetConfigOption('OGR_XLSX_FIELD_TYPES', 'AUTO')
            try:
                ds = ogr.Open(path)
                if ds is None:
                    raise ValueError(tr('Fichier Excel illisible.'))
                out = {}
                for i in range(ds.GetLayerCount()):
                    lyr = ds.GetLayer(i)
                    out[lyr.GetName()] = [[f.GetField(k) for k in range(f.GetFieldCount())] for f in lyr]
                return out
            finally:
                gdal.SetConfigOption('OGR_XLSX_HEADERS', None)
    raw = Path(path).read_bytes()
    for enc in ('utf-8-sig', 'cp1252'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    return {Path(path).stem: list(csv.reader(io.StringIO(text), dialect))}


def num(cell):
    if cell is None:
        return None
    try:
        return float(str(cell).replace(' ', '').replace(' ', '').replace(',', '.'))
    except ValueError:
        return None


def read_microplan(path):
    """Lit le microplan de la zone : cherche, dans chaque feuille, une ligne d'en-têtes avec l'aire de santé et la cible.
    Retourne {aire: {'cible': x, 'equipes': n ou None, 'population': p ou None}}."""
    for name, rows in read_rows(path).items():
        for r, row in enumerate(rows[:40]):
            heads = [nkey(c) for c in row]
            def col(*names):
                return next((i for i, h in enumerate(heads) if h and any(h == n or (len(n) > 3 and h.startswith(n)) for n in names)), None)
            a = col('as', 'airesante', 'aire', 'airedesante')
            c = col('cible')
            if a is None or c is None:
                continue
            e = col('equipe', 'equipes')
            p = col('pop', 'population')
            plan = {}
            for row2 in rows[r + 1:]:
                aire = str(row2[a] or '').strip() if a < len(row2) else ''
                if nkey(aire) in ('zs', 'total', 'totalzs', 'totalgeneral'):
                    break
                cible = num(row2[c]) if aire and c < len(row2) else None
                if cible is None:
                    continue
                plan[aire] = {'cible': cible,
                              'equipes': num(row2[e]) if e is not None and e < len(row2) else None,
                              'population': num(row2[p]) if p is not None and p < len(row2) else None}
            if plan:
                return plan
    raise ValueError(tr('Aucune colonne « AS » et « CIBLE » trouvée dans le microplan.'))


def read_population_table(path):
    """Fichier de population GRID3 par localité (aire de santé, localité, population, surface facultative).
    Retourne ({(clé aire, clé localité): population}, densité d'un hameau en hab/m² ou None)."""
    best = None
    for name, rows in read_rows(path).items():
        for r, row in enumerate(rows[:10]):
            heads = [nkey(c) for c in row]
            a = next((i for i, h in enumerate(heads) if h in ('airesante', 'aire', 'as', 'airedesante')), None)
            l = next((i for i, h in enumerate(heads) if h in ('localite', 'localites', 'nomlocalite', 'settlementname', 'nom')), None)
            p = next((i for i, h in enumerate(heads) if h.startswith('population') or h == 'pop'), None)
            if None in (a, l, p):
                continue
            s = next((i for i, h in enumerate(heads) if h in ('area', 'superficie', 'surface')), None)
            t = next((i for i, h in enumerate(heads) if h in ('extenttype', 'type')), None)
            best = (rows[r + 1:], a, l, p, s, t)
            break
        if best:
            break
    if not best:
        raise ValueError(tr('Colonnes « airesante », « localite » et « population… » introuvables dans le fichier de population.'))
    rows, a, l, p, s, t = best
    pop = defaultdict(float)
    dens = []
    for row in rows:
        if max(a, l, p) >= len(row):
            continue
        v = num(row[p])
        if v is None:
            continue
        pop[(nkey(row[a]), nkey(row[l]))] += v
        if s is not None and s < len(row) and num(row[s]):
            if t is None or 'hamlet' in nkey(row[t]) or 'hameau' in nkey(row[t]):
                dens.append(v / num(row[s]))
    dens.sort()
    return dict(pop), (dens[len(dens) // 2] if dens else None)


def weights_from_raster(raster, layer, features):
    """Population par entité : somme des pixels du raster, chaque pixel compté au prorata de la part qu'il occupe."""
    provider = raster.dataProvider()
    xform = QgsCoordinateTransform(layer.crs(), raster.crs(), QgsProject.instance())
    rx, ry = raster.rasterUnitsPerPixelX(), raster.rasterUnitsPerPixelY()
    full = raster.extent()
    nodata = provider.sourceNoDataValue(1) if provider.sourceHasNoDataValue(1) else None
    out = {}
    for fid, f in features.items():
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            out[fid] = 0.0
            continue
        g.transform(xform)
        box = g.boundingBox().intersect(full)
        if box.isEmpty():
            out[fid] = 0.0
            continue
        c0 = math.floor((box.xMinimum() - full.xMinimum()) / rx)
        c1 = math.ceil((box.xMaximum() - full.xMinimum()) / rx)
        r0 = math.floor((full.yMaximum() - box.yMaximum()) / ry)
        r1 = math.ceil((full.yMaximum() - box.yMinimum()) / ry)
        ext = QgsRectangle(full.xMinimum() + c0 * rx, full.yMaximum() - r1 * ry, full.xMinimum() + c1 * rx, full.yMaximum() - r0 * ry)
        cols, rows = max(c1 - c0, 1), max(r1 - r0, 1)
        block = provider.block(1, ext, cols, rows)
        total = 0.0
        for r in range(rows):
            for c in range(cols):
                if hasattr(block, 'isNoData') and block.isNoData(r, c):
                    continue
                v = block.value(r, c)
                if v is None or (nodata is not None and v == nodata) or v != v or v <= 0:
                    continue
                cell = QgsRectangle(ext.xMinimum() + c * rx, ext.yMaximum() - (r + 1) * ry,
                                    ext.xMinimum() + (c + 1) * rx, ext.yMaximum() - r * ry)
                cg = QgsGeometry.fromRect(cell)
                if not cg.intersects(g):
                    continue
                share = cg.intersection(g).area() / cg.area()
                total += v * share
        out[fid] = total
    return out


def weights_from_localities(metric, features, mapping, value, points, table, hamlet_density):
    """Population par entité à partir des points des localités et du fichier de population GRID3.
    Chaque morceau reçoit la population de la localité la plus proche de la même aire, au prorata de sa surface ;
    un morceau à plus de 1,5 km de toute localité reçoit la densité d'un hameau.
    points : [(clé aire, clé localité, QgsGeometry point en mètres)]."""
    pop_pt = {}
    count = defaultdict(int)
    for k_a, k_l, _ in points:
        count[(k_a, k_l)] += 1
    for i, (k_a, k_l, _) in enumerate(points):
        pop_pt[i] = table.get((k_a, k_l), 0.0) / count[(k_a, k_l)]
    by_area = defaultdict(list)
    for i, (k_a, _, g) in enumerate(points):
        by_area[k_a].append((i, g))
    pieces = []
    for fid, g in metric.items():
        k_a = nkey(value(features[fid], mapping, 'as')) if 'as' in mapping else ''
        for p in parts_of(g):
            cands = by_area.get(k_a) or [(i, gg) for i, (_, _, gg) in enumerate(points)]
            if not cands:
                pieces.append((fid, p.area(), None))
                continue
            i, d = min(((i, gg.distance(p)) for i, gg in cands), key=lambda t: t[1])
            pieces.append((fid, p.area(), i if d <= RAYON_LOCALITE else None))
    area_of = defaultdict(float)
    for fid, a, i in pieces:
        if i is not None:
            area_of[i] += a
    out = defaultdict(float)
    for fid, a, i in pieces:
        if i is not None:
            out[fid] += pop_pt[i] * a / area_of[i]
        elif hamlet_density:
            out[fid] += a * hamlet_density
    # localités sans aucun morceau proche : leur population va au morceau le plus proche de leur aire
    got = {i for _, _, i in pieces if i is not None}
    for i, (k_a, _, g) in enumerate(points):
        if i in got or not pop_pt[i]:
            continue
        same = [fid for fid in metric if nkey(value(features[fid], mapping, 'as')) == k_a] if 'as' in mapping else list(metric)
        if same:
            fid = min(same, key=lambda f: metric[f].distance(g))
            out[fid] += pop_pt[i]
    return {fid: out.get(fid, 0.0) for fid in metric}


def workload(groups, weights, plan, limit):
    """Cible estimée de chaque équipe et écart à la moyenne de son aire.
    plan : {aire: {'cible', 'equipes'}} du microplan (facultatif). Sans microplan, on compare les populations.
    Retourne [(aire, code, fids, cible estimée, moyenne de l'aire, écart relatif)] pour toutes les équipes."""
    plan_k = {nkey(a): v for a, v in (plan or {}).items()}
    by_area = defaultdict(list)
    for (aire, code), fids in groups.items():
        by_area[aire].append((code, fids, sum(weights.get(f, 0.0) for f in fids)))
    rows = []
    for aire, items in by_area.items():
        total_w = sum(w for _, _, w in items)
        n = len(items)
        info = plan_k.get(nkey(aire))
        if info:
            cible = info['cible']
            mean = cible / n
            for code, fids, w in items:
                est = cible * w / total_w if total_w else 0.0
                rows.append((aire, code, fids, est, mean, est / mean - 1 if mean else 0.0))
        else:
            mean = total_w / n if n else 0.0
            for code, fids, w in items:
                rows.append((aire, code, fids, w, mean, w / mean - 1 if mean else 0.0))
    return rows


# ---------- 6. superficie ----------

def areas_m2(metric):
    return {fid: g.area() for fid, g in metric.items()}

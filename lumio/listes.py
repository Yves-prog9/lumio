"""Rattacher les morceaux d'habitat aux équipes d'après une liste « localité → équipe » (tirée du croquis de l'IT)."""
from collections import defaultdict
from pathlib import Path

from qgis.core import NULL, QgsCoordinateTransform, QgsGeometry, QgsProject, QgsVectorLayer
from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox

from . import terrain as T
from .pieces import _copy, _replace, _shape
from .supervision import key, value
from .terrain_ui import setting
from .langue import tr, trf, trl

RAYON = 1500.0   # m : un morceau plus loin que ça de toute localité garde son équipe


def read_list(path):
    """Lit le tableau : colonnes localité, équipe, et aire de santé (facultative).
    Retourne [(aire ou '', localité, équipe)]."""
    for name, rows in T.read_rows(path).items():
        for r, row in enumerate(rows[:10]):
            heads = [T.nkey(c) for c in row]
            loc = next((i for i, h in enumerate(heads) if h in ('localite', 'localites', 'village', 'nom', 'lieu')), None)
            eq = next((i for i, h in enumerate(heads) if h in ('equipe', 'equipes', 'teamcode', 'team', 'code', 'numero')), None)
            if loc is None or eq is None:
                continue
            ar = next((i for i, h in enumerate(heads) if h in ('airesante', 'aire', 'as', 'airedesante')), None)
            out = []
            for row2 in rows[r + 1:]:
                if max(loc, eq) >= len(row2) or row2[loc] in (None, '') or row2[eq] in (None, ''):
                    continue
                team = row2[eq]
                if isinstance(team, float) and team.is_integer():
                    team = int(team)
                out.append((str(row2[ar]).strip() if ar is not None and ar < len(row2) and row2[ar] else '',
                            str(row2[loc]).strip(), str(team).strip()))
            if out:
                return out
    raise ValueError(tr('Colonnes « localité » et « équipe » introuvables dans le tableau.'))


def resolve_team(text, codes, prefix):
    """« 7 », « 007 » ou le code complet → code d'équipe. Un numéro absent devient une nouvelle équipe."""
    t = str(text).strip()
    if t in codes:
        return t
    if t.isdigit():
        for c in codes:
            tail = str(c).rpartition(' ')[2]
            if tail.isdigit() and int(tail) == int(t):
                return c
        width = max((len(str(c).rpartition(' ')[2]) for c in codes if str(c).rpartition(' ')[2].isdigit()), default=3)
        return f'{prefix} {int(t):0{width}d}' if prefix else t
    return t


def plan(dock, rows, points, f_area, f_name):
    """Calcule le nouveau rattachement. Retourne (par aire : {code: [géométries des morceaux]}, rapport)."""
    m = dock.mapping
    feats = {fid: f for fid, f in dock.data.items() if not f.geometry().isEmpty()}
    metric, utm = T.metric_geometries(dock.layer, feats)
    xform = QgsCoordinateTransform(points.crs(), utm, QgsProject.instance())
    locs = defaultdict(list)
    for f in points.getFeatures():
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            continue
        g.transform(xform)
        locs[key(f[f_area])].append((T.nkey(f[f_name]), str(f[f_name]), g))
    wanted = {}
    missing, ambiguous = [], []
    areas_in_list = set()
    by_name = defaultdict(set)
    for a, pts in locs.items():
        for n, _, _ in pts:
            by_name[n].add(a)
    for aire, loc, team in rows:
        k = T.nkey(loc)
        if aire:
            a = key(aire)
        else:
            cands = by_name.get(k, set())
            if len(cands) > 1:
                ambiguous.append(loc)
                continue
            a = next(iter(cands), None)
        if a is None or not any(n == k for n, _, _ in locs.get(a, [])):
            missing.append(f'{loc}' + (f' ({aire})' if aire else ''))
            continue
        wanted[(a, k)] = team
        areas_in_list.add(a)
    result, report = {}, {'missing': missing, 'ambiguous': ambiguous, 'moved': 0, 'areas': {}}
    for a in sorted(areas_in_list):
        fids = [fid for fid, f in feats.items() if key(value(f, m, 'as')) == a]
        if not fids:
            continue
        codes = sorted({value(feats[f], m, 'tc') for f in fids})
        prefix = next((str(c).rpartition(' ')[0] for c in codes if str(c).rpartition(' ')[2].isdigit()), '')
        teams = defaultdict(list)
        moved = 0
        for fid in fids:
            current = value(feats[fid], m, 'tc')
            for p_m, p_l in zip(T.parts_of(metric[fid]), T.parts_of(feats[fid].geometry())):
                best = min(((n, g.distance(p_m)) for n, _, g in locs.get(a, [])), key=lambda t: t[1], default=(None, 1e18))
                team = current
                if best[1] <= RAYON and (a, best[0]) in wanted:
                    team = resolve_team(wanted[(a, best[0])], codes, prefix)
                if team != current:
                    moved += 1
                teams[team].append((p_l, fid))
        report['moved'] += moved
        report['areas'][a] = {'fids': fids, 'teams': dict(teams), 'moved': moved, 'codes': codes}
        result[a] = teams
    return result, report


def apply_list(dock):
    """Fenêtre simple : choix du tableau, aperçu du rapport, application annulable."""
    pts_id = setting('points')
    points = QgsProject.instance().mapLayer(pts_id) if pts_id else None
    f_area, f_name = setting('points_aire'), setting('points_localite')
    if not isinstance(points, QgsVectorLayer) or f_area not in points.fields().names() or f_name not in points.fields().names():
        raise ValueError(tr('Choisissez d’abord la couche des localités et ses champs (contrôles de terrain → « Sources… »).'))
    path, _ = QFileDialog.getOpenFileName(dock, tr('Liste localité → équipe'), '', tr('Tableaux (*.xlsx *.xlsm *.csv)'))
    if not path:
        return
    rows = read_list(path)
    dock.refresh()
    plan_, rep = plan(dock, rows, points, f_area, f_name)
    if not plan_:
        raise ValueError(tr('Aucune localité de la liste n’a été retrouvée dans la couche des localités.'))
    layer = dock.layer
    fields = layer.fields()
    pk = set(layer.primaryKeyAttributes())
    m = dock.mapping
    remove, add, lines = [], [], []
    for a, info in rep['areas'].items():
        old_comp = defaultdict(set)
        for fid in info['fids']:
            old_comp[value(dock.data[fid], m, 'tc')].add(fid)
        for code, parts in info['teams'].items():
            fids_here = {fid for _, fid in parts}
            same = old_comp.get(code) == fids_here and all(
                len(T.parts_of(dock.data[f].geometry())) == sum(1 for _, x in parts if x == f) for f in fids_here)
            if same:
                continue
            model_fid = next(iter(old_comp[code])) if code in old_comp else parts[0][1]
            f = _copy(dock.data[model_fid], fields, pk)
            geom = QgsGeometry.unaryUnion([QgsGeometry(p) for p, _ in parts])
            if not geom.isGeosValid():
                geom = geom.makeValid()
            f.setGeometry(_shape(QgsGeometry.collectGeometry(T.parts_of(geom)), layer))
            f[m['tc']] = code
            if 'id' in m:
                from .native import build_unique_id
                f[m['id']] = build_unique_id(value(dock.data[model_fid], m, 'as'), code)
            if 'code' in m:
                f[m['code']] = str(code).strip()[-3:]
            area_field = next((x for x in fields.names() if x.lower() == 'area'), None)
            if area_field:
                f[area_field] = NULL
            add.append(f)
            lines.append(trf('{0} : {1} morceau(x)', code, len(parts)) + ('' if code in old_comp else ' (nouvelle équipe)'))
        changed_codes = {value(f, m, 'tc') for f in add}
        for code, fids_ in old_comp.items():
            if code in changed_codes or code not in info['teams']:
                remove += list(fids_)
    if not add and not remove:
        QMessageBox.information(dock, tr('Liste localité → équipe'), tr('La couche correspond déjà à la liste : rien à changer.'))
        return
    text = (trf('{0} morceau(x) changent d’équipe ; {1} équipe(s) modifiée(s) ou créée(s).', rep["moved"], len(add)))
    info = []
    gone = sorted(c for a, i in rep['areas'].items() for c in i['codes'] if c not in i['teams'])
    new = sorted({c for a, i in rep['areas'].items() for c in i['teams'] if c not in i['codes']})
    if gone:
        info.append('Équipes qui disparaissent (plus aucune localité) : ' + ', '.join(gone))
    if new:
        info.append('Nouvelles équipes : ' + ', '.join(new))
    if rep['missing']:
        info.append(trf('Localités introuvables ({0}) : ', len(rep["missing"])) + ', '.join(rep['missing'][:15]) + ('…' if len(rep['missing']) > 15 else ''))
    if rep['ambiguous']:
        info.append('Localités présentes dans plusieurs aires (ajoutez la colonne aire) : ' + ', '.join(rep['ambiguous'][:10]))
    box = QMessageBox(dock)
    box.setWindowTitle(tr('Rattacher d’après la liste'))
    box.setText(tr(text)+tr('\n\nAppliquer ? (annulable avec « Annuler »)'))
    box.setInformativeText('\n'.join(trl(info)))
    box.setDetailedText('\n'.join(trl(lines)))
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    if box.exec() != QMessageBox.StandardButton.Yes:
        return
    if not dock.multi.isChecked():
        dock.multi.setChecked(True)
    _replace(dock, 'Rattacher d’après une liste', sorted(set(remove)), add,
             trf('{0} : {1} morceau(x) rattaché(s)', Path(path).name, rep["moved"]))
    dock.iface.messageBar().pushSuccess(tr('Lumio'), tr(text))

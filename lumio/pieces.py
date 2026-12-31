"""Éclater, rattacher et regrouper les morceaux des aires de vaccination (édition à la main du découpage existant)."""
from datetime import datetime

from qgis.core import NULL, QgsFeature, QgsGeometry, QgsWkbTypes, edit
from qgis.PyQt.QtWidgets import QInputDialog, QMessageBox

from . import terrain as T
from .supervision import key, value
from .langue import tr, trf, trl


def _copy(feature, fields, pk):
    f = QgsFeature(fields)
    attrs = list(feature.attributes()) + [NULL] * (len(fields) - len(feature.attributes()))
    for i in pk:
        attrs[i] = NULL
    f.setAttributes(attrs)
    return f


def _shape(geom, layer):
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        if not geom.isMultipart():
            geom.convertToMultiType()
        return geom
    parts = T.parts_of(geom)
    return parts[0] if len(parts) == 1 else QgsGeometry()


def _replace(dock, label, remove, add, note):
    """Retire `remove` (fids) et ajoute `add` (QgsFeature) en une fois, annulable avec « Annuler »."""
    layer = dock.layer
    if layer.isEditable():
        raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
    old = [QgsFeature(dock.data[fid]) for fid in remove]
    before = {f.id() for f in layer.getFeatures()}
    with edit(layer):
        if remove and not layer.deleteFeatures(list(remove)):
            raise ValueError(tr('La couche a refusé de retirer les polygones.'))
        if add and not layer.addFeatures(add):
            raise ValueError(tr('La couche a refusé les nouveaux polygones.'))
    added = sorted({f.id() for f in layer.getFeatures()} - before)
    dock.undo_stack.append({'label': label, 'attrs': {}, 'geoms': {}, 'added': added, 'deleted': old})
    del dock.undo_stack[:-20]
    dock.update_undo()
    dock.record({'date': datetime.now().astimezone().isoformat(), 'controle': label, 'motif': note,
                 'retires': sorted(remove), 'ajoutes': added})
    layer.triggerRepaint()
    dock.refresh()
    layer.selectByIds(added)
    return added


def explode(dock):
    """Chaque morceau des aires sélectionnées devient un polygone, avec les mêmes attributs."""
    layer = dock.layer
    dock.refresh()
    sel = [fid for fid in layer.selectedFeatureIds() if fid in dock.data]
    if not sel:
        raise ValueError(tr('Sélectionnez d’abord sur la carte les aires de vaccination à éclater.'))
    multi = [fid for fid in sel if len(T.parts_of(dock.data[fid].geometry())) > 1]
    if not multi:
        raise ValueError(tr('Les aires sélectionnées n’ont qu’un seul morceau : rien à éclater.'))
    fields = layer.fields()
    pk = set(layer.primaryKeyAttributes())
    add = []
    for fid in multi:
        src = dock.data[fid]
        for part in T.parts_of(src.geometry()):
            f = _copy(src, fields, pk)
            f.setGeometry(_shape(QgsGeometry(part), layer))
            add.append(f)
    if QMessageBox.question(dock, tr('Éclater'), trf('Éclater {0} aire(s) en {1} morceaux ?\n\nLes morceaux gardent le code de leur équipe. Rattachez ensuite ceux qui doivent changer d’équipe, puis « Regrouper les morceaux par équipe ».', len(multi), len(add))) != QMessageBox.StandardButton.Yes:
        return
    if not dock.multi.isChecked():
        dock.multi.setChecked(True)
    added = _replace(dock, 'Éclater des aires', multi, add, trf('{0} aire(s) éclatée(s) en {1} morceaux', len(multi), len(add)))
    dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('{0} morceaux créés et sélectionnés.', len(added)))


def attach(dock):
    """Les morceaux sélectionnés prennent les attributs d'une équipe de la même aire."""
    layer = dock.layer
    dock.refresh()
    m = dock.mapping
    if 'tc' not in m:
        raise ValueError(tr('Le champ team_code doit être reconnu (« Associer les champs »).'))
    sel = [fid for fid in layer.selectedFeatureIds() if fid in dock.data]
    if not sel:
        raise ValueError(tr('Sélectionnez d’abord les morceaux à rattacher.'))
    areas = {key(value(dock.data[f], m, 'as')) for f in sel} if 'as' in m else {''}
    if len(areas) > 1:
        raise ValueError(tr('Les morceaux sélectionnés sont dans plusieurs aires de santé : rattachez-les aire par aire.'))
    area = areas.pop()
    teams = {}
    for fid, f in dock.data.items():
        if ('as' not in m or key(value(f, m, 'as')) == area) and fid not in sel:
            code = value(f, m, 'tc')
            if code:
                teams.setdefault(code, fid)
    if not teams:
        raise ValueError(tr('Aucune autre équipe dans cette aire.'))
    names = sorted(teams)
    choice, ok = QInputDialog.getItem(dock, tr('Rattacher'), trf('Rattacher {0} morceau(x) à l’équipe :', len(sel)), names, 0, False)
    if not ok:
        return
    model = dock.data[teams[choice]]
    fields = layer.fields()
    pk = set(layer.primaryKeyAttributes())
    add = []
    for fid in sel:
        f = _copy(model, fields, pk)
        f.setGeometry(QgsGeometry(dock.data[fid].geometry()))
        area_field = next((x for x in fields.names() if x.lower() == 'area'), None)
        if area_field:
            f[area_field] = NULL
        add.append(f)
    if not dock.multi.isChecked():
        dock.multi.setChecked(True)
    _replace(dock, trf('Rattacher à {0}', choice), sel, add, trf('{0} morceau(x) rattaché(s) à {1}', len(sel), choice))
    dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('{0} morceau(x) rattaché(s) à {1}. Pensez à « Regrouper les morceaux par équipe ».', len(sel), choice))


def regroup(dock):
    """Tous les polygones d'une même équipe deviennent un seul polygone à plusieurs morceaux."""
    layer = dock.layer
    if not QgsWkbTypes.isMultiType(layer.wkbType()):
        raise ValueError(tr('La couche n’accepte qu’un morceau par polygone : enregistrez-la en MultiPolygon pour regrouper.'))
    dock.refresh()
    m = dock.mapping
    if 'tc' not in m:
        raise ValueError(tr('Le champ team_code doit être reconnu (« Associer les champs »).'))
    sel = set(layer.selectedFeatureIds())
    codes = {value(dock.data[f], m, 'tc') for f in sel if f in dock.data} if sel else None
    groups = {}
    for fid, f in dock.data.items():
        code = value(f, m, 'tc')
        if not code or (codes is not None and code not in codes):
            continue
        k = (key(value(f, m, 'as')) if 'as' in m else '', code)
        groups.setdefault(k, []).append(fid)
    groups = {k: v for k, v in groups.items() if len(v) > 1}
    if not groups:
        raise ValueError(tr('Aucune équipe n’a plusieurs polygones')+(tr(' dans la sélection.') if sel else '.'))
    fields = layer.fields()
    pk = set(layer.primaryKeyAttributes())
    remove, add = [], []
    measure = dock.measure
    for (_, code), fids in groups.items():
        geom = QgsGeometry.unaryUnion([dock.data[f].geometry() for f in fids])
        parts = T.parts_of(geom if geom.isGeosValid() else geom.makeValid())
        if not parts:
            continue
        main = max(fids, key=lambda f: measure.measureArea(dock.data[f].geometry()))
        f = _copy(dock.data[main], fields, pk)
        f.setGeometry(_shape(QgsGeometry.collectGeometry(parts), layer))
        area_field = next((x for x in fields.names() if x.lower() == 'area'), None)
        if area_field:
            f[area_field] = NULL
        remove += fids
        add.append(f)
    if QMessageBox.question(dock, tr('Regrouper'), trf('Regrouper {0} polygones en {1} équipe(s) ?', len(remove), len(add))) != QMessageBox.StandardButton.Yes:
        return
    _replace(dock, 'Regrouper par équipe', remove, add, trf('{0} polygones regroupés en {1} équipe(s)', len(remove), len(add)))
    dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('{0} équipe(s) regroupée(s).', len(add)))

import re
import unicodedata
from collections import defaultdict
from qgis.core import (NULL, QgsCoordinateTransform, QgsDistanceArea,
                       QgsFeature, QgsField, QgsGeometry, QgsProject, QgsVectorLayer,
                       QgsWkbTypes)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor
from .langue import tr, trf, trl

HEADERS = [('zonesante', QVariant.String), ('airesante', QVariant.String),
           ('team_code', QVariant.String), ('unique_id', QVariant.String),
           ('controle', QVariant.String), ('hors_ha', QVariant.Double), ('fid_source', QVariant.LongLong)]


def key(value):
    text = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode()
    return ' '.join(text.strip().upper().split())


ROLES = {
    'zs': ['zonesante', 'zonedesante', 'zs'],
    'as': ['airesante', 'airedesante', 'as'],
    'tc': ['teamcodes', 'teamcode', 'codeequipe', 'codesequipe', 'codesource', 'sourcecode'],
    'code': ['eaidees', 'eaidas', 'eaid', 'codeea'],
    'id': ['uniqueid', 'idunique', 'identifiantunique'],
    'eq': ['equipes', 'nombreequipes', 'nbequipes', 'nbrequipes', 'totalequipes'],
}
LABELS = {'zs': 'zonesante', 'as': 'airesante', 'tc': 'team_code', 'code': 'ea_id_as', 'id': 'unique_id', 'eq': 'équipes'}
THRESHOLD = 0.82


def norm(name):
    return re.sub('[^a-z0-9]', '', unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower())


def detect(layer):
    """Retourne (correspondances rôle -> nom de champ, rôles ambigus).
    Une association manuelle enregistrée sur la couche remplace la détection automatique."""
    import json
    from difflib import SequenceMatcher
    names = layer.fields().names()
    saved = layer.customProperty('AtlasSante/champs', '')
    if saved:
        try:
            manual = json.loads(saved)
        except ValueError:
            manual = {}
        return {r: n for r, n in manual.items() if r in ROLES and n in names}, {}
    candidates, ambiguous = {}, {}
    for role, forms in ROLES.items():
        scores = sorted(((max(SequenceMatcher(None, norm(n), a).ratio() for a in forms), n) for n in names), reverse=True)
        if not scores or scores[0][0] < THRESHOLD:
            continue
        tied = [n for s, n in scores if s == scores[0][0]]
        if len(tied) == 1:
            candidates[role] = scores[0]
        else:
            ambiguous[role] = tied
    mapping, taken = {}, set()
    for role, (score, name) in sorted(candidates.items(), key=lambda kv: -kv[1][0]):
        if name not in taken:
            mapping[role] = name
            taken.add(name)
    return mapping, ambiguous


def fields(layer):
    return detect(layer)[0]


def team_view(mapping):
    """Pour la supervision, le rôle 'code' désigne le team_code (liste officielle des équipes)."""
    view = dict(mapping)
    if 'tc' in mapping:
        view['code'] = mapping['tc']
    return view


def value(f, mapping, role):
    if role not in mapping or f[mapping[role]] in (None, NULL):
        return ''
    return str(f[mapping[role]]).strip()


def supervise(source, limits=None, roster=None, tolerance=10.0):
    """tolerance : aire minimale (m²) d'un dépassement pour être signalé."""
    project=QgsProject.instance()
    crs=source.crs()
    if limits and (not crs.isValid() or not limits.crs().isValid()):
        raise ValueError(tr('Définissez le SCR de chaque couche avant la comparaison.'))
    report=QgsVectorLayer('None','Lumio — fiche de supervision','memory')
    outside=QgsVectorLayer('MultiPolygon','Lumio — dépassements','memory')
    outside.setCrs(crs)
    for layer in (report,outside):
        layer.dataProvider().addAttributes([QgsField(n,t) for n,t in HEADERS])
        layer.updateFields()
    outside.renderer().symbol().setColor(QColor('#d35228'))
    source_fields=team_view(fields(source))
    expected=defaultdict(list)
    seen=set()
    boundaries=defaultdict(list)
    ref_fields={}
    def add(attributes, geometry=None):
        for layer in ([report,outside] if geometry is not None else [report]):
            row=QgsFeature(layer.fields())
            row.setAttributes(attributes)
            if layer is outside:
                row.setGeometry(geometry)
            if not layer.dataProvider().addFeatures([row])[0]:
                raise ValueError(tr('Impossible de créer la fiche de supervision.'))
    if roster:
        rf=team_view(fields(roster))
        if 'code' not in rf:
            raise ValueError(tr('Colonne team_code introuvable ou ambiguë dans la liste officielle.'))
        for f in roster.getFeatures():
            code=value(f,rf,'code')
            if code:
                expected[key(code)].append(tuple(value(f,rf,k) for k in ('zs','as','code','id')))
        if not expected:
            raise ValueError(tr('La liste officielle ne contient aucun team_code renseigné.'))
    if limits:
        ref_fields=fields(limits)
        if 'as' not in ref_fields or 'as' not in source_fields:
            raise ValueError(tr('La comparaison nécessite une colonne airesante identifiable dans les deux couches.'))
        transform=QgsCoordinateTransform(limits.crs(),crs,project)
        for f in limits.getFeatures():
            geom=f.geometry()
            if not geom.isEmpty():
                geom.transform(transform)
            boundaries[key(value(f,ref_fields,'as'))].append((key(value(f,ref_fields,'zs')),geom))
    measure=QgsDistanceArea()
    measure.setSourceCrs(crs,project.transformContext())
    measure.setEllipsoid('WGS84')
    for f in source.getFeatures():
        zs,area,code,uid=[value(f,source_fields,k) for k in ('zs','as','code','id')]
        base=[zs,area,code,uid]
        flags=[]
        keep_default=True
        if not code:
            flags.append('team_code manquant')
        elif roster:
            if not f.geometry().isEmpty():
                seen.add(key(code))
            assignments=expected.get(key(code),[])
            if not assignments:
                flags.append('team_code absent de la liste officielle')
            elif not any((not a or key(a)==key(area)) and (not z or key(z)==key(zs)) for z,a,_,_ in assignments):
                flags.append('Affectation différente de la liste officielle')
        if limits:
            pieces=boundaries.get(key(area),[]) if area else []
            if zs and 'zs' in ref_fields:
                pieces=[(z,g) for z,g in pieces if z==key(zs)]
            geom=f.geometry()
            if not pieces or len(set(z for z,_ in pieces))>1:
                flags.append('Limite de référence absente ou ambiguë')
            elif geom.isEmpty() or not geom.isGeosValid() or any(g.isEmpty() or not g.isGeosValid() for _,g in pieces):
                flags.append('Géométrie à vérifier avant comparaison')
            else:
                remainder=geom.difference(QgsGeometry.unaryUnion([g for _,g in pieces]))
                if remainder.lastError():
                    flags.append('Comparaison géométrique à vérifier')
                else:
                    parts=[x for x in remainder.asGeometryCollection()
                           if x.type()==QgsWkbTypes.PolygonGeometry and not x.isEmpty()
                           and measure.measureArea(x)>=tolerance]
                    if parts:
                        kept=QgsGeometry.collectGeometry(parts)
                        kept.convertToMultiType()
                        add(base+['Dépassement de la limite',measure.measureArea(kept)/10000,f.id()],kept)
                        keep_default=False
        if not flags and keep_default:
            flags=['Aucun écart détecté dans les contrôles exécutés']
        for flag in flags:
            add(base+[flag,None,f.id()])
    for code in sorted(expected.keys()-seen):
        for row in expected[code]:
            add(list(row)+['Équipe attendue sans polygone',None,None])
    outside.updateExtents()
    return report,outside

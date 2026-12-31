import csv
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from qgis.core import (NULL, QgsDistanceArea, QgsFeature, QgsField, QgsGeometry, QgsProject, QgsRuleBasedRenderer,
                       QgsSettings, QgsSymbol,
                       QgsSpatialIndex, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes, edit)
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import QVariant, Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDockWidget, QCheckBox, QDoubleSpinBox,
                                 QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                                 QListWidgetItem, QMenu, QMessageBox, QScrollArea, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from .supervision import LABELS, detect, key, value
from .terrain_ui import TerrainBox
from .langue import tr, trf, trl

GEOM='Géométrie invalide ou absente'
OVER='Chevauchement'
EQUAL='Contours identiques'
GAP='Trou entre aires'
CODE='team_code manquant'
REPEAT='team_code en doublon'
NOID='unique_id manquant'
DUPID='unique_id en doublon'
SPACE='unique_id avec espaces'
TCSPACE='team_code avec espaces superflus'
NAMEVAR='nom d’aire du team_code : variante orthographique'
NAMEAFF='nom d’aire du team_code : incohérence d’affectation'
AREAVAR='airesante / zonesante : écritures différentes'
COLLISION='team_code différent pour le même unique_id'
EAMISS='ea_id_as manquant'
EADIFF='ea_id_as ≠ 3 derniers caractères de unique_id'
ZSMISS='zonesante manquante'
ASMISS='airesante manquante'
EQBAD='équipes manquant ou invalide'
EQDIFF='équipes ≠ unique_id distincts de l’aire'
ORDER=[GEOM,OVER,EQUAL,GAP,CODE,TCSPACE,NAMEAFF,NAMEVAR,AREAVAR,REPEAT,NOID,SPACE,DUPID,COLLISION,EAMISS,EADIFF,ZSMISS,ASMISS,EQBAD,EQDIFF]
FIELD_OF={CODE:'tc',REPEAT:'tc',TCSPACE:'tc',NAMEVAR:'tc',NAMEAFF:'tc',AREAVAR:'as',COLLISION:'tc',NOID:'id',DUPID:'id',SPACE:'id',
          EAMISS:'code',EADIFF:'code',ZSMISS:'zs',ASMISS:'as',EQBAD:'eq',EQDIFF:'eq'}
# champs créés automatiquement : rôle -> (nom, type, longueur)
NEW_FIELDS={'id':('unique_id',QVariant.String,150),'code':('ea_id_as',QVariant.String,3),'eq':('equipes',QVariant.Int,0)}
DESCR={'id':'airesante (espaces remplacés par « _ ») + « _ » + 3 derniers caractères de team_code',
       'code':'3 derniers caractères de unique_id',
       'eq':'nombre de unique_id distincts par airesante'}


def polygons(geom):
    """Parties polygonales non vides d'une géométrie (ignore lignes et points)."""
    return [p for p in geom.asGeometryCollection()
            if p.type()==QgsWkbTypes.PolygonGeometry and not p.isEmpty()]


def read_roster(path):
    """Lit un tableau CSV ou Excel (aire de santé, nombre d'équipes). Retourne {nom d'aire: nombre d'équipes}."""
    path=str(path)
    if path.lower().endswith(('.xlsx','.xlsm')):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ValueError(tr('Excel ne peut pas être lu ici : enregistrez le tableau au format CSV, puis rechargez-le.'))
        rows=[list(r) for r in load_workbook(path,read_only=True,data_only=True).active.iter_rows(values_only=True)]
    else:
        raw=Path(path).read_bytes()
        text=None
        for encoding in ('utf-8-sig','cp1252'):
            try:
                text=raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        try:
            dialect=csv.Sniffer().sniff(text[:2048],delimiters=',;\t')
        except csv.Error:
            dialect=csv.excel
        rows=list(csv.reader(io.StringIO(text),dialect))
    rows=[r for r in rows if any(str(c or '').strip() for c in r)]
    if len(rows)<2:
        raise ValueError(tr('Le tableau est vide.'))

    def count(cell):
        try:
            return int(float(str(cell).replace(' ','').replace(',','.')))
        except ValueError:
            return None
    header=[key(c) for c in rows[0]]
    area=next((i for i,h in enumerate(header) if h in ('AIRESANTE','AIRE','AIRE DE SANTE','AIRES DE SANTE')),0)
    number=next((i for i,h in enumerate(header) if 'EQUIPE' in h and i!=area),None)
    if number is None:
        number=next((i for i in range(len(header)) if i!=area and count(rows[1][i] if i<len(rows[1]) else '') is not None),None)
    if number is None:
        raise ValueError(tr('Colonne du nombre d’équipes introuvable.'))
    roster={}
    for row in rows[1:]:
        name=str(row[area] or '').strip() if area<len(row) else ''
        n=count(row[number]) if number<len(row) else None
        if name and n is not None:
            roster[name]=roster.get(name,0)+n
    if not roster:
        raise ValueError(tr('Aucune ligne exploitable dans le tableau.'))
    return roster


def compare_roster(features, mapping, roster):
    """Compare le nombre de polygones par aire au nombre d'équipes de la liste (information, rien n'est modifié)."""
    counts=Counter()
    shown={}
    ids=defaultdict(list)
    for fid,f in features.items():
        name=value(f,mapping,'as')
        if name:
            k=key(name)
            counts[k]+=1
            shown.setdefault(k,name)
            ids[k].append(fid)
    listed={key(n):(n,c) for n,c in roster.items()}
    pairs=[]
    used=set()
    for k in counts:
        if k in listed:
            pairs.append((k,k,''))
            used.add(k)
        else:
            squeezed=k.replace(' ','')
            match=[l for l in listed if l not in used and l.replace(' ','')==squeezed]
            if match:
                pairs.append((k,match[0],'écrit autrement'))
                used.add(match[0])
    paired={p[0] for p in pairs}
    digits=lambda text:[t for t in text.split() if t.isdigit()]
    near=sorted(((SequenceMatcher(None,a,b).ratio(),a,b) for a in counts if a not in paired
                 for b in listed if b not in used and digits(a)==digits(b)),reverse=True)
    for score,a,b in near:
        if score<0.6:
            break
        if a in paired or b in used:
            continue
        pairs.append((a,b,'nom proche, à confirmer'))
        paired.add(a)
        used.add(b)
    rows=[]
    for a,b,note in pairs:
        rows.append({'aire':shown[a],'polygones':counts[a],'liste':listed[b][0],'equipes':listed[b][1],'ids':ids[a],'note':note})
    for k in counts:
        if k not in paired:
            rows.append({'aire':shown[k],'polygones':counts[k],'liste':'','equipes':None,'ids':ids[k],'note':'absente de la liste'})
    for l in listed:
        if l not in used:
            rows.append({'aire':'','polygones':0,'liste':listed[l][0],'equipes':listed[l][1],'ids':[],'note':'absente de la couche'})
    return sorted(rows,key=lambda r:key(r['aire'] or r['liste']))


def suspects(features, mapping, ids, surplus, area):
    """Polygones à vérifier dans une aire qui en a trop : code en double d'abord, puis les plus petits.
    Retourne [(fid, surface, raisons)] ; simple aide à la décision, rien n'est supprimé."""
    sizes={fid:area(features[fid].geometry()) for fid in ids if not features[fid].geometry().isEmpty()}
    if not sizes:
        return []
    ordered=sorted(sizes.values())
    median=ordered[len(ordered)//2]
    codes=Counter(key(value(f,mapping,'tc')) for f in features.values()) if 'tc' in mapping else Counter()
    ranked=[]
    for fid,size in sizes.items():
        reasons=[]
        code=key(value(features[fid],mapping,'tc')) if 'tc' in mapping else ''
        if code and codes[code]>1:
            reasons.append('code d’équipe en double')
        if median and size<0.25*median:
            reasons.append(trf('très petit ({0:.0%} de la taille médiane)', size/median))
        ranked.append((0 if 'code d’équipe en double' in reasons else 1,0 if len(reasons)>1 else 1,size,fid,reasons))
    ranked.sort()
    return [(fid,size,reasons or ['parmi les plus petits']) for _,_,size,fid,reasons in ranked[:max(surplus,0)]]


def meter(layer):
    measure=QgsDistanceArea()
    measure.setSourceCrs(layer.crs(),QgsProject.instance().transformContext())
    measure.setEllipsoid('WGS84')
    return measure


def fit(geom, layer):
    """Ramène une géométrie au type de la couche (Polygon ou MultiPolygon) ; vide si impossible."""
    parts=polygons(geom)
    if not parts:
        return QgsGeometry()
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        return QgsGeometry.collectGeometry(parts)
    return parts[0] if len(parts)==1 else QgsGeometry()


def number(text):
    """Entier strictement positif lu dans un texte, sinon None."""
    try:
        n=float(str(text).replace(',','.').replace(' ',''))
    except ValueError:
        return None
    return int(n) if 0<n<1e9 and n==int(n) else None


def fix_unique_id(text):
    """replace(trim(unique_id), ' ', '_')"""
    return str(text).strip().replace(' ','_')


def build_unique_id(area, team):
    """concat(replace(trim(airesante),' ','_'), '_', right(trim(team_code),3))"""
    return str(area).strip().replace(' ','_')+'_'+str(team).strip()[-3:]


def last3(text):
    """right(trim(unique_id), 3)"""
    return str(text).strip()[-3:]


def team_counts(features, mapping, uids=None):
    """count_distinct(unique_id, group_by := airesante), par entité.
    `uids` : unique_id calculés (fid -> texte) quand le champ n'existe pas encore."""
    members=defaultdict(list)
    distinct=defaultdict(set)
    for fid,f in features.items():
        name=key(value(f,mapping,'as'))
        if not name:
            continue
        members[name].append(fid)
        uid=uids.get(fid,'') if uids is not None else (value(f,mapping,'id') if 'id' in mapping else '')
        if key(uid):
            distinct[name].add(key(uid))
    counts={}
    for name,ids in members.items():
        n=len(distinct[name]) if (uids is not None or 'id' in mapping) else len(ids)
        for fid in ids:
            counts[fid]=n
    return counts


CONFUSABLE=str.maketrans('0158','OISB')
SIMILAR=0.8


def name_body(team):
    """team_code sans ses 3 derniers caractères (le numéro d'équipe), normalisé."""
    return key(team)[:-3].strip()


def proposed_zone(features, mapping, fid):
    """Zone de santé la plus probable : celle des autres polygones de la même aire, sinon des polygones voisins."""
    f=features[fid]
    area=key(value(f,mapping,'as')) if 'as' in mapping else ''
    pool=Counter(value(g,mapping,'zs') for g in features.values()
                 if area and key(value(g,mapping,'as'))==area and value(g,mapping,'zs'))
    if not pool and not f.geometry().isEmpty():
        pool=Counter(value(g,mapping,'zs') for i,g in features.items()
                     if i!=fid and value(g,mapping,'zs') and not g.geometry().isEmpty() and f.geometry().intersects(g.geometry()))
    return pool.most_common(1)[0][0] if pool else ''


def proposed_area(features, mapping, fid):
    """Aire de santé lue dans le team_code (nom d'aire existant dans la couche), sinon la plus fréquente chez les voisins."""
    f=features[fid]
    body=name_body(value(f,mapping,'tc')).split() if 'tc' in mapping else []
    known={}
    for g in features.values():
        text=value(g,mapping,'as')
        if text:
            known.setdefault(key(text),Counter())[text]+=1
    for n in range(min(4,len(body)),0,-1):
        found=known.get(' '.join(body[-n:]))
        if found:
            return found.most_common(1)[0][0]
    if not f.geometry().isEmpty():
        pool=Counter(value(g,mapping,'as') for i,g in features.items()
                     if i!=fid and value(g,mapping,'as') and not g.geometry().isEmpty() and f.geometry().intersects(g.geometry()))
        if pool:
            return pool.most_common(1)[0][0]
    return ''


def letters(token):
    """Jeton alphabétique normalisé : un chiffre collé à des lettres (KILUS0NSA) est lu comme une lettre."""
    return token.translate(CONFUSABLE) if re.search('[A-Z]',token) else token


def tails(body, area):
    """Fins possibles du corps du team_code pour comparer à l'aire : de k-1 à k+1 jetons.
    Le numéro d'équipe est déjà retiré ; un « 2 » de « Dipeta 2 » reste donc dans le nom d'aire."""
    tokens=body.split()
    k=len(key(area).split())
    return [(n,tokens[-n:]) for n in (k,k-1,k+1) if 0<n<=len(tokens)]


def closeness(tail, area):
    """Similitude 0..1 entre une fin de code et un nom d'aire ; 0 si les numéros de l'aire diffèrent."""
    a=key(area).split()
    if [t for t in tail if t.isdigit()]!=[t for t in a if t.isdigit()]:
        return 0.0
    x=''.join(letters(t) for t in tail if not t.isdigit())
    y=''.join(letters(t) for t in a if not t.isdigit())
    return SequenceMatcher(None,x,y).ratio() if x and y else 0.0


def classify_name(team, area, known=()):
    """Classe le nom d'aire contenu dans un team_code par rapport à airesante.
    Retourne (classe, nombre de jetons du nom dans le code) : 'conforme', 'variante' ou 'incoherence'."""
    body=name_body(team)
    name=key(area)
    if not name or not body:
        return 'conforme',0
    options=tails(body,area)
    if not options:
        return 'incoherence',0
    for n,tail in options:
        if ' '.join(tail)==name:
            return 'conforme',n
    n,tail=max(options,key=lambda o:closeness(o[1],area))
    own=closeness(tail,area)
    if own>=SIMILAR:
        rival=max((closeness(tail,other) for other in known if other!=name),default=0.0)
        if rival<=own:
            return 'variante',n
    return 'incoherence',n


def name_matches(team, area):
    return classify_name(team,area)[0]=='conforme'


def renamed(team, area, count=None):
    """team_code dont le nom d'aire est remplacé par celui de airesante (numéro conservé)."""
    raw=str(team).strip()
    tokens=raw[:-3].split()
    k=count or len(str(area).split())
    return ' '.join(tokens[:max(0,len(tokens)-k)]+str(area).upper().split())+' '+raw[-3:]


def name_classes(features, mapping):
    """{fid: (classe, jetons)} pour chaque entité ayant team_code et airesante."""
    known={key(value(f,mapping,'as')) for f in features.values()}-{''}
    cache={}
    result={}
    for fid,f in features.items():
        raw,area=value(f,mapping,'tc'),value(f,mapping,'as')
        if raw and area:
            ck=(name_body(raw),key(area))
            if ck not in cache:
                cache[ck]=classify_name(raw,area,known)
            result[fid]=cache[ck]
    return result


def team_stats(features, mapping):
    """(polygones, équipes distinctes, équipes présentes sur plusieurs polygones)."""
    role='id' if 'id' in mapping else ('tc' if 'tc' in mapping else None)
    if role is None:
        return len(features),0,0
    groups=Counter(key(value(f,mapping,role)) for f in features.values())
    groups.pop('',None)
    return len(features),len(groups),sum(1 for n in groups.values() if n>1)


def attribute_issues(features, mapping, allow_multi=False):
    """Contrôles attributaires. team_code et unique_id doivent être uniques ; seules zonesante et airesante
    peuvent se répéter. allow_multi=True tolère une équipe répartie sur plusieurs polygones."""
    findings={}
    teams=defaultdict(list)
    uids=defaultdict(list)
    counts=team_counts(features,mapping)
    classes={}
    if 'tc' in mapping and 'as' in mapping:
        classes=name_classes(features,mapping)
        if classes and 2*sum(1 for c,_ in classes.values() if c!='incoherence')<len(classes):
            classes={}  # les codes ne contiennent pas le nom d'aire : contrôle sans objet
    for role in ('as','zs'):
        if role in mapping:
            spellings=defaultdict(Counter)
            for fid,f in features.items():
                text=value(f,mapping,role)
                if text:
                    spellings[key(text)][text]+=1
            for counter in spellings.values():
                if len(counter)>1:
                    main=counter.most_common(1)[0][0]
                    for fid,f in features.items():
                        text=value(f,mapping,role)
                        if text and key(text)==key(main) and text!=main:
                            findings[(AREAVAR,fid,None)]=None
    for fid,f in features.items():
        for role,missing in (('zs',ZSMISS),('as',ASMISS)):
            if role in mapping and not value(f,mapping,role):
                findings[(missing,fid,None)]=None
        if 'tc' in mapping:
            raw=value(f,mapping,'tc')
            if not raw:
                findings[(CODE,fid,None)]=None
            else:
                if raw!=' '.join(raw.split()):
                    findings[(TCSPACE,fid,None)]=None
                teams[key(raw)].append(fid)
                status=classes.get(fid,('conforme',0))[0]
                if status=='variante':
                    findings[(NAMEVAR,fid,None)]=None
                elif status=='incoherence':
                    findings[(NAMEAFF,fid,None)]=None
        uid=value(f,mapping,'id') if 'id' in mapping else ''
        if 'id' in mapping:
            if not uid:
                findings[(NOID,fid,None)]=None
            else:
                if ' ' in uid:
                    findings[(SPACE,fid,None)]=None
                uids[key(uid)].append(fid)
        if 'code' in mapping:
            ea=value(f,mapping,'code')
            if not ea:
                findings[(EAMISS,fid,None)]=None
            elif uid and key(ea)!=key(last3(uid)):
                findings[(EADIFF,fid,None)]=None
        if 'eq' in mapping:
            n=number(value(f,mapping,'eq'))
            if n is None:
                findings[(EQBAD,fid,None)]=None
            elif counts.get(fid) and n!=counts[fid]:
                findings[(EQDIFF,fid,None)]=None
    if not allow_multi:
        for groups,kind in ((teams,REPEAT),(uids,DUPID)):
            for ids in groups.values():
                if len(ids)>1:
                    for i in ids:
                        findings[(kind,i,None)]=None
    if 'tc' in mapping and 'id' in mapping:
        for ids in uids.values():
            codes=Counter(key(value(features[i],mapping,'tc')) for i in ids)
            if len(codes)>1:
                main=codes.most_common(1)[0][0]
                for i in ids:
                    if key(value(features[i],mapping,'tc'))!=main:
                        findings[(COLLISION,i,None)]=None
    return findings


def prepare(features, mapping, missing, names):
    """Plan de préparation des champs.
    missing : rôles absents parmi id, code, eq ; names : noms de champs existants.
    Retourne (rôles à créer, valeurs {rôle: {fid: valeur}}, avertissements).
    Pour un unique_id existant, values['id'] ne contient que les corrections d'espaces."""
    warnings=[]
    values={'id':{},'code':{},'eq':{}}
    blocked={r for r in missing if NEW_FIELDS[r][0] in names}
    for role in sorted(blocked):
        warnings.append(trf('{0} existe déjà dans la couche : utilisez « Associer les champs ».', NEW_FIELDS[role][0]))
    can_id='id' in mapping or ('id' in missing and 'id' not in blocked and 'as' in mapping and 'tc' in mapping)
    if 'id' in missing and 'id' not in blocked and not can_id:
        need=[LABELS[r] for r in ('as','tc') if r not in mapping]
        warnings.append('unique_id non créé : champ introuvable ('+', '.join(need)+') — utilisez « Associer les champs ».')
    uids={}
    for fid,f in features.items():
        if 'id' in mapping:
            current=value(f,mapping,'id')
            uids[fid]=fix_unique_id(current)
            if uids[fid]!=current:
                values['id'][fid]=uids[fid]
        elif can_id:
            area,team=value(f,mapping,'as'),value(f,mapping,'tc')
            uids[fid]=build_unique_id(area,team) if area and team else ''
            if uids[fid]:
                values['id'][fid]=uids[fid]
    create=[]
    for role in missing:
        if role in blocked:
            continue
        if role=='id':
            if can_id:
                create.append('id')
        elif not can_id:
            warnings.append(trf('{0} non créé : unique_id indisponible.', NEW_FIELDS[role][0]))
        elif role=='eq' and 'as' not in mapping:
            warnings.append('equipes non créé : airesante introuvable.')
        else:
            create.append(role)
    if 'code' in create:
        values['code']={fid:last3(u) for fid,u in uids.items() if u}
    if 'eq' in create:
        values['eq']={fid:n for fid,n in team_counts(features,mapping,uids).items() if n}
    return create,values,warnings


def plan_recoding(features, mapping, measure=None):
    """Plan de re-codage des team_code en doublon (unicité : un code par polygone).
    Passe 1 : même team_code. Passe 2 : même aire et mêmes 3 derniers caractères (même unique_id).
    Dans chaque groupe, le plus grand polygone garde son code ; les autres reçoivent le plus petit numéro
    libre de leur aire (trous de la séquence d'abord, puis après le dernier numéro).
    Retourne ({fid: (ancien, nouveau)}, [fid non re-codables])."""
    area_of=(lambda f: measure.measureArea(f.geometry()) if not f.geometry().isEmpty() else 0.0) if measure else (lambda f: 0.0)
    codes={fid:value(f,mapping,'tc') for fid,f in features.items()}
    areas={fid:key(value(f,mapping,'as')) for fid,f in features.items()}
    used=defaultdict(set)
    for fid,raw in codes.items():
        if raw and areas[fid] and raw[-3:].isdigit():
            used[areas[fid]].add(int(raw[-3:]))
    changes={}
    skipped=[]
    def resolve(group_key):
        groups=defaultdict(list)
        for fid,raw in codes.items():
            k=group_key(fid,raw)
            if k:
                groups[k].append(fid)
        for k in sorted(groups,key=str):
            ids=sorted(groups[k],key=lambda i:(-area_of(features[i]),i))
            for fid in ids[1:]:
                raw=codes[fid]
                if not areas[fid] or not raw[-3:].isdigit():
                    if fid not in skipped:
                        skipped.append(fid)
                    continue
                n=1
                while n in used[areas[fid]]:
                    n+=1
                used[areas[fid]].add(n)
                codes[fid]=f'{raw[:-3]}{n:03d}'
                changes[fid]=(changes[fid][0] if fid in changes else raw,codes[fid])
    resolve(lambda fid,raw: key(raw) if raw else None)
    resolve(lambda fid,raw: (areas[fid],raw[-3:]) if raw and areas[fid] else None)
    return changes,skipped


def derived_after_recode(features, mapping, changes, extra_areas=()):
    """Valeurs à réécrire après un re-codage : unique_id et ea_id_as des lignes modifiées,
    equipes de toutes les lignes des aires touchées. Retourne {fid: {rôle: valeur}}."""
    uids={}
    for fid,f in features.items():
        if 'id' in mapping and fid not in changes:
            uids[fid]=value(f,mapping,'id')
        else:
            code=(changes[fid][1] if fid in changes else None) or value(f,mapping,'tc')
            area=value(f,mapping,'as')
            uids[fid]=build_unique_id(area,code) if area and code else ''
    writes=defaultdict(dict)
    if 'id' in mapping:
        for fid in changes:
            writes[fid]['id']=uids[fid]
            if 'code' in mapping:
                writes[fid]['code']=last3(uids[fid])
    if 'eq' in mapping and 'as' in mapping:
        touched={key(value(features[fid],mapping,'as')) for fid in changes}|{key(a) for a in extra_areas}
        counts=team_counts(features,mapping,uids)
        for fid,f in features.items():
            if key(value(f,mapping,'as')) in touched and counts.get(fid):
                writes[fid]['eq']=counts[fid]
    return dict(writes)


def find_gaps(features, index, area, tolerance=0.0):
    """Vides entièrement entourés par les aires. Retourne [(aire voisine, polygone du trou)] ;
    la voisine est celle qui partage la plus longue frontière avec le trou."""
    valid=[f.geometry() for f in features.values() if not f.geometry().isEmpty() and f.geometry().isGeosValid()]
    if not valid:
        return []
    merged=QgsGeometry.unaryUnion(valid)
    found=[]
    for part in merged.asGeometryCollection():
        if part.type()!=QgsWkbTypes.PolygonGeometry:
            continue
        for ring in part.asPolygon()[1:]:
            gap=QgsGeometry.fromPolygonXY([ring])
            if gap.isEmpty() or area(gap)<=0 or area(gap)<tolerance:
                continue
            best,longest=None,0.0
            for other in index.intersects(gap.boundingBox()):
                shared=gap.intersection(features[other].geometry())
                if not shared.isEmpty() and shared.length()>longest:
                    best,longest=other,shared.length()
            if best is not None:
                found.append((best,gap))
    return found


def scan(features, mapping, measure=None, tolerance=0.0, allow_multi=False):
    """Anomalies de la couche. Un chevauchement n'est retenu que s'il atteint `tolerance` (m²)."""
    area=(lambda g: measure.measureArea(g)) if measure else (lambda g: g.area())
    findings=attribute_issues(features,mapping,allow_multi)
    index=QgsSpatialIndex()
    for fid,f in features.items():
        geom=f.geometry()
        if geom.isEmpty() or not geom.isGeosValid():
            findings[(GEOM,fid,None)]=None
            continue
        for other in index.intersects(geom.boundingBox()):
            adjacent=features[other].geometry()
            pair=(min(fid,other),max(fid,other))
            if geom.isGeosEqual(adjacent):
                findings[(EQUAL,*pair)]=geom
            elif geom.intersects(adjacent) and not geom.touches(adjacent):
                shared=geom.intersection(adjacent)
                if shared.lastError():
                    raise ValueError(tr(shared.lastError()))
                parts=[p for p in polygons(shared) if area(p)>0 and area(p)>=tolerance]
                if parts:
                    findings[(OVER,*pair)]=QgsGeometry.collectGeometry(parts)
        index.addFeature(f)
    for n,(neighbour,gap) in enumerate(find_gaps(features,index,area,tolerance),1):
        findings[(GAP,neighbour,-n)]=gap
    return dict(sorted(findings.items(),key=lambda kv:(ORDER.index(kv[0][0]),kv[0][1],-1 if kv[0][2] is None else kv[0][2])))


def new_issues(before, after):
    """Anomalies présentes après et pas avant. Les trous sont comparés par leur contour, pas par leur numéro :
    un trou qui existait déjà ne compte pas comme nouveau même si l'ordre de la liste a changé."""
    old_gaps=[g for k,g in before.items() if k[0]==GAP and g is not None]
    out=set()
    for k in set(after)-set(before):
        if k[0]==GAP and after[k] is not None:
            same=False
            for g in old_gaps:
                if g.boundingBox().intersects(after[k].boundingBox()):
                    shared=g.intersection(after[k])
                    if not shared.isEmpty() and shared.area()>0:
                        same=True
                        break
            if same:
                continue
        out.add(k)
    return out


def open_copy(source, path):
    if Path(path).exists():
        raise ValueError(tr('Choisissez un nouveau nom de GeoPackage pour la copie de travail.'))
    options=QgsVectorFileWriter.SaveVectorOptions()
    options.driverName='GPKG'
    options.layerName='vaccination'
    if any(n.lower()=='fid' for n in source.fields().names()):
        options.layerOptions=['FID=atlas_fid']  # la couche source a déjà un champ « fid » (ex. shapefile, texte) : il reste un champ ordinaire
    result=QgsVectorFileWriter.writeAsVectorFormatV3(source,path,QgsProject.instance().transformContext(),options)
    if result[0]!=QgsVectorFileWriter.NoError:
        raise ValueError(tr(result[1]))
    layer=QgsVectorLayer(path+'|layername=vaccination',source.name()+' — contrôle','ogr')
    if not layer.isValid():
        raise ValueError(tr('La copie de travail est illisible.'))
    layer.setCustomProperty('AtlasSante/copie',True)
    QgsProject.instance().addMapLayer(layer)
    return layer


def journal_path(layer):
    return Path(layer.source().split('|')[0]).with_suffix('.journal.json')


def load_log(layer):
    """Le journal vit à côté du GeoPackage ; la propriété du projet sert de secours."""
    path=journal_path(layer)
    try:
        if path.exists():
            return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        pass
    return json.loads(layer.customProperty('AtlasSante/journal','[]'))


def coerce(layer, field, text):
    """Convertit le texte saisi au type du champ."""
    kind=layer.fields().field(field).type()
    try:
        if kind in (QVariant.Int,QVariant.UInt,QVariant.LongLong,QVariant.ULongLong):
            return int(float(text.replace(',','.')))
        if kind==QVariant.Double:
            return float(text.replace(',','.'))
    except ValueError:
        raise ValueError(tr('Saisissez une valeur numérique.'))
    return text


def text_of(v):
    return '' if v in (None,NULL) else str(v)


class ControlDock(QDockWidget):
    def __init__(self,iface,layer):
        super().__init__(tr('Lumio · aires de vaccination'),iface.mainWindow())
        self.setObjectName('LumioControle')
        self.iface=iface
        self.layer=layer
        self.mapping,self.ambiguous=detect(layer)
        self.measure=meter(layer)
        self.log=load_log(layer)
        self.band_removed=False
        self.undo_stack=[]
        self.original_renderer=None
        self.band=QgsRubberBand(iface.mapCanvas(),QgsWkbTypes.PolygonGeometry)
        self.band.setColor(QColor(216,82,39,125))
        body=QWidget()
        layout=QVBoxLayout(body)
        head=QHBoxLayout()
        name=QLabel(tr(layer.name()))
        name.setStyleSheet('font-weight: bold;')
        head.addWidget(name,1)
        from .aide import help_button
        from .langue import ecouter, selecteur
        sources=QPushButton(tr('Sources…'))
        sources.setToolTip(tr('Microplan, population, rivières, limites des aires de santé, liste officielle, seuils'))
        head.addWidget(sources)
        head.addWidget(selecteur(self))
        aide=help_button(self)
        aide.setText('?')
        aide.setFixedWidth(28)
        head.addWidget(aide)
        ecouter(self.language_changed)
        layout.addLayout(head)
        from .tuiles import Tuile, grille, titre
        filters=QGridLayout()
        filters.setHorizontalSpacing(6)
        filters.setVerticalSpacing(0)
        self.filters={}
        cells=[('zs','Zone de santé'),('as','Aire de santé'),('tc','Équipe (team_code)'),(None,'Type d’anomalie')]
        for n,(role,label) in enumerate(cells):
            small=QLabel(tr(label))
            small.setStyleSheet('font-size: 11px;')
            small.setEnabled(False)
            combo=QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(6)
            combo.currentIndexChanged.connect(self.filter_changed)
            if role:
                self.filters[role]=combo
            else:
                self.kinds=combo
            filters.addWidget(small,(n//2)*2,n%2)
            filters.addWidget(combo,(n//2)*2+1,n%2)
        layout.addLayout(filters)
        opts=QHBoxLayout()
        self.multi=QCheckBox(tr('Plusieurs polygones par équipe'))
        self.multi.setMinimumWidth(40)
        self.multi.setToolTip(tr('Tolérer une équipe sur plusieurs polygones'))
        self.multi.setChecked(QgsSettings().value('AtlasSante/multi',False,type=bool))
        self.multi.toggled.connect(lambda checked:self.guard(self.multi_changed))
        opts.addWidget(self.multi,1)
        self.tolerance=QDoubleSpinBox()
        self.tolerance.setDecimals(1)
        self.tolerance.setRange(0,100000)
        self.tolerance.setSuffix(tr(' m²'))
        self.tolerance.setToolTip(tr('Tolérance de chevauchement'))
        self.tolerance.setValue(float(QgsSettings().value('AtlasSante/tolerance',10.0)))
        self.tolerance.editingFinished.connect(lambda:self.guard(self.tolerance_changed))
        opts.addWidget(self.tolerance)
        layout.addLayout(opts)
        self.count=QLabel()
        self.count.setWordWrap(True)
        layout.addWidget(self.count)
        self.list=QListWidget()
        layout.addWidget(self.list,1)
        self.list.currentRowChanged.connect(self.focus)
        def tile(label,icon,fn,aide=''):
            t=Tuile(label,icon,aide)
            t.clicked.connect(lambda checked=False, fn=fn:self.guard(fn))
            return t
        from . import pieces
        # 1. Contrôler
        layout.addWidget(titre('Contrôler',1))
        layout.addWidget(grille([
            tile('Examiner','mActionIdentify',lambda:self.undoable('Correction',self.correct),'Examiner et corriger le cas choisi'),
            tile('Tout corriger','algorithms/mAlgorithmCheckGeometry',lambda:self.undoable('Correction groupée',self.correct_all),'Corriger toute la liste affichée'),
            tile('Recalculer','mActionRefresh',self.recalculate,'Recalculer tous les contrôles, y compris ceux de terrain'),
            tile('Liste des équipes','mActionOpenTable',self.compare_roster_dialog,'Comparer à la liste des équipes…')]))
        self.terrain=TerrainBox(self)
        sources.clicked.connect(lambda:self.guard(self.terrain.choose_sources))
        layout.addWidget(self.terrain)
        # 2. Retoucher
        others=Tuile('Autres…','mActionOptions','Liste localités, doublons, couleurs, champs, limites des aires de santé')
        menu=QMenu(others)
        for label,fn in [('Rattacher d’après une liste localité → équipe…',self.list_dialog),
                         ('Re-coder les doublons de team_code',lambda:self.undoable('Re-codage des doublons',self.recode_duplicates)),
                         ('Comparer aux limites des aires de santé…',self.compare_limits),
                         ('Colorer les aires selon leur état',self.colour_layer),
                         ('Retirer les couleurs',self.remove_colours),
                         ('Créer / compléter les champs',lambda:self.prepare_fields(False)),
                         ('Associer les champs…',self.choose_fields)]:
            menu.addAction(tr(label)).triggered.connect(lambda checked=False, fn=fn:self.guard(fn))
        others.clicked.connect(lambda: menu.exec(others.mapToGlobal(others.rect().bottomLeft())))
        layout.addWidget(titre('Retoucher',2))
        layout.addWidget(grille([
            tile('Éclater','algorithms/mAlgorithmMultiToSingle',lambda:pieces.explode(self),'Éclater les aires sélectionnées'),
            tile('Rattacher à…','mActionAddPart',lambda:pieces.attach(self),'Rattacher les morceaux sélectionnés à une équipe…'),
            tile('Regrouper','algorithms/mAlgorithmDissolve',lambda:pieces.regroup(self),'Regrouper les morceaux par équipe'),
            tile('Microplan','mActionSplitFeatures',self.adapt_dialog,'Adapter une aire au microplan…'),
            tile('Géoréférencer','mActionAddRasterLayer',self.georef_dialog,'Géoréférencer une carte…'),
            others]))
        # 3. Superviser
        layout.addWidget(titre('Superviser',3))
        layout.addWidget(grille([tile('Traces GPS · fiche · présentation','mActionCapturePoint',self.traces_dialog,
                                      'Rattacher les polygones d’après les traces GPS, fiche de supervision et présentation'),
                                 tile('Ratissage · plan J+1','mActionShowAllLayers',self.ratissage_dialog,
                                      'Localités non visitées d’après les traces GPS : plan de rattrapage priorisé par population, carte et export CSV')]))
        self.list.setMinimumHeight(110)
        scroll=QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMinimumWidth(80)
        scroll.setWidget(body)
        from .tuiles import icone
        bar=QHBoxLayout()
        bar.setContentsMargins(6,4,6,6)
        for label,icon,fn in [('Annuler','mActionUndo',self.undo),
                              ('Rapport Excel','mActionNewReport',self.export_excel),
                              ('Export final','mActionFileSaveAs',self.export_final)]:
            button=QPushButton(icone(icon),tr(label))
            button.setToolTip(tr({'Annuler':'Annuler la dernière correction','Rapport Excel':'Rapport Excel…','Export final':'Exporter la couche finale'}[label]))
            button.clicked.connect(lambda checked=False, fn=fn:self.guard(fn))
            bar.addWidget(button)
            if fn==self.undo:
                self.undo_btn=button
        outer=QWidget()
        ov=QVBoxLayout(outer)
        ov.setContentsMargins(0,0,0,0)
        ov.setSpacing(0)
        ov.addWidget(scroll,1)
        from qgis.PyQt.QtWidgets import QFrame
        line=QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        ov.addWidget(line)
        ov.addLayout(bar)
        self.setWidget(outer)
        self.refresh()
        layer.willBeDeleted.connect(self.close)

    def fill_gaps(self,issues,ask_each=False):
        """Rattache chaque trou à l'aire voisine qui partage la plus longue frontière."""
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
        current={f.id():f for f in self.layer.getFeatures()}
        before=self.scan(current)
        todo=[k for k in issues if k in before]
        if not todo:
            raise ValueError(tr('Les données ont changé : la liste est à jour.'))
        grown={}
        total=0.0
        for kind,fid,n in todo:
            gap=before[(kind,fid,n)]
            base=grown.get(fid) or QgsFeature(current[fid]).geometry()
            new=fit(base.combine(gap),self.layer)
            if new.isEmpty() or not new.isGeosValid():
                raise ValueError(tr('Ce trou ne peut pas être rattaché proprement. Ajustez le contour avec les outils de QGIS.'))
            grown[fid]=new
            total+=self.measure.measureArea(gap)
        candidate=dict(current)
        for fid,geom in grown.items():
            feature=QgsFeature(current[fid])
            feature.setGeometry(geom)
            candidate[fid]=feature
        after=self.scan(candidate)
        if any(k[0]==OVER for k in new_issues(before,after)):
            raise ValueError(tr('Combler ce trou créerait un chevauchement. Ajustez le contour avec les outils de QGIS.'))
        if ask_each:
            self.band.setToGeometry(grown[todo[0][1]],self.layer)
            text='Le contour agrandi est affiché sur la carte. L’appliquer ?'
        else:
            text=f'Combler {len(todo)} trous ({total:,.0f} m² au total) ?'.replace(',',' ')
        if QMessageBox.question(self,tr('Combler les trous'),tr(text))!=QMessageBox.Yes:
            self.focus(self.list.currentRow())
            return
        with edit(self.layer):
            for fid,geom in grown.items():
                if not self.layer.changeGeometry(fid,geom):
                    raise ValueError(tr('La couche a refusé la modification.'))
        self.data=current
        entries=[]
        for kind,fid,n in todo:
            gap=before[(kind,fid,n)]
            entries.append(self.stamp(GAP,fid,None,'Trou rattaché à l’aire voisine',surface_trou_m2=round(self.measure.measureArea(gap),2)))
        self.record_many(entries)
        self.layer.triggerRepaint()

    def snapshot(self):
        names=self.layer.fields().names()
        return {f.id():({n:f[n] for n in names},bytes(f.geometry().asWkb())) for f in self.layer.getFeatures()}

    def undoable(self,label,action):
        """Exécute l'action et garde de quoi la défaire."""
        before=self.snapshot()
        action()
        after=self.snapshot()
        attrs={}
        geoms={}
        for fid,(old,wkb) in before.items():
            if fid not in after:
                continue
            new,new_wkb=after[fid]
            changed={n:v for n,v in old.items() if new.get(n)!=v}
            if changed:
                attrs[fid]=changed
            if wkb!=new_wkb:
                geoms[fid]=wkb
        if attrs or geoms:
            self.undo_stack.append({'label':label,'attrs':attrs,'geoms':geoms})
            del self.undo_stack[:-20]
        self.update_undo()

    def update_undo(self):
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.undo_btn.setToolTip((tr(self.undo_stack[-1]['label']) if self.undo_stack else tr('Rien à annuler')))

    def undo(self):
        if not self.undo_stack:
            return
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
        step=self.undo_stack[-1]
        fields=self.layer.fields()
        if step.get('added') or step.get('deleted'):
            with edit(self.layer):
                for fid,old in step.get('attrs',{}).items():
                    for name,val in old.items():
                        self.layer.changeAttributeValue(fid,fields.indexOf(name),val)
                if step.get('added') and not self.layer.deleteFeatures(step['added']):
                    raise ValueError(tr('La couche a refusé l’annulation.'))
                restored=[]
                for old in step.get('deleted',[]):
                    f=QgsFeature(fields)
                    f.setGeometry(old.geometry())
                    for name in old.fields().names():
                        if fields.indexOf(name)>=0:
                            f[name]=old[name]
                    restored.append(f)
                if restored and not self.layer.addFeatures(restored):
                    raise ValueError(tr('La couche a refusé l’annulation.'))
            self.undo_stack.pop()
            self.record({'date':datetime.now().astimezone().isoformat(),'controle':'Annulation','motif':step['label']})
            self.layer.triggerRepaint()
            self.refresh()
            self.iface.messageBar().pushInfo(tr('Lumio'),trf('Annulé : {0}.', step["label"]))
            return
        with edit(self.layer):
            for fid,old in step['attrs'].items():
                for name,val in old.items():
                    if not self.layer.changeAttributeValue(fid,fields.indexOf(name),val):
                        raise ValueError(tr('La couche a refusé l’annulation.'))
            for fid,wkb in step['geoms'].items():
                geom=QgsGeometry()
                geom.fromWkb(wkb)
                if not self.layer.changeGeometry(fid,geom):
                    raise ValueError(tr('La couche a refusé l’annulation.'))
        self.undo_stack.pop()
        self.record({'date':datetime.now().astimezone().isoformat(),'controle':'Annulation','motif':step['label'],
                     'entites':sorted(set(step['attrs'])|set(step['geoms']))})
        self.layer.triggerRepaint()
        self.refresh()
        self.iface.messageBar().pushInfo(tr('Lumio'),trf('Annulé : {0}.', step["label"]))

    def list_dialog(self):
        from .listes import apply_list
        apply_list(self)

    def georef_dialog(self):
        from .georef_ui import GeorefDialog
        self._georef=GeorefDialog(self)
        self._georef.show()

    def recalculate(self):
        self.refresh()
        try:
            self.terrain.run()
        except ValueError as exc:
            self.iface.messageBar().pushInfo(tr('Lumio'), tr(str(exc)))

    def compare_limits(self):
        """Fiche de supervision des affectations et des limites (anciennement au lancement)."""
        from .supervision import supervise
        from .terrain_ui import setting
        P=QgsProject.instance()
        ref=P.mapLayer(setting('limites') or '')
        teams=P.mapLayer(setting('liste') or '')
        if not (ref or teams):
            raise ValueError(tr('Indiquez les limites des aires de santé ou la liste officielle dans « Sources… ».'))
        table,extent=supervise(self.layer,ref,teams,self.tolerance.value())
        P.addMapLayer(table)
        if extent.featureCount():
            P.addMapLayer(extent)
        path,_=QFileDialog.getSaveFileName(self,tr('Exporter la fiche de supervision'),'supervision.xlsx',tr('Classeur Excel (*.xlsx)'))
        if path:
            if not path.lower().endswith('.xlsx'):
                path+='.xlsx'
            options=QgsVectorFileWriter.SaveVectorOptions()
            options.driverName='XLSX'
            result=QgsVectorFileWriter.writeAsVectorFormatV3(table,path,P.transformContext(),options)
            if result[0]!=QgsVectorFileWriter.NoError:
                raise ValueError(tr(result[1]))
        self.iface.messageBar().pushSuccess(tr('Lumio'),tr('Fiche ajoutée au projet (couches temporaires : exportez-les pour les conserver).'))

    def traces_dialog(self):
        from .traces_ui import open_traces
        open_traces(self)

    def ratissage_dialog(self):
        from .ratissage_ui import open_ratissage
        open_ratissage(self)

    def language_changed(self):
        from .langue import retraduire
        retraduire(self)
        self.guard(self.refresh)
        self.guard(self.terrain.describe_sources)

    def adapt_dialog(self):
        from .adapt_ui import AdaptDialog
        self.refresh()
        self._adapt=AdaptDialog(self)
        self._adapt.show()

    def export_final(self):
        """Écrit une copie finale : fid, zonesante, airesante, equipes, unique_id, ea_id_as, team_code."""
        if 'tc' not in self.mapping:
            raise ValueError(tr('Champ team_code introuvable : associez-le d’abord.'))
        self.refresh()
        if self.all:
            n=len(self.all)
            answer=QMessageBox.question(self,tr('Lumio'),trf('Il reste {0} problème{1}. Exporter quand même ?', n, "s" if n>1 else ""))
            if answer!=QMessageBox.Yes:
                return
        path,_=QFileDialog.getSaveFileName(self,tr('Couche finale'),'aires_finales.gpkg',tr('GeoPackage (*.gpkg)'))
        if not path:
            return
        if not path.lower().endswith('.gpkg'):
            path+='.gpkg'
        skip={self.layer.fields().at(i).name() for i in self.layer.primaryKeyAttributes()}
        order=[self.mapping[r] for r in ('zs','as','eq','id','code','tc') if r in self.mapping]
        names=[n for n in order if n not in skip]
        left_out=[n for n in self.layer.fields().names() if n not in names and n not in skip]
        fields=[QgsField(self.layer.fields().field(n)) for n in names]
        uri=f'{QgsWkbTypes.displayString(self.layer.wkbType())}?crs={self.layer.crs().authid()}'
        memory=QgsVectorLayer(uri,'aires_finales','memory')
        memory.dataProvider().addAttributes(fields)
        memory.updateFields()
        rows=[]
        for f in self.layer.getFeatures():
            row=QgsFeature(memory.fields())
            row.setGeometry(f.geometry())
            row.setAttributes([f[n] for n in names])
            rows.append(row)
        memory.dataProvider().addFeatures(rows)
        options=QgsVectorFileWriter.SaveVectorOptions()
        options.driverName='GPKG'
        options.layerName='aires_finales'
        result=QgsVectorFileWriter.writeAsVectorFormatV3(memory,path,QgsProject.instance().transformContext(),options)
        if result[0]!=QgsVectorFileWriter.NoError:
            raise ValueError(tr(result[1]))
        final=QgsVectorLayer(path+'|layername=aires_finales','aires_finales','ogr')
        if final.isValid():
            QgsProject.instance().addMapLayer(final)
        self.record({'date':datetime.now().astimezone().isoformat(),'controle':'Export final','motif':'Ordre des champs : zonesante, airesante, equipes, unique_id, ea_id_as, team_code','champs_non_exportes':left_out,
                     'fichier':path,'problemes_restants':len(self.all)})
        self.iface.messageBar().pushSuccess(tr('Lumio'),trf('Couche finale écrite : {0}', path)+(trf(' · Champs non exportés : {0}', ", ".join(left_out)) if left_out else ''))

    def apply_list_names(self,rows):
        """Remplace le nom d'aire de la couche par celui de la liste ; recalcule unique_id, ea_id_as et équipes."""
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
        field=self.mapping['as']
        current={f.id():f for f in self.layer.getFeatures()}
        candidate=dict(current)
        changed={}
        for row in rows:
            for fid in row['ids']:
                feature=QgsFeature(candidate[fid])
                feature[field]=row['liste']
                candidate[fid]=feature
                changed[fid]=(None,None)
        writes=derived_after_recode(candidate,self.mapping,changed,extra_areas=[r['aire'] for r in rows])
        with edit(self.layer):
            for row in rows:
                for fid in row['ids']:
                    if not self.layer.changeAttributeValue(fid,self.layer.fields().indexOf(field),row['liste']):
                        raise ValueError(tr('La couche a refusé la modification.'))
            for fid,values in writes.items():
                for role,val in values.items():
                    index=self.layer.fields().indexOf(self.mapping[role])
                    if index>=0:
                        self.layer.changeAttributeValue(fid,index,val)
        self.data=current
        self.record_many([self.stamp('Nom d’aire aligné sur la liste',fid,None,'Nom d’aire repris de la liste des équipes',
                                     champ=field,avant=value(current[fid],self.mapping,'as'),apres=row['liste'])
                          for row in rows for fid in row['ids']])
        self.layer.triggerRepaint()
        self.refresh()

    def colour_layer(self):
        """Colore les polygones : rouge = à corriger, orange = aire différente de la liste, vert = en règle."""
        self.refresh()
        red=set()
        for kind,i,j in self.all:
            for fid in (i,j):
                if fid is not None and fid in self.data:
                    red.add(fid)
        orange=set()
        path=QgsSettings().value('AtlasSante/liste','')
        if path and Path(path).is_file() and 'as' in self.mapping:
            try:
                rows=compare_roster(self.data,self.mapping,read_roster(path))
            except Exception:
                rows=[]
            for row in rows:
                if row['equipes'] is None or row['polygones']!=row['equipes']:
                    orange.update(row['ids'])
        orange-=red
        if self.original_renderer is None:
            self.original_renderer=self.layer.renderer().clone()
        root=QgsRuleBasedRenderer.Rule(None)

        def add(label,expression,rgb):
            symbol=QgsSymbol.defaultSymbol(self.layer.geometryType())
            symbol.setColor(QColor(*rgb))
            symbol.setOpacity(0.75)
            root.appendChild(QgsRuleBasedRenderer.Rule(symbol,0,0,expression,label))
        ids=lambda group:'$id IN ('+','.join(str(i) for i in sorted(group))+')'
        if red:
            add(trf('À corriger ({0})', len(red)),ids(red),(214,69,65))
        if orange:
            add(trf('Aire différente de la liste ({0})', len(orange)),ids(orange),(235,160,50))
        add(trf('En règle ({0})', len(self.data)-len(red)-len(orange)),'ELSE',(90,170,110))
        self.layer.setRenderer(QgsRuleBasedRenderer(root))
        self.layer.triggerRepaint()
        self.iface.layerTreeView().refreshLayerSymbology(self.layer.id())

    def remove_colours(self):
        if self.original_renderer is None:
            raise ValueError(tr('Aucune couleur n’a été appliquée.'))
        self.layer.setRenderer(self.original_renderer.clone())
        self.original_renderer=None
        self.layer.triggerRepaint()
        self.iface.layerTreeView().refreshLayerSymbology(self.layer.id())

    def compare_roster_dialog(self):
        settings=QgsSettings()
        path=settings.value('AtlasSante/liste','')
        if not path or not Path(path).is_file():
            path,_=QFileDialog.getOpenFileName(self,tr('Liste des équipes par aire (CSV ou Excel)'),'',tr('Tableaux (*.csv *.xlsx *.xlsm)'))
            if not path:
                return
        dlg=QDialog(self)
        dlg.setWindowTitle(tr('Comparer à la liste des équipes'))
        dlg.resize(760,560)
        box=QVBoxLayout(dlg)
        top=QHBoxLayout()
        name=QLabel()
        choose=QPushButton(tr('Choisir un autre fichier…'))
        top.addWidget(name,1)
        top.addWidget(choose)
        box.addLayout(top)
        summary=QLabel()
        box.addWidget(summary)
        table=QTableWidget(0,6)
        table.setHorizontalHeaderLabels([tr('Aire (couche)'), tr('Polygones'), tr('Aire (liste)'), tr('Équipes (liste)'), tr('Écart'), tr('Remarque')])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        box.addWidget(table,1)
        hint=QLabel(tr('La liste sert de repère : seul « Appliquer les noms de la liste » modifie la couche. Double-cliquez une ligne pour la voir sur la carte.'))
        hint.setWordWrap(True)
        box.addWidget(hint)
        tools=QHBoxLayout()
        names=QPushButton(tr('Appliquer les noms de la liste…'))
        review=QPushButton(tr('Polygones à vérifier (ligne choisie)'))
        review_all=QPushButton(tr('Tous les polygones à vérifier'))
        tools.addWidget(names)
        tools.addWidget(review)
        tools.addWidget(review_all)
        box.addLayout(tools)
        bottom=QHBoxLayout()
        save=QPushButton(tr('Exporter en CSV…'))
        close=QPushButton(tr('Fermer'))
        bottom.addWidget(save)
        bottom.addStretch(1)
        bottom.addWidget(close)
        box.addLayout(bottom)
        state={'rows':[]}
        path_now=[path]
        tint=QBrush(QColor(216,160,39,70))

        def load(file):
            try:
                roster=read_roster(file)
            except Exception as exc:
                QMessageBox.warning(dlg,tr('Lumio'),tr(str(exc)))
                return False
            data={f.id():f for f in self.layer.getFeatures()}
            rows=compare_roster(data,self.mapping,roster)
            state['rows']=rows
            settings.setValue('AtlasSante/liste',file)
            path_now[0]=file
            name.setText(tr(Path(file).name))
            table.setRowCount(len(rows))
            for r,row in enumerate(rows):
                gap=None if row['equipes'] is None else row['polygones']-row['equipes']
                cells=[row['aire'],str(row['polygones']),row['liste'],'' if row['equipes'] is None else str(row['equipes']),
                       '' if gap is None else f'{gap:+d}' if gap else '0',row['note']]
                for c,text in enumerate(cells):
                    item=QTableWidgetItem(tr(text))
                    if c in (1,3,4):
                        item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter))
                    if gap or gap is None:
                        item.setBackground(tint)
                    table.setItem(r,c,item)
            polygons=sum(r['polygones'] for r in rows)
            teams=sum(r['equipes'] or 0 for r in rows)
            differ=sum(1 for r in rows if r['equipes'] is None or r['polygones']!=r['equipes'])
            summary.setText(trf('{0} polygones · {1} équipes dans la liste · écart {2:+d} · {3} aire{4} à confirmer', polygons, teams, polygons-teams, differ, "s" if differ>1 else ""))
            return True

        def zoom(row,column):
            ids=state['rows'][row]['ids']
            if ids:
                self.layer.selectByIds(ids)
                self.iface.mapCanvas().zoomToSelected(self.layer)

        def other():
            file,_=QFileDialog.getOpenFileName(dlg,tr('Liste des équipes par aire (CSV ou Excel)'),'',tr('Tableaux (*.csv *.xlsx *.xlsm)'))
            if file:
                load(file)

        def export():
            file,_=QFileDialog.getSaveFileName(dlg,tr('Exporter la comparaison'),'comparaison_equipes.csv',tr('CSV (*.csv)'))
            if not file:
                return
            with open(file,'w',encoding='utf-8-sig',newline='') as handle:
                out=csv.writer(handle,delimiter=';')
                out.writerow(['aire_couche','polygones','aire_liste','equipes_liste','ecart','remarque'])
                for row in state['rows']:
                    out.writerow([row['aire'],row['polygones'],row['liste'],'' if row['equipes'] is None else row['equipes'],
                                  '' if row['equipes'] is None else row['polygones']-row['equipes'],row['note']])

        def surplus_of(row):
            return 0 if row['equipes'] is None else row['polygones']-row['equipes']

        def inspect(rows):
            data={f.id():f for f in self.layer.getFeatures()}
            found=[]
            for row in rows:
                if surplus_of(row)>0:
                    for fid,size,reasons in suspects(data,self.mapping,row['ids'],surplus_of(row),self.measure.measureArea):
                        found.append((row['aire'],fid,size,reasons))
            if not found:
                QMessageBox.information(dlg,tr('Lumio'),tr('Aucune aire n’a plus de polygones que d’équipes dans la liste.'))
                return
            self.layer.selectByIds([fid for _,fid,_,_ in found])
            self.iface.mapCanvas().zoomToSelected(self.layer)
            lines=[f'{aire} — fid {fid} — {size:,.0f} m² — {", ".join(reasons)}'.replace(',',' ') for aire,fid,size,reasons in found]
            box=QMessageBox(dlg)
            box.setWindowTitle(tr('Polygones à vérifier'))
            box.setText(trf('{0} polygone{1} sélectionné{2} sur la carte. Ce sont des pistes : décidez vous-même lesquels sont de vrais doublons.', len(found), "s" if len(found)>1 else "", "s" if len(found)>1 else ""))
            box.setDetailedText('\n'.join(trl(lines)))
            box.exec()

        def inspect_row():
            current=table.currentRow()
            if current<0:
                QMessageBox.information(dlg,tr('Lumio'),tr('Choisissez d’abord une ligne du tableau.'))
                return
            inspect([state['rows'][current]])

        def align_names():
            rows=[r for r in state['rows'] if r['aire'] and r['liste'] and key(r['aire'])!=key(r['liste'])]
            if not rows:
                QMessageBox.information(dlg,tr('Lumio'),tr('Tous les noms d’aire correspondent déjà à la liste.'))
                return
            pick=QDialog(dlg)
            pick.setWindowTitle(tr('Appliquer les noms de la liste'))
            lay=QVBoxLayout(pick)
            lay.addWidget(QLabel(tr('Cochez les aires à renommer. Les team_code ne sont pas modifiés.')))
            lst=QListWidget()
            for row in rows:
                item=QListWidgetItem(trf('{0}  →  {1}   ({2} polygones)', row["aire"], row["liste"], row["polygones"]))
                item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked if 'confirmer' in row['note'] else Qt.CheckState.Checked)
                lst.addItem(tr(item))
            lay.addWidget(lst)
            hint2=QLabel(tr('Les lignes « nom proche » sont décochées : cochez-les seulement si c’est bien la même aire.'))
            hint2.setWordWrap(True)
            lay.addWidget(hint2)
            line=QHBoxLayout()
            cancel=QPushButton(tr('Annuler'))
            go=QPushButton(tr('Renommer'))
            go.setDefault(True)
            cancel.clicked.connect(pick.reject)
            go.clicked.connect(pick.accept)
            line.addStretch(1)
            line.addWidget(cancel)
            line.addWidget(go)
            lay.addLayout(line)
            if not pick.exec():
                return
            chosen=[row for n,row in enumerate(rows) if lst.item(n).checkState()==Qt.CheckState.Checked]
            if not chosen:
                return
            self.undoable('Noms d’aire alignés sur la liste',lambda:self.apply_list_names(chosen))
            load(path_now[0])

        choose.clicked.connect(lambda checked=False:other())
        names.clicked.connect(lambda checked=False:self.guard(align_names))
        review.clicked.connect(lambda checked=False:self.guard(inspect_row))
        review_all.clicked.connect(lambda checked=False:self.guard(lambda:inspect(state['rows'])))
        save.clicked.connect(lambda checked=False:export())
        close.clicked.connect(dlg.accept)
        table.cellDoubleClicked.connect(zoom)
        if load(path):
            dlg.exec()

    def cleanup(self):
        if self.band_removed:
            return
        self.band_removed=True
        self.band.reset(QgsWkbTypes.PolygonGeometry)
        self.iface.mapCanvas().scene().removeItem(self.band)

    def closeEvent(self,event):
        self.cleanup()
        super().closeEvent(event)

    def guard(self,fn):
        try:
            fn()
        except Exception as exc:
            QMessageBox.warning(self,tr('Lumio'),tr(str(exc)))

    def scan(self,features):
        return scan(features,self.mapping,self.measure,self.tolerance.value(),self.multi.isChecked())

    def multi_changed(self):
        QgsSettings().setValue('AtlasSante/multi',self.multi.isChecked())
        self.refresh()

    def tolerance_changed(self):
        QgsSettings().setValue('AtlasSante/tolerance',self.tolerance.value())
        self.refresh()

    def choose_fields(self):
        """Association manuelle : remplace la détection automatique pour cette couche."""
        names=self.layer.fields().names()
        options=['(aucun)']+names
        chosen={}
        for role,label in LABELS.items():
            current=self.mapping.get(role)
            item,ok=QInputDialog.getItem(self,tr('Associer les champs'),trf('Champ utilisé pour {0}', label),
                                         options,options.index(current) if current in options else 0,False)
            if not ok:
                return
            if item!=options[0]:
                chosen[role]=item
        self.layer.setCustomProperty('AtlasSante/champs',json.dumps(chosen))
        QgsProject.instance().setDirty(True)
        self.mapping,self.ambiguous=detect(self.layer)
        self.refresh()

    def label(self,f,fid):
        return ' · '.join(filter(None,[value(f,self.mapping,'as'),value(f,self.mapping,'tc'),f'id {fid}']))

    def prepare_fields(self,auto=False):
        """Crée automatiquement unique_id, ea_id_as et equipes s'ils n'existent pas et les calcule ;
        corrige les espaces d'un unique_id existant. Travaille sur la copie de travail, sans confirmation."""
        names=self.layer.fields().names()
        missing=[r for r in ('id','code','eq') if r not in self.mapping and r not in self.ambiguous]
        create,values,warnings=prepare(self.data,self.mapping,missing,names)
        fixes=len(values['id']) if 'id' in self.mapping else 0
        if not create and not fixes:
            if warnings:
                self.iface.messageBar().pushWarning(tr('Lumio'),' '.join(trl(warnings)))
            elif not auto:
                self.iface.messageBar().pushInfo(tr('Lumio'),tr('Aucun champ à créer ni à corriger.'))
            return
        if create:
            with edit(self.layer):
                for role in create:
                    name,kind,length=NEW_FIELDS[role]
                    if not self.layer.addAttribute(QgsField(name,kind,'',length)):
                        raise ValueError(trf('Impossible de créer le champ {0}.', name))
        written={}
        with edit(self.layer):
            for role in ('id','code','eq'):
                if role in create:
                    name=NEW_FIELDS[role][0]
                elif role=='id' and 'id' in self.mapping:
                    name=self.mapping['id']
                else:
                    continue
                index=self.layer.fields().indexOf(name)
                if index<0:
                    raise ValueError(trf('Champ {0} introuvable après création.', name))
                for fid,val in values[role].items():
                    self.layer.changeAttributeValue(fid,index,val)
                written[name]=len(values[role])
        saved=self.layer.customProperty('AtlasSante/champs','')
        if saved:
            manual=json.loads(saved)
            manual.update({r:NEW_FIELDS[r][0] for r in create})
            self.layer.setCustomProperty('AtlasSante/champs',json.dumps(manual))
        self.mapping,self.ambiguous=detect(self.layer)
        self.record({'date':datetime.now().astimezone().isoformat(),'controle':'Préparation des champs',
                     'champs_crees':[NEW_FIELDS[r][0] for r in create],'valeurs_ecrites':written,
                     'avertissements':warnings,'motif':'Calcul automatique'})
        self.layer.triggerRepaint()
        self.refresh()
        self.iface.messageBar().pushSuccess(tr('Lumio'),tr('Champs préparés : ')+', '.join(trl((trf('{0} ({1} valeurs)', k, v) for k,v in written.items())))+(' · '+' '.join(trl(warnings)) if warnings else ''))

    def refresh(self):
        self.data={f.id():f for f in self.layer.getFeatures()}
        self.all=self.scan(self.data)
        for entry in self.log:
            if 'affectation' in entry:
                issue=(REPEAT,entry['entite'],entry['autre'])
                if issue in self.all and self.assignment(issue)==entry['affectation']:
                    del self.all[issue]
        for role,combo in self.filters.items():
            old=combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(tr('Tous'),'')
            shown={}
            for f in self.data.values():
                text=value(f,self.mapping,role)
                if text:
                    shown.setdefault(key(text),text)
            for name in sorted(shown.values(),key=key):
                combo.addItem(tr(name),key(name))
            combo.setCurrentIndex(max(0,combo.findText(old)))
            combo.blockSignals(False)
        counts=Counter(k[0] for k in self.all)
        previous=self.kinds.currentData()
        self.kinds.blockSignals(True)
        self.kinds.clear()
        self.kinds.addItem(tr('Tous les types'),'')
        for kind in ORDER:
            if counts[kind]:
                self.kinds.addItem(trf('{0} ({1})', kind, counts[kind]),kind)
        self.kinds.setCurrentIndex(max(0,self.kinds.findData(previous or '')))
        self.kinds.blockSignals(False)
        self.filter_changed()
        self.update_undo()

    def filter_changed(self,*args):
        selected={role:c.currentData() for role,c in self.filters.items() if c.currentData()}
        kind=self.kinds.currentData()
        ids={i for i,f in self.data.items() if all(key(value(f,self.mapping,r))==v for r,v in selected.items())}
        self.visible=[issue for issue in self.all
                      if (issue[1] in ids or issue[2] in ids) and (not kind or issue[0]==kind)]
        self.list.clear()
        self.band.reset(QgsWkbTypes.PolygonGeometry)
        for name,i,j in self.visible:
            f=self.data[i]
            self.list.addItem(' · '.join(trl(filter(None,[name,value(f,self.mapping,'as'),value(f,self.mapping,'tc'),str(i) if j is None or j<0 else f'{i} / {j}']))))
        polygons_n,teams_n,multi_n=team_stats(self.data,self.mapping)
        lines=[trf('{0} entités · {1} points à vérifier', len(ids), len(self.visible))]
        classes=Counter(c for c,_ in name_classes(self.data,self.mapping).values())
        if classes:
            lines.append(trf('Noms d’aire dans team_code : {0} conformes · {1} variantes orthographiques · {2} incohérences d’affectation', classes["conforme"], classes["variante"], classes["incoherence"]))
        if teams_n:
            lines.append(trf('{0} équipes sur {1} polygones ({2} équipes couvrent plusieurs polygones)', teams_n, polygons_n, multi_n))
        if self.mapping:
            lines.append(tr('Champs reconnus : ')+', '.join(f'{LABELS[r]} → {n}' if LABELS[r]!=n else n for r,n in self.mapping.items()))
        missing=[LABELS[r] for r in LABELS if r not in self.mapping and r not in self.ambiguous]
        if missing:
            lines.append('Champs non reconnus : '+', '.join(missing)+' (bouton « Associer les champs »)')
        if self.ambiguous:
            lines.append('Champs ambigus : '+'; '.join(f'{LABELS[r]} ({", ".join(n)})' for r,n in self.ambiguous.items()))
        self.count.setText('\n'.join(trl(lines)))
        if selected and ids:
            self.iface.mapCanvas().zoomToFeatureIds(self.layer,list(ids))

    def focus(self,row):
        self.band.reset(QgsWkbTypes.PolygonGeometry)
        if row<0 or row>=len(self.visible):
            return
        issue=self.visible[row]
        ids=[i for i in issue[1:] if i in self.data]
        self.layer.selectByIds(ids)
        self.iface.mapCanvas().zoomToFeatureIds(self.layer,ids)
        shape=self.all[issue]
        if shape is not None:
            self.band.setToGeometry(shape,self.layer)

    def assignment(self,issue):
        return [[value(self.data[fid],self.mapping,role) for role in ('tc','as','zs','id')]
                for fid in issue[1:] if fid is not None]

    def record(self,entry):
        self.log.append(entry)
        self.layer.setCustomProperty('AtlasSante/journal',json.dumps(self.log,ensure_ascii=False))
        QgsProject.instance().setDirty(True)
        try:
            journal_path(self.layer).write_text(json.dumps(self.log,ensure_ascii=False,indent=2),encoding='utf-8')
        except OSError as exc:
            raise ValueError(trf('Journal non écrit à côté du GeoPackage : {0}', exc))

    def record_many(self,entries):
        self.log.extend(entries)
        self.layer.setCustomProperty('AtlasSante/journal',json.dumps(self.log,ensure_ascii=False))
        QgsProject.instance().setDirty(True)
        try:
            journal_path(self.layer).write_text(json.dumps(self.log,ensure_ascii=False,indent=2),encoding='utf-8')
        except OSError as exc:
            raise ValueError(trf('Journal non écrit à côté du GeoPackage : {0}', exc))

    def stamp(self,kind,fid,other,note,**extra):
        f=self.data.get(fid)
        entry={'date':datetime.now().astimezone().isoformat(),'controle':kind,'entite':fid,'autre':other,
               'aire':value(f,self.mapping,'as') if f else '','code':value(f,self.mapping,'tc') if f else '',
               'motif':note}
        entry.update(extra)
        return entry

    def recode_duplicates(self):
        """Re-code les team_code en doublon : un polygone garde le code, les autres reçoivent un code libre."""
        if 'tc' not in self.mapping:
            raise ValueError(tr('Champ team_code introuvable : utilisez « Associer les champs ».'))
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS avant de lancer cette opération.'))
        current={f.id():f for f in self.layer.getFeatures()}
        changes,skipped=plan_recoding(current,self.mapping,self.measure)
        if not changes:
            self.iface.messageBar().pushInfo(tr('Lumio'),tr('Aucun team_code en doublon à re-coder.')+(trf(' {0} ligne(s) ne se terminent pas par 3 chiffres.', len(skipped)) if skipped else ''))
            return
        box=QMessageBox(self)
        box.setWindowTitle(tr('Re-coder les doublons de team_code'))
        box.setText(trf('{0} polygone(s) en doublon recevront un nouveau team_code. Dans chaque groupe, le plus grand polygone garde son code.', len(changes)))
        box.setInformativeText(tr('Corrigez d’abord les noms d’aire erronés. Affichez les détails pour voir la liste complète. '
                               'unique_id, ea_id_as et equipes seront recalculés.')+(trf('\n{0} ligne(s) ne se terminent pas par 3 chiffres et sont ignorées.', len(skipped)) if skipped else ''))
        box.setDetailedText('\n'.join(trl((f'{value(current[g],self.mapping,"as")} · fid {g} : {old}  →  {new}'
                                      for g,(old,new) in sorted(changes.items())))))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        if box.exec()!=QMessageBox.Yes:
            return
        note,ok=QInputDialog.getMultiLineText(self,tr('Valider le re-codage'),tr('Motif du re-codage :'),'Unicité des team_code : un code par polygone')
        if not ok or not note.strip():
            return
        field=self.mapping['tc']
        index=self.layer.fields().indexOf(field)
        candidate={}
        for g,f in current.items():
            feature=QgsFeature(f)
            if g in changes:
                feature[field]=changes[g][1]
            candidate[g]=feature
        if any(k[0]==REPEAT for k in self.scan(candidate)):
            raise ValueError(tr('Le plan de re-codage laisse des doublons. Aucune modification n’a été faite.'))
        writes=derived_after_recode(candidate,self.mapping,changes)
        with edit(self.layer):
            for g,(old,new) in changes.items():
                if not self.layer.changeAttributeValue(g,index,new):
                    raise ValueError(tr('La couche a refusé la modification.'))
            for g,values in writes.items():
                for role,val in values.items():
                    i=self.layer.fields().indexOf(self.mapping[role])
                    if i>=0:
                        self.layer.changeAttributeValue(g,i,val)
        stamp=datetime.now().astimezone().isoformat()
        entries=[{'date':stamp,'controle':REPEAT,'entite':g,'autre':None,'aire':value(current[g],self.mapping,'as'),
                  'code':new,'motif':note.strip(),'champ':field,'avant':old,'apres':new,
                  'regle':'le plus grand polygone du groupe garde le code'} for g,(old,new) in sorted(changes.items())]
        self.record_many(entries)
        self.layer.triggerRepaint()
        self.refresh()
        self.iface.messageBar().pushSuccess(tr('Lumio'),trf('{0} team_code re-codés ; champs dérivés recalculés.', len(changes)))

    def fix_name(self,target,current,before,kind):
        """Variante orthographique : correction groupée du nom d'aire dans team_code.
        Incohérence d'affectation : on choisit si c'est team_code ou airesante qui est faux."""
        field=self.mapping['tc']
        old=current[target]
        area=value(old,self.mapping,'as')
        classes=name_classes(current,self.mapping)
        if kind==NAMEAFF:
            tokens=name_body(value(old,self.mapping,'tc')).split()
            n=classes[target][1] or len(key(area).split())
            named=' '.join(tokens[-n:]) if n else ''
            spelled={}
            for f in current.values():
                spelled.setdefault(key(value(f,self.mapping,'as')),value(f,self.mapping,'as'))
            options=['Corriger team_code (nom d’aire pris dans airesante)']
            if named in spelled and 'as' in self.mapping:
                options.append(trf('Corriger airesante (« {0} », aire indiquée par le code)', spelled[named]))
            choice,ok=QInputDialog.getItem(self,tr(kind),trf('« {0} » est affecté à l’aire « {1} ». Que corriger ?', value(old,self.mapping,"tc"), area),options,0,False)
            if not ok:
                return
            if choice.startswith('Corriger airesante'):
                return self.fix_area(target,current,spelled[named],kind)
            group=[target]
        else:
            body=name_body(value(old,self.mapping,'tc'))
            group=[g for g in current
                   if (NAMEVAR,g,None) in before
                   and name_body(value(current[g],self.mapping,'tc'))==body
                   and key(value(current[g],self.mapping,'as'))==key(area)]
        changes={g:renamed(value(current[g],self.mapping,'tc'),area,classes.get(g,('',0))[1]) for g in group}
        sample='\n'.join(f'  {value(current[g],self.mapping,"tc")}  →  {new}' for g,new in list(changes.items())[:3])
        answer=QMessageBox.question(self,tr(kind),trf('{0} ligne(s) de l’aire « {1} » :\n{2}\n\nAppliquer cette correction ?', len(changes), area, sample))
        if answer!=QMessageBox.Yes:
            return
        note,ok=QInputDialog.getMultiLineText(self,tr('Valider la correction'),tr('Motif de la correction :'))
        if not ok or not note.strip():
            return
        index=self.layer.fields().indexOf(field)
        candidate=dict(current)
        for g,new in changes.items():
            feature=QgsFeature(current[g])
            feature[field]=new
            candidate[g]=feature
        after=self.scan(candidate)
        if any((kind,g,None) in after for g in changes) or any(k[0]==REPEAT for k in new_issues(before,after)):
            raise ValueError(tr('La correction proposée ne rétablit pas la correspondance avec airesante ou crée un doublon de team_code.'))
        with edit(self.layer):
            for g,new in changes.items():
                if not self.layer.changeAttributeValue(g,index,new):
                    raise ValueError(tr('La couche a refusé la modification.'))
        self.data=current
        for g,new in changes.items():
            self.record(self.stamp(kind,g,None,note.strip(),champ=field,avant=value(current[g],self.mapping,'tc'),apres=new,
                                   classification='variante orthographique' if kind==NAMEVAR else 'incohérence d’affectation'))
        self.layer.triggerRepaint()
        self.refresh()

    def fix_area(self,target,current,area,kind,role='as'):
        """Remplace airesante (ou zonesante) d'une entité ; pour airesante, recalcule unique_id, ea_id_as, equipes."""
        field=self.mapping[role]
        old=current[target]
        note,ok=QInputDialog.getMultiLineText(self,tr('Valider la correction'),trf('{0} : « {1} » → « {2} »\nMotif de la correction :', field, value(old,self.mapping,role), area))
        if not ok or not note.strip():
            return
        candidate=dict(current)
        feature=QgsFeature(old)
        feature[field]=area
        candidate[target]=feature
        if (kind,target,None) in self.scan(candidate):
            raise ValueError(tr('La correction ne rétablit pas la correspondance.'))
        writes=derived_after_recode(candidate,self.mapping,{target:(None,None)},extra_areas=[value(old,self.mapping,'as')]) if role=='as' else {}
        with edit(self.layer):
            if not self.layer.changeAttributeValue(target,self.layer.fields().indexOf(field),area):
                raise ValueError(tr('La couche a refusé la modification.'))
            for g,values in writes.items():
                for role,val in values.items():
                    i=self.layer.fields().indexOf(self.mapping[role])
                    if i>=0:
                        self.layer.changeAttributeValue(g,i,val)
        self.data=current
        self.record(self.stamp(kind,target,None,note.strip(),champ=field,avant=value(old,self.mapping,role),apres=area,
                               **({'classification':'incohérence d’affectation'} if kind in (NAMEAFF,) else {})))
        self.layer.triggerRepaint()
        self.refresh()

    def correct(self):
        row=self.list.currentRow()
        if row<0:
            raise ValueError(tr('Sélectionnez un point à vérifier.'))
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS avant de lancer cette correction.'))
        issue=self.visible[row]
        kind,i,j=issue
        current={f.id():f for f in self.layer.getFeatures()}
        before=self.scan(current)
        if issue not in before:
            self.refresh()
            raise ValueError(tr('Les données ont changé. La liste a été actualisée.'))
        if kind==GAP:
            self.fill_gaps([issue],ask_each=True)
            self.refresh()
            return
        if kind==EQUAL:
            QMessageBox.information(self,tr('Contours identiques'),tr('Vérifiez les deux entités sélectionnées. Utilisez les outils d’édition de QGIS sur la copie pour ajuster les contours ou retirer le doublon, puis recalculez les contrôles.'))
            return
        if kind in (NAMEVAR,NAMEAFF):
            self.fix_name(i,current,before,kind)
            return
        if kind==AREAVAR:
            for role in ('as','zs'):
                if role not in self.mapping:
                    continue
                same=Counter(value(f,self.mapping,role) for f in current.values()
                             if key(value(f,self.mapping,role))==key(value(current[i],self.mapping,role)))
                if same and value(current[i],self.mapping,role)!=same.most_common(1)[0][0]:
                    self.fix_area(i,current,same.most_common(1)[0][0],kind,role)
                    return
            raise ValueError(tr('Aucune autre écriture trouvée pour cette entité.'))
        if kind==REPEAT:
            choice,ok=QInputDialog.getItem(self,tr(kind),tr('Décision pour ce team_code'),
                ['Modifier ce team_code','Confirmer que cette équipe couvre plusieurs polygones'],0,False)
            if not ok:return
            if choice.startswith('Confirmer'):
                note,ok=QInputDialog.getMultiLineText(self,tr(kind),tr('Comment cette affectation a-t-elle été vérifiée ?'))
                if ok and note.strip():
                    code=key(value(current[i],self.mapping,'tc'))
                    self.data=current
                    for g,f in current.items():
                        if key(value(f,self.mapping,'tc'))==code:
                            self.record(self.stamp(kind,g,None,note.strip(),affectation=self.assignment((kind,g,None))))
                    self.refresh()
                return
        target,other=i,j
        if kind==OVER:
            names=[self.label(current[i],i),self.label(current[j],j)]
            choice,ok=QInputDialog.getItem(self,tr(kind),tr('Retrancher le chevauchement de quelle aire ?'),names,0,False)
            if not ok:return
            if names.index(choice)==1:
                target,other=j,i
        old=current[target]
        proposed=QgsFeature(old)
        field=None
        text=''
        if kind in (OVER,GEOM):
            geom=old.geometry()
            if geom.isEmpty():
                raise ValueError(tr('Dessinez le contour manquant sur la copie dans QGIS, puis recalculez les contrôles.'))
            raw=geom.makeValid() if kind==GEOM else geom.difference(current[other].geometry())
            new=fit(raw,self.layer)
            if kind==OVER and (new.isEmpty() or not new.isGeosValid()):
                alt=fit(current[other].geometry().difference(geom),self.layer)
                if alt.isEmpty() or not alt.isGeosValid():
                    raise ValueError(tr('Retirer la zone commune ne donne une surface valide pour aucune des deux aires '
                                     '(l’une est presque entièrement couverte, ou serait coupée en plusieurs morceaux alors que '
                                     'la couche n’accepte qu’un morceau par polygone). Ajustez le contour avec les outils de QGIS.'))
                answer=QMessageBox.question(self,tr(kind),trf('Retirer la zone commune de « {0} » ne donne pas une surface valide (presque entièrement couverte, ou coupée en morceaux).\n\nLa retirer plutôt de « {1} » ?', self.label(old,target), self.label(current[other],other)))
                if answer!=QMessageBox.Yes:
                    return
                target,other=other,target
                old=current[target]
                proposed=QgsFeature(old)
                new=alt
            if new.isEmpty() or not new.isGeosValid():
                raise ValueError(tr('La proposition ne donne pas une surface valide. Ajustez cette aire avec les outils de QGIS.'))
            proposed.setGeometry(new)
        else:
            role=FIELD_OF[kind]
            if role not in self.mapping:
                raise ValueError(tr('Champ introuvable : utilisez « Associer les champs ».'))
            field=self.mapping[role]
            default=text_of(old[field])
            uid=value(old,self.mapping,'id')
            counts=team_counts(current,self.mapping)
            if kind==SPACE:
                default=fix_unique_id(uid)
            elif kind==TCSPACE:
                default=' '.join(default.split())
            elif kind in (EAMISS,EADIFF) and uid:
                default=last3(uid)
            elif kind in (EQDIFF,EQBAD) and counts.get(target):
                default=str(counts[target])
            elif kind==ZSMISS:
                default=proposed_zone(current,self.mapping,target)
            elif kind==ASMISS:
                default=proposed_area(current,self.mapping,target)
            text,ok=QInputDialog.getText(self,tr(kind),trf('Valeur proposée pour le champ « {0} » (entité {1})', field, target),text=default)
            if not ok:return
            text=text.strip()
            if not text:raise ValueError(tr('Saisissez une valeur.'))
            if role=='eq' and number(text) is None:
                raise ValueError(tr('Saisissez un nombre entier positif.'))
            proposed[field]=coerce(self.layer,field,text)
        candidate=dict(current)
        candidate[target]=proposed
        after=self.scan(candidate)
        created=new_issues(before,after)
        shared=set()
        if field is not None and field==self.mapping.get('tc'):
            shared={k for k in created if k[0]==REPEAT}
        side={k for k in created if k[0] in (EQDIFF,EADIFF)}
        if issue in after or created-shared-side:
            raise ValueError(tr('La proposition conserve le problème ou crée une nouvelle anomalie. Vérifiez la valeur ou le contour proposé.'))
        if shared:
            answer=QMessageBox.question(self,tr('Valeur déjà utilisée'),trf('« {0} » est déjà utilisé par un autre polygone. Confirmer qu’une même équipe couvre plusieurs polygones ?', text))
            if answer!=QMessageBox.Yes:
                return
        if field is None:
            self.band.setToGeometry(proposed.geometry(),self.layer)
        note,ok=QInputDialog.getMultiLineText(self,tr('Valider la correction'),trf('{0} · entité {1}\n', kind, target)+(tr('Le contour proposé est affiché sur la carte.\n') if field is None else '')+tr('Motif de la correction :'))
        if not ok or not note.strip():
            self.focus(row)
            return
        note=note.strip()
        with edit(self.layer):
            changed=self.layer.changeGeometry(target,proposed.geometry()) if field is None else self.layer.changeAttributeValue(target,self.layer.fields().indexOf(field),proposed[field])
            if not changed:raise ValueError(tr('La couche a refusé la modification.'))
        if field is None:
            a0=self.measure.measureArea(old.geometry())
            a1=self.measure.measureArea(proposed.geometry())
            extra={'surface_avant_m2':round(a0,2),'surface_apres_m2':round(a1,2),'variation_m2':round(a1-a0,2)}
        else:
            extra={'champ':field,'avant':text_of(old[field]),'apres':text}
        self.data=current
        self.record(self.stamp(kind,target,other if kind==OVER else j,note,**extra))
        self.layer.triggerRepaint()
        self.refresh()
        for k in sorted(shared,key=lambda x:(x[1],x[2] or 0)):
            if k in self.all:
                self.record(self.stamp(REPEAT,k[1],k[2],note,affectation=self.assignment(k)))
        if shared:
            self.refresh()

    def bulk_proposal(self,kind,fid,current):
        """(rôle du champ, valeur proposée) pour une correction groupée, ou None si rien n'est proposé."""
        f=current[fid]
        m=self.mapping
        tc=value(f,m,'tc') if 'tc' in m else ''
        area=value(f,m,'as') if 'as' in m else ''
        uid=value(f,m,'id') if 'id' in m else ''
        if kind==TCSPACE and tc:
            return 'tc',' '.join(tc.split())
        if kind==SPACE and uid:
            return 'id',fix_unique_id(uid)
        if kind==NOID and area and tc:
            return 'id',build_unique_id(area,tc)
        if kind in (EAMISS,EADIFF) and uid:
            return 'code',last3(uid)
        if kind in (EQBAD,EQDIFF):
            n=team_counts(current,m).get(fid)
            return ('eq',str(n)) if n else None
        if kind==ZSMISS:
            text=proposed_zone(current,m,fid)
            return ('zs',text) if text else None
        if kind==ASMISS:
            text=proposed_area(current,m,fid)
            return ('as',text) if text else None
        if kind==AREAVAR:
            for role in ('as','zs'):
                if role not in m:
                    continue
                same=Counter(value(g,m,role) for g in current.values() if key(value(g,m,role))==key(value(f,m,role)))
                if same and value(f,m,role)!=same.most_common(1)[0][0]:
                    return role,same.most_common(1)[0][0]
        return None

    def correct_all(self):
        """Applique la valeur proposée à tous les cas du même type que la ligne choisie (dans la liste affichée)."""
        if not self.visible:
            raise ValueError(tr('Aucun point à vérifier dans la liste affichée.'))
        if self.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS avant de lancer cette correction.'))
        row=self.list.currentRow()
        kind=self.visible[row if 0<=row<len(self.visible) else 0][0]
        issues=[k for k in self.visible if k[0]==kind]
        if kind==GAP:
            self.fill_gaps(issues)
            self.refresh()
            return
        if kind==OVER:
            self.fix_overlaps(issues)
            return
        if kind in (NAMEVAR,NAMEAFF,REPEAT,DUPID,COLLISION,EQUAL,GEOM,CODE):
            raise ValueError(tr('Ce type se corrige cas par cas (« Examiner et corriger »), ou avec « Re-coder les doublons de team_code ».'))
        current={f.id():f for f in self.layer.getFeatures()}
        before=self.scan(current)
        todo=[k for k in issues if k in before]
        plan={}
        skipped=0
        for k in todo:
            found=self.bulk_proposal(kind,k[1],current)
            if found:
                plan[k]=found
            else:
                skipped+=1
        if not plan:
            raise ValueError(tr('Aucune valeur n’est proposée pour ces cas : corrigez-les un par un.'))
        candidate=dict(current)
        for k,(role,text) in plan.items():
            field=self.mapping[role]
            feature=QgsFeature(candidate[k[1]])
            feature[field]=coerce(self.layer,field,text)
            candidate[k[1]]=feature
        area_changes={k[1] for k,(role,text) in plan.items() if role=='as'}
        derived={}
        if area_changes:
            olds=[value(current[fid],self.mapping,'as') for fid in area_changes]
            derived=derived_after_recode(candidate,self.mapping,{fid:(None,None) for fid in area_changes},extra_areas=olds)
            for fid,values in derived.items():
                feature=QgsFeature(candidate[fid])
                for role,val in values.items():
                    if role in self.mapping:
                        feature[self.mapping[role]]=coerce(self.layer,self.mapping[role],str(val))
                candidate[fid]=feature
        after=self.scan(candidate)
        side={EQDIFF,EADIFF}
        created={k for k in new_issues(before,after) if k[0] not in side}
        if created:
            raise ValueError(tr('Cette correction groupée créerait une nouvelle anomalie (')+tr(sorted(created)[0][0])+tr('). Corrigez ces cas un par un.'))
        fixed={k:v for k,v in plan.items() if k not in after}
        if not fixed:
            raise ValueError(tr('Les valeurs proposées ne règlent pas le problème : corrigez-les un par un.'))
        lines=[f'{value(current[k[1]],self.mapping,"as") if "as" in self.mapping else ""} · fid {k[1]} · {self.mapping[role]} : '
               f'{text_of(current[k[1]][self.mapping[role]]) or "(vide)"}  →  {text}' for k,(role,text) in sorted(fixed.items(),key=lambda x:x[0][1])]
        box=QMessageBox(self)
        box.setWindowTitle(tr('Corriger toute la liste'))
        box.setText(trf('{0} cas de « {1} » seront corrigés.', len(fixed), kind))
        box.setInformativeText(tr('Affichez les détails pour voir chaque valeur avant et après.')+(trf('\n{0} cas sans valeur proposée restent à corriger un par un.', skipped+len(plan)-len(fixed)) if skipped+len(plan)-len(fixed) else ''))
        box.setDetailedText('\n'.join(trl(lines)))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        if box.exec()!=QMessageBox.Yes:
            return
        fields=self.layer.fields()
        with edit(self.layer):
            for k,(role,text) in fixed.items():
                if not self.layer.changeAttributeValue(k[1],fields.indexOf(self.mapping[role]),candidate[k[1]][self.mapping[role]]):
                    raise ValueError(tr('La couche a refusé la modification.'))
            for fid,values in derived.items():
                for role,val in values.items():
                    index=fields.indexOf(self.mapping[role]) if role in self.mapping else -1
                    if index>=0:
                        self.layer.changeAttributeValue(fid,index,candidate[fid][self.mapping[role]])
        self.data=current
        self.record_many([self.stamp(kind,k[1],None,'Correction groupée depuis le panneau',champ=self.mapping[role],
                                     avant=text_of(current[k[1]][self.mapping[role]]),apres=text)
                          for k,(role,text) in fixed.items()])
        self.layer.triggerRepaint()
        self.refresh()
        self.iface.messageBar().pushSuccess(tr('Lumio'),trf('{0} cas corrigés.', len(fixed)))

    def fix_overlaps(self, issues):
        """Corrige tous les chevauchements affichés : la zone commune est retirée du plus grand des deux polygones
        (le plus petit garde sa forme). Si cela ne donne pas une surface valide, on essaie l'autre polygone."""
        current={f.id():f for f in self.layer.getFeatures()}
        before=self.scan(current)
        todo=[k for k in issues if k in before]
        if not todo:
            raise ValueError(tr('Les données ont changé : recalculez les contrôles.'))
        work={}
        geom=lambda fid: work.get(fid) or current[fid].geometry()
        plan=[]
        skipped=[]
        for k in todo:
            i,j=k[1],k[2]
            gi,gj=geom(i),geom(j)
            if not gi.intersects(gj) or gi.touches(gj):
                continue
            order=sorted((i,j),key=lambda f:-self.measure.measureArea(geom(f)))
            done=False
            for target,other in (order,order[::-1]):
                new=fit(geom(target).difference(geom(other)),self.layer)
                if new.isEmpty() or not new.isGeosValid():
                    continue
                removed=self.measure.measureArea(geom(target))-self.measure.measureArea(new)
                work[target]=new
                plan.append((k,target,other,removed))
                done=True
                break
            if not done:
                skipped.append(k)
        if not plan:
            raise ValueError(tr('Aucun de ces chevauchements ne peut être retiré proprement (polygone presque entièrement couvert, '
                             'ou coupé en plusieurs morceaux alors que la couche n’accepte qu’un morceau par polygone). '
                             'Corrigez-les avec les outils de QGIS.'))
        candidate=dict(current)
        for fid,g in work.items():
            feature=QgsFeature(current[fid])
            feature.setGeometry(g)
            candidate[fid]=feature
        after=self.scan(candidate)
        created={k for k in new_issues(before,after) if k[0] in (GEOM,OVER,EQUAL,GAP)}
        if created:
            raise ValueError(tr('Cette correction groupée créerait une nouvelle anomalie (')+tr(sorted(created)[0][0])+tr('). Corrigez ces chevauchements un par un (« Examiner et corriger »).'))
        lines=[trf('{0}  :  {1:,.0f} m² retirés (chevauchement avec {2})', self.label(current[t],t), r, self.label(current[o],o)).replace(',',' ')
               for k,t,o,r in plan]
        rest=[k for k in todo if k in after]
        box=QMessageBox(self)
        box.setWindowTitle(tr('Corriger les chevauchements'))
        box.setText(trf('{0} chevauchement{1}, à chaque fois du plus grand des deux polygones.', len(plan), "s seront retirés" if len(plan)>1 else " sera retiré"))
        info='Affichez les détails pour voir chaque polygone modifié. La correction peut être annulée.'
        if skipped:
            info+=trf('\n{0} cas {1} pas être corrigé{2} ainsi : à reprendre avec les outils de QGIS.', len(skipped), "ne peuvent" if len(skipped)>1 else "ne peut", "s" if len(skipped)>1 else "")
        if rest:
            info+=trf('\n{0} cas {1} un reste de chevauchement au-dessus de la tolérance.', len(rest), "gardent" if len(rest)>1 else "garde")
        box.setInformativeText(tr(info))
        box.setDetailedText('\n'.join(trl(lines)))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        if box.exec()!=QMessageBox.Yes:
            return
        def apply():
            with edit(self.layer):
                for fid,g in work.items():
                    if not self.layer.changeGeometry(fid,g):
                        raise ValueError(tr('La couche a refusé la modification.'))
        self.undoable('Chevauchements corrigés',apply)
        self.data=current
        self.record_many([self.stamp(OVER,t,o,'Correction groupée : chevauchement retiré du plus grand polygone',
                                     surface_retiree_m2=round(r,2)) for k,t,o,r in plan])
        self.layer.triggerRepaint()
        self.refresh()
        self.iface.messageBar().pushSuccess(tr('Lumio'),trf('{0} chevauchements corrigés.', len(plan)))

    def mark_start(self):
        """Note l'état de départ (une seule fois) pour le rapport avant/après."""
        if any(e.get('controle')=='Départ' for e in self.log):
            return
        self.refresh()
        self.record({'date':datetime.now().astimezone().isoformat(),'controle':'Départ',
                     'bilan':dict(Counter(k[0] for k in self.all)),'polygones':len(self.data),
                     'motif':'État au début du contrôle'})

    @staticmethod
    def write_sheets(path, sheets):
        """Écrit un classeur Excel à plusieurs feuilles avec le pilote XLSX de QGIS : [(nom, en-têtes, lignes)]."""
        if os.path.exists(path):
            os.remove(path)
        for number,(name,header,rows) in enumerate(sheets):
            name,header=tr(name)[:31],[tr(h) for h in header]
            memory=QgsVectorLayer('None?encoding=UTF-8',name,'memory')
            memory.dataProvider().addAttributes([QgsField(h,QVariant.String) for h in header])
            memory.updateFields()
            features=[]
            for row in rows:
                feature=QgsFeature(memory.fields())
                feature.setAttributes(['' if c is None else tr(str(c)) for c in row])
                features.append(feature)
            memory.dataProvider().addFeatures(features)
            options=QgsVectorFileWriter.SaveVectorOptions()
            options.driverName='XLSX'
            options.layerName=name
            if number:
                options.actionOnExistingFile=QgsVectorFileWriter.CreateOrOverwriteLayer
            result=QgsVectorFileWriter.writeAsVectorFormatV3(memory,path,QgsProject.instance().transformContext(),options)
            if result[0]!=QgsVectorFileWriter.NoError:
                raise ValueError(trf('Feuille « {0} » : {1}', name, result[1]))

    def export_excel(self):
        """Rapport Excel : résumé, avant/après, corrections, comparaison à la liste, problèmes restants."""
        self.refresh()
        path,_=QFileDialog.getSaveFileName(self,tr('Rapport Lumio'),'rapport_lumio.xlsx',tr('Classeur Excel (*.xlsx)'))
        if not path:
            return
        if not path.lower().endswith('.xlsx'):
            path+='.xlsx'
        now=Counter(k[0] for k in self.all)
        start=next((e for e in self.log if e.get('controle')=='Départ'),None)
        before=start['bilan'] if start else {}
        corrections=[e for e in self.log if e.get('controle') not in ('Départ',)]
        cancelled=sum(1 for e in corrections if e.get('controle')=='Annulation')
        done=len(corrections)-cancelled
        roster_name=''
        roster_rows=[]
        saved=QgsSettings().value('AtlasSante/liste','')
        if saved and Path(saved).is_file() and 'as' in self.mapping:
            try:
                rows=compare_roster(self.data,self.mapping,read_roster(saved))
                roster_name=Path(saved).name
                for r in rows:
                    gap='' if r['equipes'] is None else r['polygones']-r['equipes']
                    roster_rows.append([r['aire'],r['polygones'],r['liste'],'' if r['equipes'] is None else r['equipes'],gap,r['note']])
            except Exception:
                roster_name=''
        summary=[['Couche',self.layer.name()],
                 ['Date du rapport',datetime.now().astimezone().strftime('%d/%m/%Y %H:%M')],
                 ['Polygones',len(self.data)],
                 ['Problèmes au départ',sum(before.values()) if start else 'non enregistré'],
                 ['Problèmes restants',sum(now.values())],
                 ['Corrections enregistrées',done],
                 ['Annulations',cancelled],
                 ['Liste des équipes comparée',roster_name or 'aucune']]
        if roster_rows:
            summary.append(['Équipes dans la liste',sum(r[3] for r in roster_rows if r[3]!='')])
        kinds=[k for k in ORDER if before.get(k) or now.get(k)]+[k for k in set(before)|set(now) if k not in ORDER]
        sheets=[('Résumé',['Élément','Valeur'],summary),
                ('Avant-après',['Type de problème','Au départ','Maintenant'],[[k,before.get(k,0) if start else '',now.get(k,0)] for k in kinds]),
                ('Corrections',['Date','Contrôle','Entité','Aire','Code','Champ','Avant','Après','Motif'],
                 [[e.get('date','')[:19].replace('T',' '),e.get('controle',''),e.get('entite',''),e.get('aire',''),e.get('code',''),
                   e.get('champ',''),e.get('avant',''),e.get('apres',''),e.get('motif','')] for e in corrections])]
        if roster_rows:
            sheets.append(('Comparaison liste',['Aire (couche)','Polygones','Aire (liste)','Équipes (liste)','Écart','Remarque'],roster_rows))
        sheets.append(('Problèmes restants',['Type','Aire','Code','Entité'],
                       [[k,value(self.data[i],self.mapping,'as') if 'as' in self.mapping else '',value(self.data[i],self.mapping,'tc') if 'tc' in self.mapping else '',i]
                        for k,i,j in self.all if i in self.data]))
        sheets.extend(self.terrain.sheets())
        self.write_sheets(path,sheets)
        self.iface.messageBar().pushSuccess(tr('Lumio'),trf('Rapport écrit : {0}', path))

    def export(self):
        self.refresh()
        path,_=QFileDialog.getSaveFileName(self,tr('Rapport Lumio'),'rapport_lumio.json',tr('Rapport JSON (*.json)'))
        if path:
            report={'couche':self.layer.name(),'champs':self.mapping,'tolerance_m2':self.tolerance.value(),
                    'bilan':dict(Counter(k[0] for k in self.all)),
                    'classification_noms':dict(Counter(c for c,_ in name_classes(self.data,self.mapping).values())),
                    'anomalies':[{'controle':k,'entite':i,'autre':j} for k,i,j in self.all],'journal':self.log}
            Path(path).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

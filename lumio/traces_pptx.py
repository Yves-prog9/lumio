"""Présentation PowerPoint de supervision GPS, remplie à partir d'un modèle (sans bibliothèque externe).

Le modèle `modeles/supervision.pptx` contient des repères {{…}} dans les textes, quatre graphiques natifs
(entonnoir, progression, quatre cases, aires à suivre) et deux images (carte, zoom). On remplace les repères,
les données des graphiques (valeurs écrites dans le graphique, modifiables dans PowerPoint) et les images.
"""
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

from qgis.core import (QgsFeature, QgsField, QgsFillSymbol, QgsGeometry, QgsGraduatedSymbolRenderer,
                       QgsMapRendererParallelJob, QgsMapSettings, QgsPalLayerSettings, QgsRectangle,
                       QgsRendererRange, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer,
                       QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QSize, QVariant
from qgis.PyQt.QtGui import QColor

from . import terrain as T
from . import traces as TR
from .langue import tr, trf
from .supervision import key, value

MODELE = Path(__file__).parent / 'modeles' / 'supervision.pptx'
CLASSES = [(0, 10, 'E24B4A'), (10, 25, 'F2A65A'), (25, 50, 'F2D16B'), (50, 101, '2F9E4F')]


def _num(n):
    return f'{n:,}'.replace(',', ' ')


# ---------- chiffres ----------
def figures(result, data, mapping, sheets):
    """Tous les chiffres de la présentation, comptés par équipe (une aire de vaccination par équipe)."""
    eq = [r for r in sheets[2][2] if r[0] != tr('(hors couche)')]
    aires = []
    for r in sheets[1][2]:
        aires.append({'aire': str(r[0]), 'n': int(r[1]), 'own': int(r[2]), 'pct': int(str(r[3]).split()[0] or 0),
                      'half': int(r[4]), 'others': int(r[5]), 'none': int(r[6])})
    n = sum(a['n'] for a in aires)
    own = sum(a['own'] for a in aires)
    half = sum(a['half'] for a in aires)
    none = sum(a['none'] for a in aires)
    others = sum(a['others'] for a in aires)
    by = defaultdict(list)
    for p in result['pieces']:
        by[T.nkey(p['code'])].append(p)
    days = result['all_days']
    first_own, first_any = {}, {}
    for k, ps in by.items():
        if sum(p['work'].get(k, 0) for p in ps) >= TR.VISITE_MIN:
            ds = [p['own_days'][0] for p in ps if p['own_days']]
            if ds:
                first_own[k] = min(ds)
        if sum(p['minutes'] for p in ps) >= TR.VISITE_MIN:
            ds = [p['any_days'][0] for p in ps if p['any_days']]
            if ds:
                first_any[k] = min(ds)
    cum_own = [sum(1 for d0 in first_own.values() if d0 <= d) for d in days]
    cum_any = [sum(1 for d0 in first_any.values() if d0 <= d) for d in days]
    temp = result.get('temp') or {'teams': {}}
    allm = [sum(t['mins'][i] for t in temp['teams'].values()) for i in range(4)]
    tm = sum(allm)
    scatter = []
    for r in eq:
        t = temp['teams'].get(T.nkey(r[1]))
        if t is None or not r[3]:
            continue
        scatter.append((int(str(r[3]).split()[0]), round(t['mins'][3] / 60, 1)))
    quad = Counter(('peu' if x < 50 else 'bien') + ('_chaud' if y > 5 else '_ok') for x, y in scatter)
    return {'n': n, 'own': own, 'half': half, 'none': none, 'others': others, 'any': n - none, 'aires': aires,
            'days': [d.strftime('%d/%m') for d in days], 'cum_own': cum_own, 'cum_any': cum_any,
            't28': round(100 * allm[1] / tm) if tm else None, 't25': round(100 * allm[3] / tm) if tm else None,
            'alert': sum(1 for r in eq if r[-1]), 'nteams': len(eq), 'scatter': scatter, 'quad': quad,
            'has_temp': bool(tm)}


def textes(F, zone, periode):
    pct = lambda a, b: round(100 * a / b) if b else 0
    top = sorted(F['aires'], key=lambda a: -a['pct'])
    above = sum(1 for a in top if a['pct'] >= 50)
    miss = sorted(({'aire': a['aire'], 'k': a['others'] + a['none'], 'n': a['n']} for a in F['aires']),
                  key=lambda r: -r['k'])[:10]
    tot = sum(r['k'] for r in miss)
    d3 = F['cum_any'][2] if len(F['cum_any']) > 2 else (F['cum_any'][-1] if F['cum_any'] else 0)
    dend = F['cum_any'][-1] if F['cum_any'] else 0
    part = pct(F['own'], F['n'])
    if part < 25:
        t2 = tr('Moins d’une équipe sur quatre a travaillé dans sa propre aire de vaccination')
    elif part < 50:
        t2 = tr('Moins de la moitié des équipes ont travaillé dans leur propre aire de vaccination')
    else:
        t2 = trf('{0} % des équipes ont travaillé dans leur propre aire de vaccination', part)
    zero = [a['aire'] for a in top if a['pct'] == 0]
    q = F['quad']
    v = {
        'TITRE': trf('Supervision GPS des équipes — ZS {0}', zone),
        'SOUS_TITRE': trf('{0} · analyse Lumio', periode),
        'PIED': trf('Lumio · traces GPS · ZS {0}, {1}', zone, periode),
        'T2': t2,
        'K1V': f'{part} %', 'K1L': tr('des aires de vaccination visitées par leur équipe'),
        'K1S': trf('{0} équipes sur {1}', F['own'], F['n']),
        'K2V': f"{pct(F['none'], F['n'])} %", 'K2L': tr('des aires de vaccination visitées par aucune équipe'),
        'K2S': trf('{0} équipes', F['none']),
        'K3V': f"{F['t28']} %" if F['has_temp'] else '—', 'K3L': tr('du temps mesuré entre 2 et 8 °C'),
        'K3S': trf('{0} % au-dessus de 25 °C', F['t25']) if F['has_temp'] else tr('pas de température'),
        'K4V': str(F['alert']), 'K4L': tr('équipes avec au moins une alerte'), 'K4S': trf('sur {0} équipes', F['nteams']),
        'T3': trf('Sur {0} équipes, {1} ont travaillé dans leur aire et {2} l’ont couverte à moitié', F['n'], F['own'], F['half']),
        'C3A': trf('{0} aires', F['none']), 'C3B': trf('{0} aires', F['others']),
        'T4': (trf('{0} aires de santé sur {1} ont plus de la moitié de leurs équipes dans leur aire', above, len(top)) if above > 1
               else trf('{0} aire de santé sur {1} a plus de la moitié de ses équipes dans son aire', above, len(top))),
        'MIEUX': ' · '.join(f"{a['aire']} {a['pct']} %" for a in top[:4]),
        'AUCUNE_TITRE': tr('Aucune équipe dans son aire') if zero else tr('Les moins suivies'),
        'AUCUNE': ' · '.join(zero) if zero else ' · '.join(f"{a['aire']} {a['pct']} %" for a in top[-4:]),
        'T5': tr('Progression des aires de vaccination visitées, jour par jour'),
        'C5V': f'{pct(d3, dend)} %',
        'C5T': trf('des aires de vaccination visitées pendant la campagne l’étaient dès le 3e jour ({0}).',
                   F['days'][2] if len(F['days']) > 2 else (F['days'][-1] if F['days'] else '')),
        'T6': trf('{0} équipes cumulent peu de visites et plus de 5 h au-dessus de 25 °C', q.get('peu_chaud', 0))
        if F['has_temp'] else tr('Couverture de l’aire et température (pas de température dans les traces)'),
        'Q1': str(q.get('peu_chaud', 0)), 'Q2': str(q.get('bien_chaud', 0)), 'Q3': str(q.get('peu_ok', 0)),
        'Q4': str(q.get('bien_ok', 0)),
        'T7': trf('{0} aires de santé regroupent {1} équipes qui n’ont pas travaillé dans leur aire', len(miss), tot),
        'A1': trf('Revoir avec les IT de {0} où les équipes ont réellement travaillé.',
                  ' et '.join(r['aire'] for r in miss[:2]) or '—'),
        'NOTE_1': tr('Positions GPS des équipes croisées avec la couche des aires de vaccination. Une aire de vaccination = le polygone d’une équipe.'),
        'NOTE_2': tr('Visitée = au moins 10 minutes d’arrêt de l’équipe dans son polygone (marge de 50 m). Les arrêts au point de départ commun sont retirés. Température : vérifier où le boîtier est fixé (dans ou hors de la glacière).'),
        'NOTE_4': tr('Pourcentage = part des équipes de l’aire de santé qui ont passé au moins 10 minutes dans leur propre aire de vaccination.'),
        'NOTE_6': tr('Un point par équipe ; bien visité = au moins 50 % de sa surface ; chaud = plus de 5 h au-dessus de 25 °C.'),
        'NOTE_7': tr('Entre parenthèses : nombre d’équipes de l’aire de santé. Barre = équipes dont l’aire de vaccination n’a pas reçu 10 minutes de travail de leur équipe.'),
    }
    charts = [
        [{'name': tr('Aires de vaccination'),
          'cats': [tr('Aires de vaccination (équipes)'), tr('Visitées par une équipe'), tr('Visitées par leur équipe'),
                   tr('Couvertes à 50 % par leur équipe')],
          'vals': [F['n'], F['any'], F['own'], F['half']]}],
        [{'name': tr('Aires visitées par une équipe'), 'cats': F['days'], 'vals': F['cum_any']},
         {'name': tr('Aires visitées par leur équipe'), 'cats': F['days'], 'vals': F['cum_own']}],
        [{'name': tr('Équipes'), 'x': [p[0] for p in F['scatter']], 'y': [p[1] for p in F['scatter']]}],
        [{'name': tr('Équipes hors de leur aire'), 'cats': [f"{r['aire']} ({r['n']})" for r in miss],
          'vals': [r['k'] for r in miss]}],
    ]
    return v, charts


# ---------- écriture du fichier ----------
def _str_lit(items):
    pts = ''.join(f'<c:pt idx="{i}"><c:v>{escape(str(s))}</c:v></c:pt>' for i, s in enumerate(items))
    return f'<c:strLit><c:ptCount val="{len(items)}"/>{pts}</c:strLit>'


def _num_lit(items):
    pts = ''.join(f'<c:pt idx="{i}"><c:v>{x}</c:v></c:pt>' for i, x in enumerate(items))
    return f'<c:numLit><c:formatCode>General</c:formatCode><c:ptCount val="{len(items)}"/>{pts}</c:numLit>'


def _chart(xml, series):
    sers = list(re.finditer(r'<c:ser>.*?</c:ser>', xml, re.S))
    out, last = [], 0
    for m, s in zip(sers, series):
        block = m.group(0)
        block = re.sub(r'<c:tx>.*?</c:tx>', f'<c:tx><c:v>{escape(s["name"])}</c:v></c:tx>', block, count=1, flags=re.S)
        if 'x' in s:
            block = re.sub(r'<c:xVal>.*?</c:xVal>', f'<c:xVal>{_num_lit(s["x"])}</c:xVal>', block, count=1, flags=re.S)
            block = re.sub(r'<c:yVal>.*?</c:yVal>', f'<c:yVal>{_num_lit(s["y"])}</c:yVal>', block, count=1, flags=re.S)
        else:
            block = re.sub(r'<c:cat>.*?</c:cat>', f'<c:cat>{_str_lit(s["cats"])}</c:cat>', block, count=1, flags=re.S)
            block = re.sub(r'<c:val>.*?</c:val>', f'<c:val>{_num_lit(s["vals"])}</c:val>', block, count=1, flags=re.S)
        out.append(xml[last:m.start()])
        out.append(block)
        last = m.end()
    out.append(xml[last:])
    xml = ''.join(out)
    return re.sub(r'<c:externalData[^>]*>.*?</c:externalData>|<c:externalData[^>]*/>', '', xml, flags=re.S)


def write(path, values, charts, images):
    """images : {'image-4-1.png': bytes, 'image-4-2.png': bytes}"""
    with zipfile.ZipFile(MODELE) as src, zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            name = item.filename
            if name.startswith('ppt/embeddings/') or (name.startswith('ppt/charts/_rels/')):
                continue
            data = src.read(name)
            base = name.rsplit('/', 1)[-1]
            if name.startswith('ppt/media/') and base in images:
                data = images[base]
            elif name.endswith('.xml') or name.endswith('.rels'):
                text = data.decode('utf-8')
                if '{{' in text:
                    text = re.sub(r'\{\{([A-Z0-9_]+)\}\}', lambda m: escape(str(values.get(m.group(1), ''))), text)
                m = re.match(r'ppt/charts/chart(\d+)\.xml$', name)
                if m and int(m.group(1)) <= len(charts):
                    text = _chart(text, charts[int(m.group(1)) - 1])
                if name == '[Content_Types].xml':
                    text = re.sub(r'<Override PartName="/ppt/embeddings/[^"]*"[^>]*/>', '', text)
                data = text.encode('utf-8')
            dst.writestr(item, data)


# ---------- cartes ----------
def _render(layer, extent, size):
    ms = QgsMapSettings()
    ms.setLayers([layer])
    ms.setDestinationCrs(layer.crs())
    ms.setOutputSize(QSize(*size))
    ms.setExtent(extent)
    ms.setBackgroundColor(QColor(255, 255, 255, 0))
    job = QgsMapRendererParallelJob(ms)
    job.start()
    job.waitForFinished()
    from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    job.renderedImage().save(buf, 'PNG')
    return bytes(ba)


def maps(aires, data, mapping, boundaries=None, crs=None):
    """Carte des aires de santé colorées selon la part d'équipes dans leur aire, et zoom sur les plus petites."""
    pct = {key(a['aire']): a['pct'] for a in aires}
    names = {key(a['aire']): a['aire'] for a in aires}
    geoms = {}
    if boundaries is not None:
        fa = next((n for n in boundaries.fields().names() if n.lower() == 'airesante'), None) or \
            next((n for n in boundaries.fields().names() if 'aire' in n.lower()), None)
        if fa:
            for f in boundaries.getFeatures():
                k = key(f[fa])
                if k in pct and f.hasGeometry():
                    geoms[k] = QgsGeometry(f.geometry())
            crs = boundaries.crs()
    if not geoms:
        groups = defaultdict(list)
        for f in data.values():
            groups[key(value(f, mapping, 'as'))].append(f.geometry())
        geoms = {k: QgsGeometry.unaryUnion(v).convexHull() for k, v in groups.items() if k in pct}
    lay = QgsVectorLayer(f'MultiPolygon?crs={crs.authid()}', 'aires', 'memory')
    lay.dataProvider().addAttributes([QgsField('pct', QVariant.Int), QgsField('lab', QVariant.String)])
    lay.updateFields()
    feats = []
    for k, g in geoms.items():
        q = QgsFeature(lay.fields())
        g.convertToMultiType()
        q.setGeometry(g)
        q.setAttributes([pct[k], f'{names[k]}\n{pct[k]} %'])
        feats.append(q)
    lay.dataProvider().addFeatures(feats)
    ranges = [QgsRendererRange(lo, hi - 0.01, QgsFillSymbol.createSimple(
        {'color': '#' + c, 'outline_color': '255,255,255', 'outline_width': '0.5'}), f'{lo}-{hi}') for lo, hi, c in CLASSES]
    lay.setRenderer(QgsGraduatedSymbolRenderer('pct', ranges))
    lab = QgsPalLayerSettings()
    lab.fieldName = 'lab'
    fmt = QgsTextFormat()
    fmt.setSize(13)
    fmt.setColor(QColor('#1D3A55'))
    b = QgsTextBufferSettings()
    b.setEnabled(True)
    b.setSize(1.2)
    fmt.setBuffer(b)
    lab.setFormat(fmt)
    lay.setLabeling(QgsVectorLayerSimpleLabeling(lab))
    lay.setLabelsEnabled(True)
    ext = lay.extent()
    ext.scale(1.03)
    main = _render(lay, ext, (1400, 1100))
    small = sorted(geoms.values(), key=lambda g: g.area())[:6]
    e = QgsRectangle()
    for g in small:
        e.combineExtentWith(g.boundingBox())
    e.scale(1.25)
    zoom = _render(lay, e, (430, 330))
    return {'image-4-1.png': main, 'image-4-2.png': zoom}


def presentation(path, result, data, mapping, sheets, layer, zone, periode, boundaries=None):
    F = figures(result, data, mapping, sheets)
    values, charts = textes(F, zone, periode)
    images = maps(F['aires'], data, mapping, boundaries, layer.crs())
    write(path, values, charts, images)
    return path

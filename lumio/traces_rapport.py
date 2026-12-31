"""Fiche de supervision GPS par équipe : classeur Excel et cartes PDF par aire de santé."""
from collections import defaultdict
from statistics import median

from qgis.core import (QgsCategorizedSymbolRenderer, QgsFeature, QgsField, QgsFillSymbol, QgsGeometry,
                       QgsMapRendererParallelJob, QgsMapSettings, QgsPalLayerSettings, QgsProject,
                       QgsRectangle, QgsRendererCategory, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer,
                       QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QMarginsF, QRectF, QSize, QSizeF, Qt, QVariant
from qgis.PyQt.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter

from . import terrain as T
from . import traces as TR
from .langue import tr, trf
from .supervision import key, value

SEUIL_VISITE = 0.5     # moins de la moitié des polygones visités par l'équipe → alerte
SEUIL_AILLEURS = 0.5   # plus de la moitié du temps hors de ses polygones → alerte
CARTE = {'visité par son équipe': '47,158,79', 'visité par une autre équipe': '239,159,39',
         'non visité': '226,75,74'}


def hm(t):
    return t.strftime('%H:%M') if t else ''


def mid_time(times):
    if not times:
        return None
    secs = sorted(t.hour * 3600 + t.minute * 60 for t in times)
    m = secs[len(secs) // 2]
    from datetime import time
    return time(m // 3600, (m % 3600) // 60)


def pct(a, b):
    return f'{100 * a / b:.0f} %' if b else ''


def build(result, data, mapping):
    """Feuilles du classeur : [(nom, en-têtes, lignes)] et l'état de chaque morceau pour les cartes."""
    pieces = result['pieces']
    teams = result['teams']
    days_all = result['all_days']
    layer_teams = {}
    for fid, f in data.items():
        code = value(f, mapping, 'tc')
        layer_teams.setdefault(T.nkey(code), (code, value(f, mapping, 'as')))
    by_team = defaultdict(list)
    for p in pieces:
        by_team[T.nkey(p['code'])].append(p)
    carte = []
    for p in pieces:
        own = p['work'].get(T.nkey(p['code']), 0.0)
        if own >= TR.VISITE_MIN:
            etat = 'visité par son équipe'
        elif p['minutes'] >= TR.VISITE_MIN:
            etat = 'visité par une autre équipe'
        else:
            etat = 'non visité'
        carte.append(etat)
    rows, alerts_by_area = [], defaultdict(int)
    keys = sorted(set(layer_teams) | {k for k, i in teams.items() if i['own'] + i['same_area'] + i['other_area'] > 0},
                  key=lambda k: (k not in layer_teams, str(layer_teams[k][1]) if k in layer_teams else '',
                                 str(layer_teams[k][0]) if k in layer_teams else teams[k]['name']))
    # jours de campagne propres à chaque aire : ceux où au moins une de ses équipes a des traces
    area_days = defaultdict(set)
    for k, (code, aire) in layer_teams.items():
        if k in teams:
            area_days[key(aire)] |= set(teams[k]['days'])
    etat_equipe = {}   # k -> 'visitée' | 'autres seulement' | 'non visitée'
    for k in keys:
        code, aire = layer_teams[k] if k in layer_teams else (teams[k]['name'], tr('(hors couche)'))
        campagne = sorted(area_days.get(key(aire), set())) or days_all
        mine = by_team.get(k, [])
        own_min = sum(p['work'].get(k, 0.0) for p in mine)
        other_min = sum(v for p in mine for kk, v in p['work'].items() if kk != k)
        area_all = sum(p['area_m2'] for p in mine)
        area_vis = sum(p['area_m2'] for p in mine if p['work'].get(k, 0.0) >= TR.VISITE_MIN)
        if mine:
            etat_equipe[k] = ('visitée' if own_min >= TR.VISITE_MIN else
                              'autres seulement' if other_min >= TR.VISITE_MIN else 'non visitée')
        visitee = tr('oui') if own_min >= TR.VISITE_MIN else tr('non')
        info = teams.get(k)
        alerts = []
        if mine and own_min < TR.VISITE_MIN:
            alerts.append(tr('aire de vaccination non visitée par son équipe'))
        elif mine and area_all and area_vis < SEUIL_VISITE * area_all:
            alerts.append(tr('moins de la moitié de sa surface visitée'))
        if info is None:
            alerts.append(tr('aucune trace GPS'))
            rows.append([aire, code, visitee if mine else '', pct(area_vis, area_all), f'{own_min:.0f}', f'{other_min:.0f}',
                         0, len(campagne), '', '', '', '', '', '', '', '; '.join(alerts)])
            alerts_by_area[key(aire)] += 1
            continue
        work = info['own'] + info['same_area'] + info['other_area'] + info['outside']
        days = sorted(info['days'])
        missing = [d for d in campagne if d not in info['days']]
        starts = [info['days'][d][0] for d in days]
        ends = [info['days'][d][1] for d in days]
        per_day = sum(info['work_by_day'].values()) / len(days) / 60 if days else 0
        if work and (work - info['own']) > SEUIL_AILLEURS * work:
            alerts.append(tr('travaille surtout hors de son aire de vaccination'))
        if info['other_area'] > 0.2 * work if work else False:
            alerts.append(tr('beaucoup de temps dans une autre aire'))
        if missing:
            alerts.append(trf('{0} jour(s) sans trace', len(missing)))
        if not mine:
            alerts.append(tr('équipe absente de la couche'))
        if alerts:
            alerts_by_area[key(aire)] += 1
        rows.append([aire, code, visitee if mine else '', pct(area_vis, area_all), f'{own_min:.0f}', f'{other_min:.0f}',
                     len(days), len(missing), hm(mid_time(starts)), hm(mid_time(ends)), f'{per_day:.1f}',
                     pct(info['own'], work), pct(info['same_area'], work), pct(info['other_area'], work),
                     pct(info['outside'], work), '; '.join(alerts)])
    equipes = ('Équipes', ['Aire', 'Équipe', 'Visitée par son équipe', '% de sa surface visitée',
                           'Minutes de l’équipe dans son aire', 'Minutes des autres équipes dans son aire',
                           'Jours avec traces', 'Jours sans trace', 'Début (médiane)',
                           'Fin (médiane)', 'Arrêts de travail par jour (h)', 'Dans son aire de vaccination',
                           'Ailleurs dans l’aire de santé', 'Dans une autre aire de santé', 'Hors polygones', 'Alertes'], rows)
    by_area = defaultdict(lambda: [0, 0, 0, 0, 0])
    names = {}
    for k, (code, aire) in layer_teams.items():
        if k not in etat_equipe:
            continue
        a = by_area[key(aire)]
        names[key(aire)] = aire
        a[0] += 1
        e = etat_equipe[k]
        a[1] += e == 'visitée'
        mine = by_team.get(k, [])
        tot_a = sum(p['area_m2'] for p in mine)
        a[2] += tot_a > 0 and sum(p['area_m2'] for p in mine if p['work'].get(k, 0.0) >= TR.VISITE_MIN) >= SEUIL_VISITE * tot_a
        a[3] += e == 'autres seulement'
        a[4] += e == 'non visitée'
    aires = ('Aires', ['Aire', 'Équipes (aires de vaccination)', 'Visitées par leur équipe', '% visitées par leur équipe',
                       'Couvertes à au moins 50 % par leur équipe', 'Travaillées seulement par d’autres équipes',
                       'Non visitées', 'Équipes avec alerte'],
             [[names[a], v[0], v[1], pct(v[1], v[0]), v[2], v[3], v[4], alerts_by_area.get(a, 0)]
              for a, v in sorted(by_area.items())])
    n_eq = sum(v[0] for v in by_area.values())
    tot_eq = [sum(v[i] for v in by_area.values()) for i in range(5)]
    non = ('Morceaux non visités', ['Aire', 'Équipe', 'Polygone', 'Morceau', 'Surface (m²)'],
           [[p['aire'], p['code'], p['fid'], p['part'] + 1, f"{p['area_m2']:.0f}"]
            for p, etat in zip(pieces, carte) if etat == 'non visité'])
    jours = []
    for k in keys:
        info = teams.get(k)
        if not info:
            continue
        for d in sorted(info['days']):
            a, b, n = info['days'][d]
            jours.append([layer_teams.get(k, (info['name'],))[0], d.isoformat(), hm(a), hm(b), n,
                          f"{info['work_by_day'].get(d, 0):.0f}"])
    par_jour = ('Par jour', ['Équipe', 'Jour', 'Première position', 'Dernière position', 'Positions', 'Arrêts (min)'],
                jours)
    s = result['stats']
    resume = ('Résumé', ['Élément', 'Valeur'], [
        ['Jours de campagne', f"{days_all[0]} → {days_all[-1]} ({len(days_all)} jours)" if days_all else ''],
        ['Équipes avec traces', s['teams']], ['Positions utilisées', s['positions']],
        ['Positions ignorées (sans équipe ou sans heure)', s['skipped']], ['Arrêts', s['stops']],
        ['Arrêts au point de départ commun (ignorés)', s['base']], ['Arrêts hors des polygones', s['outside']],
        ['Aires de vaccination (une par équipe)', n_eq],
        ['Visitées par leur équipe (au moins 10 min)', f"{tot_eq[1]} ({pct(tot_eq[1], n_eq)})"],
        ['Couvertes à au moins 50 % de leur surface par leur équipe', f"{tot_eq[2]} ({pct(tot_eq[2], n_eq)})"],
        ['Travaillées seulement par d’autres équipes', f"{tot_eq[3]} ({pct(tot_eq[3], n_eq)})"],
        ['Visitées par aucune équipe', f"{tot_eq[4]} ({pct(tot_eq[4], n_eq)})"],
        ['Morceaux (parties des aires de vaccination)', len(pieces)],
        ['Morceaux non visités', f"{carte.count('non visité')} ({pct(carte.count('non visité'), len(pieces))})"],
        ['Équipes avec au moins une alerte', sum(1 for r in rows if r[-1])],
        ['Règles', f'arrêt ≥ {TR.DUREE_ARRET:.0f} min dans {TR.RAYON_ARRET:.0f} m ; visite ≥ {TR.VISITE_MIN:.0f} min ; '
                   f'marge {TR.MARGE:.0f} m autour des polygones']])
    sheets = [resume, aires, equipes, non, par_jour]
    temp = result.get('temp')
    if temp and temp['teams']:
        trows = []
        for k in keys:
            ti = temp['teams'].get(k)
            if not ti:
                continue
            code, aire = layer_teams[k] if k in layer_teams else (teams[k]['name'], tr('(hors couche)'))
            tot = sum(ti['mins']) or 1e-9
            trows.append([aire, code, f'{tot / 60:.1f}'] + [f'{100 * m / tot:.0f} %' for m in ti['mins']] +
                         [f"{ti['mins'][3] / 60:.1f}", f"{ti['max']:.1f}", f"{ti['longest_hot']:.0f}",
                          ti['hottest_day'].isoformat() if ti['hottest_day'] else ''])
        sheets.append(('Température', ['Aire', 'Équipe', 'Heures mesurées', '% < 2 °C', '% 2–8 °C', '% 8–25 °C',
                                       '% > 25 °C', 'Heures > 25 °C', 'Maximum (°C)',
                                       'Plus long épisode > 25 °C (min)', 'Jour le plus chaud'], trows))
        sheets.append(('Température par heure', ['Heure', 'Médiane (°C)', '90 % des mesures sous (°C)', '% > 25 °C'],
                       [[f'{h:02d} h', f'{m:.1f}', f'{p90:.1f}', f'{100 * hot:.0f} %']
                        for h, (m, p90, hot) in sorted(temp['hours'].items())]))
        allm = [sum(t['mins'][i] for t in temp['teams'].values()) for i in range(4)]
        tot = sum(allm) or 1e-9
        resume[2].extend([
            ['Température : temps mesuré (h)', f'{tot / 60:.0f}'],
            ['Température : répartition', ' · '.join(f'{b[0]} {100 * m / tot:.0f} %' for b, m in zip(TR.BANDES, allm))],
            ['Équipes avec plus d’une heure au-dessus de 25 °C', sum(1 for t in temp['teams'].values() if t['mins'][3] > 60)],
            ['Mesures de température aberrantes ignorées (< -30 °C ou > 60 °C)', temp['aberrant']]])
    return sheets, carte


def maps_pdf(path, layer, data, mapping, pieces, carte):
    """Une page par aire de santé : polygones colorés selon la visite, avec le numéro d'équipe."""
    mem = QgsVectorLayer(f'MultiPolygon?crs={layer.crs().authid()}', 'supervision', 'memory')
    mem.dataProvider().addAttributes([QgsField('etat', QVariant.String), QgsField('aire', QVariant.String),
                                      QgsField('num', QVariant.String)])
    mem.updateFields()
    feats, extents = [], defaultdict(QgsRectangle)
    for p, etat in zip(pieces, carte):
        parts = T.parts_of(data[p['fid']].geometry())
        if p['part'] >= len(parts):
            continue
        g = QgsGeometry(parts[p['part']])
        g.convertToMultiType()
        f = QgsFeature(mem.fields())
        f.setGeometry(g)
        f.setAttributes([etat, str(p['aire']), str(p['code']).strip()[-3:]])
        feats.append(f)
        r = extents[str(p['aire'])]
        if r.isEmpty():
            extents[str(p['aire'])] = QgsRectangle(g.boundingBox())
        else:
            r.combineExtentWith(g.boundingBox())
    mem.dataProvider().addFeatures(feats)
    cats = [QgsRendererCategory(e, QgsFillSymbol.createSimple({'color': c + ',220', 'outline_color': c,
                                                                'outline_width': '0.7'}), tr(e)) for e, c in CARTE.items()]
    mem.setRenderer(QgsCategorizedSymbolRenderer('etat', cats))
    # un seul numéro par équipe, sur son plus grand morceau
    labels = QgsVectorLayer(f'Point?crs={layer.crs().authid()}', 'num', 'memory')
    labels.dataProvider().addAttributes([QgsField('num', QVariant.String)])
    labels.updateFields()
    biggest = {}
    for f in feats:
        k = (f['aire'], f['num'])
        if k not in biggest or f.geometry().area() > biggest[k].area():
            biggest[k] = f.geometry()
    lf = []
    for (a, num), g in biggest.items():
        q = QgsFeature(labels.fields())
        q.setGeometry(g.pointOnSurface())
        q.setAttributes([num])
        lf.append(q)
    labels.dataProvider().addFeatures(lf)
    from qgis.core import QgsMarkerSymbol, QgsSingleSymbolRenderer
    labels.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({'size': '0'})))
    lab = QgsPalLayerSettings()
    lab.fieldName = 'num'
    fmt = QgsTextFormat()
    fmt.setSize(8)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    fmt.setBuffer(buf)
    lab.setFormat(fmt)
    labels.setLabeling(QgsVectorLayerSimpleLabeling(lab))
    labels.setLabelsEnabled(True)
    pdf = QPdfWriter(path)
    pdf.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Landscape,
                                  QMarginsF(10, 10, 10, 10)))
    pdf.setResolution(150)
    painter = QPainter(pdf)
    W, H = pdf.width(), pdf.height()
    for n, aire in enumerate(sorted(extents)):
        if n:
            pdf.newPage()
        ext = QgsRectangle(extents[aire])
        ext.scale(1.08)
        ms = QgsMapSettings()
        ms.setLayers([labels, mem])
        ms.setDestinationCrs(layer.crs())
        ms.setOutputSize(QSize(W, H - 160))
        ms.setExtent(ext)
        ms.setBackgroundColor(QColor('white'))
        job = QgsMapRendererParallelJob(ms)
        job.start()
        job.waitForFinished()
        painter.setFont(QFont('Sans', 14, QFont.Weight.Bold))
        painter.drawText(QRectF(0, 0, W, 60), Qt.AlignmentFlag.AlignLeft, trf('Aire de santé {0} — passage des équipes (traces GPS)', aire))
        painter.drawImage(0, 70, job.renderedImage())
        painter.setFont(QFont('Sans', 9))
        x = 0
        for e, c in CARTE.items():
            r, g, b = (int(v) for v in c.split(','))
            painter.fillRect(QRectF(x, H - 70, 40, 30), QColor(r, g, b))
            painter.drawText(QRectF(x + 50, H - 75, 600, 40), Qt.AlignmentFlag.AlignVCenter, tr(e))
            x += 650
    painter.end()

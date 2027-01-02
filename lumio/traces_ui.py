"""Fenêtre « Traces GPS » : quelle équipe a travaillé dans chaque polygone, et rattachement validé par l'IT."""
from collections import defaultdict

from qgis.core import (NULL, QgsCategorizedSymbolRenderer, QgsFeature, QgsField, QgsFillSymbol, QgsGeometry,
                       QgsMapLayerProxyModel, QgsProject, QgsRendererCategory, QgsVectorLayer)
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import QVariant, Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
                                 QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTableWidget,
                                 QTableWidgetItem, QVBoxLayout, QWidget)

from . import terrain as T
from . import traces as TR
from .langue import tr, trf, trl
from .pieces import _copy, _replace, _shape
from .supervision import key, value
from .terrain_ui import set_setting, setting

COULEURS = {'confirmé': '47,158,79', 'autre équipe': '226,75,74', 'autre aire': '153,53,86',
            'travail en commun': '239,159,39', 'indécis': '136,135,128', 'non visité': '220,220,220'}


class TracesDialog(QDialog):
    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        self.result = None
        self.preview = None
        self.setWindowTitle(tr('Traces GPS des équipes'))
        self.resize(980, 640)
        box = QVBoxLayout(self)
        intro = QLabel(tr('Chaque polygone garde sa forme. Lumio compte le temps d’arrêt de chaque équipe dans chaque '
                          'polygone (au moins 10 min dans un rayon de 50 m), ignore les trajets et le point de départ '
                          'commun, puis propose de rattacher le polygone à l’équipe qui y a réellement travaillé. '
                          'Rien ne change avant « Appliquer ».'))
        intro.setWordWrap(True)
        box.addWidget(intro)
        form = QFormLayout()
        self.points = QgsMapLayerComboBox()
        self.points.setFilters(QgsMapLayerProxyModel.PointLayer)
        saved = QgsProject.instance().mapLayer(setting('traces_points') or '')
        if saved is not None:
            self.points.setLayer(saved)
        source = QWidget()
        source_row = QHBoxLayout(source)
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.addWidget(self.points, 1)
        gts_btn = QPushButton(tr('Connexion GTS…'))
        gts_btn.setToolTip(tr('Importer directement les traces d’un Tracking Round GTS (lecture seule)'))
        gts_btn.clicked.connect(lambda: self.dock.guard(self.connect_gts))
        source_row.addWidget(gts_btn)
        form.addRow(tr('Points GPS'), source)
        self.f_team = QComboBox()
        self.f_time = QComboBox()
        form.addRow(tr('Code équipe'), self.f_team)
        form.addRow(tr('Date et heure'), self.f_time)
        self.f_temp = QComboBox()
        form.addRow(tr('Température (facultatif)'), self.f_temp)
        self.limits = QgsMapLayerComboBox()
        self.limits.setFilters(QgsMapLayerProxyModel.PolygonLayer)
        self.limits.setAllowEmptyLayer(True)
        saved_l = QgsProject.instance().mapLayer(setting('traces_limites') or setting('limites') or '')
        self.limits.setLayer(saved_l)
        self.limits.setToolTip(tr('Pour dessiner la carte de la présentation avec les vraies limites des aires de santé'))
        form.addRow(tr('Limites des aires de santé (facultatif)'), self.limits)
        row = QHBoxLayout()
        self.minutes = QDoubleSpinBox()
        self.minutes.setRange(2, 120)
        self.minutes.setDecimals(0)
        self.minutes.setSuffix(' min')
        self.minutes.setValue(TR.DUREE_ARRET)
        self.radius = QDoubleSpinBox()
        self.radius.setRange(10, 500)
        self.radius.setDecimals(0)
        self.radius.setSuffix(' m')
        self.radius.setValue(TR.RAYON_ARRET)
        row.addWidget(QLabel(tr('Arrêt d’au moins')))
        row.addWidget(self.minutes)
        row.addWidget(QLabel(tr('dans un rayon de')))
        row.addWidget(self.radius)
        row.addStretch(1)
        form.addRow(row)
        box.addLayout(form)
        self.points.layerChanged.connect(self.fill_fields)
        self.fill_fields(self.points.currentLayer())
        run = QPushButton(tr('Analyser'))
        run.clicked.connect(lambda: self.dock.guard(self.run))
        box.addWidget(run)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(trl(['Statut', 'Aire', 'Polygone', 'Équipe actuelle', 'Équipe GPS',
                                                  'Part du temps', 'Minutes', 'Jours']))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self.zoom)
        box.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        from .aide import help_button
        buttons.addWidget(help_button(self, 'traces'))
        buttons.addStretch(1)
        self.report_btn = QPushButton(tr('Fiche de supervision…'))
        self.report_btn.setToolTip(tr('Classeur Excel par équipe et cartes PDF par aire de santé'))
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(lambda: self.dock.guard(self.report))
        buttons.addWidget(self.report_btn)
        self.apply_btn = QPushButton(tr('Appliquer les rattachements cochés'))
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(lambda: self.dock.guard(self.apply))
        buttons.addWidget(self.apply_btn)
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        box.addLayout(buttons)

    def connect_gts(self):
        from .gts_ui import open_gts

        def imported(layer):
            self.points.setLayer(layer)
            self.fill_fields(layer)
            set_setting('traces_points', layer.id())

        open_gts(self.dock, imported)

    def fill_fields(self, layer):
        for combo in (self.f_team, self.f_time, self.f_temp):
            combo.clear()
        self.f_temp.addItem('—', None)
        if layer is None:
            return
        names = layer.fields().names()
        for n in names:
            self.f_team.addItem(n, n)
            self.f_time.addItem(n, n)
        for n in names:
            self.f_temp.addItem(n, n)
        temp = TR.guess_temp(layer)
        if temp:
            self.f_temp.setCurrentIndex(self.f_temp.findData(temp))
        team, time = TR.guess_fields(layer)
        if team:
            self.f_team.setCurrentIndex(self.f_team.findData(team))
        if time:
            self.f_time.setCurrentIndex(self.f_time.findData(time))

    def run(self):
        points = self.points.currentLayer()
        if points is None:
            raise ValueError(tr('Ajoutez la couche des points GPS au projet, puis choisissez-la.'))
        f_team, f_time = self.f_team.currentData(), self.f_time.currentData()
        if not f_team or not f_time or f_team == f_time:
            raise ValueError(tr('Choisissez le champ du code équipe et celui de la date et heure.'))
        set_setting('traces_points', points.id())
        self.dock.refresh()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.result = TR.analyse(self.dock.layer, self.dock.data, self.dock.mapping, points, f_team, f_time,
                                     QApplication.processEvents, self.radius.value(), self.minutes.value(),
                                     self.f_temp.currentData())
        finally:
            QApplication.restoreOverrideCursor()
        s = self.result['stats']
        self.summary.setText(
            trf('{0} équipes, {1} positions ({2} ignorées sans équipe ou sans heure). {3} arrêts, dont {4} au point de '
                'départ commun et {5} hors des polygones.', s['teams'], s['positions'], s['skipped'], s['stops'],
                s['base'], s['outside']) + '\n' +
            trf('Polygones : {0} confirmés · {1} travaillés par une autre équipe de l’aire · {2} par une équipe d’une '
                'autre aire · {3} en commun · {4} indécis · {5} non visités.', s['confirmé'], s['autre équipe'],
                s['autre aire'], s['travail en commun'], s['indécis'], s['non visité']) + '\n' +
            tr('Seuls les polygones « autre équipe » peuvent être rattachés ; décochez ceux que l’IT ne valide pas.'))
        self.fill_table()
        self.show_preview()
        self.report_btn.setEnabled(True)

    def fill_table(self):
        rows = [r for r in self.result['pieces'] if r['statut'] in ('autre équipe', 'autre aire', 'travail en commun')]
        rows.sort(key=lambda r: (str(r['aire']), r['statut'] != 'autre équipe', str(r['code'])))
        self.rows = rows
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            check = QTableWidgetItem(tr(r['statut']))
            if r['statut'] == 'autre équipe':
                check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                check.setCheckState(Qt.CheckState.Checked)
            else:
                check.setFlags(check.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            cells = [check, str(r['aire']), f"{r['fid']}" + (f" · {r['part'] + 1}" if r['part'] else ''),
                     str(r['code']), str(r['gps'] or ''), f"{r['share']:.0%}", f"{r['minutes']:.0f}", str(r['days'])]
            for j, c in enumerate(cells):
                item = c if isinstance(c, QTableWidgetItem) else QTableWidgetItem(c)
                if j:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if j == 4 and r['others']:
                    item.setToolTip(tr('Autres équipes : ') + r['others'])
                self.table.setItem(i, j, item)
        self.apply_btn.setEnabled(any(r['statut'] == 'autre équipe' for r in rows))

    def show_preview(self):
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
        layer = self.dock.layer
        mem = QgsVectorLayer(f'MultiPolygon?crs={layer.crs().authid()}', tr('Traces GPS – polygones'), 'memory')
        mem.dataProvider().addAttributes([QgsField(n, t) for n, t in (
            ('statut', QVariant.String), ('aire', QVariant.String), ('equipe', QVariant.String),
            ('equipe_gps', QVariant.String), ('part', QVariant.Double), ('minutes', QVariant.Double))])
        mem.updateFields()
        feats = []
        for r in self.result['pieces']:
            parts = T.parts_of(self.dock.data[r['fid']].geometry())
            if r['part'] >= len(parts):
                continue
            f = QgsFeature(mem.fields())
            g = QgsGeometry(parts[r['part']])
            g.convertToMultiType()
            f.setGeometry(g)
            f.setAttributes([r['statut'], str(r['aire']), str(r['code']), str(r['gps'] or ''), round(r['share'] * 100),
                             round(r['minutes'])])
            feats.append(f)
        mem.dataProvider().addFeatures(feats)
        cats = [QgsRendererCategory(s, QgsFillSymbol.createSimple({'color': COULEURS[s] + ',170', 'outline_color': '80,80,80',
                                                                    'outline_width': '0.2'}), tr(s)) for s in TR.STATUTS]
        mem.setRenderer(QgsCategorizedSymbolRenderer('statut', cats))
        QgsProject.instance().addMapLayer(mem)
        self.preview = mem

    def zoom(self):
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows:
            return
        r = self.rows[rows[0]]
        self.dock.layer.selectByIds([r['fid']])
        try:
            self.dock.iface.mapCanvas().zoomToSelected(self.dock.layer)
        except Exception:
            pass

    def chosen(self):
        out = []
        for i, r in enumerate(self.rows):
            item = self.table.item(i, 0)
            if r['statut'] == 'autre équipe' and item.checkState() == Qt.CheckState.Checked:
                out.append(r)
        return out

    def apply(self):
        moves = self.chosen()
        if not moves:
            raise ValueError(tr('Aucun rattachement coché.'))
        dock = self.dock
        m = dock.mapping
        layer = dock.layer
        fields = layer.fields()
        pk = set(layer.primaryKeyAttributes())
        wanted = {(r['fid'], r['part']): r['gps'] for r in moves}
        areas = {key(r['aire']) for r in moves}
        remove, add, lines = [], [], []
        for a in sorted(areas):
            fids = [fid for fid, f in dock.data.items() if key(value(f, m, 'as')) == a]
            teams = defaultdict(list)
            old_comp = defaultdict(set)
            for fid in fids:
                cur = value(dock.data[fid], m, 'tc')
                old_comp[cur].add(fid)
                for n, p in enumerate(T.parts_of(dock.data[fid].geometry())):
                    teams[wanted.get((fid, n), cur)].append((p, fid))
            changed = set()
            for code, parts in teams.items():
                fids_here = {fid for _, fid in parts}
                same = old_comp.get(code) == fids_here and all(
                    len(T.parts_of(dock.data[f].geometry())) == sum(1 for _, x in parts if x == f) for f in fids_here)
                if same:
                    continue
                model = next(iter(old_comp[code])) if code in old_comp else parts[0][1]
                f = _copy(dock.data[model], fields, pk)
                geom = QgsGeometry.collectGeometry([QgsGeometry(p) for p, _ in parts])
                f.setGeometry(_shape(geom, layer))
                f[m['tc']] = code
                if 'id' in m:
                    from .native import build_unique_id
                    f[m['id']] = build_unique_id(value(dock.data[model], m, 'as'), code)
                if 'code' in m:
                    f[m['code']] = str(code).strip()[-3:]
                area_field = next((x for x in fields.names() if x.lower() == 'area'), None)
                if area_field:
                    f[area_field] = NULL
                add.append(f)
                changed.add(code)
                lines.append(trf('{0} : {1} morceau(x)', code, len(parts)) + ('' if code in old_comp else tr(' (nouvelle équipe)')))
            for code, fs in old_comp.items():
                if code in changed or code not in teams:
                    remove += list(fs)
        box = QMessageBox(self)
        box.setWindowTitle(tr('Traces GPS des équipes'))
        box.setText(trf('{0} polygone(s) changent d’équipe ; {1} équipe(s) modifiée(s) ou créée(s).', len(moves), len(add))
                    + tr('\n\nAppliquer ? (annulable avec « Annuler »)'))
        box.setDetailedText('\n'.join(lines))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        if not dock.multi.isChecked():
            dock.multi.setChecked(True)
        _replace(dock, 'Rattacher d’après les traces GPS', sorted(set(remove)), add,
                 trf('{0} polygone(s) rattaché(s) d’après les traces GPS', len(moves)))
        dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('{0} polygone(s) rattaché(s) d’après les traces GPS', len(moves)))
        self.run()

    def report(self, path=None):
        if not self.result:
            raise ValueError(tr('Cliquez d’abord sur « Analyser ».'))
        from qgis.PyQt.QtWidgets import QFileDialog
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, tr('Fiche de supervision'), 'supervision_gps.xlsx',
                                                  tr('Classeur Excel (*.xlsx)'))
            if not path:
                return
        if not path.lower().endswith('.xlsx'):
            path += '.xlsx'
        from . import traces_rapport as R
        from .native import ControlDock
        sheets, carte = R.build(self.result, self.dock.data, self.dock.mapping)
        ControlDock.write_sheets(path, sheets)
        pdf = path[:-5] + '_cartes.pdf'
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            R.maps_pdf(pdf, self.dock.layer, self.dock.data, self.dock.mapping, self.result['pieces'], carte)
        finally:
            QApplication.restoreOverrideCursor()
        pptx = path[:-5] + '_presentation.pptx'
        from . import traces_pptx as PP
        from collections import Counter
        m = self.dock.mapping
        zones = Counter(str(value(f, m, 'zs')) for f in self.dock.data.values() if 'zs' in m and value(f, m, 'zs'))
        zone = zones.most_common(1)[0][0] if zones else self.dock.layer.name()
        days = self.result['all_days']
        mois = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
                'novembre', 'décembre']
        periode = (trf('du {0} au {1} {2} {3}', days[0].day, days[-1].day, tr(mois[days[-1].month - 1]), days[-1].year)
                   if days else '')
        limits = self.limits.currentLayer()
        if limits is not None:
            set_setting('traces_limites', limits.id())
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            PP.presentation(pptx, self.result, self.dock.data, m, sheets, self.dock.layer, zone, periode, limits)
        finally:
            QApplication.restoreOverrideCursor()
        n_alert = sum(1 for r in sheets[2][2] if r[-1])
        self.dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('Fiche de supervision écrite : {0}, {1} et {2} ({3} équipes avec alerte).', path, pdf, pptx, n_alert))
        return path, pdf, pptx

    def closeEvent(self, event):
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
            self.preview = None
        super().closeEvent(event)


def open_traces(dock):
    dock._traces = TracesDialog(dock)
    dock._traces.show()
    return dock._traces

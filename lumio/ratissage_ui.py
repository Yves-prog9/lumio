"""Fenêtre « Ratissage » : localités non visitées d'après les traces GPS, plan de rattrapage priorisé."""
from qgis.core import (QgsCategorizedSymbolRenderer, QgsFeature, QgsField, QgsMarkerSymbol,
                       QgsMapLayerProxyModel, QgsProject, QgsRendererCategory, QgsVectorLayer)
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import QVariant, Qt
from pathlib import Path

from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                                 QFormLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
                                 QTableWidgetItem, QVBoxLayout, QWidget)

from . import ratissage as R
from . import traces as TR
from . import terrain as T
from .langue import tr, trf, trl
from .terrain_ui import set_setting, setting

COULEURS = {'visitée': '47,158,79', 'frôlée': '239,159,39', 'jamais approchée': '226,75,74'}
NOM_HINTS = ('localite', 'localites', 'village', 'nom', 'name', 'lieu')
AIRE_HINTS = ('airesante', 'aire', 'as', 'airedesante')
POP_HINTS = ('population', 'pop', 'habitants', 'hab', 'nombrehabitants', 'totalpop', 'worldpop')


class RatissageDialog(QDialog):
    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        self.plan = None
        self.preview = None
        self.source = None
        self.setWindowTitle(tr('Ratissage — localités à reprendre'))
        self.resize(900, 600)
        box = QVBoxLayout(self)
        intro = QLabel(tr('Une localité est « visitée » si une équipe s’y est arrêtée au moins 10 min dans un rayon '
                          'de 50 m (comme dans Traces GPS, hors point de départ commun) à moins de 100 m d’elle. '
                          'Les autres sont « frôlées » (arrêt à moins de 500 m) ou « jamais approchées ». '
                          'Le plan de ratissage est trié par population décroissante.'))
        intro.setWordWrap(True)
        box.addWidget(intro)
        form = QFormLayout()
        self.points = QgsMapLayerComboBox()
        self.points.setFilters(QgsMapLayerProxyModel.PointLayer)
        saved = QgsProject.instance().mapLayer(setting('traces_points') or '')
        if saved is not None:
            self.points.setLayer(saved)
        form.addRow(tr('Points GPS'), self._avec_bouton(self.points, gts=True))
        self.f_team, self.f_time = QComboBox(), QComboBox()
        form.addRow(tr('Code équipe'), self.f_team)
        form.addRow(tr('Date et heure'), self.f_time)
        self.localites = QgsMapLayerComboBox()
        self.localites.setFilters(QgsMapLayerProxyModel.PointLayer | QgsMapLayerProxyModel.PolygonLayer)
        saved_l = QgsProject.instance().mapLayer(setting('ratissage_localites') or setting('points') or '')
        if saved_l is not None:
            self.localites.setLayer(saved_l)
        form.addRow(tr('Localités (villages, hameaux)'), self._avec_bouton(self.localites))
        self.f_nom, self.f_aire, self.f_pop = QComboBox(), QComboBox(), QComboBox()
        form.addRow(tr('Nom de la localité'), self.f_nom)
        form.addRow(tr('Aire de santé (facultatif)'), self.f_aire)
        form.addRow(tr('Population (facultatif)'), self.f_pop)
        row = QHBoxLayout()
        self.rayon = QDoubleSpinBox()
        self.rayon.setRange(20, 1000)
        self.rayon.setDecimals(0)
        self.rayon.setSuffix(' m')
        self.rayon.setValue(R.RAYON_VISITE)
        self.frole = QDoubleSpinBox()
        self.frole.setRange(100, 5000)
        self.frole.setDecimals(0)
        self.frole.setSuffix(' m')
        self.frole.setValue(R.RAYON_FROLE)
        row.addWidget(QLabel(tr('Visitée si arrêt à moins de')))
        row.addWidget(self.rayon)
        row.addWidget(QLabel(tr('· frôlée jusqu’à')))
        row.addWidget(self.frole)
        row.addStretch(1)
        form.addRow(row)
        box.addLayout(form)
        self.points.layerChanged.connect(self.fill_gps_fields)
        self.localites.layerChanged.connect(self.fill_loc_fields)
        self.fill_gps_fields(self.points.currentLayer())
        self.fill_loc_fields(self.localites.currentLayer())
        # par défaut, éviter de sélectionner la même couche pour les GPS et les localités
        if self.localites.currentLayer() in (None, self.points.currentLayer()):
            for i in range(self.localites.count()):
                autre = self.localites.layer(i)
                if autre is not None and autre != self.points.currentLayer():
                    self.localites.setLayer(autre)
                    break
        self.indice = QLabel('')
        self.indice.setWordWrap(True)
        self.indice.setStyleSheet('color: #b26a00;')
        box.addWidget(self.indice)
        self._maj_indice()
        run = QPushButton(tr('Calculer le plan de ratissage'))
        run.clicked.connect(lambda: self.dock.guard(self.run))
        box.addWidget(run)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(trl(['Priorité', 'Aire', 'Localité', 'Population', 'Statut',
                                                  'Arrêt le plus proche (m)', 'Équipes dans le rayon']))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self.zoom)
        box.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        from .aide import help_button
        buttons.addWidget(help_button(self, 'traces'))
        buttons.addStretch(1)
        self.export_btn = QPushButton(tr('Exporter la liste (CSV)…'))
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(lambda: self.dock.guard(self.export))
        buttons.addWidget(self.export_btn)
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        box.addLayout(buttons)

    def _avec_bouton(self, combo, gts=False):
        """Combo de couche + chargement de fichier, et import GTS facultatif pour les GPS."""
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(combo, 1)
        b = QPushButton('…')
        b.setFixedWidth(28)
        b.setToolTip(tr('Charger un fichier (GeoPackage, Shapefile, GeoJSON, KML, GPX)'))
        b.clicked.connect(lambda: self.dock.guard(lambda: self._charger(combo)))
        h.addWidget(b)
        if gts:
            gts_btn = QPushButton(tr('GTS…'))
            gts_btn.setToolTip(tr('Importer directement les traces d’un Tracking Round GTS (lecture seule)'))
            gts_btn.clicked.connect(lambda: self.dock.guard(self.connect_gts))
            h.addWidget(gts_btn)
        return w

    def connect_gts(self):
        from .gts_ui import open_gts

        def imported(layer):
            self.points.setLayer(layer)
            self.fill_gps_fields(layer)
            set_setting('traces_points', layer.id())
            self._maj_indice()

        open_gts(self.dock, imported)

    def _charger(self, combo):
        path, _ = QFileDialog.getOpenFileName(
            self, tr('Charger une couche'), '',
            tr('Couches vectorielles (*.gpkg *.shp *.geojson *.json *.kml *.gpx);;Tous les fichiers (*)'))
        if not path:
            return
        uri = path + '|layername=waypoints' if path.lower().endswith('.gpx') else path
        layer = QgsVectorLayer(uri, Path(path).stem, 'ogr')
        if not layer.isValid():
            raise ValueError(tr('Couche illisible : {0}. Un CSV de positions doit d’abord être chargé dans QGIS '
                                'comme « couche de texte délimité » avec les champs X/Y, puis ajouté au projet.')
                             .format(path))
        QgsProject.instance().addMapLayer(layer)
        combo.setLayer(layer)
        self._maj_indice()

    def _maj_indice(self):
        """Message d’aide quand une liste est vide (couche absente ou filtrée)."""
        messages = []
        if self.points.count() == 0:
            messages.append(tr('Aucune couche de points GPS dans le projet : chargez-la avec le bouton « … » '
                               '(un CSV doit d’abord être chargé comme couche de points X/Y dans QGIS).'))
        if self.localites.count() == 0:
            messages.append(tr('Aucune couche de localités (points ou polygones) dans le projet : '
                               'chargez-la avec le bouton « … ».'))
        self.indice.setText('\n'.join(messages))

    @staticmethod
    def _devine(layer, hints):
        for n in layer.fields().names():
            if T.nkey(n) in hints:
                return n
        return None

    def fill_gps_fields(self, layer):
        for combo in (self.f_team, self.f_time):
            combo.clear()
        if layer is None:
            return
        for n in layer.fields().names():
            self.f_team.addItem(n, n)
            self.f_time.addItem(n, n)
        team, time = TR.guess_fields(layer)
        if team:
            self.f_team.setCurrentIndex(self.f_team.findData(team))
        if time:
            self.f_time.setCurrentIndex(self.f_time.findData(time))

    def fill_loc_fields(self, layer):
        for combo in (self.f_nom, self.f_aire, self.f_pop):
            combo.clear()
        self.f_aire.addItem('—', None)
        self.f_pop.addItem('—', None)
        if layer is None:
            return
        for n in layer.fields().names():
            self.f_nom.addItem(n, n)
            self.f_aire.addItem(n, n)
            self.f_pop.addItem(n, n)
        for combo, hints in ((self.f_nom, NOM_HINTS), (self.f_aire, AIRE_HINTS), (self.f_pop, POP_HINTS)):
            n = self._devine(layer, hints)
            if n:
                combo.setCurrentIndex(combo.findData(n))

    def run(self):
        points, locs = self.points.currentLayer(), self.localites.currentLayer()
        if points is None or locs is None:
            raise ValueError(tr('Choisissez la couche des points GPS et celle des localités.'))
        f_team, f_time, f_nom = self.f_team.currentData(), self.f_time.currentData(), self.f_nom.currentData()
        if not f_team or not f_time or f_team == f_time:
            raise ValueError(tr('Choisissez le champ du code équipe et celui de la date et heure.'))
        if not f_nom:
            raise ValueError(tr('Choisissez le champ du nom de la localité.'))
        set_setting('traces_points', points.id())
        set_setting('ratissage_localites', locs.id())
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.plan = R.analyser(points, f_team, f_time, locs, f_nom,
                                   self.f_aire.currentData(), self.f_pop.currentData(),
                                   self.rayon.value(), self.frole.value(), QApplication.processEvents)
        finally:
            QApplication.restoreOverrideCursor()
        self.source = locs
        t = self.plan['total']
        a = self.plan['arrets']
        self.summary.setText(
            trf('{0} arrêts de travail retenus ({1} écartés au point de départ commun).', a['travail'], a['base_exclus'])
            + '\n' + trf('{0} localités : {1} à reprendre, soit environ {2} personnes encore à couvrir. '
                         'La carte colore chaque localité selon son statut.',
                         t['localites'], t['a_reprendre'], t['pop_restante']))
        self.fill_table()
        self.show_preview()
        self.export_btn.setEnabled(True)

    def fill_table(self):
        rows = self.plan['a_reprendre']
        self.rows = rows
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = [str(r['priorite']), str(r['aire']), str(r['nom']), str(r['pop'] or ''),
                     tr(r['statut']), str(r['distance']) if r['distance'] is not None else '',
                     ', '.join(r['equipes'])]
            for j, c in enumerate(cells):
                item = QTableWidgetItem(c)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(i, j, item)

    def show_preview(self):
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
        locs = self.source
        mem = QgsVectorLayer(f'Point?crs={locs.crs().authid()}', tr('Ratissage – localités'), 'memory')
        mem.dataProvider().addAttributes([QgsField(n, t) for n, t in (
            ('statut', QVariant.String), ('nom', QVariant.String), ('aire', QVariant.String),
            ('population', QVariant.Int), ('priorite', QVariant.Int), ('distance_m', QVariant.Int),
            ('minutes', QVariant.Double))])
        mem.updateFields()
        orig = {f.id(): f for f in locs.getFeatures()}
        feats, kept = [], []
        for r in self.plan['localites']:
            if r['fid'] not in orig:
                continue
            f = QgsFeature(mem.fields())
            f.setGeometry(orig[r['fid']].geometry())
            f.setAttributes([r['statut'], r['nom'], r['aire'], r['pop'] or 0,
                             r.get('priorite', 0), r['distance'], r['minutes']])
            feats.append(f)
            kept.append(r)
        mem.dataProvider().addFeatures(feats)
        self.preview_ids = {r['fid']: f.id() for r, f in zip(kept, mem.getFeatures())}
        cats = [QgsRendererCategory(s, QgsMarkerSymbol.createSimple(
            {'name': 'circle', 'color': COULEURS[s] + ',220', 'size': '3',
             'outline_color': '80,80,80', 'outline_width': '0.2'}), tr(s))
                for s in ('visitée', 'frôlée', 'jamais approchée')]
        mem.setRenderer(QgsCategorizedSymbolRenderer('statut', cats))
        QgsProject.instance().addMapLayer(mem)
        self.preview = mem

    def zoom(self):
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows or self.preview is None:
            return
        fid = self.preview_ids.get(self.rows[rows[0]]['fid'])
        if fid is not None:
            self.preview.selectByIds([fid])
            try:
                self.dock.iface.mapCanvas().zoomToSelected(self.preview)
            except Exception:
                pass

    def export(self):
        if not self.plan:
            raise ValueError(tr('Cliquez d’abord sur « Calculer le plan de ratissage ».'))
        path, _ = QFileDialog.getSaveFileName(self, tr('Plan de ratissage'), 'ratissage.csv',
                                              tr('Tableau CSV (*.csv)'))
        if not path:
            return
        if not path.lower().endswith('.csv'):
            path += '.csv'
        R.export_csv(self.plan, path)
        self.dock.iface.messageBar().pushSuccess(
            tr('Lumio'), trf('Plan de ratissage écrit : {0} ({1} localités à reprendre).',
                             path, self.plan['total']['a_reprendre']))

    def closeEvent(self, event):
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
            self.preview = None
        super().closeEvent(event)


def open_ratissage(dock):
    dock._ratissage = RatissageDialog(dock)
    dock._ratissage.show()
    return dock._ratissage

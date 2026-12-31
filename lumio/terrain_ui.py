"""Section « Contrôles de terrain » du panneau Lumio."""
from datetime import datetime
from pathlib import Path

from qgis.core import (NULL, QgsCoordinateTransform, QgsField, QgsGeometry, QgsProject, QgsRasterLayer, QgsSettings,
                       QgsVectorLayer, QgsWkbTypes, edit)
from qgis.PyQt.QtCore import QVariant, Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                                 QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                                 QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import terrain as T
from .supervision import value
from .langue import tr, trf, trl

S = 'AtlasSante/terrain/'


def setting(name, default=''):
    return QgsSettings().value(S + name, default)


def set_setting(name, v):
    QgsSettings().setValue(S + name, v)


class TerrainBox(QWidget):
    ROWS = [
        ('fentes', 'Fentes (traits fins)', 'dans une équipe ou entre deux équipes voisines'),
        ('melange', 'Équipes entremêlées', 'deux équipes de la même aire dans la même zone'),
        ('etalee', 'Équipe trop étalée', 'un morceau loin du reste de l’équipe'),
        ('riviere', 'À cheval sur une rivière', ''),
        ('charge', 'Charge de travail', ''),
        ('surface', 'Superficie (champ area)', ''),
    ]

    TUILES = {'fentes': ('Fentes', 'mActionDeleteRing'), 'melange': ('Entremêlées', 'mActionSelectRectangle'),
              'etalee': ('Étalées', 'mActionMeasure'), 'riviere': ('Rivières', 'mIconLineLayer'),
              'charge': ('Charge', 'mActionCalculateField'), 'surface': ('Superficie', 'mActionMeasureArea')}

    def __init__(self, dock):
        super().__init__()
        from .tuiles import Tuile, grille
        self.dock = dock
        self.results = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.count = {}
        self.sub = {}
        self.tiles = {}
        tiles = []
        for k, title, sub in self.ROWS:
            short, icon = self.TUILES[k]
            t = Tuile(short, icon, title, chiffre=(k != 'surface'))
            t.clicked.connect(lambda checked=False, k=k: self.dock.guard(lambda: self.open_tile(k)))
            self.tiles[k] = t
            self.count[k] = t.chiffre if t.chiffre is not None else QLabel()
            self.sub[k] = QLabel(tr(sub))
            tiles.append(t)
        box.addWidget(grille(tiles))
        # seuils : réglés dans « Sources… » (widgets gardés pour les calculs)
        self.spread_km = QDoubleSpinBox()
        self.spread_km.setDecimals(1)
        self.spread_km.setRange(0.1, 100)
        self.spread_km.setSuffix(tr(' km'))
        self.spread_km.setValue(float(setting('etalement_km', 2.0)))
        self.limit = QDoubleSpinBox()
        self.limit.setDecimals(0)
        self.limit.setRange(5, 200)
        self.limit.setSuffix(' %')
        self.limit.setValue(float(setting('seuil_charge', 30)))
        self.describe_sources()

    def open_tile(self, k):
        """Clic sur une tuile : la liste à voir, ou l'action directe quand il n'y a rien à lister."""
        if k == 'surface':
            return self.fill_area()
        if k == 'riviere' and not self.river_layer():
            return self.choose_river()
        if k not in self.results:
            self.run()
        if k == 'charge' and 'charge' not in self.results:
            return self.choose_sources()
        return self.show_rows(k)

    def sync_tips(self):
        for k, title, _ in self.ROWS:
            sub = self.sub[k].text()
            self.tiles[k].setToolTip(tr(title) + (' — ' + sub if sub else ''))

    def actions(self, k):
        see = ('Voir', lambda k=k: self.show_rows(k))
        return {'fentes': [see, ('Corriger', self.fix_slits)],
                'melange': [see],
                'etalee': [see],
                'riviere': [('Rivières…', self.choose_river), see],
                'charge': [('Sources…', self.choose_sources), see],
                'surface': [('Remplir', self.fill_area)]}[k]

    # ---------- sources ----------

    def river_layer(self):
        lid = setting('riviere')
        layer = QgsProject.instance().mapLayer(lid) if lid else None
        return layer if isinstance(layer, QgsVectorLayer) and layer.isValid() else None

    def describe_sources(self):
        river = self.river_layer()
        self.sub['riviere'].setText((trf('couche des rivières : {0}', river.name()) if river else tr('aucune couche de rivières choisie')))
        parts = []
        mp = setting('microplan')
        parts.append(trf('microplan : {0}', Path(mp).name) if mp and Path(mp).is_file() else 'sans microplan')
        raster = QgsProject.instance().mapLayer(setting('raster')) if setting('raster') else None
        points = QgsProject.instance().mapLayer(setting('points')) if setting('points') else None
        if raster:
            parts.append(trf('population : {0}', raster.name()))
        elif points and setting('population') and Path(setting('population')).is_file():
            parts.append(trf('population : {0} + {1}', points.name(), Path(setting("population")).name))
        else:
            parts.append('population non choisie')
        self.sub['charge'].setText(' · '.join(trl(parts)))
        name = self.area_field()
        self.sub['surface'].setText((trf('en m², champ « {0} »', name) if name else tr('en m², champ « area » à créer')))
        self.sync_tips()

    def choose_river(self):
        layers = [l for l in QgsProject.instance().mapLayers().values()
                  if isinstance(l, QgsVectorLayer) and l.geometryType() in (QgsWkbTypes.LineGeometry, QgsWkbTypes.PolygonGeometry)
                  and l.id() != self.dock.layer.id()]
        if not layers:
            raise ValueError(tr('Ajoutez au projet une couche de rivières (lignes ou polygones), puis réessayez.'))
        dlg = QDialog(self)
        dlg.setWindowTitle(tr('Couche des rivières'))
        form = QFormLayout(dlg)
        combo = QComboBox()
        combo.addItem(tr('Aucune'), '')
        for l in layers:
            combo.addItem(tr(l.name()), l.id())
        combo.setCurrentIndex(max(0, combo.findData(setting('riviere'))))
        form.addRow(tr('Rivières'), combo)
        ok = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok.accepted.connect(dlg.accept)
        ok.rejected.connect(dlg.reject)
        form.addRow(tr(ok))
        if dlg.exec():
            set_setting('riviere', combo.currentData())
            self.describe_sources()

    def choose_sources(self):
        dlg = QDialog(self)
        dlg.setWindowTitle(tr('Charge de travail : sources'))
        dlg.resize(520, 0)
        form = QFormLayout(dlg)
        info = QLabel(tr('Le microplan de la zone donne la cible de chaque aire. La population GRID3 sert seulement à '
                      'répartir cette cible entre les équipes de l’aire. Choisissez le raster de population, '
                      'ou à défaut les points des localités avec le fichier de population par localité.'))
        info.setWordWrap(True)
        form.addRow(tr(info))
        mp = [setting('microplan')]
        mp_label = QLabel((tr(Path(mp[0]).name) if mp[0] else tr('aucun')))

        def pick_mp():
            f, _ = QFileDialog.getOpenFileName(dlg, tr('Microplan de la zone'), '', tr('Tableaux (*.xlsx *.xlsm *.csv)'))
            if f:
                plan = T.read_microplan(f)
                mp[0] = f
                mp_label.setText(trf('{0} ({1} aires)', Path(f).name, len(plan)))
        row = QHBoxLayout()
        row.addWidget(mp_label, 1)
        b = QPushButton(tr('Choisir…'))
        b.clicked.connect(lambda: self.dock.guard(pick_mp))
        row.addWidget(b)
        form.addRow(tr('Microplan de la zone'), row)
        raster = QComboBox()
        raster.addItem(tr('Aucun'), '')
        for l in QgsProject.instance().mapLayers().values():
            if isinstance(l, QgsRasterLayer):
                raster.addItem(tr(l.name()), l.id())
        raster.setCurrentIndex(max(0, raster.findData(setting('raster'))))
        form.addRow(tr('Raster de population'), raster)
        points = QComboBox()
        points.addItem(tr('Aucune'), '')
        for l in QgsProject.instance().mapLayers().values():
            if isinstance(l, QgsVectorLayer) and l.geometryType() == QgsWkbTypes.PointGeometry:
                points.addItem(tr(l.name()), l.id())
        points.setCurrentIndex(max(0, points.findData(setting('points'))))
        form.addRow(tr('ou points des localités'), points)
        f_area, f_name = QComboBox(), QComboBox()

        def fill_fields():
            for combo, wanted, saved in ((f_area, ('airesante', 'aire', 'airedesante', 'as'), setting('points_aire')),
                                         (f_name, ('localite', 'nomlocalite', 'nom', 'name'), setting('points_localite'))):
                combo.clear()
                layer = QgsProject.instance().mapLayer(points.currentData()) if points.currentData() else None
                if not layer:
                    continue
                names = layer.fields().names()
                combo.addItems(names)
                pick = saved if saved in names else next((n for n in names if T.nkey(n) in wanted), '')
                combo.setCurrentIndex(max(0, combo.findText(pick)))
        points.currentIndexChanged.connect(fill_fields)
        fill_fields()
        form.addRow(tr('   champ de l’aire de santé'), f_area)
        form.addRow(tr('   champ du nom de la localité'), f_name)
        pop = [setting('population')]
        pop_label = QLabel((tr(Path(pop[0]).name) if pop[0] else tr('aucun')))

        def pick_pop():
            f, _ = QFileDialog.getOpenFileName(dlg, tr('Population par localité (GRID3)'), '', tr('Tableaux (*.xlsx *.xlsm *.csv)'))
            if f:
                table, _ = T.read_population_table(f)
                pop[0] = f
                pop_label.setText(trf('{0} ({1} localités)', Path(f).name, len(table)))
        row2 = QHBoxLayout()
        row2.addWidget(pop_label, 1)
        b2 = QPushButton(tr('Choisir…'))
        b2.clicked.connect(lambda: self.dock.guard(pick_pop))
        row2.addWidget(b2)
        form.addRow(tr('   fichier de population'), row2)
        from qgis.gui import QgsMapLayerComboBox
        from qgis.core import QgsMapLayerProxyModel
        limites = QgsMapLayerComboBox()
        limites.setFilters(QgsMapLayerProxyModel.PolygonLayer)
        limites.setAllowEmptyLayer(True)
        limites.setLayer(QgsProject.instance().mapLayer(setting('limites') or ''))
        form.addRow(tr('Limites des aires de santé'), limites)
        liste = QgsMapLayerComboBox()
        liste.setFilters(QgsMapLayerProxyModel.VectorLayer)
        liste.setAllowEmptyLayer(True)
        liste.setLayer(QgsProject.instance().mapLayer(setting('liste') or ''))
        form.addRow(tr('Liste officielle des équipes'), liste)
        seuils = QHBoxLayout()
        spread = QDoubleSpinBox()
        spread.setDecimals(1)
        spread.setRange(0.1, 100)
        spread.setSuffix(tr(' km'))
        spread.setValue(self.spread_km.value())
        spread.setToolTip(tr('Distance au-delà de laquelle un morceau est trop loin du reste de son équipe'))
        lim = QDoubleSpinBox()
        lim.setDecimals(0)
        lim.setRange(5, 200)
        lim.setSuffix(' %')
        lim.setValue(self.limit.value())
        lim.setToolTip(tr('Écart toléré entre la charge d’une équipe et la moyenne de son aire'))
        seuils.addWidget(QLabel(tr('Étalement au-delà de')))
        seuils.addWidget(spread)
        seuils.addWidget(QLabel(tr('Charge ±')))
        seuils.addWidget(lim)
        seuils.addStretch(1)
        form.addRow(tr('Seuils'), seuils)
        ok = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok.accepted.connect(dlg.accept)
        ok.rejected.connect(dlg.reject)
        form.addRow(tr(ok))
        if dlg.exec():
            set_setting('microplan', mp[0] or '')
            set_setting('raster', raster.currentData())
            set_setting('points', points.currentData())
            set_setting('points_aire', f_area.currentText())
            set_setting('points_localite', f_name.currentText())
            set_setting('population', pop[0] or '')
            set_setting('limites', limites.currentLayer().id() if limites.currentLayer() else '')
            set_setting('liste', liste.currentLayer().id() if liste.currentLayer() else '')
            self.spread_km.setValue(spread.value())
            self.limit.setValue(lim.value())
            set_setting('etalement_km', spread.value())
            set_setting('seuil_charge', lim.value())
            self.describe_sources()

    # ---------- calculs ----------

    def area_field(self):
        names = self.dock.layer.fields().names()
        return next((n for n in names if n.lower() in ('area', 'superficie_m2')), '')

    def run(self):
        dock = self.dock
        dock.refresh()
        feats = {fid: f for fid, f in dock.data.items() if not f.geometry().isEmpty()}
        metric, utm = T.metric_geometries(dock.layer, feats)
        groups = T.teams(feats, dock.mapping, value)
        self.metric, self.utm = metric, utm
        shown = {}
        for (a_, code_), fids_ in groups.items():
            tc = value(feats[fids_[0]], dock.mapping, 'tc') if 'tc' in dock.mapping else ''
            shown[code_] = tc or code_
        res = {}

        def label(fid):
            f = feats.get(fid)
            return (value(f, dock.mapping, 'as') if f and 'as' in dock.mapping else '',
                    value(f, dock.mapping, 'tc') if f and 'tc' in dock.mapping else str(fid))
        rows = []
        for kind, fid, other, area in T.find_slits(metric):
            a, c = label(fid)
            if other is None:
                rows.append(([a, c, 'dans l’équipe', f'{area:.1f} m²'], [fid]))
            else:
                a2, c2 = label(other)
                rows.append(([a, f'{c} / {c2}', 'entre deux équipes', trf('écart {0:.0f} cm', metric[fid].distance(metric[other]) * 100)], [fid, other]))
        res['fentes'] = (['Aire', 'Équipe(s)', 'Où', 'Taille'], rows)
        res['melange'] = (['Aire', 'Équipe', 'Équipe', 'Recouvrement'],
                          [([a, shown[c1], shown[c2], f'{s:.0%}'], fids) for a, c1, c2, fids, s in T.find_mixed(metric, groups)])
        res['etalee'] = (['Aire', 'Équipe', 'Plus grand écart'],
                         [([a, shown[c], f'{g / 1000:.1f} km'], fids) for a, c, fids, g in
                          sorted(T.find_spread(metric, groups, self.spread_km.value() * 1000), key=lambda r: -r[3])])
        river = self.river_layer()
        if river:
            xform = QgsCoordinateTransform(river.crs(), utm, QgsProject.instance())
            lines = []
            for f in river.getFeatures():
                g = QgsGeometry(f.geometry())
                if not g.isEmpty():
                    g.transform(xform)
                    lines.append(g)
            res['riviere'] = (['Aire', 'Équipe', 'Côtés'],
                              [([a, shown[c], str(n)], fids) for a, c, fids, n in T.find_river_crossings(metric, groups, lines)])
        weights = self.population(feats, metric, utm)
        if weights is not None:
            mp = setting('microplan')
            plan = T.read_microplan(mp) if mp and Path(mp).is_file() else None
            lim = self.limit.value() / 100
            all_rows = [(a, shown[c], f, e, m, d) for a, c, f, e, m, d in T.workload(groups, weights, plan, lim)]
            self.charge_all = all_rows
            unit = 'enfants (cible)' if plan else 'habitants'
            res['charge'] = (['Aire', 'Équipe', trf('Charge estimée ({0})', unit), 'Moyenne de l’aire', 'Écart'],
                             [([a, c, f'{est:.0f}', f'{mean:.0f}', f'{d:+.0%}'], fids)
                              for a, c, fids, est, mean, d in sorted(all_rows, key=lambda r: -abs(r[5])) if abs(d) > lim])
        name = self.area_field()
        def blank(v):
            return v is None or v == NULL or str(v).strip() in ('', 'NULL', 'nan', 'None')
        empty = [fid for fid, f in feats.items() if not name or blank(f[name])]
        res['surface'] = (['Entité'], [([str(fid)], [fid]) for fid in empty])
        self.results = res
        for k, _, _ in self.ROWS:
            self.count[k].setText((tr(str(len(res[k][1]))) if k in res else '—'))
            from .theme import couleurs
            c = couleurs()
            color = '' if k not in res else (f"color: {c['rouge']}; font-weight: bold;" if res[k][1] else f"color: {c['vert']}; font-weight: bold;")
            self.count[k].setStyleSheet(color)
        self.describe_sources()
        dock.iface.messageBar().pushInfo(tr('Lumio'), tr('Contrôles de terrain terminés.'))

    def population(self, feats, metric, utm):
        raster = QgsProject.instance().mapLayer(setting('raster')) if setting('raster') else None
        if isinstance(raster, QgsRasterLayer):
            return T.weights_from_raster(raster, self.dock.layer, feats)
        points = QgsProject.instance().mapLayer(setting('points')) if setting('points') else None
        popfile = setting('population')
        if isinstance(points, QgsVectorLayer) and popfile and Path(popfile).is_file():
            table, density = T.read_population_table(popfile)
            fa, fn = setting('points_aire'), setting('points_localite')
            names = points.fields().names()
            if fa not in names or fn not in names:
                raise ValueError(tr('Choisissez les champs de l’aire et du nom de la localité (bouton « Sources… »).'))
            xform = QgsCoordinateTransform(points.crs(), utm, QgsProject.instance())
            pts = []
            for f in points.getFeatures():
                g = QgsGeometry(f.geometry())
                if g.isEmpty():
                    continue
                g.transform(xform)
                pts.append((T.nkey(f[fa]), T.nkey(f[fn]), g))
            mine = {T.nkey(value(f, self.dock.mapping, 'as')) for f in feats.values()} if 'as' in self.dock.mapping else None
            if mine:
                pts = [p for p in pts if p[0] in mine]
            return T.weights_from_localities(metric, feats, self.dock.mapping, value, pts, table, density)
        return None

    # ---------- affichage ----------

    def show_rows(self, k):
        if k not in self.results:
            if not self.results:
                raise ValueError(tr('Cliquez d’abord sur « Lancer les contrôles de terrain ».'))
            raise ValueError(tr({'riviere': 'Choisissez d’abord la couche des rivières (bouton « Rivières… »).',
                              'charge': 'Choisissez d’abord les sources (bouton « Sources… »).'}.get(k, 'Rien à afficher.')))
        headers, rows = self.results[k]
        if not rows:
            QMessageBox.information(self, tr('Lumio'), tr('Rien à signaler.'))
            return
        title = next(t for kk, t, _ in self.ROWS if kk == k)
        dlg = QDialog(self)
        dlg.setWindowTitle(trf('{0} ({1})', title, len(rows)))
        dlg.resize(640, 460)
        box = QVBoxLayout(dlg)
        table = QTableWidget(len(rows), len(headers))
        table.setHorizontalHeaderLabels(trl(headers))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        for r, (cells, _) in enumerate(rows):
            for c, text in enumerate(cells):
                table.setItem(r, c, QTableWidgetItem(tr(str(text))))
        box.addWidget(table, 1)
        hint = QLabel(tr('Cliquez une ligne pour la voir sur la carte.'))
        box.addWidget(hint)
        row = QHBoxLayout()
        extra = {'fentes': [('Corriger', self.fix_slits)], 'riviere': [('Rivières…', self.choose_river)],
                 'charge': [('Sources…', self.choose_sources)]}.get(k, [])
        for label, fn in extra:
            b = QPushButton(tr(label))
            b.clicked.connect(lambda checked=False, fn=fn: (dlg.accept(), self.dock.guard(fn)))
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(dlg.accept)
        row.addWidget(close)
        box.addLayout(row)

        def zoom():
            r = table.currentRow()
            if 0 <= r < len(rows):
                fids = rows[r][1]
                self.dock.layer.selectByIds(fids)
                self.dock.iface.mapCanvas().zoomToSelected(self.dock.layer)
        table.itemSelectionChanged.connect(zoom)
        self.dock.layer.selectByIds(sorted({f for _, fids in rows for f in fids}))
        dlg.show()
        self._dialog = dlg

    # ---------- corrections ----------

    def fix_slits(self):
        if 'fentes' not in self.results:
            raise ValueError(tr('Cliquez d’abord sur « Lancer les contrôles de terrain ».'))
        inside = sorted({fids[0] for cells, fids in self.results['fentes'][1] if len(fids) == 1})
        pairs = [tuple(fids) for _, fids in self.results['fentes'][1] if len(fids) == 2]
        if not inside and not pairs:
            raise ValueError(tr('Aucune fente à refermer.'))
        parts = []
        if inside:
            parts.append(trf('refermer les fentes à l’intérieur de {0} équipe{1} (les vrais trous sont gardés)', len(inside), "s" if len(inside) > 1 else ""))
        if pairs:
            parts.append(trf('refermer {0} écart{1} de moins de 50 cm entre équipes voisines (la bande vide est rattachée à la plus grande des deux)', len(pairs), "s" if len(pairs) > 1 else ""))
        if QMessageBox.question(self, tr('Fentes'), tr('Voulez-vous ')+' et '.join(trl(parts))+' ?') != QMessageBox.StandardButton.Yes:
            return
        from .native import fit
        dock = self.dock
        metric = self.metric
        back = QgsCoordinateTransform(self.utm, dock.layer.crs(), QgsProject.instance())
        fwd = QgsCoordinateTransform(dock.layer.crs(), self.utm, QgsProject.instance())

        def without_slits(g):
            gm = QgsGeometry(g)
            gm.transform(fwd)
            return fit(T.remove_thin_holes(g, gm), dock.layer)
        work = {}
        notes = {}
        for fid in inside:
            new = fit(T.remove_thin_holes(dock.data[fid].geometry(), metric[fid]), dock.layer)
            if not new.isEmpty() and new.isGeosValid():
                work[fid] = new
                notes[fid] = ['fentes internes refermées']
        closed = 0
        for a, b in pairs:
            if a not in metric or b not in metric:
                continue
            target, other = (a, b) if metric[a].area() >= metric[b].area() else (b, a)
            box_ = QgsGeometry.unaryUnion([metric[a], metric[b]]).boundingBox()
            box_.grow(5)
            near = [g for f, g in metric.items() if f not in (a, b) and g.boundingBox().intersects(box_)]
            sliver = T.close_gap(metric[target], metric[other], near)
            if sliver.isEmpty():
                continue
            sliver.transform(back)
            base = work.get(target) or dock.data[target].geometry()
            new = fit(base.combine(sliver), dock.layer)
            if new.isEmpty() or not new.isGeosValid():
                continue
            clean = without_slits(new)
            work[target] = clean if not clean.isEmpty() and clean.isGeosValid() else new
            notes.setdefault(target, []).append(trf('écart refermé avec l’entité {0}', other))
            closed += 1
        if not work:
            raise ValueError(tr('Aucune fente n’a pu être refermée proprement. Utilisez « Voir » et l’outil d’accrochage de QGIS.'))

        def apply():
            if dock.layer.isEditable():
                raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
            with edit(dock.layer):
                for fid, g in work.items():
                    if not dock.layer.changeGeometry(fid, g):
                        raise ValueError(tr('La couche a refusé la modification.'))
            dock.record_many([dock.stamp('Fente', fid, None, ' ; '.join(notes[fid]).capitalize()) for fid in work])
        dock.undoable('Fentes refermées', apply)
        dock.layer.triggerRepaint()
        self.run()
        left = len(self.results['fentes'][1])
        dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('{0} écart(s) entre équipes et {1} équipe(s) traitées. Il reste {2} fente(s) à voir.', closed, len(inside), left))

    def fill_area(self):
        dock = self.dock
        if dock.layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
        feats = {fid: f for fid, f in dock.data.items() if not f.geometry().isEmpty()}
        metric, _ = T.metric_geometries(dock.layer, feats)
        name = self.area_field()
        if not name:
            if not dock.layer.dataProvider().addAttributes([QgsField('area', QVariant.Double, 'double', 20, 2)]):
                raise ValueError(tr('Impossible de créer le champ « area ».'))
            dock.layer.updateFields()
            name = 'area'
        idx = dock.layer.fields().indexOf(name)
        kind = dock.layer.fields().field(idx).type()

        def apply():
            with edit(dock.layer):
                for fid, g in metric.items():
                    v = round(g.area(), 2)
                    dock.layer.changeAttributeValue(fid, idx, v if kind in (QVariant.Double, QVariant.Int, QVariant.LongLong) else f'{v:.2f}')
            dock.record({'date': datetime.now().astimezone().isoformat(), 'controle': 'Superficie',
                         'motif': trf('Champ « {0} » rempli en m² ({1} entités)', name, len(metric))})
        dock.undoable('Superficie remplie', apply)
        self.describe_sources()
        dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('Superficie écrite dans « {0} » (m²).', name))
        if self.results:
            self.run()

    # ---------- rapport ----------

    def sheets(self):
        out = []
        names = {'fentes': 'Terrain - fentes', 'melange': 'Terrain - entremêlées', 'etalee': 'Terrain - étalées',
                 'riviere': 'Terrain - rivière', 'charge': 'Terrain - charge'}
        for k, sheet in names.items():
            if k in self.results:
                headers, rows = self.results[k]
                out.append((sheet, headers + ['Entités'], [cells + [', '.join(map(str, fids))] for cells, fids in rows]))
        if getattr(self, 'charge_all', None):
            out.append(('Charge par équipe', ['Aire', 'Équipe', 'Charge estimée', 'Moyenne de l’aire', 'Écart'],
                        [[a, c, f'{est:.0f}', f'{mean:.0f}', f'{d:+.0%}'] for a, c, fids, est, mean, d in sorted(self.charge_all)]))
        return out

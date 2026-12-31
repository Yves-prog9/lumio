"""Fenêtre « Adapter une aire au microplan » : proposition, aperçu sur la carte, puis application annulable."""
from datetime import datetime
from pathlib import Path

from qgis.core import (NULL, QgsCategorizedSymbolRenderer, QgsFeature, QgsField, QgsPalLayerSettings, QgsProject,
                       QgsRasterLayer, QgsRendererCategory, QgsSymbol, QgsVectorLayer, QgsVectorLayerSimpleLabeling,
                       QgsWkbTypes, edit)
from qgis.PyQt.QtCore import QVariant, Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                                 QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import adapt as A
from . import terrain as T
from .supervision import key, value
from .terrain_ui import setting
from .langue import tr, trf, trl

COLOURS = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf',
           '#aec7e8', '#ffbb78', '#98df8a', '#ff9896', '#c5b0d5', '#c49c94', '#f7b6d2', '#dbdb8d', '#9edae5', '#393b79']


def split_code(c):
    head, _, tail = str(c).rpartition(' ')
    return (head, tail) if tail.isdigit() else (None, None)


def assign_codes(teams, old_codes, renumber=False):
    """Codes des équipes proposées.
    Par défaut : les équipes conservées gardent leur code ; les nouvelles reprennent d'abord les numéros libérés,
    puis les suivants. Avec renumber=True : toutes les équipes sont numérotées de 001 à N (l'ancien code reste
    dans ancien_team_code)."""
    parsed = [split_code(c) for c in old_codes]
    nums = [int(t) for h, t in parsed if h is not None]
    prefix = next((h for h, t in parsed if h is not None), None)
    width = next((len(t) for h, t in parsed if h is not None), 3)
    if prefix is None:
        base = str(old_codes[0]) if old_codes else 'EQUIPE'
        for i, t in enumerate(teams):
            t['code'] = t['old'] or f'{base}_N{i + 1}'
        return
    fmt = lambda n: f'{prefix} {n:0{width}d}'
    if renumber:
        order = sorted(teams, key=lambda t: (int(split_code(t['old'])[1]) if t['old'] and split_code(t['old'])[0] else 10 ** 6,
                                             -t['pop']))
        for n, t in enumerate(order, 1):
            t['code'] = fmt(n)
        return
    kept = {int(split_code(t['old'])[1]) for t in teams if t['old'] and split_code(t['old'])[0]}
    free = [n for n in range(1, (max(nums) if nums else 0) + 1) if n not in kept]
    nxt = (max(nums) if nums else 0) + 1
    for t in sorted([t for t in teams if not t['old']], key=lambda t: -t['pop']):
        if free:
            t['code'] = fmt(free.pop(0))
        else:
            t['code'] = fmt(nxt)
            nxt += 1
    for t in teams:
        if t['old']:
            t['code'] = t['old']


class AdaptDialog(QDialog):
    def __init__(self, dock):
        super().__init__(tr(dock))
        self.dock = dock
        self.preview = None
        self.result = None
        self.setWindowTitle(tr('Adapter une aire au microplan'))
        self.resize(760, 620)
        box = QVBoxLayout(self)
        intro = QLabel(tr('Redécoupe une aire de santé en autant d’équipes que le microplan, avec une charge proche pour '
                       'chacune. La population du raster GRID3 sert seulement à placer la cible sur la carte. '
                       'Rien n’est modifié avant « Appliquer ».'))
        intro.setWordWrap(True)
        box.addWidget(intro)
        form = QFormLayout()
        self.area = QComboBox()
        counts = {}
        for f in dock.data.values():
            a = value(f, dock.mapping, 'as')
            if a:
                counts[a] = counts.get(a, 0) + 1
        for a in sorted(counts, key=key):
            self.area.addItem(trf('{0} ({1} polygones)', a, counts[a]), a)
        form.addRow(tr('Aire de santé'), self.area)
        self.teams = QSpinBox()
        self.teams.setRange(1, 500)
        form.addRow(tr('Équipes voulues'), self.teams)
        self.plan_info = QLabel('')
        form.addRow('', self.plan_info)
        self.raster = QComboBox()
        for l in QgsProject.instance().mapLayers().values():
            if isinstance(l, QgsRasterLayer):
                self.raster.addItem(tr(l.name()), l.id())
        self.raster.setCurrentIndex(max(0, self.raster.findData(setting('raster'))))
        form.addRow(tr('Raster de population'), self.raster)
        self.renumber = QCheckBox(tr('Renuméroter toutes les équipes de 001 à N (l’ancien code reste dans ancien_team_code)'))
        self.renumber.setToolTip(tr('Sans cette case : les équipes gardent leur code, et les nouvelles reprennent d’abord les numéros libérés.'))
        self.renumber.toggled.connect(lambda checked: self.dock.guard(self.recode))
        form.addRow('', self.renumber)
        box.addLayout(form)
        self.plan = {}
        mp = setting('microplan')
        if mp and Path(mp).is_file():
            try:
                self.plan = {key(a): v for a, v in T.read_microplan(mp).items()}
            except ValueError:
                self.plan = {}
        self.area.currentIndexChanged.connect(self.area_changed)
        buttons = QHBoxLayout()
        self.go = QPushButton(tr('Proposer'))
        self.go.clicked.connect(lambda: self.dock.guard(self.run))
        self.apply_btn = QPushButton(tr('Appliquer à la couche'))
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(lambda: self.dock.guard(self.apply))
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        buttons.addWidget(self.go)
        buttons.addWidget(self.apply_btn)
        buttons.addStretch(1)
        from .aide import help_button
        buttons.addWidget(help_button(self, 'microplan'))
        buttons.addWidget(close)
        box.addLayout(buttons)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([tr('Équipe'), tr('Ancien code'), tr('Population'), tr('Cible'), tr('Écart'), tr('Zone gardée'), tr('État')])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.setToolTip(tr('Double-cliquez sur un code d’équipe pour le changer (numéro choisi par l’IT).'))
        self.table.itemChanged.connect(self.code_edited)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.zoom_row)
        box.addWidget(self.table, 1)
        self.area_changed()

    # ---------- choix ----------

    def current_area(self):
        return self.area.currentData()

    def area_fids(self):
        a = key(self.current_area())
        return [fid for fid, f in self.dock.data.items() if key(value(f, self.dock.mapping, 'as')) == a]

    def area_changed(self, *args):
        self.clear_preview()
        info = self.plan.get(key(self.current_area() or ''))
        n = len(self.area_fids())
        if info and info.get('equipes'):
            self.teams.setValue(int(info['equipes']))
            self.plan_info.setText(trf('microplan : {0} équipes, cible {1:.0f} (couche : {2} polygones)', int(info["equipes"]), info["cible"], n))
        else:
            self.teams.setValue(n)
            self.plan_info.setText(tr('aire absente du microplan (bouton « Sources… » des contrôles de terrain) : '
                                   'saisissez le nombre d’équipes'))
        self.apply_btn.setEnabled(False)

    # ---------- proposition ----------

    def run(self):
        if 'as' not in self.dock.mapping or 'tc' not in self.dock.mapping:
            raise ValueError(tr('Les champs airesante et team_code doivent être reconnus (« Associer les champs »).'))
        raster = QgsProject.instance().mapLayer(self.raster.currentData()) if self.raster.currentData() else None
        if not isinstance(raster, QgsRasterLayer):
            raise ValueError(tr('Ajoutez au projet le raster de population GRID3, puis choisissez-le.'))
        fids = self.area_fids()
        if not fids:
            raise ValueError(tr('Aucun polygone pour cette aire.'))
        codes = {fid: value(self.dock.data[fid], self.dock.mapping, 'tc') or f'#{fid}' for fid in fids}
        info = self.plan.get(key(self.current_area()))
        self.clear_preview()
        res = A.propose_existing(self.dock.layer, fids, codes, self.teams.value(), raster,
                                 info['cible'] if info else None, False, float(setting('seuil_charge', 30)) / 100)
        self.old_codes = sorted(set(codes.values()))
        self.result = res
        self.recode()
        self.apply_btn.setEnabled(True)

    def recode(self):
        res = self.result
        if not res:
            return
        assign_codes(res['teams'], self.old_codes, self.renumber.isChecked())
        res['teams'].sort(key=lambda t: t['code'])
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
            self.preview = None
        self.show_result(res)

    def show_result(self, res):
        teams = res['teams']
        mean = sum(t['pop'] for t in teams) / len(teams)
        gaps = [abs(t['pop'] / mean - 1) for t in teams]
        feats = {i: _F(t['geometry']) for i, t in enumerate(teams)}
        metric, _ = T.metric_geometries(self.dock.layer, feats)
        spread = T.find_spread(metric, {('', str(i)): [i] for i in feats}, float(setting('etalement_km', 2.0)) * 1000)
        before = list(res['before'].values())
        mb = sum(before) / len(before) if before else 0
        gb = sorted(abs(p / mb - 1) for p in before) if mb else [0]
        self.summary.setText(
            trf('{0} → {1} équipes. Écart à la moyenne : médian {2:.0%} (avant {3:.0%}), {4} équipe(s) hors ±30 %. {5} équipe(s) avec un morceau à plus de {6:.1f} km. ', len(before), len(teams), sorted(gaps)[len(gaps) // 2], gb[len(gb) // 2], sum(g > 0.3 for g in gaps), len(spread), float(setting("etalement_km", 2.0)))+tr((lambda gone: f'Codes qui disparaissent : {", ".join(c[-3:] for c in gone)}. ' if gone else '')(
                sorted(set(self.old_codes) - {t['code'] for t in teams})))+trf('Numérotation : {0} à {1}. ', teams[0]["code"][-3:], teams[-1]["code"][-3:])+(trf('Équipes inchangées : {0} sur {1}. ', res["unchanged"], len(teams)) if 'unchanged' in res else '')+(trf('Changements : {0}. ', ", ".join(res["log"])) if res.get('log') else '')+(trf('{0} morceau(x) passé(s) à une voisine. ', res["moved"]) if res.get('moved') else '')+(trf('{0} polygone(s) pèsent à eux seuls plus d’une équipe ({1}) : sans les découper à la main, la charge ne peut pas être équilibrée. ', len(res['heavy']), ', '.join(f'{c[-3:]} ×{x:.1f}' for c, x in sorted(res['heavy'].items()))) if res.get('heavy') else '')+tr('Vérifiez la carte avant d’appliquer.'))
        self.table.blockSignals(True)
        self.table.setRowCount(len(teams))
        for r, t in enumerate(teams):
            cells = [t['code'], t['old'] or 'nouvelle', f'{t["pop"]:.0f}', f'{t["cible"]:.0f}' if t['cible'] is not None else '',
                     f'{t["pop"] / mean - 1:+.0%}', f'{t["kept"]:.0%}' if t['old'] else '',
                     'inchangée' if t.get('same') else ('nouvelle' if not t['old'] else 'modifiée')]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(tr(text))
                if c != 0:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                else:
                    item.setToolTip(tr('Double-cliquez pour saisir le numéro choisi par l’IT'))
                self.table.setItem(r, c, item)
        self.table.blockSignals(False)
        self.add_preview(teams)

    def add_preview(self, teams):
        layer = self.dock.layer
        mem = QgsVectorLayer(f'MultiPolygon?crs={layer.crs().authid()}', trf('Proposition – {0}', self.current_area()), 'memory')
        mem.dataProvider().addAttributes([QgsField('equipe', QVariant.String), QgsField('etiquette', QVariant.String),
                                          QgsField('n', QVariant.Int)])
        mem.updateFields()
        feats = []
        for n, t in enumerate(teams):
            f = QgsFeature(mem.fields())
            g = t['geometry']
            if not g.isMultipart():
                g.convertToMultiType()
            f.setGeometry(g)
            label = t['code'][-3:] + (f'\n{t["cible"]:.0f}' if t['cible'] is not None else f'\n{t["pop"]:.0f}')
            f.setAttributes([t['code'], label, n])
            feats.append(f)
        ok, added = mem.dataProvider().addFeatures(feats)
        self._preview_ids = [f.id() for f in added]
        cats = []
        for i, t in enumerate(teams):
            sym = QgsSymbol.defaultSymbol(QgsWkbTypes.PolygonGeometry)
            col = QColor(COLOURS[i % len(COLOURS)])
            col.setAlpha(170)
            sym.setColor(col)
            cats.append(QgsRendererCategory(i, sym, t['code'][-3:]))
        mem.setRenderer(QgsCategorizedSymbolRenderer('n', cats))
        pal = QgsPalLayerSettings()
        pal.fieldName = 'etiquette'
        mem.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        mem.setLabelsEnabled(True)
        QgsProject.instance().addMapLayer(mem)
        self.preview = mem
        canvas = self.dock.iface.mapCanvas()
        canvas.setExtent(canvas.mapSettings().layerExtentToOutputExtent(mem, mem.extent()))
        canvas.refresh()

    def code_edited(self, item):
        if item.column() != 0 or not self.result:
            return
        r = item.row()
        teams = self.result['teams']
        new = item.text().strip()
        if not new:
            self.table.blockSignals(True)
            item.setText(tr(teams[r]['code']))
            self.table.blockSignals(False)
            self.dock.iface.messageBar().pushWarning(tr('Lumio'), tr('Un code d’équipe ne peut pas être vide.'))
            return
        teams[r]['code'] = new
        dup = {t['code'] for t in teams if sum(1 for x in teams if x['code'] == t['code']) > 1}
        self.table.blockSignals(True)
        for i, t in enumerate(teams):
            cell = self.table.item(i, 0)
            from .theme import couleurs
            cell.setBackground(QColor(couleurs()['alerte_fond']) if t['code'] in dup else QColor(0, 0, 0, 0))
        self.table.blockSignals(False)
        self.apply_btn.setEnabled(not dup)
        if dup:
            self.dock.iface.messageBar().pushWarning(tr('Lumio'), tr('Deux équipes ont le même code : ')+', '.join(trl(sorted(dup))))
        if self.preview is not None:
            with edit(self.preview):
                idx_e, idx_l = self.preview.fields().indexOf('equipe'), self.preview.fields().indexOf('etiquette')
                for f in self.preview.getFeatures():
                    if f.id() == self._preview_ids[r]:
                        self.preview.changeAttributeValue(f.id(), idx_e, new)
                        lab = str(f['etiquette']).split('\n', 1)
                        self.preview.changeAttributeValue(f.id(), idx_l, new[-3:] + ('\n' + lab[1] if len(lab) > 1 else ''))
            self.preview.triggerRepaint()

    def zoom_row(self):
        r = self.table.currentRow()
        if self.preview and self.result and 0 <= r < len(self.result['teams']):
            self.preview.selectByIds([self._preview_ids[r]])
            self.dock.iface.mapCanvas().zoomToSelected(self.preview)

    def clear_preview(self):
        if self.preview is not None:
            try:
                QgsProject.instance().removeMapLayer(self.preview.id())
            except RuntimeError:
                pass
            self.preview = None
        self.result = None
        self.table.setRowCount(0) if hasattr(self, 'table') else None
        if hasattr(self, 'summary'):
            self.summary.setText('')

    # ---------- application ----------

    def apply(self):
        dock = self.dock
        layer = dock.layer
        res = self.result
        if not res:
            raise ValueError(tr('Cliquez d’abord sur « Proposer ».'))
        if layer.isEditable():
            raise ValueError(tr('Terminez les modifications en cours dans QGIS, puis réessayez.'))
        fids = self.area_fids()
        aire = self.current_area()
        codes = [t['code'] for t in res['teams']]
        if any(not c for c in codes) or len(set(codes)) != len(codes):
            raise ValueError(tr('Chaque équipe doit avoir un code, et deux équipes ne peuvent pas avoir le même.'))
        others = {value(f, dock.mapping, 'tc') for fid, f in dock.data.items() if fid not in set(fids)}
        clash = sorted(set(codes) & others)
        if clash:
            raise ValueError(tr('Ce code existe déjà dans une autre aire : ')+', '.join(trl(clash)))
        same = sum(1 for t in res['teams'] if t.get('same'))
        text = (f'« {aire} » : {len(res["teams"])} équipes, dont {same} inchangée(s) et '
                f'{len(res["teams"]) - same} créée(s) ou modifiée(s). Appliquer ?\n\n'
                'La correction peut être annulée avec « Annuler ».')
        if QMessageBox.question(self, tr('Adapter au microplan'), tr(text)) != QMessageBox.StandardButton.Yes:
            return
        provider = layer.dataProvider()
        wanted = [('ancien_team_code', QVariant.String), ('cible_microplan', QVariant.Double)]
        missing = [QgsField(n, t) for n, t in wanted if layer.fields().indexOf(n) < 0]
        if missing:
            if not provider.addAttributes(missing):
                raise ValueError(tr('Impossible d’ajouter les champs ancien_team_code et cible_microplan.'))
            layer.updateFields()
        fields = layer.fields()
        pk = set(layer.primaryKeyAttributes())
        m = dock.mapping
        n = len(res['teams'])
        keep = {t['src'] for t in res['teams'] if t.get('same')}
        remove = [fid for fid in fids if fid not in keep]
        old = {fid: QgsFeature(dock.data[fid]) for fid in remove}
        new_feats = []
        updates = {}
        for t in res['teams']:
            if t.get('same'):
                vals = {}
                if 'eq' in m:
                    fld = fields.field(fields.indexOf(m['eq']))
                    vals[m['eq']] = n if fld.type() in (QVariant.Int, QVariant.LongLong, QVariant.Double) else str(n)
                vals['cible_microplan'] = round(t['cible'], 1) if t['cible'] is not None else NULL
                if t['code'] != t['old']:
                    vals[m['tc']] = t['code']
                    vals['ancien_team_code'] = t['old']
                    if 'id' in m:
                        from .native import build_unique_id
                        vals[m['id']] = build_unique_id(aire, t['code'])
                    if 'code' in m:
                        vals[m['code']] = str(t['code']).strip()[-3:]
                updates[t['src']] = vals
                continue
            src = dock.data.get(t['src']) or dock.data[fids[0]]
            f = QgsFeature(fields)
            attrs = list(src.attributes()) + [NULL] * (len(fields) - len(src.attributes()))
            for i in pk:
                attrs[i] = NULL
            f.setAttributes(attrs)
            geom = t['geometry']
            if QgsWkbTypes.isMultiType(layer.wkbType()) and not geom.isMultipart():
                geom.convertToMultiType()
            if not QgsWkbTypes.isMultiType(layer.wkbType()) and geom.isMultipart():
                parts = T.parts_of(geom)
                if len(parts) != 1:
                    raise ValueError(tr('La couche n’accepte qu’un morceau par polygone, mais une équipe proposée en a plusieurs. '
                                     'Enregistrez la couche en MultiPolygon, puis réessayez.'))
                geom = parts[0]
            f.setGeometry(geom)
            f[m['tc']] = t['code']
            if 'id' in m:
                from .native import build_unique_id
                f[m['id']] = build_unique_id(aire, t['code'])
            if 'code' in m:
                f[m['code']] = str(t['code']).strip()[-3:]
            if 'eq' in m:
                f[m['eq']] = n if fields.field(fields.indexOf(m['eq'])).type() in (QVariant.Int, QVariant.LongLong, QVariant.Double) else str(n)
            f['ancien_team_code'] = t['old'] or NULL
            f['cible_microplan'] = round(t['cible'], 1) if t['cible'] is not None else NULL
            area_field = next((x for x in fields.names() if x.lower() == 'area'), None)
            if area_field:
                f[area_field] = NULL
            new_feats.append(f)
        before_ids = {f.id() for f in layer.getFeatures()}
        undo_attrs = {fid: {name: (dock.data[fid][name] if dock.data[fid].fields().indexOf(name) >= 0 else NULL)
                            for name in vals if fields.indexOf(name) >= 0}
                      for fid, vals in updates.items()}
        with edit(layer):
            for fid, vals in updates.items():
                for name, v in vals.items():
                    if fields.indexOf(name) >= 0:
                        layer.changeAttributeValue(fid, fields.indexOf(name), v)
            if remove and not layer.deleteFeatures(remove):
                raise ValueError(tr('La couche a refusé de retirer les anciens polygones.'))
            if new_feats and not layer.addFeatures(new_feats):
                raise ValueError(tr('La couche a refusé les nouveaux polygones.'))
        added = sorted({f.id() for f in layer.getFeatures()} - before_ids)
        dock.undo_stack.append({'label': trf('Adapter « {0} » au microplan', aire), 'attrs': undo_attrs, 'geoms': {},
                                'added': added, 'deleted': list(old.values())})
        del dock.undo_stack[:-20]
        dock.update_undo()
        dock.record({'date': datetime.now().astimezone().isoformat(), 'controle': 'Adapter au microplan',
                     'aire': aire, 'avant': len(fids), 'apres': n, 'equipes_inchangees': len(keep),
                     'codes_supprimes': sorted(set(self.old_codes) - {t['code'] for t in res['teams']}),
                     'nouvelles_equipes': [t['code'] for t in res['teams'] if not t['old']],
                     'renumerotation': self.renumber.isChecked(),
                     'motif': trf('Aire redécoupée en {0} équipes selon le microplan', n)})
        self.clear_preview()
        self.apply_btn.setEnabled(False)
        layer.triggerRepaint()
        dock.refresh()
        dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('« {0} » : {1} équipes appliquées. « Annuler » remet l’ancien découpage.', aire, n))

    def closeEvent(self, event):
        self.clear_preview()
        super().closeEvent(event)


class _F:
    def __init__(self, g):
        self.g = g

    def geometry(self):
        return self.g

"""Fenêtre « Géoréférencer une carte » : clic sur l'image, choix du lieu, calage, carte ajoutée en transparence."""
from pathlib import Path

from qgis.core import (QgsCoordinateTransform, QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer, QgsWkbTypes)
from qgis.gui import QgsMapToolEmitPoint
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QPen, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QCompleter, QDialog, QDialogButtonBox, QFileDialog,
                                 QFormLayout, QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView, QLabel,
                                 QPushButton, QRadioButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                                 QWidget)

from . import georef as G
from .langue import tr, trf, trl


class ImageView(QGraphicsView):
    """Image zoomable (molette) ; un clic gauche donne la position du pixel."""

    def __init__(self, on_click):
        super().__init__()
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.on_click = on_click
        self.marks = []
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.pix = None

    def load(self, path):
        self.scene_.clear()
        self.marks = []
        pm = QPixmap(path)
        if pm.isNull():
            raise ValueError(tr('Cette image ne peut pas être affichée.'))
        self.pix = self.scene_.addPixmap(pm)
        self.fitInView(self.pix, Qt.AspectRatioMode.KeepAspectRatio)
        return pm.width(), pm.height()

    def wheelEvent(self, e):
        f = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.scale(f, f)

    def mouseDoubleClickEvent(self, e):
        if self.pix is None:
            return
        p = self.mapToScene(e.pos())
        self.on_click(p.x(), p.y())

    def mark(self, x, y, label):
        r = 6 / max(self.transform().m11(), 1e-6)
        pen = QPen(QColor('#d62728'))
        pen.setWidthF(2 / max(self.transform().m11(), 1e-6))
        c = self.scene_.addEllipse(x - r, y - r, 2 * r, 2 * r, pen, QBrush(QColor(214, 39, 40, 80)))
        t = self.scene_.addText(label)
        t.setDefaultTextColor(QColor('#d62728'))
        t.setPos(x + r, y + r)
        t.setScale(1 / max(self.transform().m11(), 1e-6))
        self.marks.append((c, t))

    def clear_marks(self):
        for c, t in self.marks:
            self.scene_.removeItem(c)
            self.scene_.removeItem(t)
        self.marks = []


class GeorefDialog(QDialog):
    def __init__(self, dock):
        super().__init__(tr(dock))
        self.dock = dock
        self.crs = dock.layer.crs()
        self.image = None
        self.gcps = []          # [(px, py, X, Y, libellé)]
        self.setWindowTitle(tr('Géoréférencer une carte'))
        self.resize(1100, 720)
        box = QVBoxLayout(self)
        top = QHBoxLayout()
        b = QPushButton(tr('Ouvrir une image ou un PDF…'))
        b.clicked.connect(lambda: self.dock.guard(self.open))
        top.addWidget(b)
        self.file_label = QLabel(tr('aucune carte'))
        top.addWidget(self.file_label, 1)
        top.addWidget(QLabel(tr('Lieux de référence :')))
        self.ref = QComboBox()
        for l in QgsProject.instance().mapLayers().values():
            if isinstance(l, QgsVectorLayer) and l.geometryType() == QgsWkbTypes.PointGeometry:
                self.ref.addItem(tr(l.name()), l.id())
        top.addWidget(self.ref)
        box.addLayout(top)
        help_ = QLabel(tr('Double-cliquez sur un endroit de l’image (molette pour zoomer), puis choisissez le lieu '
                       'correspondant (localité, formation sanitaire) ou cliquez-le sur la carte QGIS. '
                       '4 à 6 points bien répartis suffisent pour une carte imprimée ; un croquis en demande davantage.'))
        help_.setWordWrap(True)
        box.addWidget(help_)
        split = QSplitter()
        self.view = ImageView(self.picked)
        split.addWidget(self.view)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([tr('Pixel'), tr('Lieu'), tr('Erreur (m)'), ''])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        rv.addWidget(self.table, 1)
        self.rms = QLabel('')
        self.rms.setWordWrap(True)
        rv.addWidget(self.rms)
        m = QHBoxLayout()
        self.affine = QRadioButton(tr('Affine (carte imprimée)'))
        self.affine.setChecked(True)
        self.soft = QRadioButton(tr('Souple (croquis)'))
        m.addWidget(self.affine)
        m.addWidget(self.soft)
        rv.addLayout(m)
        go = QPushButton(tr('Caler et ajouter la carte'))
        go.clicked.connect(lambda: self.dock.guard(self.run))
        rv.addWidget(go)
        split.addWidget(right)
        split.setSizes([750, 350])
        box.addWidget(split, 1)
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        from .aide import help_button
        bottom = QHBoxLayout()
        bottom.addWidget(help_button(self, 'georef'))
        bottom.addWidget(close, 1)
        box.addLayout(bottom)
        self.tool = None

    def open(self):
        f, _ = QFileDialog.getOpenFileName(self, tr('Carte à géoréférencer'), '', tr('Cartes (*.jpg *.jpeg *.png *.tif *.tiff *.pdf)'))
        if not f:
            return
        self.load(f)

    def load(self, f):
        self.image = G.open_image(f)
        self.view.load(self.image)
        self.gcps = []
        self.refresh_table()
        self.file_label.setText(tr(Path(f).name))

    # ---------- points ----------

    def picked(self, px, py):
        dlg = QDialog(self)
        dlg.setWindowTitle(tr('Quel est ce lieu ?'))
        form = QFormLayout(dlg)
        combo = QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        layer = QgsProject.instance().mapLayer(self.ref.currentData()) if self.ref.currentData() else None
        pts = G.reference_points(layer) if layer else []
        xform = QgsCoordinateTransform(layer.crs(), self.crs, QgsProject.instance()) if layer else None
        for label, x, y in pts:
            combo.addItem(tr(label), (x, y))
        combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        combo.setCurrentIndex(-1)
        form.addRow(tr('Lieu'), combo)
        on_map = QPushButton(tr('Cliquer plutôt sur la carte QGIS'))
        form.addRow(tr(on_map))
        ok = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok.accepted.connect(dlg.accept)
        ok.rejected.connect(dlg.reject)
        form.addRow(tr(ok))
        result = {}

        def map_click():
            dlg.reject()
            self.wait_map_click(px, py)
            result['map'] = True
        on_map.clicked.connect(map_click)
        if dlg.exec() and combo.currentIndex() >= 0 and combo.currentData():
            x, y = combo.currentData()
            p = xform.transform(QgsPointXY(x, y))
            self.add_gcp(px, py, p.x(), p.y(), combo.currentText().split(' – ')[0])

    def wait_map_click(self, px, py):
        canvas = self.dock.iface.mapCanvas()
        previous = canvas.mapTool()
        tool = QgsMapToolEmitPoint(canvas)

        def got(point, button):
            xform = QgsCoordinateTransform(canvas.mapSettings().destinationCrs(), self.crs, QgsProject.instance())
            p = xform.transform(point)
            self.add_gcp(px, py, p.x(), p.y(), 'point cliqué')
            canvas.setMapTool(previous) if previous else canvas.unsetMapTool(tool)
            self.show()
            self.raise_()
        tool.canvasClicked.connect(got)
        self.tool = tool
        canvas.setMapTool(tool)
        self.dock.iface.messageBar().pushInfo(tr('Lumio'), tr('Cliquez le même endroit sur la carte QGIS.'))

    def add_gcp(self, px, py, X, Y, label):
        self.gcps.append((px, py, X, Y, label))
        self.view.mark(px, py, str(len(self.gcps)))
        self.refresh_table()

    def remove(self, i):
        del self.gcps[i]
        self.view.clear_marks()
        for n, g in enumerate(self.gcps, 1):
            self.view.mark(g[0], g[1], str(n))
        self.refresh_table()

    def refresh_table(self):
        errs, rms = ([], None)
        pts = [g[:4] for g in self.gcps]
        if len(pts) >= 3:
            try:
                errs, rms = G.residuals(pts, self.crs)
            except ValueError:
                errs, rms = [], None
        self.table.setRowCount(len(self.gcps))
        for r, g in enumerate(self.gcps):
            self.table.setItem(r, 0, QTableWidgetItem(trf('{0} : {1:.0f}, {2:.0f}', r + 1, g[0], g[1])))
            self.table.setItem(r, 1, QTableWidgetItem(tr(g[4])))
            self.table.setItem(r, 2, QTableWidgetItem((trf('{0:.0f}', errs[r]) if errs else '')))
            d = QPushButton(tr('Retirer'))
            d.clicked.connect(lambda checked=False, i=r: self.remove(i))
            self.table.setCellWidget(r, 3, d)
        if rms is None:
            self.rms.setText(trf('{0} point(s). Il en faut au moins 3 (affine) ou 6 (souple).', len(self.gcps)))
        else:
            worst = max(range(len(errs)), key=lambda i: errs[i]) + 1
            self.rms.setText(trf('{0} points. Erreur moyenne (affine) : {1:.0f} m. Le point le moins bien placé est le n° {2} ({3:.0f} m).', len(self.gcps), rms, worst, max(errs))+(tr(' Pour un croquis, une erreur élevée est normale : choisissez « Souple ».') if rms > 150 else ''))

    # ---------- calage ----------

    def run(self):
        if not self.image:
            raise ValueError(tr('Ouvrez d’abord une carte.'))
        pts = [g[:4] for g in self.gcps]
        method = 'souple' if self.soft.isChecked() else 'affine'
        out = str(Path(self.image).with_name(f'{Path(self.image).stem}_cale_{method}.tif'))
        G.warp(self.image, pts, self.crs, out, method)
        G.write_points(str(Path(self.image).with_suffix('.points')), pts, self.crs)
        lay = QgsRasterLayer(out, trf('{0} (calée, {1})', Path(self.image).stem, method))
        if not lay.isValid():
            raise ValueError(tr('La carte calée ne peut pas être ouverte.'))
        lay.renderer().setOpacity(0.55)
        QgsProject.instance().addMapLayer(lay)
        root = QgsProject.instance().layerTreeRoot()
        node = root.findLayer(lay.id())
        if node:
            clone = node.clone()
            root.insertChildNode(len(root.children()), clone)
            node.parent().removeChildNode(node)
        self.dock.iface.mapCanvas().refresh()
        self.dock.iface.messageBar().pushSuccess(tr('Lumio'), trf('Carte calée : {0} (transparence 45 %). Les points sont dans le fichier .points, lisible par le Géoréférenceur de QGIS.', Path(out).name))
        self.last_output = out

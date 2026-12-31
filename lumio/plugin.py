from pathlib import Path

from qgis.core import (QgsProject, QgsSettings, QgsVectorFileWriter,
                       QgsVectorLayer, QgsWkbTypes)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (QAction, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                                 QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton)
from .native import ControlDock, open_copy
from .aide import help_button, show_help
from .langue import ecouter, retraduire, selecteur
from .langue import tr, trf, trl


class Lumio:
    def __init__(self, iface):
        self.iface=iface
        self.dock=None

    def initGui(self):
        icon=QIcon(str(Path(__file__).parent/'icon.svg'))
        self.action=QAction(icon,tr('Lumio — aires de vaccination'),self.iface.mainWindow())
        self.action.triggered.connect(self.open)
        self.iface.addPluginToMenu('Lumio',self.action)
        self.help_action=QAction(QIcon(str(Path(__file__).parent/'aide'/'aide.svg')),tr('Aide de Lumio'),self.iface.mainWindow())
        self.help_action.triggered.connect(lambda: show_help(self.iface.mainWindow()))
        self.iface.addPluginToMenu('Lumio',self.help_action)
        # barre d'outils propre à Lumio (Vue › Barres d'outils › Lumio)
        self.toolbar=None
        if hasattr(self.iface,'addToolBar'):
            self.toolbar=self.iface.addToolBar('Lumio')
            self.toolbar.setObjectName('LumioToolbar')
            self.toolbar.setToolTip(tr('Lumio'))
            self.toolbar.addAction(self.action)
            self.toolbar.addAction(self.help_action)
        else:
            self.iface.addToolBarIcon(self.action)
        def relabel():
            self.action.setText(tr('Lumio — aires de vaccination'))
            self.help_action.setText(tr('Aide de Lumio'))
        ecouter(relabel)

    def unload(self):
        self.iface.removePluginMenu('Lumio',self.action)
        self.iface.removePluginMenu('Lumio',self.help_action)
        self.help_action.deleteLater()
        if self.toolbar is not None:
            self.toolbar.deleteLater()
            self.toolbar=None
        else:
            self.iface.removeToolBarIcon(self.action)
        self.action.deleteLater()
        if self.dock:
            self.dock.close()
            self.dock.deleteLater()

    def open(self):
        dlg=QDialog(self.iface.mainWindow())
        dlg.setWindowTitle(tr('Lumio'))
        form=QFormLayout(dlg)
        def chooser(polygon,optional):
            combo=QComboBox()
            combo.addItem((tr('Aucune') if optional else tr('Choisir une couche polygonale…')),None)
            for layer in QgsProject.instance().mapLayers().values():
                if isinstance(layer,QgsVectorLayer) and (not polygon or layer.geometryType()==QgsWkbTypes.PolygonGeometry):
                    combo.addItem(tr(layer.name()),layer.id())
            return combo
        source=chooser(True,False)
        current=self.iface.activeLayer()
        if current and source.findData(current.id())>=0:
            source.setCurrentIndex(source.findData(current.id()))
        form.addRow(tr('Aires de vaccination'),source)
        info=QLabel(tr('Le contrôle s’ouvre à côté de la carte. Les corrections sont faites sur une copie GeoPackage, avec un journal ; la couche d’origine ne change pas. Les autres réglages sont dans « Sources… », en haut du panneau.'))
        info.setWordWrap(True)
        form.addRow(info)
        def layer(combo):
            return QgsProject.instance().mapLayer(combo.currentData()) if combo.currentData() else None
        def run_atlas():
            selected=layer(source)
            if selected is None:
                raise ValueError(tr('Ajoutez une couche polygonale au projet et sélectionnez-la.'))
            if not selected.customProperty('AtlasSante/copie',False):
                path,_=QFileDialog.getSaveFileName(dlg,tr('Créer une copie de travail'),'aires_controlees.gpkg',tr('GeoPackage (*.gpkg)'))
                if not path:return False
                selected=open_copy(selected,path if path.lower().endswith('.gpkg') else path+'.gpkg')
            if self.dock:
                self.dock.close()
                self.dock.deleteLater()
            self.dock=ControlDock(self.iface,selected)
            self.iface.addDockWidget(Qt.RightDockWidgetArea,self.dock)
            self.iface.setActiveLayer(selected)
            self.dock.show()
            self.dock.guard(lambda:self.dock.prepare_fields(True))
            self.dock.guard(self.dock.mark_start)
        def button(label,callback):
            def invoke():
                try:
                    if callback() is not False:
                        dlg.accept()
                except Exception as exc:
                    QMessageBox.warning(dlg,tr('Lumio'),tr(str(exc)))
            btn=QPushButton(tr(label))
            btn.clicked.connect(invoke)
            form.addRow(tr(btn))
        button('Ouvrir le contrôle',run_atlas)
        lang_row=QHBoxLayout()
        lang_row.addWidget(help_button(dlg,'demarrer'),1)
        lang_row.addWidget(selecteur(dlg))
        form.addRow(lang_row)
        ecouter(lambda: retraduire(dlg))
        dlg.exec()

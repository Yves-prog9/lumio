"""Import en lecture seule des traces GTS vers une couche mémoire QGIS."""
from qgis.core import QgsFeature, QgsField, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QDate, QVariant, Qt
from qgis.PyQt.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QFormLayout,
                                 QHBoxLayout, QLabel, QLineEdit, QProgressDialog, QPushButton, QVBoxLayout)

from .gts import BASE_URL, GTSClient, GTSCancelled, GTSError, row_to_point
from .langue import tr, trf
from .terrain_ui import set_setting, setting

FIELDS = (
    ('track_id', QVariant.String),
    ('team_code', QVariant.String),
    ('username', QVariant.String),
    ('imei', QVariant.String),
    ('gps_time', QVariant.String),
    ('phone_time', QVariant.String),
    ('latitude', QVariant.Double),
    ('longitude', QVariant.Double),
    ('accuracy_m', QVariant.Double),
    ('speed_mps', QVariant.Double),
    ('temp_c', QVariant.Double),
    ('valid', QVariant.Int),
)
ATTRIBUTES = tuple(name for name, _ in FIELDS)
BATCH_SIZE = 5000


def new_layer(round_id):
    """Couche temporaire WGS 84 prête pour les moteurs Traces GPS et Ratissage."""
    layer = QgsVectorLayer('Point?crs=EPSG:4326', trf('GTS – round {0}', round_id), 'memory')
    if not layer.isValid() or not layer.dataProvider().addAttributes(
            [QgsField(name, kind) for name, kind in FIELDS]):
        raise GTSError(tr('Impossible de créer la couche mémoire pour les traces GTS.'))
    layer.updateFields()
    return layer


def point_feature(layer, point):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(point['longitude'], point['latitude'])))
    feature.setAttributes([point.get(name) for name in ATTRIBUTES])
    return feature


def append_points(layer, points):
    """Ajoute un lot de positions normalisées et vérifie l’écriture du fournisseur mémoire."""
    features = [point_feature(layer, point) for point in points]
    if features and not layer.dataProvider().addFeatures(features):
        raise GTSError(tr('QGIS a refusé l’ajout des positions GTS à la couche mémoire.'))
    if hasattr(layer, 'updateExtents'):
        layer.updateExtents()
    else:
        layer.updateExtent()
    return len(features)


class GTSDialog(QDialog):
    """Connexion GTS sans persistance du mot de passe ni écriture sur le serveur."""

    def __init__(self, dock, on_imported):
        super().__init__(dock)
        self.dock = dock
        self.on_imported = on_imported
        self.result = None
        self._progress_dialog = None
        self.setWindowTitle(tr('Connexion GTS — importer les traces'))
        self.resize(620, 360)
        box = QVBoxLayout(self)
        intro = QLabel(tr('Import en lecture seule depuis le service OData de GTS. Le compte doit disposer de '
                          'l’autorisation « API access ». Le mot de passe n’est jamais enregistré.'))
        intro.setWordWrap(True)
        box.addWidget(intro)
        form = QFormLayout()
        self.server = QLineEdit(setting('gts_server', BASE_URL) or BASE_URL)
        form.addRow(tr('Serveur GTS'), self.server)
        self.username = QLineEdit(setting('gts_username', '') or '')
        form.addRow(tr('Nom d’utilisateur'), self.username)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(tr('Mot de passe'), self.password)
        round_row = QHBoxLayout()
        self.round = QComboBox()
        self.round.setEditable(True)
        self.round.setToolTip(tr('Choisissez un round dans la liste ou saisissez directement son identifiant numérique.'))
        last_round = setting('gts_round', '')
        if last_round:
            self.round.setEditText(str(last_round))
        round_row.addWidget(self.round, 1)
        self.list_btn = QPushButton(tr('Lister les rounds'))
        self.list_btn.clicked.connect(lambda: self.dock.guard(self.list_rounds))
        round_row.addWidget(self.list_btn)
        form.addRow(tr('Tracking Round'), round_row)
        self.use_dates = QCheckBox(tr('Limiter à une période (dates UTC incluses)'))
        self.use_dates.setToolTip(tr('Recommandé pour les gros rounds : Lumio utilise raw_track par fenêtres de 24 heures.'))
        form.addRow(self.use_dates)
        dates = QHBoxLayout()
        self.start, self.end = QDateEdit(), QDateEdit()
        for widget in (self.start, self.end):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat('yyyy-MM-dd')
            widget.setDate(QDate.currentDate())
            widget.setEnabled(False)
        dates.addWidget(self.start)
        dates.addWidget(QLabel(tr('à')))
        dates.addWidget(self.end)
        dates.addStretch(1)
        form.addRow(tr('Du / au'), dates)
        self.use_dates.toggled.connect(self.start.setEnabled)
        self.use_dates.toggled.connect(self.end.setEnabled)
        box.addLayout(form)
        note = QLabel(tr('Les données OData peuvent avoir 1 à 3 heures de retard. La couche importée est temporaire : '
                         'exportez-la pour la conserver. Les positions contiennent des données sensibles d’équipes et '
                         'd’appareils.'))
        note.setWordWrap(True)
        box.addWidget(note)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.import_btn = QPushButton(tr('Importer dans QGIS'))
        self.import_btn.clicked.connect(lambda: self.dock.guard(self.import_tracks))
        buttons.addWidget(self.import_btn)
        close = QPushButton(tr('Fermer'))
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        box.addLayout(buttons)

    def _client(self):
        return GTSClient(self.username.text().strip(), self.password.text(), self.server.text())

    def _save_connection(self, client):
        set_setting('gts_server', client.base_url)
        set_setting('gts_username', self.username.text().strip())

    def round_id(self):
        """Identifiant choisi, ou nombre saisi dans la liste déroulante éditable."""
        index = self.round.currentIndex()
        if index >= 0 and self.round.currentText() == self.round.itemText(index):
            value = self.round.itemData(index)
            if value is not None:
                return int(value)
        text = self.round.currentText().strip()
        if not text.isdigit():
            raise GTSError(tr('Choisissez un Tracking Round ou saisissez son identifiant numérique.'))
        return int(text)

    def _start_progress(self, title):
        progress = QProgressDialog(self)
        progress.setWindowTitle(title)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setRange(0, 0)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        self._progress_dialog = progress
        self.list_btn.setEnabled(False)
        self.import_btn.setEnabled(False)
        return progress

    def _check_cancel(self):
        QApplication.processEvents()
        if self._progress_dialog is not None and self._progress_dialog.wasCanceled():
            raise GTSCancelled()

    def _progress(self, total, listing=False):
        self._check_cancel()
        text = (trf('Lecture des Tracking Rounds : {0} ligne(s) reçue(s).', total) if listing else
                trf('Import GTS : {0} position(s) reçue(s).', total))
        self._progress_dialog.setLabelText(text)

    def _finish_progress(self):
        if self._progress_dialog is not None:
            self._progress_dialog.close()
            self._progress_dialog = None
        self.list_btn.setEnabled(True)
        self.import_btn.setEnabled(True)

    def list_rounds(self):
        client = self._client()
        self._start_progress(tr('Connexion GTS'))
        try:
            rounds = client.list_rounds(tick=lambda n: self._progress(n, listing=True))
        except GTSCancelled:
            self.status.setText(tr('Lecture des rounds annulée.'))
            return
        finally:
            self._finish_progress()
        previous = self.round.currentText().strip()
        self.round.clear()
        for item in rounds:
            self.round.addItem(f"{item['name']} — {item['id']}", item['id'])
        if previous:
            index = next((i for i, item in enumerate(rounds) if str(item['id']) == previous), -1)
            if index >= 0:
                self.round.setCurrentIndex(index)
            else:
                self.round.setEditText(previous)
        self._save_connection(client)
        self.status.setText(trf('{0} Tracking Round(s) trouvé(s). Vous pouvez aussi saisir directement un identifiant.',
                                len(rounds)))

    def import_tracks(self):
        client = self._client()
        round_id = self.round_id()
        start = self.start.date().toPyDate() if self.use_dates.isChecked() else None
        end = self.end.date().toPyDate() if self.use_dates.isChecked() else None
        self._start_progress(tr('Import GTS'))
        layer = None
        try:
            layer = new_layer(round_id)
            points, received, ignored = [], 0, 0
            for row in client.iter_tracks(round_id, start, end, tick=self._progress):
                received += 1
                point = row_to_point(row)
                if point is None:
                    ignored += 1
                    continue
                points.append(point)
                if len(points) >= BATCH_SIZE:
                    append_points(layer, points)
                    points.clear()
                    self._check_cancel()
            append_points(layer, points)
            if received == 0:
                raise GTSError(tr('GTS n’a renvoyé aucune position pour ce round et cette période.'))
            if layer.featureCount() == 0:
                raise GTSError(tr('Aucune position GTS ne contient des coordonnées valides.'))
        except GTSCancelled:
            self.status.setText(tr('Import annulé : aucune couche partielle n’a été ajoutée au projet.'))
            return
        finally:
            self._finish_progress()
        QgsProject.instance().addMapLayer(layer)
        self.result = layer
        set_setting('gts_round', round_id)
        self._save_connection(client)
        self.on_imported(layer)
        self.dock.iface.messageBar().pushSuccess(
            tr('Lumio'), trf('GTS : {0} position(s) importée(s), {1} ligne(s) sans coordonnées valides ignorée(s).',
                             layer.featureCount(), ignored))
        self.password.clear()
        self.accept()

    def closeEvent(self, event):
        self.password.clear()
        super().closeEvent(event)


def open_gts(dock, on_imported):
    dialog = GTSDialog(dock, on_imported)
    dock._gts_dialog = dialog
    dialog.show()
    return dialog

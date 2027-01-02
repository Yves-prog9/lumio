# Lumio

Lumio (anciennement Atlas Santé) — extension QGIS pour contrôler la couche des aires de vaccination (microplan) :
topologie (contours invalides, chevauchements, trous), champs `zonesante`, `airesante`,
`team_code`, `unique_id`, `ea_id_as`, `equipes`, avec corrections tracées dans un journal.

## Utilisation
1. Ajouter la couche polygonale au projet, puis cliquer sur l'icône Lumio.
2. Une copie de travail GeoPackage est créée : le fichier d'origine ne change pas.
3. Examiner chaque point à vérifier, corriger, annuler si besoin, puis exporter la couche finale.

## Traces GTS

Dans **Traces GPS**, le bouton **Connexion GTS…** importe un Tracking Round par OData en lecture
seule ; dans **Ratissage**, utiliser **GTS…**. Un compte avec **API access** est nécessaire.
Les dates UTC facultatives activent `raw_track` par fenêtres de 24 heures. Le mot de passe n’est
pas enregistré. La couche temporaire EPSG:4326 créée est directement utilisable par les analyses.

## Licence
GNU GPL v2 ou ultérieure (voir LICENSE).

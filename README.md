# Lumio — aires de vaccination pour microplans

Extension **QGIS** pour contrôler et superviser les aires de vaccination des campagnes
(polio et autres) : qualité topologique, affectations d'équipes, adaptation au microplan,
géoréférencement de cartes scannées, analyse des traces GPS et plan de ratissage.
Les calculs s’exécutent **en local**, en français ou en anglais. Seule l’importation GTS,
lancée explicitement par l’utilisateur, se connecte au serveur GTS en lecture seule.

## Fonctionnalités

- **Contrôler** : contours invalides, chevauchements (avec tolérance en m²), trous entre
  aires, contours identiques ; champs `zonesante`, `airesante`, `team_code`, `unique_id`,
  `ea_id_as`, `equipes` ; corrections journalisées et annulables, couche d'origine intacte
  (copie de travail GeoPackage).
- **Retoucher** : éclater / rattacher / regrouper les morceaux, adapter une aire de santé
  au microplan (population GRID3, équilibrage des équipes), rattacher d'après une liste
  « localité → équipe », géoréférencer une carte scannée.
- **Superviser** : traces GPS des équipes (qui a réellement travaillé chaque polygone),
  chaîne du froid (températures), fiche Excel + cartes PDF + présentation PowerPoint.
- **Connexion GTS (nouveau, 3.3.0)** : import OData en lecture seule d’un Tracking Round,
  pagination et fenêtres UTC de 24 h, création automatique d’une couche WGS 84 utilisable
  immédiatement par Traces GPS et Ratissage. Le mot de passe n’est jamais enregistré.
- **Ratissage (3.2.0)** : localités « visitée / frôlée / jamais approchée » d'après
  les arrêts GPS, plan de rattrapage priorisé par population, carte colorée et export CSV.

## Installation

1. Télécharger le zip de la [dernière version](../../releases).
2. QGIS → **Extensions → Installer/Gérer les extensions → Installer depuis un ZIP**.
3. Ajouter la couche polygonale des aires de vaccination au projet, cliquer sur l'icône Lumio.

Version minimale : **QGIS 3.34**. Aucune bibliothèque Python supplémentaire requise.

## Connexion GTS

Dans **Traces GPS**, cliquer sur **Connexion GTS…** ; dans **Ratissage**, cliquer sur **GTS…**.
Saisir un compte GTS disposant de **API access**, puis choisir un Tracking Round ou entrer son
identifiant numérique. Les dates facultatives sont inclusives et exprimées en UTC ; elles activent
`raw_track` par fenêtres de 24 heures, recommandé pour les gros rounds.

L’import est en lecture seule et annulable entre les pages. Seuls le serveur, le nom d’utilisateur
et le dernier round sont mémorisés ; jamais le mot de passe. La couche mémoire EPSG:4326 est
ajoutée au projet et sélectionnée automatiquement. Elle doit être exportée pour être conservée.
Les données OData peuvent avoir 1 à 3 heures de retard. La connexion réelle nécessite un compte
autorisé ; les tests automatisés utilisent un transport simulé et ne contactent pas GTS.

## Développement et tests

```bash
# tests unitaires (sans QGIS, sans dépendance)
LUMIO_PLUGIN_DIR=$PWD python lumio_tests/run_tests.py

# tests d'intégration (dans la console Python de QGIS)
exec(open(r'/chemin/vers/lumio_tests/run_integration_qgis.py', encoding='utf-8').read())
```

91 tests : 72 unitaires (logique pure et protocole GTS simulé) + 19 d’intégration (QGIS/GEOS/PROJ réels).
Les workflows GitHub Actions les rejouent à chaque push (voir `.github/workflows/`).

## Publication sur le dépôt officiel QGIS

Voir **[PUBLICATION.md](PUBLICATION.md)** : métadonnées à compléter, compte OSGeo,
revue par les administrateurs, automatisations disponibles.

## Licence

GNU GPL v2 ou ultérieure — voir `lumio/LICENSE`.

## Auteur

**Yves Lumbu** — spécialiste SIG (QGIS, R), campagnes de vaccination.

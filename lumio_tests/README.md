# Suite de tests Lumio

Tests du plugin QGIS **Lumio** (aires de vaccination / microplans).

## Contenu

| Fichier | Couvre |
|---|---|
| `tests/test_langue.py` | traduction FR/EN (`tr`, `trf`, `vers`) |
| `tests/test_names.py` | `unique_id`, classification des `team_code` (conforme / variante / incohérence) |
| `tests/test_roster.py` | listes officielles d'équipes (CSV utf-8 / cp1252, `;`, doublons, erreurs) |
| `tests/test_traces.py` | arrêts GPS, formats date/heure, chaîne du froid (`temperatures`) |
| `tests/test_split_k.py` | partage d'une aire en équipes de charge proche (`adapt.split_k`) |
| `tests/test_listes.py` | résolution des codes équipe, lecture « localité → équipe » |
| `tests/test_georef.py` | géoréférencement : `solve_affine` (moindres carrés, points alignés) |
| `tests/test_ratissage.py` | plan de ratissage : statuts visitée/frôlée/jamais approchée, priorité par population, CSV |
| `tests/test_gts.py` | OData GTS : URL HTTPS, rounds, conversion, Basic Auth, pagination sûre, raw_track 24 h, erreurs, annulation |
| `integration/test_geometrie_qgis.py` | **QGIS réel requis** : topologie `scan`/`find_gaps`, UTM, `parts_of`, `_shape` |
| `integration/test_ratissage_qgis.py` | **QGIS réel requis** : ratissage de bout en bout (GPS + localités, UTM réel) |
| `integration/test_gts_qgis.py` | **QGIS réel requis** : couche mémoire GTS WGS 84, géométrie, attributs, ajout au projet et champs reconnus |

Les tests de `tests/` couvrent la logique pure : ils s'exécutent **sans QGIS**
(les modules `qgis`/`osgeo` sont simulés par `conftest.py`).
Ceux de `integration/` demandent un QGIS réel.

## 1. Tests unitaires (poste de développement, sans QGIS)

Depuis le dossier qui contient `lumio/` :

```bash
python run_tests.py             # sans aucune dépendance
# ou, si pytest est installé :
python -m pytest tests/ -v
```

Si `lumio/` n'est pas à côté du dossier `lumio_tests/` :

```bash
export LUMIO_PLUGIN_DIR=/chemin/vers/plugin   # Linux/Mac
set LUMIO_PLUGIN_DIR=C:\chemin\vers\plugin    # Windows
```

## 2. Tests d'intégration (dans QGIS)

Copier `lumio_tests/` à côté du paquet `lumio/`, puis dans QGIS :
**Extensions → Console Python**, et coller :

```python
exec(open(r'C:\chemin\vers\lumio_tests\run_integration_qgis.py', encoding='utf-8').read())
```

(Linux/Mac : adapter le chemin, ex. `exec(open('/home/moi/lumio_tests/run_integration_qgis.py').read())`.)

Le lanceur affiche chaque test puis le bilan (`N réussis, M échecs`).
Avec pytest installé dans le Python de QGIS, `pytest integration/ -v` fonctionne aussi.

## Vérifié

- Suite unitaire : **72/72 réussis** (logique pure et protocole GTS simulé, stubs qgis).
- Intégration : **19/19 réussis dans QGIS 4.4.1** (GEOS réel, PROJ réel,
  exécution headless via micromamba + conda-forge). Les tests d'intégration
  valident notamment la topologie GEOS, la zone UTM 35 sud pour Kinkondja et
  la création de la couche mémoire GTS dans QGIS.

### Rejouer l'intégration sans installation système (option)

```bash
micromamba create -y -p /tmp/qgis_env -c https://repo.prefix.dev/conda-forge qgis
PYTHONPATH=/tmp/qgis_env/share/qgis/python QT_QPA_PLATFORM=offscreen \
  LUMIO_PLUGIN_DIR=/chemin/vers/plugin /tmp/qgis_env/bin/python run_integration_qgis.py
```

(Dans la console Python de QGIS, la méthode `exec(open(...))` reste la plus simple.)

## Limites

- Les dialogues (`ControlDock`, boîtes Qt) et les exports Excel/PPTX ne sont pas
  couverts : ils relèvent d'un test manuel ou d'un QApplication complet.
- Les tests GTS simulent le transport HTTP : aucun compte réel ni mot de passe n’est utilisé.
  Une connexion à un serveur GTS avec un compte autorisé **API access** reste à valider sur le terrain.
- `openpyxl` n'est pas requis : les imports du plugin sont paresseux (Excel a un
  repli GDAL). Le test `test_roster_excel…` est ignoré si openpyxl manque.

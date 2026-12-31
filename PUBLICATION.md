# Checklist de publication sur plugins.qgis.org

## 1. Personnaliser les métadonnées (obligatoire)

Dans `lumio/metadata.txt`, remplacer **toutes** les occurrences de :

| Marqueur | Par quoi |
|---|---|
| `VOTRE_PSEUDO` | votre nom d'utilisateur GitHub (dans `homepage`, `repository`, `tracker`) |
| `votre.email@example.org` | votre adresse e-mail réelle (champ `email`) |

Vérifier aussi : `description`, `about`, `tags`, `icon`, `category`, `qgisMinimumVersion`.
Ne modifier `qgisMaximumVersion` qu'après un essai manuel complet sur la version visée.

## 2. Créer le dépôt GitHub

```bash
cd Lumio            # ce dossier
git init
git add .
git commit -m "Lumio 3.2.0 : contrôle des aires de vaccination et plan de ratissage"
git branch -M main
git remote add origin https://github.com/VOTRE_PSEUDO/lumio.git
git push -u origin main
```

Activer les **Issues** (elles servent de `tracker`). Vérifier que `lumio/metadata.txt`
affiche les bonnes URL après remplacement des marqueurs.

## 3. Compte OSGeo et upload

1. Créer un compte sur **osgeo.org** (Community → User ID / « OSGeo account »).
2. Se connecter sur **plugins.qgis.org** avec ce compte.
3. *Add new plugin* → envoyer le zip produit par le workflow `package.yml`
   (structure : un seul dossier `lumio/` à la racine).
4. Cocher **experimental** si vous préférez un lancement prudent.

## 4. Revue par les administrateurs

Un premier plugin est **validé manuellement** (quelques jours à quelques semaines).
Surveiller l'e-mail du compte OSGeo : des corrections peuvent être demandées.
Après approbation, le plugin apparaît dans le gestionnaire d'extensions de QGIS.

## 5. Versions suivantes

1. Incrémenter `version` dans `lumio/metadata.txt` et compléter `changelog`.
2. Commit, puis tag : `git tag v3.3.0 && git push --tags`.
3. Le workflow **Package du plugin** construit le zip et l'attache à la release GitHub.
4. Uploader ce zip sur plugins.qgis.org (ou automatiser, voir ci-dessous).

## 6. Publication automatisée (optionnel)

Le workflow `publish.yml` utilise **qgis-plugin-ci** pour publier sur le dépôt officiel
à chaque tag. Préalables :

- secrets GitHub du dépôt : `OSGEO_USERNAME` et `OSGEO_PASSWORD`
  (*Settings → Secrets and variables → Actions*) ;
- vérifier les options exactes avec `qgis-plugin-ci release --help`
  (l'outil évolue ; le workflow fourni est un point de départ).

**Sans rien publier officiellement**, le zip reste distribuable tel quel :
*Extensions → Installer depuis un ZIP* — idéal pour les équipes terrain.

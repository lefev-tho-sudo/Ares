# ARES

## 1. Présentation d’ARES

ARES (*Autonomous Research & Ethical Security*) est un outil local de recherche
en sécurité informatique. Il aide à organiser des programmes de divulgation,
examiner leurs périmètres autorisés, analyser des observations et produire des
rapports locaux.

ARES s’adresse aux chercheurs en sécurité, aux équipes techniques et aux
personnes qui découvrent l’analyse de sécurité encadrée. Il assiste le travail
humain : il ne confirme pas automatiquement une vulnérabilité et ne soumet pas
de rapport à une plateforme.

## 2. Fonctionnalités

- **Catalogue de programmes** : import de fichiers JSON locaux et
  synchronisation en lecture seule avec les API chercheur de HackerOne,
  Bugcrowd et Intigriti.
- **Contrôle du périmètre** : règles d’inclusion et d’exclusion, vérification
  de l’autorisation et approbation humaine liée à la politique en vigueur.
- **Inventaire encadré** : découverte passive par DNS et Certificate
  Transparency (transparence des certificats), avec filtrage selon le périmètre
  approuvé.
- **Vérifications limitées** : une requête HTTP `HEAD` ou une négociation TLS,
  chacune lancée séparément et soumise à autorisation et confirmation.
- **Analyse et rapports** : analyse locale d’observations, priorisation
  expliquée et rapports JSON, Markdown ou HTML.
- **Renseignements de sécurité** : recherche et rapprochement avec des avis
  publics CVE, suivi facultatif de ces avis, ainsi que collecte, indexation et
  recherche de documentation locale avec citations.
- **Missions et flux de travail** : étapes locales vérifiables qui analysent les
  données déjà enregistrées et produisent un rapport. Une mission peut inclure
  l’inventaire passif si cette option est demandée ; elle ne lance pas de
  vérification active de cible.
- **Interface graphique locale** : tableau de bord, mémoire et expériences,
  paramètres Ollama et sauvegardes, ainsi que consultation des programmes,
  flux de travail, avis et rapports depuis un serveur lié à la machine locale.
- **Recommandations consultatives** : conservation de retours humains et
  évaluations expérimentales. Les modèles candidats n’influencent pas les
  décisions ni les actions d’ARES.
- **Mises à jour d’ARES** : vérification et installation encadrées de versions
  officielles compatibles, après contrôle de leur empreinte et de leur
  provenance. Cette fonction nécessite l’interface officielle GitHub CLI
  (`gh`) et une version publiée accompagnée d’une attestation valide.

Les connexions aux API chercheurs servent à importer des métadonnées et des
périmètres. Elles ne créent pas d’autorisation et ne lancent pas de tests sur
les cibles.

## 3. Technologies utilisées

- **Python 3.13 ou version ultérieure** pour l’application et son interface en
  ligne de commande.
- **SQLite** pour la base de données locale, les migrations et l’historique.
- **Trousseau du système d’exploitation** pour les jetons des API chercheurs.
- **HTML, CSS et JavaScript** pour l’interface graphique locale.
- **Ollama**, facultatif, pour la génération de réponses et les embeddings
  locaux (représentations vectorielles). La recherche lexicale fonctionne sans
  Ollama.
- **pytest** pour les tests.

## 4. Installation

### Prérequis

- Python 3.13 ou ultérieur.
- `pip` et la prise en charge des environnements virtuels.
- Pour les tests : les dépendances facultatives installées avec `.[test]`.
- Ollama n’est requis que si vous souhaitez utiliser ses fonctions locales.

Depuis la racine du dépôt, créez un environnement virtuel et installez ARES
avec ses dépendances de test.

**Linux et macOS :**

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
```

**Windows PowerShell :**

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
```

L’installation en mode éditable rend la commande `ares` disponible dans
l’environnement virtuel activé.

## 5. Démarrage

Vérifiez l’installation et l’état local :

```text
ares doctor
ares status
```

Pour initialiser ARES, effectuer une synchronisation puis quitter :

```text
ares start --once
```

Pour démarrer le suivi en premier plan, avec une synchronisation au démarrage
puis des synchronisations planifiées :

```text
ares start
```

Interrompez le suivi avec `Ctrl+C`. Pour ouvrir l’interface graphique locale :

```text
ares ui
```

Le serveur utilise le port `8765` par défaut. Consultez l’aide de la commande
pour choisir un autre port : `ares ui --help`.

## 6. Configuration

Les paramètres peuvent être fournis comme variables d’environnement. Le fichier
[.env.example](.env.example) en donne des exemples ; ARES ne charge pas
automatiquement un fichier `.env`.

| Variable | Rôle | Valeur par défaut |
| --- | --- | --- |
| `ARES_HOME` | Emplacement des données et journaux ARES | `~/.ares` sur les systèmes Unix ; `%LOCALAPPDATA%\ARES` sous Windows |
| `ARES_NETWORK_MODE` | Mode réseau initial : `direct`, `tor` ou `offline` | `direct` |
| `ARES_OLLAMA_URL` | Adresse du service Ollama local | `http://127.0.0.1:11434` |
| `ARES_OLLAMA_MODEL` | Modèle local de génération | `qwen2.5:7b` |
| `ARES_OLLAMA_EMBEDDING_MODEL` | Modèle local d’embeddings, facultatif | Non défini |

Le mode réseau peut aussi être modifié après installation :

```text
ares network status
ares network set offline
```

Le mode `tor` n’est pas un proxy Tor. Les fonctions qui nécessitent un accès
réseau direct ne sont pas automatiquement routées par Tor.

Les jetons HackerOne, Bugcrowd et Intigriti se configurent depuis la CLI et sont
stockés dans le trousseau du système, pas dans la base ARES :

```text
ares credentials set hackerone
ares credentials set bugcrowd
ares credentials set intigriti
```

L’accès aux API dépend des droits accordés par chaque plateforme. Ollama et ses
modèles doivent être installés et configurés séparément ; ARES ne les installe
pas automatiquement.

Documentation officielle : [API HackerOne](https://api.hackerone.com/),
[API Bugcrowd](https://docs.bugcrowd.com/api/getting-started/) et
[programmes de recherche Intigriti](https://www.intigriti.com/researchers/bug-bounty-programs).

## 7. Architecture du projet

```text
src/ares/       Application et modules fonctionnels
  discovery/    Catalogue et synchronisation des programmes
  phase3/       Périmètres, actifs, vérifications et rapports
  phase4/       Renseignements CVE
  analysis/     Analyse locale et corrélation des observations
  knowledge/    Collecte et conservation de documents
  rag/          Indexation et recherche locale avec citations
  ui/           Interface graphique locale
tests/          Tests automatisés
docs/           Documentation détaillée par fonctionnalité
scripts/        Vérifications d’installation
```

La CLI, la configuration, le stockage SQLite, les contrôles de sécurité, les
flux de travail et l’apprentissage consultatif se trouvent également dans `src/ares/`.
Pour les détails spécialisés, consultez [la documentation de reconnaissance et
d’analyse](docs/phase3.md), [les renseignements CVE](docs/phase4.md),
[le moteur de connaissances](docs/phase5-knowledge-engine.md),
[la recherche locale](docs/phase5-rag.md), [les missions encadrées](docs/phase7-missions.md)
et [les fonctions d’apprentissage](docs/phase7-learning.md).

## 8. Tests

Après l’installation des dépendances de test, lancez la suite depuis la racine
du dépôt :

```bash
python -m pytest -q
```

Les tests utilisent notamment des bases temporaires et des réponses de services
simulées. Les vérifications ciblées sont décrites dans les fichiers de
documentation associés.

## 9. Sécurité et utilisation responsable

- N’utilisez ARES que dans un périmètre pour lequel vous avez une autorisation
  explicite et actuelle.
- Vérifiez vous-même la politique officielle du programme. L’import d’un
  programme ou de son périmètre ne constitue pas une autorisation.
- Enregistrez l’approbation humaine avant toute action. Une modification du
  périmètre invalide l’approbation précédente.
- Les vérifications actives disponibles sont limitées à une requête HTTP
  `HEAD` ou à une négociation TLS. Elles exigent une autorisation du programme
  et une confirmation explicite pour chaque commande.
- ARES n’implémente pas de balayage de ports, d’exploitation, d’authentification
  sur cible, de téléchargement de fichiers, d’extraction de données ni de
  soumission automatique de rapports.
- Les résultats et les rapprochements sont des observations à examiner, pas
  des vulnérabilités confirmées. Protégez la base locale, les rapports et les
  jetons d’accès.

## 10. Licence et contribution

Aucun fichier de licence ni guide de contribution n’est présent dans le dépôt.
La licence du projet et les modalités de contribution restent donc à préciser
par ses responsables.

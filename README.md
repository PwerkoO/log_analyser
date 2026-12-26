# Sentinelle

Analyseur de logs en ligne de commande (commande `sentinelle`) et interface web locale, Python 3.12 sans aucune dépendance (bibliothèque standard seulement), qui analyse de
gros fichiers `.log` (plusieurs Go, plusieurs fichiers à la fois) à partir d'un **profil JSON** : le profil décrit
le format des logs, l'outil n'en connaît aucun en dur. Lecture en flux, mémoire bornée.

**Pour l'utiliser : [`docs/guide-utilisateur.md`](docs/guide-utilisateur.md)** (principe, écriture d'un profil, chaque commande,
gros volumes, automatisation, dépannage).

Pour les développeurs : `CLAUDE.md` (conventions), `docs/architecture.md` (modules), `docs/decisions.md` (choix et
raisons), `BACKLOG.md` (priorités), `docs/idee.md` (origine),
`docs/grammaire.md` (grammaire du profil, codes de sortie, limites).

## Installation

Rien à installer. Deux façons de l'utiliser :

- **Livraison** (réseau fermé) : copier `sentinelle-X.Y.Z.pyz` sur la machine, puis
  `python3 sentinelle-X.Y.Z.pyz COMMANDE ...` (Python 3.12 ou plus). Les fichiers `SHA256SUMS` et
  `MODULES-STDLIB.txt` l'accompagnent : voir « Contrôler la livraison ».
- **Dépôt** : `./sentinelle COMMANDE ...` depuis le dossier du projet (ou
  `PYTHONPATH=src python3 -m analyseur_logs ...`).

`sentinelle --version` donne la version de l'outil, celle de Python et celle de la grammaire de profil.

## Les commandes

Toutes s'écrivent `COMMANDE PROFIL FICHIER [FICHIER ...] [options]` ; un dossier peut remplacer les fichiers
(tous ses `*.log`, `--include` et `--recursive` pour affiner). Plusieurs fichiers sont fusionnés et triés par date.

| Commande | Rôle |
|---|---|
| `check profil.json` | vérifie le profil (erreurs avec leur chemin dans le JSON, avertissements, empreinte SHA-256) |
| `search` | cherche des entrées (`--regex`, `--rule`, `--from`, `--to`...) et les affiche triées par date ; `--full` montre l'entrée entière, `--count` compte |
| `run` | exécute des règles du profil, **quel que soit leur type** (`--rule` répétable, sinon toutes) : entrées retenues pour une règle d'entrée, détections pour une fenêtre ou une séquence, un résultat par règle ; `--limit`, `--count`, `--format csv` |
| `stats` | compte les valeurs d'un champ, résume des durées ou des nombres, série par heure |
| `anomalies` | rafales d'erreurs et requêtes sans réponse (règles du profil) ; `--fail-on-detection` pour un script |
| `pre-analyse` | applique les contrôles « interdit » / « attendu » du profil (clé `preanalyse`) et donne un verdict OK / KO par contrôle ; `--fail-on-ko` pour un script, `--format csv` ou `html` et `-o` pour un export |
| `report` | bilan + statistiques + anomalies en texte, CSV ou page HTML autonome (`-o rapport.html`) |
| `trajectoires` | positions d'entités (x, y, z) et cônes depuis l'origine (section `trajectories` du profil, `docs/grammaire.md` §13) : résumé par entité, `--format csv` ou `json` |
| `interface` | ouvre l'interface dans Chrome (serveur sur 127.0.0.1 seulement) : onglets Recherche, Anomalies, Pré-analyse, Trajectoires (vue 3D) et Règles (voir et modifier le profil) ; voir `docs/guide-interface.md` |

Exemples :

```
sentinelle check profiles/exemple.json
sentinelle search profiles/exemple.json app-*.log --regex ERROR --limit 20
sentinelle pre-analyse profiles/java-logback.json app-*.log --fail-on-ko
sentinelle report profiles/exemple.json /mnt/partage/logs --format html -o rapport.html --log run.log
sentinelle trajectoires profiles/trajectoires-exemple.json out/scenario/*.log
sentinelle interface
```

Pour essayer les trajectoires sans vrais logs : `python3 scripts/generer_scenario.py` (scénario fictif dans
`out/scenario/`, au format de `profiles/trajectoires-exemple.json`).

`COMMANDE --help` donne toutes les options, avec des exemples. Les résultats vont sur la sortie standard ; le
bilan et la progression vont sur la sortie d'erreur (`--quiet` pour les masquer ; la progression n'apparaît que dans un terminal).

## Codes de sortie

| Code | Sens |
|---|---|
| 0 | succès |
| 1 | `anomalies --fail-on-detection` : au moins une détection ; `pre-analyse --fail-on-ko` : au moins un contrôle KO |
| 2 | profil ou option invalide, mauvais usage |
| 3 | arrêt en mode `strict` (ligne non reconnue) |
| 4 | log illisible |
| 5 | écriture impossible : rapport `-o`, dossier ou disque temporaire, processus de lecture, journal |
| 70 | erreur interne (relancer avec `--debug` et signaler) |
| 129, 143 | arrêt par `SIGHUP` (fermeture du terminal) ou `SIGTERM` : le nettoyage est fait |
| 130 | Ctrl+C |

## Ressources et limites

- **Mémoire** : `--memory 512M` (défaut) borne le tampon de tri ; au-delà, l'outil écrit des fichiers temporaires.
- **Dossier temporaire** (`--tmp-dir`) : choisir un **disque local avec de la place** — jamais un partage réseau
  (lent et fragile) ni un dossier en mémoire (`tmpfs`) : un avertissement le signale. Un lancement interrompu
  brutalement (`kill -9`) laisse un dossier `analyseur-logs-*`, supprimé automatiquement au lancement suivant.
- **Parallélisme** : un processus par fichier (`--processes N`, 0 = automatique, au plus 4). Un seul gros fichier
  reste lu par un seul processus.
- **Lignes géantes** : une ligne de plus de `max_line_length` caractères (65 536 par défaut) est coupée, comme
  une entrée de plus de `max_entry_length` ; le bilan les compte. Réglables dans le profil.
- **Regex** : le module `re` de Python ne protège pas des regex catastrophiques. Un avertissement signale les
  répétitions imbriquées comme `(\w+\s?)+`. En parallèle, Ctrl+C arrête les processus après quelques secondes
  même s'ils sont bloqués sur une regex.
- **Dates** : heure du log, sans fuseau horaire (un changement d'heure peut faire paraître un fichier « dans le
  désordre »).

## Traçabilité

Un rapport (`report`) porte sa **provenance** : version de l'outil, date, profil et empreinte SHA-256, dossier,
commande complète, fichiers lus (chemin absolu, taille, date de modification). Avec `SOURCE_DATE_EPOCH`, la date
est fixée et deux exécutions identiques donnent des rapports identiques. Attention : le rapport révèle donc les
chemins et les arguments (y compris une regex saisie).

`--log FICHIER` ajoute à ce fichier un journal de l'exécution (durée et débit par fichier, débordements sur
disque, avertissements, code de sortie) ; `--debug` donne le détail technique.

## Contrôler la livraison

Construction (poste de développement) :

```
python3 scripts/construire_pyz.py            # écrit dist/ : le .pyz, SHA256SUMS, MODULES-STDLIB.txt
python3 scripts/construire_pyz.py --verifier # compare dist/ à SHA256SUMS
```

L'archive est **reproductible** : le même code donne le même fichier, donc la même empreinte. Sur la machine cible,
`sha256sum -c SHA256SUMS` (dans le dossier des trois fichiers) contrôle la copie. `MODULES-STDLIB.txt` liste les
modules de la bibliothèque standard utilisés, pour l'audit ; l'outil n'ouvre jamais de connexion réseau.

## Développement

Il faut Python 3.12.7 (celui de la VM ; build autonome décrit dans `CLAUDE.md`), et une fois par clone :

```
python3 -m venv ~/opt/sentinelle-outils
~/opt/sentinelle-outils/bin/pip install -r requirements-dev.txt   # ruff et mypy, développement seulement
git config core.hooksPath scripts/hooks                          # vérifications avant chaque commit
```

| Pour | Commande |
|---|---|
| tout vérifier (syntaxe, ruff, mypy, tests) | `python3 scripts/check.py` |
| remettre en forme | `~/opt/sentinelle-outils/bin/ruff format .` |
| essayer la page dans un vrai Chrome | `python3 scripts/essai_navigateur.py` |
| construire la livraison | `python3 scripts/construire_pyz.py` |

GitHub lance `check.py --ci` à chaque push. Sans réseau, `check.py` signale que ruff et mypy manquent et lance quand
même les tests. Les logs d'exemple sont fictifs (`tests/fixtures/`, générés par `scripts/generer_fixtures.py`).

Pour livrer : changer `__version__` dans `src/analyseur_logs/__init__.py`, tout vérifier, construire, puis copier les
trois fichiers de `dist/` sur la machine cible (voir « Contrôler la livraison »).

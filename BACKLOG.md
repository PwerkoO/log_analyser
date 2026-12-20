# Backlog

Légende : 🔴 prioritaire · 🟡 utile · 🟢 plus tard · `[x]` fait.

## Étape 0 — Conception
- [x] 🔴 Fixer la grammaire du JSON sur papier (`docs/grammaire.md`) : `start_line`, feuilles des matchers, extraction de champs typés (texte, entier, flottant, date, durée), fenêtres de temps, séquences (A suivi de B, A sans B), réglage `unmatched`.
- [x] 🔴 Écrire des logs fictifs (`tests/fixtures/`) couvrant : entrées simples, multi-lignes, lignes non reconnues, dates mal formées, fichier vide.

## Cœur
- [x] 🔴 `config` : chargement et validation stricte du JSON (erreurs avec chemin). Livré avec `valeurs` et la sous-commande `check`.
- [x] 🔴 `parser` : lecture en flux, découpage en entrées (`start_line`), multi-lignes. Typage des groupes, non reconnus (`strict` / `liste` / `ignore`), désordre, progression ; ~45 Mo/s mesurés sur un log fictif de 100 Mo.
- [x] 🔴 `matchers` : `all` / `any` / `not` et feuilles. Compilés en fonctions au chargement ; surcoût mesuré de ~60 % sur le parser pour 8 prédicats par entrée (6 min pour 11 Go).
- [x] 🔴 `actions` : registre, action « extraire des champs » (v1).
- [x] 🔴 `moteur` : pipeline des règles dans l'ordre du profil, comptage des sélections, événements compacts `(t, fichier, lineno, règle, rôle, clé)` pour fenêtres et séquences ; `analyser_fichier` avec annulation et progression.
- [ ] 🟡 Performance du pipeline : mesuré sur un log fictif de 100 Mo où chaque entrée déclenche `extract` (cas défavorable) : parser seul 47 Mo/s, moteur 17 Mo/s (≈ 11 min pour 11 Go), avec événements 14 Mo/s (≈ 13 min). Le traitement parallèle par fichier est fait (voir `ordre`). Pistes restantes, par gain probable : fusion des étapes multi-entrées consécutives (un seul test `pour_multi`), prédicats identiques partagés entre séquences, une seule recherche regex par règle d'extraction.
- [ ] 🔴 Benchmark de débit sur un log fictif de 500 Mo (lignes/s, mémoire) pour viser l'usage réel (22 fichiers ≈ 11 Go) ; si trop lent, étudier un traitement parallèle par fichier (`multiprocessing`, stdlib).
- [x] 🔴 `ordre` : plusieurs fichiers (ordre non fiable, chevauchements) et tri global par horodatage des événements retenus par les règles : suites triées sur disque (`suites`), fusion `heapq.merge`, lecture parallèle un processus par fichier (`parallele`), `Analyse` avec annulation et progression. Mesuré sous **Python 3.9.24** (la cible) sur 4 logs fictifs de 100 Mo qui se chevauchent : 10 Mo/s en séquentiel, 32 Mo/s avec 4 processus (≈ 5,8 min pour 11 Go ; Python 3.14 est environ 25 % plus rapide) ; règle large (3,4 M d'événements) : 20 Mo/s avec 4 processus ; fusion ≈ 340 000 événements/s ; mémoire du parent 45 Mo pour un budget de 64 Mo.
- [x] 🟡 Suites de `ordre` : la CLI attrape `ErreurTri` (message français, code 4) ; `lire()` ne peut être appelé qu'une fois (`RuntimeError`).
- [ ] 🟡 Suites de `ordre` : un `SIGKILL` laisse `analyseur-logs-*` le temps d'un lancement (purgé au suivant, voir « Audit » C1) ; accélérer la fusion (≈ 340 000 événements/s) si les règles sont très larges.
- [x] 🟡 `windows` : règles par fenêtre de temps (N entrées en T secondes), état borné par `max_groups`.
- [x] 🟡 `sequences` : A suivi de B, A sans B, état borné par `max_pending`, manques et incomplets de fin de flux.
- [x] 🟡 CLI : `check`, `search`, `anomalies`, `stats` et `report` sont faits (`search --count` ne trie ni n'écrit rien, `search --limit` est borné en mémoire). `anomalies` mesuré sous **Python 3.9.24** (2 logs fictifs de 100 Mo, 2,2 M d'entrées) : une règle de rafale à 2 processus : 10 s et 24 Mo ; toutes les règles avec 4,4 M d'événements de séquence : 37 s et 29 Mo pour un budget de 64 Mo. `stats` : 25 s en séquentiel et 14 s à 2 processus pour 16 à 18 Mo (sans tri ni fichier temporaire) ; ~2 M de valeurs distinctes (`req_id`, `max_keys` 10 000) : 12 s et 21 Mo. `report` HTML avec toutes les règles et les stats : 43 s, 29 Mo, page de 180 Ko (8 777 rafales, 1 000 listées).
- [x] 🟡 `search` à l'affichage condensé (remplace la recherche regex dans Notepad) : date, `fichier:ligne`, champs extraits choisis, ordre chronologique sur l'ensemble des fichiers. Mesuré sous **Python 3.9.24** (logs fictifs, `extract` sur chaque entrée) : 2 logs de 100 Mo, 17 s en séquentiel et 10 s avec 2 processus pour 3 691 résultats ; 1,98 M de résultats triés sur disque : 39 s et 45 Mo de mémoire pour un budget de 64 Mo. `--full` (entrée complète, pile d'appels) fait : relecture du fichier à la ligne trouvée (index de points de reprise), mesuré sous 3.9.24 : 3 000 résultats en 16 s au lieu de 9 s, 24 Mo.
- [ ] 🟡 Détection automatique des `Exception` et `ERROR` (règles du profil, match sur `_raw`), regroupées par type avec comptage ; règles de séquences type ping / pong (`followed_by` ou `missing`) : les mécanismes (`anomalies`) existent, il reste à écrire les règles dans un profil (`profiles/java-logback.json`).
- [ ] 🟡 Traces : série (date, valeur) d'un champ extrait, sur l'ensemble des fichiers.
- [x] 🟡 Pré-analyse (`pre-analyse`) : section `preanalyse` du profil (contrôles `forbidden` / `required` sur une règle ou un `match` en ligne, `max`, `min`, `max_gap`), une seule lecture, verdicts OK / KO / INCERTAIN, `--only`, `--details`, `--from` / `--to`, `--fail-on-ko`. Conçue avec l'architecte (grammaire : `docs/grammaire.md` §12). Mesuré sous Python 3.14 (WSL, pas de 3.9 sur la machine) sur un log Logback fictif de 100 Mo (1,3 M d'entrées, regex sur `_raw` dans le profil) : `search --count` 13,3 s, `pre-analyse` avec 1 contrôle 12,8 s et avec 3 contrôles 13,5 s, mémoire 25 à 29 Mo (ordre de grandeur : le coût de la pré-analyse est dans le bruit, celui du profil domine). Export CSV et page HTML autonome des verdicts faits (`--format csv|html`, `-o` atomique, provenance). Reste : refaire la mesure sous 3.9.24 avec un `max_gap` sur une règle large (beaucoup d'événements triés sur disque) et plusieurs fichiers, contrôle « au plus N par heure ».
- [x] 🟡 Commande `run` : exécuter des règles de n'importe quel type (`--rule` répétable, sinon toutes), un résultat par règle (entrées retenues comme `search`, détections comme `anomalies`), une seule lecture. Conçue avec l'architecte : `execution.py` (événements des règles d'entrée par fichier, `Retenues`), `Analyse(execution=...)`, `sections.py` (flux trié réparti en une suite par règle, un `Detecteur` par règle, équivalence avec le `Detecteur` global testée), `--limit` par règle (un `Limiteur` par fichier), `--count`, `--format csv`. Mesuré sous Python 3.14 sur un log fictif de 100 Mo (1,9 M d'entrées, profil `exemple.json`, 6 règles, 1 processus) : `run --count` 32,9 s et 166 Mo ; `anomalies --count` 31,4 s et 201 Mo ; `search --rule erreur-lente --count` 10,7 s et 25 Mo ; `run --limit 5` 46,4 s (la répartition par règle écrit puis relit les événements des fenêtres et séquences). Une exécution de toutes les règles coûte donc à peu près une `anomalies`, au lieu de `anomalies` + un `search` par règle d'entrée. Reste : refaire la mesure sous 3.9.24 et sur plusieurs fichiers, `--fail-on-detection` pour `run`, vérifier le nombre de descripteurs ouverts avec beaucoup de règles.
- [ ] 🟡 Profil et log fictif Logback (fait : `profiles/java-logback.json` pour le motif `%d{YYYY-MM-dd HH:mm:ss:SSS, UTC} %-5level %msg%n` ; reste : un log fictif Logback généré par `scripts/generer_fixtures.py`, et le « UTC » du motif, voir « Fuseaux horaires »). Description d'origine : (cible : un projet Java) : `profiles/java-logback.json` et un log fictif avec millisecondes (`%d{yyyy-MM-dd HH:mm:ss.SSS}` lu par `%f`), thread entre crochets, logger, niveaux dont `TRACE`, piles d'appels (`\tat …`, `Caused by:`, `... n more`). Le motif exact (`pattern` du `logback.xml`) est à récupérer auprès de l'utilisateur. Rien de propre à Java dans le code : tout reste dans le profil.

## Audit du code (2026-10-31, architecte) — usage professionnel
Effort : S < ½ j · M 1 à 2 j · L ≥ 3 j. Le cœur (validation, parsing, tri, rendus) est jugé fiable ; les points ci-dessous concernent l'exploitation sur la VM cible. Ordre des chantiers = ordre des sous-sections.

### 1. Arrêt propre et nettoyage
- [x] 🔴 C1 (M) — fait (branche `auto/arret-propre`, `signaux.py`, fichier `pid` et `purger_orphelins`) : `SIGHUP` (coupure MobaXterm) et `SIGTERM` tuent le parent sans `finally` : suites `analyseur-logs-*` orphelines (parfois Go, tmpfs = RAM). Gestionnaires de signaux qui retombent dans le nettoyage existant (`parallele.py:41`, `cli.py:674`, `suites.py:81`, `ordre.py:302`) ; purge des orphelins au démarrage (fichier `pid` dans le dossier de session) ; test avec un sous-processus + `SIGTERM`. Complète la ligne « SIGKILL » de l'étape `ordre`.
- [x] 🟡 I1 (M) — fait (`parallele.py` : `ctx.Process`, 3 s de grâce, `terminate()`, `kill()` ; reste, pour une coupure externe en pleine écriture d'un gros résultat, un message partiel possible dans la file) : annulation coopérative : un fils bloqué (regex, partage gelé) empêche `pool.shutdown(wait=True)` de rendre la main (`parallele.py:121`). Délai de grâce puis `terminate()` (gérer des `ctx.Process` et une file de résultats). À régler avant la GUI.
- [x] 🟡 I2 (S) — fait (code 70, `--debug`) : aucun filet `except Exception` dans `cli.py:652-685` : trace brute (contraire à la règle), `commande_check` non protégée. Message court, code 70, option `--debug`.
- [x] 🟢 M12 (S) — fait : `rmtree(ignore_errors=True)` silencieux (`suites.py:84`) : avertir si le dossier existe encore.

### 2. Garde-fous de ressources
- [x] 🟡 I3 (S) — fait : `DemandeRecherche.compter`, la sortie jette les événements (ni tri, ni disque, ni dossier temporaire en parallèle).
- [x] 🟡 I6 (S) — fait (plafond 10⁷ entrées, `Detection.nombre`, `report --details` limité à 100 lignes par rafale) : `count` des fenêtres sans maximum (`config.py:1046`, `windows.py:54`) : refuser au chargement si `count × max_groups` dépasse un budget (~10⁷), avec le chemin d'erreur ; `Detection.entrees` ne garde que première/dernière entrée sauf `--details`.
- [x] 🟡 I4 (M) — fait (`max_line_length` 65536, `max_entry_length` 1048576 ; `--full` aligné ; débit parser −3,5 % mesuré sous 3.9.24, à reprendre sur la VM) : ligne et entrée non bornées en octets (`parser.py:214`, `moteur.py:173`) : `readline(LIMITE)`, clés `max_line_length` et `max_entry_bytes`, compteur de lignes tronquées ; test avec une ligne de quelques Mo.
- [x] 🟡 I7 (M) — fait pour le tampon de tri (échantillonnage `sys.getsizeof`, `max_key_length` 200) ; reste à mesurer sur la VM avec le benchmark de 500 Mo, et les événements gardés en mémoire hors tampon (`restant`, `GARDER_MAX_PARALLELE`) comptent encore en nombre d'événements : budget en nombre d'événements, taille réelle non mesurée, clés `group_by`/`correlate` non tronquées (`ordre.py:35`, `moteur.py:181`) : budget en octets (échantillonnage `sys.getsizeof`), à mesurer avec le benchmark de 500 Mo.
- [x] 🟡 I8 (S) — fait (`diagnostiquer_dossier` à la première écriture, aide de `--tmp-dir`) : `/tmp` peut être un tmpfs et l'espace libre n'est jamais vérifié (`ordre.py:48`, `suites.py:70`) : `shutil.disk_usage` au premier débordement, détection via `/proc/mounts`, documenter `--tmp-dir` (disque local, jamais le partage Windows).
- [x] 🟡 I5 (M) — fait en avertissement (quantificateurs imbriqués seulement ; `(a|aa)+` n'est pas repéré, `re` réécrit l'arbre) : pas de protection ReDoS (profil, `--regex`, `--match` ; `config.py:482`, `matchers.py:141`, `actions.py:32`) : avertissement sur quantificateurs imbriqués (via `sre_parse`), bornes de I4, terminaison de I1, note dans l'aide.

### 3. Qualification sur la cible
- [x] 🟡 I10 (S) — fait (`PYTHON39` dans `check.py`, hook étendu au lanceur) : compatibilité 3.9 vérifiée seulement en syntaxe, avec `python3` (3.14) : `check.py` relance la suite avec l'interpréteur 3.9 si `PYTHON39` est défini (avertissement sinon) ; le hook `pre-commit` couvre aussi le lanceur `analyseur-logs`.
- [x] 🟡 I9 (S) — fait (inode nul : chemin réel ; sinon taille et date aussi comparées) ; reste à vérifier sur le partage de la VM : dédoublonnage par `(st_dev, st_ino)` (`ordre.py:152`) peut écarter des fichiers différents sur CIFS/drvfs/FUSE si `st_ino` vaut 0 : repli sur `realpath`, comparer aussi taille et date ; à vérifier sur la VM.
- [ ] 🔴 Benchmark de 500 Mo (déjà listé dans « Cœur ») : toujours ouvert, à faire sur la VM cible avec I7.

### 4. Traçabilité
- [x] 🟡 I11 (M) — fait : `__version__` 0.9.0 et `--version`, module `provenance` (bloc dans `report` texte/CSV/HTML : version, SHA-256 du profil, date, dossier, commande, fichiers avec taille et date), module `journal` (`--log` en ajout, `--debug` : durées par fichier et par phase, débordements sur disque, avertissements).
- [x] 🟢 M16 (S) — fait (4 = lecture des logs, 5 = écriture et ressources, documenté dans l'aide et `docs/grammaire.md` §7) : codes de sortie ambigus (2 : argparse et profil ; 4 : lecture et disque temporaire) : distinguer un 5 (disque/tri), documenter dans l'aide.

### 5. Livraison
- [x] 🟡 I12 (M) — fait (voir « Livraison en réseau fermé ») : `README.md:3` périmé (annonce `check` et `search` seulement) ; `.pyz` (voir « Plus tard », à tester sous 3.9 avec `spawn`), `SHA256SUMS`, README utilisateur (commandes, codes de sortie, `--tmp-dir`, limites), liste des modules stdlib.

### 6. Maintenabilité
- [x] 🟢 M1 (S) — fait (`_sortie_tolerante`, `_effacer_progression`) : CLI : factoriser `reconfigure(errors="replace")`, lecture de `--from`/`--to`, effacement de la progression (`cli.py:348, 440, 526, 600`).
- [x] 🟢 M2 (M) — fait (`demandes.py` : `Noms` porte l'origine, CLI ou formulaire ; erreur sur le champ de la regex combinée à `--match` attribuée à `--in`) : `_traduire_chemins` (`cli.py:123`) compare des préfixes de texte : fragile ; porter l'origine CLI dans `DemandeRecherche`.
- [ ] 🟢 M3 (M) — `config.py` (1 353 lignes, `_Validateur` ≈ 850) : séparer `modele.py` et `validation.py`.
- [x] 🟢 M4 (M) — fait (`SpecAction.validateur`, test de parité) : la validation d'`extract` est en dur dans `_Validateur` (`config.py:265, 1035`) : `SpecAction` porte son validateur (le test de parité existe).
- [x] 🟢 M5 (S) — fait (`Analyse.annulee/notifier/texte_profil`, `ParseurFr.options/trier_groupes`) : attributs privés d'`Analyse` (`_progression`, `_arret`, `_lire_sequentiel`) et d'argparse (`_action_groups`, `_option_string_actions`) : méthodes publiques, encapsuler dans `ParseurFr`.
- [x] 🟡 M19 (M) — fait sauf la regex pathologique (`test_synthese.py`, propriété du tri à graine fixe contre `sorted`, signaux, ligne géante) : tests manquants : `test_synthese.py`, propriété du tri (permutations à graine fixe contre `sorted`), signaux, ligne géante, regex pathologique.

### 7. Mineurs au fil de l'eau
- [x] 🟢 M6 (S) — fait : CSV de `search` : noms de fichiers non protégés (`report.py:180`), appliquer `_texte_csv`.
- [x] 🟢 M7 (S) — fait : `check` affiche `profil.name` sans `_nettoyer` (`cli.py:303`).
- [x] 🟢 M8 (S) — fait : `report -o` peut écraser un log d'entrée (`cli.py:487`) : refuser si `samefile`.
- [ ] 🟢 M9 (S) — `errors="replace"` cache un mauvais encodage (`parser.py:136`) : compter les `U+FFFD`, afficher dans le bilan.
- [ ] 🟢 M10 (M) — `--full` en UTF-16 relit depuis le début (`relecture.py:31, 74`). Fait : index et relecture annulables (`Relecteur(arret=...)`, `RelectureAnnulee`).
- [ ] 🟢 M11 (S) — Dates naïves : faux désordre au changement d'heure, année 1900 sans `%Y` (`moteur.py:55`, `valeurs.py:65`) ; avertir au `check`, voir « Fuseaux horaires ».
- [ ] 🟢 M13 (S) — `marshal.load` sur données forgées (`suites.py:13, 147`) : documenter `--tmp-dir` local ou vérifier propriétaire et droits.
- [x] 🟢 M14 (S) — fait : `any([...])` sans court-circuit (`recherche.py:147`).
- [x] 🟢 M15 (S) — fait (`glob` dans `elargir_dossiers`) : L'aide promet des jokers mais le shell les développe (`cli.py:168`) : `glob.glob` si l'argument contient `*?[` et n'existe pas.
- [ ] 🟢 M17 (L) — Un gros fichier unique reste séquentiel : documenter, découper plus tard par plages d'octets.
- [ ] 🟢 M18 (S) — HTML : jusqu'à 100 000 `<rect>` pour la série (`rendu_html.py:107`) : plafonner et agréger.
- [ ] 🟢 M20 (L) — Interface graphique absente de `main` ; devient l'interface web locale (voir « Interface graphique »).

## Interface graphique : application web locale (objectif final)
Décidé le 2026-12-20 : `tkinter` est abandonné (trop pauvre visuellement) au profit d'une application web servie sur `127.0.0.1` par le moteur et ouverte dans Chrome sur la VM (affichage MobaXterm vérifié par l'utilisateur ; il ne peut rien exécuter sur Windows). Conception de l'architecte faite (2026-12-20) ; questions encore ouvertes dans `docs/idee.md`.
- [x] 🟡 Technologie décidée : serveur stdlib (`http.server`, `ThreadingHTTPServer`) sur `127.0.0.1` seulement, clé aléatoire (jeton d'ouverture à usage unique échangé contre un cookie), contrôle de `Host` et `Origin`, CSP stricte ; HTML, CSS et JS écrits à la main.
- [ ] 🔴 Mesurer le prototype 3D sur la VM (Chrome via MobaXterm) : images/s, ligne « rendu GPU » (Chrome récent : WebGL logiciel seulement avec `--enable-unsafe-swiftshader`). Fixe `max_points` et la version allégée ; à faire avant la page Trajectoires.
- [ ] 🟡 Branche `gui` (9 commits, tkinter, poussée) : en extraire ce qui ne dépend pas de tkinter (`taches` : demandes sans argparse ; pagination des résultats sur disque ; contrôleur de travail en arrière-plan ; annulation de `signaux` et `relecture`) avant d'écrire `demandes` et `travaux`, puis abandonner la branche.
- [ ] 🟡 Prévoir dès le cœur : une analyse annulable avec progression (octets lus, entrées), pour que CLI et interface partagent le même code. Cœur en place : `Progression` (octets lus, octets totaux, entrées, fichiers), `Analyse.notifier`, l'annulation, `Analyse.octets_total()` (calculée une fois) ; la CLI affiche pourcentage, débit et reste estimé. Reste à vérifier avec l'interface (analyse dans un thread, annulation).
- [x] 🟡 Squelette (2026-12-20) : `securite_web` (pur : `Gardien`, jeton d'ouverture à usage unique échangé contre un cookie `HttpOnly` `SameSite=Strict`, `Host`, `Origin` obligatoire en POST, CSP), `serveur` (seul module réseau, `server_bind` sans DNS, statiques en liste blanche, délai de 30 s, connexion fermée après un refus, jeton masqué dans le journal), commande `interface` (`--port`, `--no-browser`, `--browser` ; arrêt par « Quitter », Ctrl+C ou signal), `navigateur` (Chrome par `subprocess`, profil dédié 0700, jeton passé par une page locale 0600 et jamais dans les arguments visibles par `ps`, fenêtre fermée à l'arrêt), `statique/` dans le `.pyz`, test AST des imports réseau. Reste : essai dans le vrai Chrome de la VM (aucun Chrome sous WSL).
- [ ] 🟡 `travaux` (un travail à la fois, progression, annulation, résultats en JSON Lines paginés), `vues_json`, `demandes` (JSON de l'interface vers les demandes, extrait de `cli.construire_demande`, règle aussi M2), API : état, profils, vérification, dossiers et fichiers.
- [ ] 🟡 Pages : Trajectoires (reprise du prototype), Recherche (pages, entrée complète, export CSV), puis Run, Anomalies, Stats, Pré-analyse, Rapport ; historique des travaux ; « Quitter » et arrêt automatique sans page ouverte.

## Trajectoires (2026-12-20)
Une dizaine d'entités, une position toutes les 250 ms, étendue de centaines de km. Prototype visuel validé, hors dépôt (`/mnt/e/Users/matio/prototype-3d/trajectoires-3d.html`). Plan de l'architecte : une trajectoire est une recherche (`DemandeRecherche` → `Analyse(recherche=...)`) réduite par entité, sans toucher à `ordre`, `parallele`, `suites` ni `moteur`.
- [ ] 🔴 Forme réelle des lignes de position (attendue de l'utilisateur) : champs, entités par ligne, repère, sens de Z, nombres, disparitions.
- [ ] 🟡 Grammaire `trajectories` (`rules` ou `match`, `entity`, `x`, `y`, `z`, `unit`, `break_after`, `max_entities`, `max_points`, plafond au chargement), `docs/grammaire.md` §13 et chemins d'erreur §8.
- [ ] 🟡 Fixtures fictives (deux fichiers qui se chevauchent, désordre, coordonnées invalides, z absent, trou) et profil d'exemple.
- [ ] 🟡 `Reduction` : cases de temps adaptatives (premier, dernier, min et max de x, y, z par case ; largeur doublée au-delà de `max_points`), points réels seulement.
- [ ] 🟡 `points` : tous les points sur disque par entité (`struct`, index clairsemé), détail d'une période à la demande, encodage binaire pour le navigateur.
- [ ] 🟡 `Collecteur` et commande CLI `trajectoires` (résumé par entité, `--format csv`, `--from`/`--to`, `--only`, `--max-points`).
- [ ] 🟡 Cônes depuis l'origine (azimut début/fin, élévation début/fin) dans la vue 3D : questions ouvertes dans `docs/idee.md` (source des angles, portée, durée de vie, unités et conventions).
- [ ] 🟢 Coloration par un champ (`color_by`) ; export HTML autonome en 3D.

## Sorties
- [x] 🟡 Rapport texte (terminal), CSV, HTML autonome (`report`) : une seule lecture, `-o` atomique, page sans script ni ressource externe, CSP stricte, échappement central. Reste pour plus tard : version imprimable, graphiques supplémentaires.
- [x] 🟡 Statistiques : comptages par champ, par heure, top N (`stats`) ; min, max, moyenne, percentiles à 1 % près ; comptes approchés (Misra-Gries) au-delà de `max_keys`. Reste : `--split` (série découpée par un champ), moyennes par heure (voir « Traces »).
- [ ] 🟡 Détection d'anomalies **statistiques** (valeur inhabituelle d'un champ extrait) : à définir ; les rafales et séquences (`anomalies`) sont faites.

## Plus tard
- [ ] 🟢 Fichiers compressés (`.gz`, `.bz2`) et rotation de logs (import différé de `gzip`/`bz2`, message clair si le module manque).
- [x] 🟢 Livraison en réseau fermé : `scripts/construire_pyz.py` (archive `.pyz` reproductible, `SHA256SUMS`, `MODULES-STDLIB.txt`), README utilisateur ; l'archive tourne sous 3.9.24, `spawn` compris. Reste : la tester sur la VM cible.
- [ ] 🟢 Fuseaux horaires.
- [ ] 🟢 Suivi en direct (`tail -f`).
- [ ] 🟢 Autres actions : compter / agréger, marquer / alerter, ignorer / regrouper.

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
- [ ] 🟡 Profil et log fictif Logback (cible : un projet Java) : `profiles/java-logback.json` et un log fictif avec millisecondes (`%d{yyyy-MM-dd HH:mm:ss.SSS}` lu par `%f`), thread entre crochets, logger, niveaux dont `TRACE`, piles d'appels (`\tat …`, `Caused by:`, `... n more`). Le motif exact (`pattern` du `logback.xml`) est à récupérer auprès de l'utilisateur. Rien de propre à Java dans le code : tout reste dans le profil.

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
- [ ] 🟢 M2 (M) — `_traduire_chemins` (`cli.py:123`) compare des préfixes de texte : fragile ; porter l'origine CLI dans `DemandeRecherche`.
- [ ] 🟢 M3 (M) — `config.py` (1 353 lignes, `_Validateur` ≈ 850) : séparer `modele.py` et `validation.py`.
- [x] 🟢 M4 (M) — fait (`SpecAction.validateur`, test de parité) : la validation d'`extract` est en dur dans `_Validateur` (`config.py:265, 1035`) : `SpecAction` porte son validateur (le test de parité existe).
- [x] 🟢 M5 (S) — fait (`Analyse.annulee/notifier/texte_profil`, `ParseurFr.options/trier_groupes`) : attributs privés d'`Analyse` (`_progression`, `_arret`, `_lire_sequentiel`) et d'argparse (`_action_groups`, `_option_string_actions`) : méthodes publiques, encapsuler dans `ParseurFr`.
- [x] 🟡 M19 (M) — fait sauf la regex pathologique (`test_synthese.py`, propriété du tri à graine fixe contre `sorted`, signaux, ligne géante) : tests manquants : `test_synthese.py`, propriété du tri (permutations à graine fixe contre `sorted`), signaux, ligne géante, regex pathologique.

### Tests instables (à surveiller)
- [ ] 🟡 Échecs ponctuels de la suite, jamais reproduits à la demande (la suite repasse au relancement). Cas relevés : `tests/test_signaux.py::TestSousProcessus::test_sigterm_parallele_arrete_aussi_les_fils` (1 fois, sous charge : trace `EOFError: Ran out of input` d'un fils `spawn` qui reçoit SIGTERM avant d'avoir lu ses données) ; un test non identifié qui a fait échouer le hook `pre-commit` au commit de l'étape 6 (2026-11-01), alors que cinq passages complets ont suivi sans échec. Candidats : tests qui lancent des processus ou des threads (`test_signaux`, `test_parallele`, `test_gui`, `test_controleur`). Piste : en cas d'échec du hook, relancer avec la sortie gardée (`python3 scripts/check.py > sortie.txt 2>&1`) pour nommer le test, puis le fiabiliser (attente sur un événement plutôt que sur un délai, fils tolérants à un signal précoce).

### 7. Mineurs au fil de l'eau
- [x] 🟢 M6 (S) — fait : CSV de `search` : noms de fichiers non protégés (`report.py:180`), appliquer `_texte_csv`.
- [x] 🟢 M7 (S) — fait : `check` affiche `profil.name` sans `_nettoyer` (`cli.py:303`).
- [x] 🟢 M8 (S) — fait : `report -o` peut écraser un log d'entrée (`cli.py:487`) : refuser si `samefile`.
- [ ] 🟢 M9 (S) — `errors="replace"` cache un mauvais encodage (`parser.py:136`) : compter les `U+FFFD`, afficher dans le bilan.
- [x] 🟢 M10 (M) — fait (`Relecteur(arret=)`, `RelectureAnnulee`) : `--full` en UTF-16 relit depuis le début (`relecture.py:31, 74`) ; l'index n'est pas annulable.
- [ ] 🟢 M11 (S) — Dates naïves : faux désordre au changement d'heure, année 1900 sans `%Y` (`moteur.py:55`, `valeurs.py:65`) ; avertir au `check`, voir « Fuseaux horaires ».
- [ ] 🟢 M13 (S) — `marshal.load` sur données forgées (`suites.py:13, 147`) : documenter `--tmp-dir` local ou vérifier propriétaire et droits.
- [x] 🟢 M14 (S) — fait : `any([...])` sans court-circuit (`recherche.py:147`).
- [x] 🟢 M15 (S) — fait (`glob` dans `elargir_dossiers`) : L'aide promet des jokers mais le shell les développe (`cli.py:168`) : `glob.glob` si l'argument contient `*?[` et n'existe pas.
- [ ] 🟢 M17 (L) — Un gros fichier unique reste séquentiel : documenter, découper plus tard par plages d'octets.
- [ ] 🟢 M18 (S) — HTML : jusqu'à 100 000 `<rect>` pour la série (`rendu_html.py:107`) : plafonner et agréger.
- [ ] 🟢 M20 (L) — Module `gui` cité mais absent ; dépend de I1 (voir « Interface graphique »).

## Interface graphique (objectif final, après le cœur et la CLI)
- [x] 🟡 Technologie décidée : `tkinter` (stdlib, import différé, message clair s'il manque). Cible : VM Linux via MobaXterm (affichage X11).
- [ ] 🟡 Vérifier sur une VM cible : `python3 -c "import tkinter; tkinter._test()"` (paquet `python3-tk` autorisé ? `DISPLAY` fourni par MobaXterm ?).
- [ ] 🟡 Prévoir dès le cœur : une analyse annulable avec progression (octets lus, entrées), pour que CLI et interface partagent le même code.
- [ ] 🟡 **Conception `gui` validée (architecte, choix de l'utilisateur)** : sous-commande `analyseur-logs gui [profil] [fichiers…]` qui pré-remplit le formulaire ; résultats dans un **cahier sur disque** (`pagination.py`, index borné, saut à une date, dossier local jamais le partage) ; **Recherche d'abord** (avec export CSV), puis Anomalies, puis Statistiques et Rapport ; formulaire commun (profil, fichiers, période) ; rapport HTML **exporté sans ouverture de navigateur**. Modules : `taches.py` (préparation extraite de `cli.py`, `classer_erreur`, `ecrire_atomique`, `commande_equivalente`), `pagination.py`, `controleur.py` (thread de travail non démon, `Event` d'annulation, file de messages, progression en « dernière valeur », `pour_tk` pour les caractères hors du plan de base), `gui.py` (tkinter seul). Signaux : variante `drapeau_sur_signal` qui pose un `Event` (une exception serait avalée par Tk). À régler avec : M10 (index de `Relecteur` annulable), M2 (`_traduire_chemins`), `tests/test_construire_pyz.py` (autoriser `tkinter` dans `gui.py` seulement).
  - [x] Étape 1 : `taches.py` extrait de `cli.py` (codes, bornes de période, écriture atomique, classement des erreurs, `demande_recherche`, `traduire_chemins`). Reste, au besoin de l'étape 4 : les ouvreurs par commande et `commande_equivalente`.
  - [x] Étape 2 : `signaux.drapeau_sur_signal` et `arret` dans l'index de `Relecteur`.
  - [x] Étape 3 : `pagination.py` (`Cahier`) et ses tests ; mesuré : 2 millions d'enregistrements, 11 s d'écriture, 121 Mo, index 0,2 Mo, page en 20 ms.
  - [x] Étape 4 : `controleur.py` (`Travail`, messages, `tache_recherche`, `ResultatRecherche`, `pour_tk`, `texte_progression`, `etat_pagination`) et ses tests, dont 2 processus lancés depuis un thread. Les tâches Anomalies / Stats / Rapport viennent avec leurs onglets.
  - [x] Étape 5 : squelette de `gui.py` (sous-commande `gui`, messages tkinter absent / sans affichage, formulaire commun, Vérifier, progression, Annuler, fermeture propre, signaux). Validée sur WSL (Python 3.14, `python3-tk`) : fenêtre, profil valide et refusé, fichiers, croix, Ctrl+C. Reste à valider sur la VM cible et sous 3.9.
  - [x] Étape 6 : onglet Recherche (`gui_recherche.py`) : formulaire avec filtres avancés repliés, tableau paginé de 200 lignes (première page visible pendant le rangement), saut à une date, détail dans un volet sous le tableau, Compter, export CSV atomique et annulable. À valider dans la fenêtre réelle (WSL, puis VM).
  - [ ] Étape 7 : onglet Anomalies. Étape 8 : Statistiques et Rapport.
  - [ ] Étape 9 : qualification sur la VM (`tkinter._test()`, MobaXterm, latence) et documentation.
- [ ] 🟡 `gui` : choix du profil et des fichiers, recherche par regex à affichage condensé, anomalies, séquences, export CSV / HTML ; analyse dans un thread, résultats paginés (jamais 11 Go dans un tableau).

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

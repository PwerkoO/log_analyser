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
- [ ] 🟡 Suites de `ordre` : un `SIGKILL` du programme laisse `analyseur-logs-*` dans le dossier temporaire ; accélérer la fusion (≈ 340 000 événements/s) si les règles sont très larges.
- [x] 🟡 `windows` : règles par fenêtre de temps (N entrées en T secondes), état borné par `max_groups`.
- [x] 🟡 `sequences` : A suivi de B, A sans B, état borné par `max_pending`, manques et incomplets de fin de flux.
- [x] 🟡 CLI : `check`, `search`, `anomalies`, `stats` et `report` sont faits (`search --count` ne trie pas, `search --limit` est borné en mémoire). `anomalies` mesuré sous **Python 3.9.24** (2 logs fictifs de 100 Mo, 2,2 M d'entrées) : une règle de rafale à 2 processus : 10 s et 24 Mo ; toutes les règles avec 4,4 M d'événements de séquence : 37 s et 29 Mo pour un budget de 64 Mo. `stats` : 25 s en séquentiel et 14 s à 2 processus pour 16 à 18 Mo (sans tri ni fichier temporaire) ; ~2 M de valeurs distinctes (`req_id`, `max_keys` 10 000) : 12 s et 21 Mo. `report` HTML avec toutes les règles et les stats : 43 s, 29 Mo, page de 180 Ko (8 777 rafales, 1 000 listées).
- [x] 🟡 `search` à l'affichage condensé (remplace la recherche regex dans Notepad) : date, `fichier:ligne`, champs extraits choisis, ordre chronologique sur l'ensemble des fichiers. Mesuré sous **Python 3.9.24** (logs fictifs, `extract` sur chaque entrée) : 2 logs de 100 Mo, 17 s en séquentiel et 10 s avec 2 processus pour 3 691 résultats ; 1,98 M de résultats triés sur disque : 39 s et 45 Mo de mémoire pour un budget de 64 Mo. `--full` (entrée complète, pile d'appels) fait : relecture du fichier à la ligne trouvée (index de points de reprise), mesuré sous 3.9.24 : 3 000 résultats en 16 s au lieu de 9 s, 24 Mo.
- [ ] 🟡 Détection automatique des `Exception` et `ERROR` (règles du profil, match sur `_raw`), regroupées par type avec comptage ; règles de séquences type ping / pong (`followed_by` ou `missing`) : les mécanismes (`anomalies`) existent, il reste à écrire les règles dans un profil (`profiles/java-logback.json`).
- [ ] 🟡 Traces : série (date, valeur) d'un champ extrait, sur l'ensemble des fichiers.
- [ ] 🟡 Profil et log fictif Logback (cible : un projet Java) : `profiles/java-logback.json` et un log fictif avec millisecondes (`%d{yyyy-MM-dd HH:mm:ss.SSS}` lu par `%f`), thread entre crochets, logger, niveaux dont `TRACE`, piles d'appels (`\tat …`, `Caused by:`, `... n more`). Le motif exact (`pattern` du `logback.xml`) est à récupérer auprès de l'utilisateur. Rien de propre à Java dans le code : tout reste dans le profil.

## Interface graphique (objectif final, après le cœur et la CLI)
- [x] 🟡 Technologie décidée : `tkinter` (stdlib, import différé, message clair s'il manque). Cible : VM Linux via MobaXterm (affichage X11).
- [ ] 🟡 Vérifier sur une VM cible : `python3 -c "import tkinter; tkinter._test()"` (paquet `python3-tk` autorisé ? `DISPLAY` fourni par MobaXterm ?).
- [ ] 🟡 Prévoir dès le cœur : une analyse annulable avec progression (octets lus, entrées), pour que CLI et interface partagent le même code.
- [ ] 🟡 `gui` : choix du profil et des fichiers, recherche par regex à affichage condensé, anomalies, séquences, export CSV / HTML ; analyse dans un thread, résultats paginés (jamais 11 Go dans un tableau).

## Sorties
- [x] 🟡 Rapport texte (terminal), CSV, HTML autonome (`report`) : une seule lecture, `-o` atomique, page sans script ni ressource externe, CSP stricte, échappement central. Reste pour plus tard : version imprimable, graphiques supplémentaires.
- [x] 🟡 Statistiques : comptages par champ, par heure, top N (`stats`) ; min, max, moyenne, percentiles à 1 % près ; comptes approchés (Misra-Gries) au-delà de `max_keys`. Reste : `--split` (série découpée par un champ), moyennes par heure (voir « Traces »).
- [ ] 🟡 Détection d'anomalies **statistiques** (valeur inhabituelle d'un champ extrait) : à définir ; les rafales et séquences (`anomalies`) sont faites.

## Plus tard
- [ ] 🟢 Fichiers compressés (`.gz`, `.bz2`) et rotation de logs (import différé de `gzip`/`bz2`, message clair si le module manque).
- [ ] 🟢 Livraison en réseau fermé : archive `.pyz` (`zipapp`, stdlib) à un seul fichier, avec empreinte (hash) pour le contrôle ; liste des modules stdlib utilisés pour l'audit.
- [ ] 🟢 Fuseaux horaires.
- [ ] 🟢 Suivi en direct (`tail -f`).
- [ ] 🟢 Autres actions : compter / agréger, marquer / alerter, ignorer / regrouper.

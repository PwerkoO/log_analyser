# Sentinelle

Outil **en ligne de commande** (`sentinelle`) avec une interface web locale, qui analyse de gros fichiers `.log` à partir de **règles en JSON**. Python 3.12, bibliothèque standard seulement. Code, commits et échanges en **français**. Le paquet Python s'appelle `analyseur_logs` et le dépôt `log_analyser` : anciens noms, conservés.

À lire selon le besoin : `docs/architecture.md` (modules), `docs/decisions.md` (choix et raisons), `docs/grammaire.md` (JSON), `docs/idee.md` (origine), `BACKLOG.md` (priorités). Règles par sujet dans `.claude/rules/` (`python`, `regles-json`).

## Commandes
- `python3 scripts/check.py` : toutes les vérifications (syntaxe, ruff, mypy, tests), environ une minute. La CI lance la même avec `--ci`.
- `python3 scripts/essai_navigateur.py` : la page dans un vrai Chrome. À lancer après tout changement de l'interface.
- `python3 -m unittest tests.test_X` (avec `PYTHONPATH=src`) : un seul module.
- `~/opt/sentinelle-outils/bin/ruff format .` : mise en forme.
- `python3 scripts/construire_pyz.py` : livraison dans `dist/`.

## Principes (non négociables)
- Tout ce qui décrit un logiciel vient du **JSON** : aucun format de log en dur dans le code.
- Le JSON ne contient **aucun code** : matchers (`all` / `any` / `not`) et actions prédéfinies. Une clé inconnue est refusée au chargement, avec son chemin.
- Lecture **en flux** et mémoire **bornée**, sur des fichiers de plusieurs Go. Tout état (fenêtres, séquences, comptages) a un plafond.
- Une ligne qui ne correspond pas à `start_line` est la suite de l'entrée précédente.
- **Aucune dépendance** dans le logiciel livré et aucune connexion sortante. Seuls `ruff` et `mypy` sont admis, en développement (`requirements-dev.txt`, installés dans `~/opt/sentinelle-outils`).

## Environnement
- `python3` doit être **3.12.7**, comme la VM cible : build `python-build-standalone` `20241016`, `cpython-3.12.7+20241016-x86_64-unknown-linux-gnu-install_only.tar.gz` (SHA-256 `43576f7db1033dd57b900307f09c2e86f371152ac8a2607133afa51cbfc36064`), dans `~/opt/cpython-3.12.7`, en tête du `PATH`. `check.py` refuse une autre version.
- Cible : VM Linux en réseau fermé (MobaXterm, X11), logs sur un partage Windows.
- Hook à activer une fois par clone : `git config core.hooksPath scripts/hooks`.
- Pas de vrai log fourni : tests et exemples reposent sur des **logs fictifs** (`tests/fixtures/`).

## Conventions
- Logique pure et testable par module ; la CLI, l'API et le JavaScript ne font qu'appeler.
- Annotations de type partout. Le style ancien (`Optional[int]`, `# type:`) reste ; suivre celui du module touché.
- Erreur de l'utilisateur : message clair en français, code de sortie non nul, jamais de trace brute. Erreur de profil : avec le chemin (`rules[2].match.all[0].regex`).
- Git : un commit par sujet, titre court et corps qui dit pourquoi, terminé par la ligne `Co-Authored-By` de l'environnement. Identité locale : Pwerko. Pas de fusion dans `main` sans demande.

## Erreurs à éviter
- Consulter l'annulation seulement entre deux entrées : un log où rien n'est reconnu n'en rend aucune.
- Encoder un nom de fichier en UTF-8 strict : il peut contenir des octets invalides (`surrogateescape`).
- Ouvrir une sortie sans vérifier qu'elle ne désigne pas une entrée (log ou profil).
- Lever une exception de nettoyage par-dessus l'erreur d'origine, ou oublier le dossier temporaire.
- Importer depuis `modele` ou `validation` : passer par `config`.
- Désactiver un test ou une règle pour faire passer les vérifications.

## Terminé, c'est
1. Le besoin est couvert, cas d'erreur compris (fichier vide, dernière ligne sans `\n`, JSON abîmé, disque plein).
2. Tout comportement nouveau a son test ; un bug a d'abord un test qui échoue.
3. `check.py` passe, et l'essai Chrome si la page a changé.
4. Ni secret ni code mort ajouté ; documentation, `BACKLOG.md` et `docs/decisions.md` à jour.

## Travailler avec l'utilisateur
- Fonctionnalité non triviale : questions de conception (AskUserQuestion), conception présentée, puis code.
- Agents (`.claude/agents/`) : `architecte`, `testeur`, `gardien`, `docs`, `decideur`, `veilleur`. Pipeline : `architecte` -> questions -> code -> `gardien` -> validation -> commit -> `docs`. Skill `/autonome <idée>` : même chose sans question, sur une branche `auto/<nom>`.

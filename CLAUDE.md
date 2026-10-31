# Analyseur de logs — contexte du projet

Outil **en ligne de commande**, en **Python 3.9 pur** (bibliothèque standard uniquement, aucune dépendance), qui analyse de gros fichiers `.log` à partir de **règles de parsing configurables en JSON**. Langue du projet, des commits et des échanges : **français**. Fiche d'origine et décisions : `docs/idee.md` (à relire avant de concevoir).

## Principe (non négociable)
- Tout ce qui décrit un logiciel (début d'entrée `start_line`, matchers, champs à extraire, fenêtres, séquences) vient du **JSON**. Le code n'en suppose rien et ne contient aucun format en dur.
- Le JSON ne contient **aucun code** : il assemble des matchers dynamiques (`all` / `any` / `not` et leurs feuilles) et appelle des **actions prédéfinies** du logiciel (registre dans `actions`). Une règle ou une action inconnue est refusée au chargement, avec le chemin de l'erreur.
- Lecture **en flux** (générateurs, ligne par ligne) : mémoire bornée sur des fichiers de plusieurs Go. Les fenêtres et séquences gardent un état borné et purgé.
- Une ligne qui ne correspond pas à `start_line` est la suite de l'entrée précédente (multi-lignes).
- Entrée non reconnue : réglage du JSON (`strict`, `liste`, `ignore`).
- Pas de vrai log fourni par l'utilisateur : tests et exemples reposent sur des **logs fictifs** (`tests/fixtures/`).

## Environnement
- Python **3.9** visé. La machine WSL a Python 3.14 : ne pas utiliser de syntaxe ou d'API postérieures à 3.9 (pas de `match`, pas de `X | Y` en annotation évaluée sans `from __future__ import annotations`, pas de `zip(strict=)`, pas de `int | None` à l'exécution). `scripts/check.py` parse tout le code en `feature_version=(3, 9)` pour attraper la syntaxe trop récente. Pour exécuter réellement sous 3.9 (suite de tests et mesures de débit) : build autonome `python-build-standalone`, publication `20251014`, `cpython-3.9.24+20251014-x86_64-unknown-linux-gnu-install_only.tar.gz` (SHA-256 `866745efbee219a3f9b9d54ee1477ebf92542bb9ff9f6591a7e5a3643a0d4214`), à télécharger et extraire hors du dépôt puis `<chemin>/python/bin/python3.9 scripts/check.py` ; cette version inclut `tkinter`. La suite passe sous 3.9.24 (1047 tests).
- Aucun paquet tiers : ni `pip install`, ni `requirements.txt`. Tests avec `unittest`. Seul module de la stdlib dépendant du système accepté : `tkinter` pour l'interface (import différé). Cible d'exécution : VM Linux (accès par MobaXterm, affichage X11), fichiers sur un partage Windows, réseau fermé.
- Vérifications avant de conclure : `python3 scripts/check.py` (compatibilité 3.9, compilation, `python3 -m unittest discover -s tests`). Le hook `scripts/hooks/pre-commit` le lance avant chaque commit touchant au code (déjà activé : `git config core.hooksPath scripts/hooks` ; contournement : `--no-verify`).

## Architecture (cible, à ajuster au fil du code)
Paquet `src/analyseur_logs/` : `config` (lecture et validation du JSON), `matchers` (arbre `all`/`any`/`not` + feuilles), `actions` (registre des comportements prédéfinis), `parser` (flux d'entrées, multi-lignes), `moteur` (règles du profil appliquées à chaque entrée, étape de collecte de la recherche, événements pour fenêtres et séquences ; un `Moteur` par fichier et par thread), `recherche` (critère de `search`, `Limiteur`, décodage des résultats), `valeurs` (conversion des types : durées, dates, flottants), `windows`, `sequences`, `detection` et `anomalies` (fenêtres, séquences, `Detecteur` sur le flux trié), `stats` (comptages bornés, résumés, séries, fusionnables), `synthese` (bilan + stats + anomalies d'un rapport), `rendu_html` (page HTML autonome), `report` (rendu texte, CSV, bilan, couleurs), `relecture` (entrée complète de `search --full`), `aide` (textes de `-h` et parseur d'arguments en français), `interaction` (confirmation avant un très grand affichage dans un terminal), `ordre` (plusieurs fichiers, tri global par horodatage ; `suites` = tri externe sur disque, `parallele` = un processus par fichier, `Analyse` = point d'entrée), `cli` (argparse, sous-commandes), `gui` (tkinter, couche fine au-dessus des mêmes modules ; objectif final : tout ce que fait la CLI se fait aussi en interface graphique). Tests dans `tests/test_*.py`, profils d'exemple dans `profiles/`.

## Conventions
- Logique pure et testable par module ; la CLI ne fait qu'appeler. Toute logique nouvelle ou modifiée a son test `unittest` (cas nominal, limites : fichier vide, ligne vide, dernière entrée sans fin de ligne, regex invalide, JSON abîmé).
- Annotations de type partout (compatibles 3.9 : `typing.Optional`, `List`, `Dict`).
- Erreurs de configuration : message clair avec le chemin dans le JSON (`rules[2].match.all[0].regex`), code de sortie non nul, jamais de trace brute pour l'utilisateur.
- Git : un commit par modification logique, message en français (titre court + corps expliquant le pourquoi), terminé par la ligne `Co-Authored-By` demandée par l'environnement. Identité locale : Pwerko. Ne rien commiter que l'utilisateur n'a pas validé s'il y a un doute ; ne jamais pousser sans demande.

## Façon de travailler avec l'utilisateur
- Avant une fonctionnalité non triviale : poser les questions de conception (AskUserQuestion), présenter la conception, puis coder.
- Agents (`.claude/agents/`) : `architecte` (conception, lecture seule), `testeur` (n'écrit que des `tests/test_*.py` et lance les vérifications), `gardien` (relecture du diff, lecture seule), `docs` (propose les mises à jour de la doc, lecture seule), `decideur` (répond à la place de l'utilisateur en mode autonome), `veilleur` (veille et audit périodique, lecture seule). Skill `autonome` : `/autonome <idée>` travaille sur une branche `auto/<nom>`. Pipeline pour une fonctionnalité non triviale : `architecte` -> questions -> code, `testeur` pour la logique -> `gardien` -> validation -> « commite » -> `docs`. Un agent ajouté en cours de session n'est chargé qu'après redémarrage de Claude Code.
- Règles détaillées par sujet dans `.claude/rules/` (chargées quand on touche aux fichiers concernés) : `python` (compatibilité 3.9, stdlib), `regles-json` (grammaire du JSON, à compléter dès qu'elle est fixée).
- Priorités : `BACKLOG.md`.

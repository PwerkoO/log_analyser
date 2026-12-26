---
paths:
  - "src/analyseur_logs/config.py"
  - "src/analyseur_logs/modele.py"
  - "src/analyseur_logs/validation.py"
  - "src/analyseur_logs/matchers.py"
  - "src/analyseur_logs/actions.py"
  - "profiles/**"
  - "docs/grammaire.md"
---

# Grammaire du JSON de règles

La référence complète est `docs/grammaire.md` (version 1) : à relire avant de toucher à `config`, `matchers` ou `actions`, et à mettre à jour avec tout changement de grammaire. Points à ne pas oublier :
- `start_line` : regex avec groupes nommés marquant le début d'une entrée ; le reste est la suite de l'entrée précédente. Pseudo-champs réservés : `_raw`, `_line`, `_lineno`.
- Matchers : `all` / `any` / `not` ; feuilles `regex`, `contains`, `starts_with`, `ends_with`, `equals`, `gt/gte/lt/lte`, `in`, `exists` (un seul opérateur par nœud).
- Champs typés : `str`, `int`, `float`, `date`, `duration` ; valeur invalide = `null` + compteur, jamais de rejet de l'entrée.
- Une seule action en v1 : `extract` (`action` facultative sur une règle d'entrée : sans elle, la règle sélectionne et compte) (registre fixe ; le JSON ne contient pas de code). Règles multi-entrées : `kind` `window` et `sequence`, horodatage du log (jamais l'horloge système), états bornés (`max_groups`, `max_pending`).
- `unmatched` : `strict` (sortie 3), `liste`, `ignore`. Non reconnu = orpheline, horodatage invalide, niveau hors `levels`.
- Fixtures de référence : `profiles/exemple.json`, `tests/fixtures/` (générées par `scripts/generer_fixtures.py`, chiffres attendus dans `attentes.json`) ; ne pas les éditer à la main.
- Validation : `src/analyseur_logs/validation.py` (`_Validateur`), modèle dans `modele.py` (`Profil`, `ErreurConfig`), tout s'importe depuis `config`, `docs/grammaire.md` §11 pour les précisions. Les regex doivent compiler en Python 3.12 (groupes atomiques et quantificateurs possessifs admis ; `\z`, de 3.14, refusé). `ACTIONS` (config) est le registre des actions ; `actions.py` devra en rester la parité.
- Toute clé inconnue ou valeur invalide est refusée au chargement, avec son chemin ; erreurs collectées (50 max), sortie 2.
- Limites de mémoire (racine, facultatives, en **caractères**) : `max_line_length` (65536), `max_entry_length` (1048576, ≥ `max_line_length`), `max_key_length` (200), en plus de `max_entry_lines`. Aucune valeur de format en dur dans le code : les défauts sont des réglages du profil. Plafond d'état des fenêtres : `count × max_groups` (et leur somme) ≤ 10⁷, refusé au chargement avec le chemin. Une regex à quantificateurs imbriqués donne un **avertissement** (`Profil.avertissements`), jamais un refus.
- Racine facultative `stats` (`count_by`, `summary`, `by`, `top`, `max_keys`, `max_buckets`) : préréglage de `stats`, validé par `config.valider_stats` (les options de la ligne de commande l'emportent) ; `count_by` str/int, `summary` int/float/duration.
- Racine facultative `search` (clé `fields`). Le critère de recherche (`--match`, `--rule`, `--fields`) passe par `config.valider_selection`, avec la même grammaire de matchers ; seules les règles d'entrée (`kind` `entry`) peuvent servir de critère.
- Racine facultative `preanalyse` (`checks`, `max_details`) : contrôles `forbidden` / `required` sur une règle (`rule`) ou un matcher en ligne (`match`), avec `max`, `min` ou `max_gap` ; validée dans `config` (`Profil.preanalyse`), grammaire au §12 de `docs/grammaire.md`.
- Racine facultative `trajectories` (`unit`, `max_points`, `max_entities`, `max_cones`, `positions`, `cones`) : désigne des règles d'entrée et les champs qu'elles extraient (aucun format de ligne) ; positions x, y, z par entité, cônes bornés en azimut et élévation (degrés, azimut depuis le nord, horaire) ; validée dans `config` (`Profil.trajectoires`), grammaire au §13 de `docs/grammaire.md`, lue par `trajectoires.py`. Réponses des cônes : `cones.results` exige `cones.id` ; `id` et `value` se lisent dans la règle `results.rule`, `cones.id` dans la règle des cônes (un champ d'une autre règle reste vide : réponses toutes incomplètes) ; si `results.rule` est la règle des cônes, une ligne sans valeur n'est pas une réponse incomplète.

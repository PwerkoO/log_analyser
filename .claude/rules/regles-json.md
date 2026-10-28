---
paths:
  - "src/analyseur_logs/config.py"
  - "src/analyseur_logs/matchers.py"
  - "src/analyseur_logs/actions.py"
  - "profiles/**"
  - "docs/grammaire.md"
---

# Grammaire du JSON de règles

À compléter dès que `docs/grammaire.md` est fixé. Principes déjà décidés (voir `docs/idee.md`) :
- `start_line` : regex avec groupes nommés marquant le début d'une entrée ; le reste est la suite de l'entrée précédente.
- Matchers assemblés par `all` / `any` / `not`. Feuilles proposées : regex (ligne ou champ), « contient » / « commence par », comparaison d'un champ (`==`, `>`, dans une liste).
- Action de la v1 : extraire des champs typés. Les actions sont un registre fixe du logiciel ; le JSON ne contient pas de code.
- Règles multi-entrées : fenêtres de temps et séquences.
- `unmatched` : `strict`, `liste` ou `ignore`.
- Toute clé inconnue ou valeur invalide est refusée au chargement, avec son chemin.

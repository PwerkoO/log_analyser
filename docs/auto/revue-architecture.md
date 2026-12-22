# Chantier autonome : revue d'architecture et de qualité (2026-12-22)

Branche `auto/revue-architecture`, **créée depuis `auto/annexes-interface`** (et non depuis `main`) : la revue
porte sur le dernier état du code, qui n'est pas encore sur `main`. Fusion à faire après celle
d'`auto/annexes-interface` dans `interface-preanalyse`.

## Demande
« Lance architecte en opus et fais-lui faire une revue d'architecture et de qualité de code. Corrige ce qu'il te
dit et échange avec lui jusqu'à ce qu'il confirme. »

## Constats de l'architecte (premier passage)
Aucun bloquant (réseau, dépendances, `innerHTML`, mémoire, API 3.12, `serveur.py` vérifiés). Treize points
« à corriger » :

1. Avertissements écrits deux fois (avant le bilan, puis dans le bilan).
2. Codes de sortie et `classer_erreur` dans `travaux` (couche web), recopiés dans `cli`.
3. Préambule recopié dans `cli.py` (`--from`/`--to`, `-o` sur un log, `_fichiers` appelé deux fois).
4. Deux `bornes_periode` de sens différent (`demandes`, `verification`).
5. Fonctions `_privées` de `report` utilisées par quatre modules.
6. `--rule[%d]` en dur dans `execution.regles_voulues`.
7. Types et opérateurs ordonnés recopiés hors de `config`.
8. Trois copies de « vouliez-vous dire ».
9. Lancement de Chrome écrit dans la CLI.
10. L'interface n'a ni `--tmp-dir`, ni `--memory`, ni `--processes`.
11. Duplications dans `api.py`.
12. Synthèse de pré-analyse construite deux fois.
13. Imports morts, docstrings périmées.

## Décisions
| Décision | Raison | Réversible ? |
|---|---|---|

## Points laissés de côté

## Risques
- Refactorisations sans changement de comportement : la suite de tests et `scripts/essai_navigateur.py` servent
  de filet.

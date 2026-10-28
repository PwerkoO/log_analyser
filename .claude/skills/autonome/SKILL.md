---
name: autonome
description: Chantier autonome d'une fonctionnalité pendant l'absence de l'utilisateur. Il lance l'idée (/autonome <idée>) ; l'architecte conçoit, le décideur répond à sa place, le code est écrit sur une branche auto/<nom>, vérifié (tests, gardien) et commité sur cette branche seulement. L'utilisateur relit et fusionne ensuite.
disable-model-invocation: true
---

Argument : l'idée de l'utilisateur, en une ou deux phrases (ou un ticket du `BACKLOG.md`). Une seule fonctionnalité par lancement. Tout est en français.

## Garde-fous (non négociables)
- Travail **uniquement sur une branche `auto/<nom-court>`** créée depuis `master`. Jamais de commit sur `master`, jamais de `git push`, `git merge`, `git reset --hard`, `git rebase`, `--no-verify`, ni de suppression de branche.
- **Aucune dépendance tierce**, pas de version de Python autre que 3.9, pas de code exécutable dans le JSON, pas de format de log en dur : ce sont des points `BLOQUANT` du décideur. Un point bloquant central arrête le chantier ; un point annexe est laissé de côté et noté.
- Rien n'est jamais demandé à l'utilisateur pendant le chantier : si une décision manque, le décideur tranche, ou le chantier s'arrête avec un rapport.

## Déroulé
1. **Préparation.** `git status` propre, branche `master`, sinon s'arrêter. Choisir `<nom-court>` (kebab-case), `git switch -c auto/<nom-court>`.
2. **Conception (jusqu'à 2 tours).** Agent `architecte` (plan + questions), puis agent `decideur` (décisions + `BLOQUANT`). Si des questions restent ou si le plan change, 2ᵉ tour ; au-delà, trancher soi-même la version la plus simple et le noter. `BLOQUANT` central : journal « bloqué », retour sur `master`, arrêt avec explication.
3. **Journal.** `docs/auto/<nom-court>.md` : idée, plan, tableau Décision / Raison / Réversible ?, points laissés de côté, risques. Premier commit « Auto : conception de <nom> ».
4. **Code.** Une étape du plan par commit, en respectant `CLAUDE.md` et les règles `.claude/rules/`. Logique nouvelle ou modifiée : agent `testeur`. Vérifications : `python3 scripts/check.py` (le hook `pre-commit` la lance aussi).
5. **Relecture.** Agent `gardien` sur `git diff master...auto/<nom-court>`. Corriger les bloquants, relancer `scripts/check.py`. Deux passes au plus.
6. **Documentation.** Mettre à jour `BACKLOG.md`, `docs/grammaire.md`, `.claude/rules/*.md` et `CLAUDE.md` si besoin. Commit « Docs : … ».
7. **Fin.** `git switch master`, branche laissée intacte. Rapport court : branche, livré, décisions prises à la place de l'utilisateur, points laissés de côté, à vérifier (lancer l'outil sur un log fictif), commande de fusion (`git merge auto/<nom>` ou `git diff master...auto/<nom>`).

## Si ça se passe mal
Vérifications rouges après deux tentatives : commiter l'état sur la branche (« Auto : travail interrompu — <raison> »), le consigner en tête du journal, revenir sur `master`, le dire en une phrase.

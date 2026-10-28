# Backlog

Légende : 🔴 prioritaire · 🟡 utile · 🟢 plus tard · `[x]` fait.

## Étape 0 — Conception
- [ ] 🔴 Fixer la grammaire du JSON sur papier (`docs/grammaire.md`) : `start_line`, feuilles des matchers, extraction de champs typés (texte, entier, flottant, date, durée), fenêtres de temps, séquences (A suivi de B, A sans B), réglage `unmatched`.
- [ ] 🔴 Écrire des logs fictifs (`tests/fixtures/`) couvrant : entrées simples, multi-lignes, lignes non reconnues, dates mal formées, fichier vide.

## Cœur
- [ ] 🔴 `config` : chargement et validation stricte du JSON (erreurs avec chemin).
- [ ] 🔴 `parser` : lecture en flux, découpage en entrées (`start_line`), multi-lignes.
- [ ] 🔴 `matchers` : `all` / `any` / `not` et feuilles.
- [ ] 🔴 `actions` : registre, action « extraire des champs » (v1).
- [ ] 🟡 `windows` : règles par fenêtre de temps (N entrées en T secondes).
- [ ] 🟡 `sequences` : A suivi de B, A sans B, état borné.
- [ ] 🟡 CLI : `search`, `stats`, `anomalies`, `report`.

## Sorties
- [ ] 🟡 Rapport texte (terminal), CSV, HTML autonome.
- [ ] 🟡 Statistiques : comptages par champ, par heure, top N.
- [ ] 🟡 Détection d'anomalies (à définir sur les champs extraits).

## Plus tard
- [ ] 🟢 Fichiers compressés (`.gz`, `.bz2`) et rotation de logs.
- [ ] 🟢 Fuseaux horaires.
- [ ] 🟢 Suivi en direct (`tail -f`).
- [ ] 🟢 Autres actions : compter / agréger, marquer / alerter, ignorer / regrouper.

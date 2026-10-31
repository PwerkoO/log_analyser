# Backlog

Légende : 🔴 prioritaire · 🟡 utile · 🟢 plus tard · `[x]` fait.

## Étape 0 — Conception
- [x] 🔴 Fixer la grammaire du JSON sur papier (`docs/grammaire.md`) : `start_line`, feuilles des matchers, extraction de champs typés (texte, entier, flottant, date, durée), fenêtres de temps, séquences (A suivi de B, A sans B), réglage `unmatched`.
- [x] 🔴 Écrire des logs fictifs (`tests/fixtures/`) couvrant : entrées simples, multi-lignes, lignes non reconnues, dates mal formées, fichier vide.

## Cœur
- [x] 🔴 `config` : chargement et validation stricte du JSON (erreurs avec chemin). Livré avec `valeurs` et la sous-commande `check`.
- [ ] 🔴 `parser` : lecture en flux, découpage en entrées (`start_line`), multi-lignes.
- [ ] 🔴 `matchers` : `all` / `any` / `not` et feuilles.
- [ ] 🔴 `actions` : registre, action « extraire des champs » (v1).
- [ ] 🟡 `windows` : règles par fenêtre de temps (N entrées en T secondes).
- [ ] 🟡 `sequences` : A suivi de B, A sans B, état borné.
- [ ] 🟡 CLI : `search`, `stats`, `anomalies`, `report`.
- [ ] 🟡 Profil et log fictif Logback (cible : un projet Java) : `profiles/java-logback.json` et un log fictif avec millisecondes (`%d{yyyy-MM-dd HH:mm:ss.SSS}` lu par `%f`), thread entre crochets, logger, niveaux dont `TRACE`, piles d'appels (`\tat …`, `Caused by:`, `... n more`). Le motif exact (`pattern` du `logback.xml`) est à récupérer auprès de l'utilisateur. Rien de propre à Java dans le code : tout reste dans le profil.

## Sorties
- [ ] 🟡 Rapport texte (terminal), CSV, HTML autonome.
- [ ] 🟡 Statistiques : comptages par champ, par heure, top N.
- [ ] 🟡 Détection d'anomalies (à définir sur les champs extraits).

## Plus tard
- [ ] 🟢 Fichiers compressés (`.gz`, `.bz2`) et rotation de logs (import différé de `gzip`/`bz2`, message clair si le module manque).
- [ ] 🟢 Livraison en réseau fermé : archive `.pyz` (`zipapp`, stdlib) à un seul fichier, avec empreinte (hash) pour le contrôle ; liste des modules stdlib utilisés pour l'audit.
- [ ] 🟢 Fuseaux horaires.
- [ ] 🟢 Suivi en direct (`tail -f`).
- [ ] 🟢 Autres actions : compter / agréger, marquer / alerter, ignorer / regrouper.

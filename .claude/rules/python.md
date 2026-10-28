---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "scripts/**/*.py"
---

# Python 3.9, bibliothèque standard

- Pas de syntaxe ni d'API postérieure à 3.9 : pas de `match`, pas de `int | None` évalué à l'exécution (utiliser `Optional[int]` ou `from __future__ import annotations`), pas de `zip(strict=)`, pas de `str.removeprefix` avant 3.9 (ok en 3.9), pas de `tomllib`. Parenthèses multi-`with` à éviter.
- Modules autorisés : uniquement la stdlib (`argparse`, `re`, `json`, `csv`, `gzip`, `bz2`, `collections`, `datetime`, `html`, `itertools`, `heapq`, `unittest`…).
- Gros fichiers : ouvrir avec `encoding="utf-8", errors="replace"`, itérer ligne par ligne, ne jamais `read()` ni `readlines()` en entier. Compteurs et fenêtres à taille bornée (`collections.deque(maxlen=…)`, purge par horodatage).
- Regex : compiler une fois au chargement de la config (`re.compile`), refuser une regex invalide avec le chemin JSON.
- Tests : `unittest`, déterministes (pas d'heure courante ni d'aléatoire), fixtures dans `tests/fixtures/`.

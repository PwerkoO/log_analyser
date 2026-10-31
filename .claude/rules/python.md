---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "scripts/**/*.py"
---

# Python 3.9, bibliothèque standard

- Pas de syntaxe ni d'API postérieure à 3.9 : pas de `match`, pas de `int | None` évalué à l'exécution (utiliser `Optional[int]` ou `from __future__ import annotations`), pas de `zip(strict=)`, pas de `str.removeprefix` avant 3.9 (ok en 3.9), pas de `tomllib`. Parenthèses multi-`with` à éviter.
- Modules autorisés : uniquement la stdlib (`argparse`, `re`, `json`, `csv`, `gzip`, `bz2`, `collections`, `datetime`, `html`, `itertools`, `heapq`, `unittest`…).
- Cible : réseau fermé, Python 3.9, contrôle strict des bibliothèques. Certains modules stdlib dépendent de bibliothèques système et peuvent manquer sur un Python minimal.
  - Modules socle, toujours présents : `re`, `json`, `argparse`, `csv`, `html`, `collections`, `datetime`, `sys`, `itertools`, `heapq`, `unittest`, `logging`, `hashlib` (SHA-256 du profil ; repli interne sans OpenSSL), `shlex`, `platform`.
  - Interdits (inutiles ici et dépendants du système) : `curses`, `readline`, `sqlite3`, `ssl`, et tout module réseau (`socket`, `urllib`, `http`…). Le code n'ouvre jamais de connexion.
  - `gzip`, `bz2`, `lzma` (dépendent de zlib, libbz2, liblzma) : import différé, au moment de l'usage, dans un `try/except ImportError` qui donne un message clair (« support .bz2 indisponible sur ce Python »), jamais en tête de module.
- Interface graphique : `tkinter` (stdlib ; sous Linux il dépend du paquet système Tcl/Tk, `python3-tk`), uniquement dans `gui.py`, import différé dans un `try/except ImportError` avec message clair (la CLI reste utilisable sans lui) ; gérer `tkinter.TclError` quand il n'y a pas d'affichage (`DISPLAY` absent). L'analyse tourne dans un `threading.Thread` ; `tkinter` n'est pas thread-safe : le thread parle à l'interface par une `queue.Queue` et reçoit l'annulation par un `threading.Event`. Aucune logique métier dans `gui.py`.
- Couleurs du terminal : séquences ANSI écrites à la main, sans bibliothèque. Désactivées si `sys.stdout.isatty()` est faux, si `NO_COLOR` est défini ou si `TERM=dumb` ; options `--no-color` / `--color`. L'information ne repose jamais sur la couleur seule.
- Rapport HTML : un seul fichier autonome, sans CDN, police ni image externe.
- Gros fichiers : ouvrir avec `encoding="utf-8", errors="replace"`, itérer ligne par ligne, ne jamais `read()` ni `readlines()` en entier. Compteurs et fenêtres à taille bornée (`collections.deque(maxlen=…)`, purge par horodatage).
- Regex : compiler une fois au chargement de la config (`re.compile`), refuser une regex invalide avec le chemin JSON.
- Tests : `unittest`, déterministes (pas d'heure courante ni d'aléatoire), fixtures dans `tests/fixtures/`.
- Tests rapides : la suite entière tourne en quelques secondes (vérifier avec `python3 -m unittest discover -s tests -t . --durations 5`, Python 3.12+). Aucune fixture de plus de quelques centaines de Ko dans le dépôt ; les gros volumes (benchmarks de débit) se génèrent hors du dépôt, jamais dans les tests. Un test qui dépasse une seconde doit réduire ses volumes (patcher une constante, petit échantillon).

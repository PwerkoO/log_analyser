---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "scripts/**/*.py"
---

# Python 3.12, bibliothèque standard

- Cible Python 3.12.7, et le même interpréteur sur le poste (`python3` = `~/opt/cpython-3.12.7`) : pas d'API postérieure à 3.12 (ex. `\z` en regex, 3.14). La syntaxe de 3.12 est permise (`X | Y`, `match`, `zip(strict=)`).
- Modules autorisés : uniquement la stdlib (`argparse`, `re`, `json`, `csv`, `gzip`, `bz2`, `collections`, `datetime`, `html`, `itertools`, `heapq`, `unittest`…).
- Cible : réseau fermé, Python 3.12.7, contrôle strict des bibliothèques. Certains modules stdlib dépendent de bibliothèques système et peuvent manquer sur un Python minimal.
  - Modules socle, toujours présents : `re`, `json`, `argparse`, `csv`, `html`, `collections`, `datetime`, `sys`, `itertools`, `heapq`, `unittest`, `logging`, `hashlib` (SHA-256 du profil ; repli interne sans OpenSSL), `shlex`, `platform`.
  - Interdits (inutiles ici et dépendants du système) : `curses`, `readline`, `sqlite3`, `ssl`, `tkinter`.
  - Réseau : aucune connexion sortante, jamais. Seule exception : le serveur local de l'interface (`serveur.py`, **seul** module autorisé à importer `http.server` et `socketserver`), qui écoute uniquement sur `127.0.0.1` (jamais `0.0.0.0` ni une autre adresse), protégé par une clé aléatoire (`secrets`) et par la vérification de `Host` et `Origin`. Interdits partout dans `src/` : `http.client`, `urllib.request`, `ssl`, `ftplib`, `smtplib`, `webbrowser`, et `socket` utilisé directement ; `urllib.parse` (sans réseau) est permis. Les tests peuvent utiliser `http.client`, vers `127.0.0.1` seulement. Un test vérifie ces imports.
  - `gzip`, `bz2`, `lzma` (dépendent de zlib, libbz2, liblzma) : import différé, au moment de l'usage, dans un `try/except ImportError` qui donne un message clair (« support .bz2 indisponible sur ce Python »), jamais en tête de module.
- Interface : application web locale (`analyseur-logs interface`), HTML, CSS et JS écrits à la main dans `src/analyseur_logs/statique/` (chargés par `pkgutil.get_data` une seule fois, au démarrage du serveur, donc aussi depuis le `.pyz` ; une modification de la page demande de relancer l'interface), sans bibliothèque JS ni ressource externe, CSP sans script en ligne. Le texte du log n'est inséré que par `textContent`, jamais `innerHTML`. Aucune logique métier dans `serveur.py` ni dans le JS. L'analyse tourne dans un `threading.Thread` (`travaux`) et s'annule par un `threading.Event`. Chrome est lancé par `subprocess` (jamais `webbrowser`) ; sans `DISPLAY` ni Chrome, l'URL est affichée. Seuls les outils de `scripts/` (`essai_navigateur.py`, `cdp.py`) pilotent Chrome pour les essais, par tubes, jamais par un port.
- Couleurs du terminal : séquences ANSI écrites à la main, sans bibliothèque. Désactivées si `sys.stdout.isatty()` est faux, si `NO_COLOR` est défini ou si `TERM=dumb` ; options `--no-color` / `--color`. L'information ne repose jamais sur la couleur seule.
- Rapport HTML : un seul fichier autonome, sans CDN, police ni image externe.
- Gros fichiers : ouvrir avec `encoding="utf-8", errors="replace"`, itérer ligne par ligne, ne jamais `read()` ni `readlines()` en entier. Compteurs et fenêtres à taille bornée (`collections.deque(maxlen=…)`, purge par horodatage).
- Regex : compiler une fois au chargement de la config (`re.compile`), refuser une regex invalide avec le chemin JSON.
- Tests : `unittest`, déterministes (pas d'heure courante ni d'aléatoire), fixtures dans `tests/fixtures/`.
- Tests rapides : la suite entière tourne en quelques secondes (vérifier avec `python3 -m unittest discover -s tests -t . --durations 5`, Python 3.12+). Aucune fixture de plus de quelques centaines de Ko dans le dépôt ; les gros volumes (benchmarks de débit) se génèrent hors du dépôt, jamais dans les tests. Un test qui dépasse une seconde doit réduire ses volumes (patcher une constante, petit échantillon).

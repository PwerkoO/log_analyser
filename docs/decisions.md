# Décisions

Une entrée par choix qui surprendrait en lisant le code. Les décisions d'origine du produit sont dans `idee.md`.

| Date | Décision | Pourquoi |
|---|---|---|
| 2026-10-28 | Bibliothèque standard seulement dans le logiciel livré | La VM est en réseau fermé, avec un contrôle strict des bibliothèques |
| 2026-10-28 | Le profil JSON ne contient aucun code | Un profil se partage et se relit sans risque ; les comportements restent testés ici |
| 2026-12-20 | Interface web locale au lieu de `tkinter` | `tkinter` dépend de bibliothèques système ; Chrome est déjà sur la VM |
| 2026-12-22 | Python 3.12.7 partout, autre version refusée par `check.py` | C'est la version de la VM : une API plus récente passerait ici et casserait là-bas |
| 2026-12-25 | Nom « Sentinelle », paquet toujours `analyseur_logs` | Renommer le paquet n'apportait rien à l'utilisateur |
| 2026-12-26 | `ruff` et `mypy` admis, développement et CI seulement | Les annotations n'étaient contrôlées par rien ; le `.pyz` ne change pas |
| 2026-12-26 | Pas de `.env` | Aucun secret : les réglages sont des options et `SENTINELLE_PROFILS` |
| 2026-12-26 | `-o` refuse le profil et les logs lus | Un rapport écrasait le profil sans rien dire |
| 2026-12-26 | Trajectoires : trop de coupures pour `max_points` raccorde la fin, avec un message | La mémoire doit rester bornée ; perdre des coupures vaut mieux que perdre la fin |
| 2026-12-26 | Nom de fichier non UTF-8 : `?` dans un CSV, nom exact dans la page | Un export doit s'ouvrir partout, et le fichier doit rester ouvrable |
| 2026-12-26 | `Analyse` et `traiter_fichier` gardent leurs nombreux paramètres | Options nommées et exclusivité contrôlée ; les regrouper toucherait tous les appelants pour peu |

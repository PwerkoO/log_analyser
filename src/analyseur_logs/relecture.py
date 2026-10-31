"""Relecture d'une entrée complète à partir de `fichier:ligne` (`search --full`).

Le tri externe ne transporte que de petites valeurs : pour voir la pile d'appels d'un résultat, on
relit le fichier à la ligne trouvée, uniquement pour les résultats affichés (rien de plus en mémoire
ni sur disque pendant l'analyse).

Pour ne pas relire un fichier depuis son début à chaque résultat, `Relecteur` construit, au premier
besoin et par fichier, un index de points de reprise tous les `TAILLE_BLOC` octets (numéro de ligne,
position en octets) : une passe binaire à la vitesse du disque, quelques milliers de points même pour
un fichier de plusieurs Go. Si l'encodage du profil n'écrit pas `\n` sur un seul octet (UTF-16...), on
relit depuis le début du fichier.

Une entrée = la ligne demandée (qui doit toujours commencer une entrée, sinon le fichier a changé) et
ses lignes de suite, jusqu'au début de l'entrée suivante ou `max_entry_lines` lignes, comme le parser.
"""
import bisect
import io
import os
from typing import Dict, List, Tuple

from analyseur_logs.config import Profil
from analyseur_logs.parser import ErreurLecture, ligne_bornee

TAILLE_BLOC = 1024 * 1024      # un point de reprise par mégaoctet lu


class Relecteur:
    def __init__(self, profil: Profil) -> None:
        self.profil = profil
        self._indexes = {}  # type: Dict[str, Tuple[List[int], List[int]]]   # chemin -> (lignes, octets) des points
        self._indexable = "\n".encode(profil.encoding) == b"\n"

    def entree(self, chemin: str, lineno: int) -> Tuple[List[str], bool]:
        """(lignes de l'entrée qui commence à `lineno`, tronquée) ; `ErreurLecture` si le fichier a changé."""
        premiere, octets = self._point_de_reprise(chemin, lineno)
        # après la ligne 1 on est au milieu du fichier : plus de BOM à retirer
        encodage = self.profil.encodage_lecture if octets == 0 else self.profil.encoding
        try:
            with open(chemin, "rb") as f:
                f.seek(octets)
                texte = io.TextIOWrapper(f, encoding=encodage, errors="replace", newline="\n")
                return self._lire(texte, chemin, lineno, lineno - premiere)
        except OSError as e:
            raise ErreurLecture(chemin, "relecture impossible : %s" % (e.strerror or e))

    def _lire(self, texte: io.TextIOWrapper, chemin: str, lineno: int, a_sauter: int) -> Tuple[List[str], bool]:
        match, maximum = self.profil.start_line.match, self.profil.max_entry_lines
        max_ligne, max_caracteres = self.profil.max_line_length, self.profil.max_entry_length
        lignes = []  # type: List[str]
        courante = taille = 0
        tronquee = False   # mêmes coupes que le parser, pour que --full montre l'entrée de la recherche
        while True:
            lue = ligne_bornee(texte, max_ligne)
            if lue is None:
                break
            ligne, coupee = lue
            if courante < a_sauter:
                courante += 1
                continue
            if not lignes:
                if match(ligne) is None:
                    raise ErreurLecture(chemin, "la ligne %d n'est plus le début d'une entrée : le fichier a changé "
                                        "depuis la recherche" % lineno)
                lignes.append(ligne)
                taille = len(ligne)
                tronquee = coupee
            elif match(ligne) is not None:
                return lignes, tronquee
            elif len(lignes) < maximum and taille + len(ligne) <= max_caracteres:
                lignes.append(ligne)
                taille += len(ligne)
                tronquee = tronquee or coupee
            else:
                return lignes, True   # suite au-delà de max_entry_lines ou max_entry_length : tronquée
        if not lignes:
            raise ErreurLecture(chemin, "la ligne %d n'existe plus : le fichier a changé depuis la recherche" % lineno)
        return lignes, tronquee

    def _point_de_reprise(self, chemin: str, lineno: int) -> Tuple[int, int]:
        """(numéro de ligne, position en octets) du dernier point de reprise au plus égal à `lineno`."""
        if not self._indexable:
            return 1, 0
        index = self._indexes.get(chemin)
        if index is None:
            index = self._indexes[chemin] = self._construire_index(chemin)
        lignes, octets = index
        k = bisect.bisect_right(lignes, lineno) - 1
        return lignes[k], octets[k]

    @staticmethod
    def _construire_index(chemin: str) -> Tuple[List[int], List[int]]:
        lignes, octets = [1], [0]
        lu = compte = 0   # octets déjà lus ; sauts de ligne déjà vus
        try:
            with open(chemin, "rb") as f:
                while True:
                    bloc = f.read(TAILLE_BLOC)
                    if not bloc:
                        break
                    dernier = bloc.rfind(b"\n")
                    if dernier >= 0:   # point de reprise juste après le dernier saut de ligne du bloc
                        compte += bloc.count(b"\n")
                        lignes.append(compte + 1)
                        octets.append(lu + dernier + 1)
                    lu += len(bloc)   # rien n'est concaténé : une ligne géante ne grossit pas la mémoire
        except OSError as e:
            raise ErreurLecture(chemin, "relecture impossible : %s" % (e.strerror or e))
        return lignes, octets

"""Statistiques en une passe, à mémoire bornée et fusionnables d'un fichier à l'autre.

Un comptage ne dépend pas de l'ordre des entrées : `stats` n'utilise donc ni le tri externe ni
les événements. Chaque fichier remplit son propre `Agregat` ; les agrégats se fusionnent
(`Agregat.fusionner`) **dans l'ordre des numéros de fichier**, ce qui donne le même résultat en
séquentiel et en parallèle. Toutes les classes sont de simples objets de module (picklables).

- `Frequences` : compteurs exacts jusqu'à `max_keys` valeurs distinctes, puis algorithme de
  Misra-Gries (les valeurs de fréquence > n/(max_keys+1) restent présentes ; chaque compte est
  un minorant à `erreur_max` près).
- `Resume` : n, min, max et somme exacts ; percentiles par histogramme logarithmique
  (erreur relative ≤ 1 %), sans hasard, fusion exacte.
- `Serie` : cases de temps alignées sur 1970 (heure naïve, pas de fuseau), au plus `max_buckets`.
"""
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation, Profil, ParamStats, valider_selection, valider_stats
from analyseur_logs.moteur import Sortie
from analyseur_logs.parser import LONGUEUR_EXTRAIT, Entree, Statistiques
from analyseur_logs.recherche import DemandeRecherche, predicat_de_selection
from analyseur_logs.windows import microsecondes_de

PERCENTILES = (50, 90, 95, 99)
_GAMMA = 1.01 / 0.99                  # rapport de deux bornes de cases voisines : erreur relative ≤ 1 %
_LOG_GAMMA = math.log(_GAMMA)
MAX_CASES_REMPLIES = 2000             # au-delà, la série n'est pas complétée par des zéros


class Frequences:
    """Comptage des valeurs d'un champ (str ou int) avec mémoire bornée."""

    def __init__(self, max_keys: int) -> None:
        self.max_keys = max_keys
        self.compteurs = {}  # type: Dict[Any, int]
        self.sans_valeur = 0       # entrées où le champ est absent ou invalide
        self.total = 0             # entrées avec une valeur
        self.erreur_max = 0        # chaque compte est un minorant, à `erreur_max` près
        self.approx = False        # le plafond a été atteint : plus de garantie d'exactitude

    def ajouter(self, valeur: Any) -> None:
        if valeur is None:
            self.sans_valeur += 1
            return
        self.total += 1
        compteurs = self.compteurs
        if valeur in compteurs:
            compteurs[valeur] += 1
        elif len(compteurs) < self.max_keys:
            compteurs[valeur] = 1
        else:   # table pleine : la nouvelle valeur et un exemplaire de chaque valeur gardée s'annulent
            self.approx = True
            self.erreur_max += 1
            self.compteurs = {k: n - 1 for k, n in compteurs.items() if n > 1}

    def distinctes(self) -> int:
        """Nombre de valeurs gardées (le nombre de valeurs distinctes si le comptage est exact)."""
        return len(self.compteurs)

    def top(self, n: int) -> List[Tuple[Any, int]]:
        """Les `n` valeurs les plus fréquentes : par compte décroissant, puis par valeur (déterministe)."""
        return sorted(self.compteurs.items(), key=lambda kv: (-kv[1], kv[0]))[:n]

    def fusionner(self, autre: "Frequences") -> None:
        """Ajoute `autre` (Agarwal et al. : somme, puis retrait du (k+1)-ième compte si trop de clés)."""
        self.sans_valeur += autre.sans_valeur
        self.total += autre.total
        self.erreur_max += autre.erreur_max
        self.approx = self.approx or autre.approx
        compteurs = self.compteurs
        for k, n in autre.compteurs.items():
            compteurs[k] = compteurs.get(k, 0) + n
        if len(compteurs) > self.max_keys:
            seuil = sorted(compteurs.values(), reverse=True)[self.max_keys]
            self.approx = True
            self.erreur_max += seuil
            self.compteurs = {k: n - seuil for k, n in compteurs.items() if n > seuil}


class Resume:
    """n, min, max, somme exacts d'un champ numérique ; percentiles approchés à 1 % près."""

    def __init__(self) -> None:
        self.n = 0
        self.sans_valeur = 0
        self.minimum = None  # type: Optional[float]
        self.maximum = None  # type: Optional[float]
        self.somme = 0  # type: Any            # int exact pour un champ int
        self.zeros = 0
        self._positifs = {}  # type: Dict[int, int]
        self._negatifs = {}  # type: Dict[int, int]

    def ajouter(self, valeur: Any) -> None:
        if valeur is None or (isinstance(valeur, float) and not math.isfinite(valeur)):
            self.sans_valeur += 1
            return
        self.n += 1
        self.somme += valeur
        if self.minimum is None or valeur < self.minimum:
            self.minimum = valeur
        if self.maximum is None or valeur > self.maximum:
            self.maximum = valeur
        if valeur > 0:
            case, cases = math.ceil(math.log(valeur) / _LOG_GAMMA), self._positifs
        elif valeur < 0:
            case, cases = math.ceil(math.log(-valeur) / _LOG_GAMMA), self._negatifs
        else:
            self.zeros += 1
            return
        cases[case] = cases.get(case, 0) + 1

    def moyenne(self) -> Optional[float]:
        return self.somme / self.n if self.n else None

    def percentile(self, q: float) -> Optional[float]:
        """Valeur du rang « nearest-rank » `q` % ; représentant de la case, ramené dans [min, max]."""
        if not self.n:
            return None
        rang = max(1, math.ceil(q / 100.0 * self.n))
        if rang <= 1:   # le plus petit et le plus grand sont connus exactement
            return self.minimum
        if rang >= self.n:
            return self.maximum
        cumul = 0
        trouve = None  # type: Optional[float]
        for case in sorted(self._negatifs, reverse=True):   # le plus négatif = la plus grande magnitude
            cumul += self._negatifs[case]
            if cumul >= rang:
                trouve = -self._representant(case)
                break
        if trouve is None:
            cumul += self.zeros
            if cumul >= rang:
                trouve = 0.0
        if trouve is None:
            for case in sorted(self._positifs):
                cumul += self._positifs[case]
                if cumul >= rang:
                    trouve = self._representant(case)
                    break
        assert trouve is not None and self.minimum is not None and self.maximum is not None
        return min(max(trouve, self.minimum), self.maximum)

    @staticmethod
    def _representant(case: int) -> float:
        return 2.0 * math.exp(case * _LOG_GAMMA) / (_GAMMA + 1.0)

    def fusionner(self, autre: "Resume") -> None:
        self.n += autre.n
        self.sans_valeur += autre.sans_valeur
        self.somme += autre.somme
        self.zeros += autre.zeros
        if autre.minimum is not None and (self.minimum is None or autre.minimum < self.minimum):
            self.minimum = autre.minimum
        if autre.maximum is not None and (self.maximum is None or autre.maximum > self.maximum):
            self.maximum = autre.maximum
        for propres, venues in ((self._positifs, autre._positifs), (self._negatifs, autre._negatifs)):
            for case, n in venues.items():
                propres[case] = propres.get(case, 0) + n


class Serie:
    """Nombre d'entrées par case de temps (`pas` en microsecondes, alignée sur 1970)."""

    def __init__(self, pas: int, max_buckets: int) -> None:
        self.pas = pas
        self.max_buckets = max_buckets
        self.cases = {}  # type: Dict[int, int]     # début de case (µs) -> nombre d'entrées
        self.hors_plafond = 0                        # entrées de nouvelles cases refusées par le plafond

    def ajouter(self, t: int) -> None:
        debut = t // self.pas * self.pas
        cases = self.cases
        if debut in cases:
            cases[debut] += 1
        elif len(cases) < self.max_buckets:
            cases[debut] = 1
        else:
            self.hors_plafond += 1

    def fusionner(self, autre: "Serie") -> None:
        self.hors_plafond += autre.hors_plafond
        cases = self.cases
        for debut in sorted(autre.cases):
            n = autre.cases[debut]
            if debut in cases:
                cases[debut] += n
            elif len(cases) < self.max_buckets:
                cases[debut] = n
            else:
                self.hors_plafond += n

    def lignes(self) -> Tuple[List[Tuple[int, int]], bool]:
        """(cases triées, complétée) : les trous sont remplis de zéros si l'intervalle tient dans
        `MAX_CASES_REMPLIES` cases, sinon la série reste creuse (une date aberrante ne fait pas
        exploser l'affichage)."""
        if not self.cases:
            return [], True
        premier, dernier = min(self.cases), max(self.cases)
        if (dernier - premier) // self.pas + 1 > MAX_CASES_REMPLIES:
            return sorted(self.cases.items()), False
        return [(d, self.cases.get(d, 0)) for d in range(premier, dernier + 1, self.pas)], True


class Agregat:
    """Tout ce que `stats` calcule pour un fichier, ou pour un ensemble de fichiers une fois fusionné."""

    def __init__(self, count_by: Tuple[str, ...], summary: Tuple[str, ...], pas: Optional[int],
                 max_keys: int, max_buckets: int) -> None:
        self.entrees = 0              # entrées retenues par le critère (et la période)
        self.sans_date = 0            # retenues, mais sans date valide (hors série ; exclues si période)
        self.frequences = {nom: Frequences(max_keys) for nom in count_by}  # type: Dict[str, Frequences]
        self.resumes = {nom: Resume() for nom in summary}  # type: Dict[str, Resume]
        self.serie = Serie(pas, max_buckets) if pas is not None else None  # type: Optional[Serie]

    def fusionner(self, autre: "Agregat") -> None:
        self.entrees += autre.entrees
        self.sans_date += autre.sans_date
        for nom, f in autre.frequences.items():
            self.frequences[nom].fusionner(f)
        for nom, r in autre.resumes.items():
            self.resumes[nom].fusionner(r)
        if self.serie is not None and autre.serie is not None:
            self.serie.fusionner(autre.serie)


# ------------------------------------------------------------------ collecte (côté moteur)

@dataclass(frozen=True)
class DemandeStats:
    """Demande brute de `stats` (CLI ou interface) : données simples, picklables (recompilées par processus)."""
    critere: DemandeRecherche = field(default_factory=DemandeRecherche)   # match, regles, depuis, jusqua
    parametres: Dict[str, Any] = field(default_factory=dict)             # clés de config.CLES_STATS (facultatives)


class CalculStats:
    """Demande compilée contre un profil : un objet par processus, un `Agregat` neuf par fichier."""

    def __init__(self, profil: Profil, demande: DemandeStats) -> None:
        critere = demande.critere
        if (critere.depuis is not None or critere.jusqua is not None) and profil.timestamp_field is None:
            raise ErreurConfig("stats", [ErreurValidation(
                "(profil)", "une période (--from, --to) exige un timestamp_field dans le profil")])
        self.profil = profil
        self.params = valider_stats(profil, demande.parametres, "stats")   # type: ParamStats
        self.selection = valider_selection(profil, critere.donnees(), "stats")
        self.predicat = predicat_de_selection(self.selection)
        self.depuis, self.jusqua = critere.depuis, critere.jusqua
        self.pas = microsecondes_de(self.params.by) if self.params.by is not None else None
        self.types = {nom: profil.champs[nom].type.nom for nom in self.params.count_by + self.params.summary}

    def nouvel_agregat(self) -> Agregat:
        p = self.params
        return Agregat(p.count_by, p.summary, self.pas, p.max_keys, p.max_buckets)

    def collecte(self, agregat: Agregat) -> Callable[..., Callable[[Entree], bool]]:
        """Collecte à passer à `moteur.Moteur` (paramètre `collecte`), qui remplit `agregat`."""
        def fabrique(stats: Statistiques, sortie: Sortie, fichier: int,
                     temps: Callable[[Entree], int]) -> Callable[[Entree], bool]:
            return self._etape(agregat, temps)
        return fabrique

    def _etape(self, agregat: Agregat, temps: Callable[[Entree], int]) -> Callable[[Entree], bool]:
        predicat, depuis, jusqua = self.predicat, self.depuis, self.jusqua
        bornee = depuis is not None or jusqua is not None
        serie = agregat.serie
        frequences = tuple([(agregat.frequences[nom].ajouter, _lecteur_cle(nom, self.types[nom]))
                            for nom in self.params.count_by])
        resumes = tuple([(agregat.resumes[nom].ajouter, nom) for nom in self.params.summary])

        def collecter(e: Entree) -> bool:
            if predicat is not None and not predicat(e):
                return False
            if e.horodatage is None:
                agregat.sans_date += 1
                if bornee:
                    return False   # impossible à placer dans la période
            else:
                t = temps(e)
                if bornee and ((depuis is not None and t < depuis) or (jusqua is not None and t >= jusqua)):
                    return False
                if serie is not None:
                    serie.ajouter(t)
            agregat.entrees += 1
            champs = e.champs
            for ajouter, lire in frequences:
                ajouter(lire(champs))
            for ajouter, nom in resumes:
                ajouter(champs.get(nom))
            return False   # une statistique ne compte pas comme une sélection de règle
        return collecter


def _lecteur_cle(nom: str, type_: str) -> Callable[[Dict[str, Any]], Any]:
    """Valeur d'un champ comptée par valeur : texte tronqué à `LONGUEUR_EXTRAIT`, entier tel quel."""
    if type_ == "str":
        def texte(champs: Dict[str, Any]) -> Any:
            v = champs.get(nom)
            return None if v is None else v[:LONGUEUR_EXTRAIT]
        return texte
    return lambda champs: champs.get(nom)

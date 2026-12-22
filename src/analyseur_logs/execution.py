"""Exécution de règles (commande `run`) : phase de lecture, par fichier.

`run` exécute des règles du profil sans que l'utilisateur ait à distinguer règles d'entrée (comme
`search --rule`) et règles de fenêtre ou de séquence (comme `anomalies`). Une seule lecture produit :
  - pour chaque règle d'entrée choisie, un événement `(t, fichier, ligne, index de la règle, 0, valeurs)`
    par entrée retenue, sur le modèle de `recherche` ;
  - pour chaque fenêtre ou séquence choisie, les événements habituels du moteur.
L'index d'une règle d'entrée est le sien (`RegleEntree.index`) : aucune autre source ne l'émet, le
`Detecteur` l'ignore, et le tri `(t, fichier, ligne, règle)` reste sans ambiguïté.

Une entrée est « retenue » comme le moteur l'a évaluée : la règle sélectionne l'entrée (`Moteur` appelle
l'observateur à cet endroit) et les champs affichés sont lus en fin de pipeline, après toutes les règles.
Contrairement à `search --rule`, la condition n'est donc pas réévaluée à la fin : les deux ne diffèrent
que si le `match` d'une règle utilise un champ extrait par une règle placée après elle.

Mémoire : un compteur par règle et par fichier (`Retenues`, fusionnable dans l'ordre des fichiers).
Ce module ne dépend ni de `ordre` ni de `anomalies` (c'est `ordre` qui l'importe).
"""
from dataclasses import dataclass
from typing import Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation, Profil, RegleEntree, suggestion_proche
from analyseur_logs.moteur import Evenement, FiltreMulti, Observateurs, Sortie
from analyseur_logs.parser import Entree, Statistiques
from analyseur_logs.recherche import DemandeRecherche, Limiteur, Recherche

SOURCE = "run"


# ------------------------------------------------------------------ demande

@dataclass(frozen=True)
class DemandeExecution:
    """Ce qu'on demande à `run` ; que des données (envoyée aux processus de lecture)."""
    regles: Tuple[str, ...]                 # noms validés (voir `regles_voulues`), dans l'ordre des sections
    champs: Tuple[str, ...] = ()            # champs affichés pour les règles d'entrée ; vide : préréglage du profil
    depuis: Optional[int] = None            # µs, inclus
    jusqua: Optional[int] = None            # µs, exclu
    compter: bool = False                   # seuls les nombres comptent : aucun événement d'entrée n'est produit
    limite: Optional[int] = None            # résultats listés au plus par règle d'entrée : chaque fichier ne garde que
                                            # les `limite` plus anciens (les totaux restent exacts)


def regles_voulues(profil: Profil, noms: Optional[Sequence[str]], source: str = SOURCE,
                   option: str = "--rule") -> Tuple[str, ...]:
    """Règles à exécuter : celles de `--rule` (sans doublon, dans l'ordre donné), sinon toutes, dans l'ordre du profil.

    Lève `ErreurConfig` pour une règle inconnue (avec une suggestion) ou un profil sans règle. `option` nomme le
    réglage dans les erreurs (`--rule[1]` en CLI, comme `regles_anomalies` et `controles_voulus`).
    """
    existantes = [r.name for r in profil.rules]
    if not existantes:
        raise ErreurConfig(source, [ErreurValidation("(profil)", "aucune règle dans ce profil")])
    if not noms:
        return tuple(existantes)
    erreurs = []  # type: List[ErreurValidation]
    for j, nom in enumerate(noms):
        if nom not in existantes:
            erreurs.append(ErreurValidation("%s[%d]" % (option, j), "règle inconnue « %s »%s ; règles du profil : %s"
                                            % (nom, suggestion_proche(nom, existantes), ", ".join(existantes))))
    if erreurs:
        raise ErreurConfig(source, erreurs)
    return tuple(dict.fromkeys(noms))


# ------------------------------------------------------------------ constats par fichier

class Retenues:
    """Entrées retenues par règle d'entrée pour un fichier ; fusionnables dans l'ordre des fichiers."""

    def __init__(self, noms: Sequence[str]) -> None:
        self.par_regle = {nom: 0 for nom in noms}    # type: Dict[str, int]   # retenues, date valide et dans la période
        self.sans_date = {nom: 0 for nom in noms}    # type: Dict[str, int]   # retenues mais sans date valide (non listées)

    def fusionner(self, autre: "Retenues") -> None:
        for nom, n in autre.par_regle.items():
            self.par_regle[nom] += n
        for nom, n in autre.sans_date.items():
            self.sans_date[nom] += n


# ------------------------------------------------------------------ calcul par processus

class CalculExecution:
    """Règles choisies d'un profil, prêtes à être appliquées ; reconstruit dans chaque processus."""

    def __init__(self, profil: Profil, demande: DemandeExecution) -> None:
        self.profil = profil
        self.demande = demande
        choisies = set(demande.regles)
        inconnues = sorted(choisies - set(r.name for r in profil.rules))
        if inconnues:
            raise ValueError("règle inconnue : %s" % ", ".join(inconnues))
        self.regles_entree = tuple(r for r in profil.rules
                                   if isinstance(r, RegleEntree) and r.name in choisies)   # type: Tuple[RegleEntree, ...]
        self.regles_multi = tuple(r for r in profil.rules
                                  if not isinstance(r, RegleEntree) and r.name in choisies)
        # la recherche valide les champs affichés et l'horodatage (ErreurConfig) ; ses lecteurs servent ici
        self.recherche = Recherche(profil, DemandeRecherche(champs=demande.champs, depuis=demande.depuis,
                                                            jusqua=demande.jusqua))
        self.champs = self.recherche.champs
        self.types = self.recherche.types

    def indices_multi(self) -> FrozenSet[int]:
        return frozenset(r.index for r in self.regles_multi)

    def filtre(self) -> FiltreMulti:
        """Seules les fenêtres et séquences choisies produisent des événements."""
        return FiltreMulti(self.indices_multi(), self.demande.depuis, self.demande.jusqua)

    def nouvelles_retenues(self) -> Retenues:
        return Retenues([r.name for r in self.regles_entree])

    def brancher(self, retenues: Retenues, capacite: Optional[int] = None
                 ) -> Tuple[Observateurs, Callable[..., Callable[[Entree], bool]], Callable[[], List[Evenement]]]:
        """(observateurs, étape de collecte, vidage) d'un fichier ; les deux premiers partagent la liste des règles
        qui ont retenu l'entrée courante. Sans règle d'entrée choisie : ({}, étape qui ne fait rien, vidage vide).

        Avec `limite` (qui tient dans `capacite`, le tampon de tri), chaque règle d'entrée garde ses `limite` plus
        anciens événements en mémoire (`Limiteur`) : ni tri ni disque pour le reste. L'appelant ajoute à son tri les
        événements rendus par le vidage, à la fin du fichier."""
        marques = []  # type: List[RegleEntree]
        observateurs = {}  # type: Observateurs
        for regle in self.regles_entree:
            observateurs[regle.name] = self._marqueur(marques, regle)
        lecteurs = self.recherche.lecteurs()
        depuis, jusqua = self.demande.depuis, self.demande.jusqua
        borne = depuis is not None or jusqua is not None
        compter = self.demande.compter
        limite = self.demande.limite
        limiteurs = ({r.index: Limiteur(limite) for r in self.regles_entree}
                     if limite is not None and not compter and (capacite is None or limite <= capacite)
                     else {})   # type: Dict[int, Limiteur]

        def etape(stats: Statistiques, sortie: Sortie, fichier: int,
                  temps: Callable[[Entree], int]) -> Callable[[Entree], bool]:
            def collecter(e: Entree) -> bool:
                if not marques:
                    return False
                retenant = tuple(marques)
                del marques[:]
                if e.horodatage is None:
                    for regle in retenant:
                        retenues.sans_date[regle.name] += 1
                    return False
                t = temps(e)
                if borne and ((depuis is not None and t < depuis) or (jusqua is not None and t >= jusqua)):
                    return False
                valeurs = None if compter else tuple([lire(e) for lire in lecteurs])
                for regle in retenant:
                    retenues.par_regle[regle.name] += 1
                    if valeurs is not None:
                        evenement = (t, fichier, e.lineno, regle.index, 0, valeurs)
                        if limiteurs:
                            limiteurs[regle.index].ajouter(evenement)
                        else:
                            sortie(evenement)
                        stats.evenements += 1
                return False   # `run` ne compte pas comme une sélection de règle
            return collecter

        def vider() -> List[Evenement]:
            gardes = []  # type: List[Evenement]
            for limiteur in limiteurs.values():
                gardes.extend(limiteur.gardes())
            return gardes
        return observateurs, etape, vider

    @staticmethod
    def _marqueur(marques: List[RegleEntree], regle: RegleEntree) -> Callable[[Entree], None]:
        def marquer(e: Entree) -> None:
            marques.append(regle)
        return marquer


"""Trajectoires d'entités (positions x, y, z) et cônes depuis l'origine, lus dans les logs (section `trajectories`).

Une trajectoire est une exécution de règles d'entrée (`execution`) : une seule lecture, tous fichiers fusionnés et
triés par date (`ordre`), donne les entrées des règles « positions » et « cônes » avec leurs champs. Ce module ne
fait que les ranger. Rien n'est propre à un format de log : la règle et les champs viennent du profil.

Mémoire bornée :
- `Reduction` garde au plus `max_points` **points réels** par entité, quel que soit le nombre de positions : des
  cases de temps dont on garde le premier, le dernier et les extrêmes de x, y et z ; quand il y a trop de points, la
  largeur des cases double et les cases voisines fusionnent. Une coupure (silence plus long que `break_after`)
  commence un nouveau morceau, que la réduction ne fusionne pas avec le précédent. Seule exception : des morceaux
  si nombreux qu'ils dépassent `max_points` à eux seuls (`break_after` plus court que la période des positions).
  Les `max_points // 16` premiers sont gardés, la suite est raccordée en un seul et `coupures_ignorees` le dit.
- au plus `max_entities` entités et `max_cones` cônes ; le reste est compté, jamais gardé.
- réponses des cônes (`cones.results`) : seuls les cônes encore en attente sont indexés par leur id, ceux joués depuis
  moins de max(`within`, `display`) ; les plus anciens sont purgés au fil du flux trié.

Réponse d'un cône : la ligne de réponse qui porte le même id. Arrivée dans `within`, c'est son résultat ; plus tard,
tant que le cône est encore affiché (`display`), elle est rattachée mais marquée tardive ; sinon, ou si l'id n'est
celui d'aucun cône en attente, elle est orpheline (comptée). Un cône sans réponse : « rien trouvé ».
"""

from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Set, Tuple

from analyseur_logs.config import ErreurConfig, ErreurValidation, ParamTrajectoires, Profil
from analyseur_logs.execution import DemandeExecution
from analyseur_logs.moteur import Evenement
from analyseur_logs.ordre import Analyse, Bilan, Progression, Reglages, lire_sinon_avertir

SOURCE = "trajectoires"
LARGEUR_INITIALE = 1  # µs : au départ, chaque position a sa case

# Une position gardée : (t en µs, x, y, z, fichier, ligne, segment)
Point = Tuple[int, float, float, float, int, int, int]
_PREMIER, _DERNIER = 0, 1  # rôles d'un point dans sa case ; puis min et max de x (2, 3), y (4, 5), z (6, 7)


def _fusionner(a: List[Point], b: List[Point]) -> List[Point]:
    """Rôles d'une case formée de deux cases successives `a` puis `b` (même segment)."""
    res = [a[_PREMIER], b[_DERNIER]]
    for axe in range(3):
        cle = 1 + axe
        res.append(a[2 + 2 * axe] if a[2 + 2 * axe][cle] <= b[2 + 2 * axe][cle] else b[2 + 2 * axe])
        res.append(a[3 + 2 * axe] if a[3 + 2 * axe][cle] >= b[3 + 2 * axe][cle] else b[3 + 2 * axe])
    return res


def _distincts(roles: List[Point]) -> int:
    return len(set(roles))


class Reduction:
    """Positions d'une entité réduites à `max_points` points réels au plus (voir le module)."""

    def __init__(self, max_points: int, largeur: int = LARGEUR_INITIALE) -> None:
        if max_points < 8:
            raise ValueError("max_points doit valoir au moins 8 (huit rôles par case)")
        self.max_points = max_points
        self.largeur = largeur
        # une case garde au plus 8 points : ces morceaux prennent au plus la moitié de `max_points`, le reste
        # donne du détail à la fin de la trajectoire
        self.segments_max = max(1, max_points // 16)
        self.raccorde = False  # vrai : les prochaines positions vont toutes dans le dernier morceau gardé
        self._cases = []  # type: List[Tuple[int, int, List[Point]]]   # (segment, numéro de case, rôles)
        self._gardes = 0

    def ajouter(self, point: Point) -> int:
        """Ajoute une position ; les dates arrivent dans l'ordre (flux trié), les morceaux sont numérotés de 1 en 1.

        Rend le nombre de coupures que cet ajout a obligé à effacer (0, sauf une fois au plus par entité) : le
        numéro du dernier morceau est alors `segments_max`, à utiliser pour toutes les positions suivantes."""
        segment, numero = point[6], point[0] // self.largeur
        if self._cases and self._cases[-1][0] == segment and self._cases[-1][1] == numero:
            seg, num, roles = self._cases[-1]
            self._gardes -= _distincts(roles)
            roles = _fusionner(roles, [point] * 8)
            self._cases[-1] = (seg, num, roles)
            self._gardes += _distincts(roles)
        else:
            self._cases.append((segment, numero, [point] * 8))
            self._gardes += 1
        perdues = 0
        while self._gardes > self.max_points:
            if not self._doubler():  # une case par morceau, et encore trop de points
                perdues += self._raccorder()
        return perdues

    def _raccorder(self) -> int:
        """Réunit les morceaux à partir du `segments_max`-ième en un seul ; rend le nombre de coupures effacées."""
        dernier, avant = self.segments_max, len(self._cases)
        cases = self._cases[: dernier - 1]
        for _, numero, roles in self._cases[dernier - 1 :]:
            roles = [p[:6] + (dernier,) for p in roles]
            if cases and cases[-1][:2] == (dernier, numero):
                cases[-1] = (dernier, numero, _fusionner(cases[-1][2], roles))
            else:
                cases.append((dernier, numero, roles))
        self._cases = cases
        self._gardes = sum(_distincts(roles) for _, _, roles in cases)
        self.raccorde = True
        return avant - dernier

    def _doubler(self) -> bool:
        """Double la largeur des cases (autant de fois qu'il faut) jusqu'à fusionner des cases voisines ; faux s'il
        ne reste qu'une case par segment (plus rien à fusionner)."""
        segments = len(set(segment for segment, _, _ in self._cases))
        while len(self._cases) > segments:
            self.largeur *= 2
            nouvelles = []  # type: List[Tuple[int, int, List[Point]]]
            for segment, numero, roles in self._cases:
                numero //= 2
                if nouvelles and nouvelles[-1][0] == segment and nouvelles[-1][1] == numero:
                    nouvelles[-1] = (segment, numero, _fusionner(nouvelles[-1][2], roles))
                else:
                    nouvelles.append((segment, numero, roles))
            if len(nouvelles) < len(self._cases):
                self._cases = nouvelles
                self._gardes = sum(_distincts(roles) for _, _, roles in nouvelles)
                return True
            self._cases = nouvelles  # numéros divisés par deux, aucune fusion : on double encore
        return False

    @property
    def gardes(self) -> int:
        return self._gardes

    def points(self) -> List[Point]:
        """Points gardés, dans l'ordre (date, fichier, ligne)."""
        res = []  # type: List[Point]
        for _, _, roles in self._cases:
            res.extend(sorted(set(roles), key=lambda p: (p[0], p[4], p[5])))
        return res


# ------------------------------------------------------------------ scène


@dataclass
class Entite:
    nom: str
    reduction: Reduction
    positions: int = 0  # positions lues (avant réduction)
    segments: int = 0  # morceaux de trajectoire séparés par une coupure
    debut: int = 0  # µs
    fin: int = 0
    portee: float = 0.0  # plus grande distance horizontale à l'origine
    dernier: Optional[int] = None  # µs de la dernière position


@dataclass(frozen=True)
class Cone:
    t: int
    type: Optional[str]
    az1: float
    az2: float
    el1: float
    el2: float
    fichier: int
    ligne: int
    id: Optional[str] = None  # None : le cône n'a pas d'id (aucune réponse ne s'y rattache)
    resultat: Optional[str] = None  # valeur de la réponse ; None : pas de réponse
    delai: Optional[int] = None  # µs entre le cône et sa réponse
    tardive: bool = False  # réponse arrivée après `within`


@dataclass
class Scene:
    unite: str
    fichiers: Tuple[str, ...]
    entites: List[Entite]
    cones: List[Cone]
    portee_cones: Optional[float]
    affichage_cones: Optional[float]  # secondes
    types_cones: List[Tuple[str, str, Optional[str]]]  # (valeur, libellé, couleur) : ceux du profil, puis les autres
    positions_incompletes: int = 0  # coordonnée ou identifiant absent ou invalide
    entites_ignorees: int = 0  # au-delà de max_entities
    positions_ignorees: int = 0  # positions de ces entités
    coupures_ignorees: int = 0  # silences qui ne coupent plus : trop de morceaux pour max_points
    cones_incomplets: int = 0
    cones_ignores: int = 0  # au-delà de max_cones
    fenetre_resultats: Optional[float] = None  # secondes ; None : pas de section `results`
    valeurs_resultats: List[Tuple[str, str, Optional[str]]] = field(default_factory=list)  # comme types_cones
    sans_reponse: Tuple[str, Optional[str]] = ("", None)  # libellé et couleur de « pas de réponse »
    reponses: int = 0  # réponses rattachées à un cône
    reponses_tardives: int = 0
    reponses_orphelines: int = 0  # id d'aucun cône en attente (ou cône déjà répondu)
    reponses_incompletes: int = 0  # id ou valeur absent ou invalide
    debut: Optional[int] = None
    fin: Optional[int] = None
    complet: bool = True


class Collecteur:
    """Range le flux trié des événements des deux règles dans une `Scene`."""

    def __init__(
        self,
        param: ParamTrajectoires,
        index_positions: int,
        index_cones: Optional[int],
        champs: Sequence[str],
        fichiers: Tuple[str, ...],
        index_resultats: Optional[int] = None,
    ) -> None:
        self.param = param
        self.index_positions = index_positions
        self.index_cones = index_cones
        self.index_resultats = index_resultats
        rang = {nom: i for i, nom in enumerate(champs)}
        p = param.positions
        self._pos = (tuple(rang[n] for n in p.entite), rang[p.x], rang[p.y], rang[p.z] if p.z is not None else None)
        self._separateur = p.separateur
        c = param.cones
        self._cone = (
            None
            if c is None
            else (
                rang[c.type] if c.type is not None else None,
                rang[c.azimut_debut],
                rang[c.azimut_fin],
                rang[c.elevation_debut],
                rang[c.elevation_fin],
            )
        )
        self._coupure = int(p.coupure.total_seconds() * 1000000) if p.coupure is not None else None
        self._entites = {}  # type: Dict[str, Entite]
        self._ignorees = set()  # type: Set[str]
        self.scene = Scene(
            param.unite,
            fichiers,
            [],
            [],
            c.portee if c is not None else None,
            c.affichage.total_seconds() if c is not None else None,
            [(ty.cle, ty.libelle, ty.couleur) for ty in c.types] if c is not None else [],
        )
        self._types_vus = set(ty.cle for ty in c.types) if c is not None else set()  # type: Set[str]
        self._i_id = rang[c.id] if c is not None and c.id is not None else None
        r = c.resultats if c is not None else None
        self._res = None if r is None else (rang[r.id], rang[r.valeur])
        self._fenetre = int(r.fenetre.total_seconds() * 1000000) if r is not None else 0
        self._garde = (
            max(self._fenetre, int(c.affichage.total_seconds() * 1000000)) if c is not None and r is not None else 0
        )
        self._en_attente = {}  # type: Dict[str, int]                # id -> indice du cône dans scene.cones
        self._file = deque()  # type: Deque[Tuple[int, str, int]]    # (t, id, indice), dans l'ordre du flux
        self.scene.valeurs_resultats = [(v.cle, v.libelle, v.couleur) for v in r.valeurs] if r is not None else []
        self._valeurs_vues = set(v.cle for v in r.valeurs) if r is not None else set()  # type: Set[str]
        if r is not None:
            self.scene.fenetre_resultats = r.fenetre.total_seconds()
            self.scene.sans_reponse = (r.aucun.libelle, r.aucun.couleur)

    def ajouter(self, evenement: Evenement) -> None:
        t, fichier, ligne, regle, _, valeurs = evenement
        s = self.scene
        s.debut = t if s.debut is None else s.debut
        s.fin = t
        if regle == self.index_positions:
            self._position(t, fichier, ligne, valeurs)
        if self._res is not None:
            self._purger(t)
        if regle == self.index_cones:
            self._cone_lu(t, fichier, ligne, valeurs)
        if regle == self.index_resultats:
            self._reponse(t, valeurs)

    def _position(self, t: int, fichier: int, ligne: int, valeurs: Tuple[Any, ...]) -> None:
        i_ent, i_x, i_y, i_z = self._pos
        idents, x, y = [valeurs[i] for i in i_ent], valeurs[i_x], valeurs[i_y]
        z = valeurs[i_z] if i_z is not None else 0.0
        if None in idents or x is None or y is None or z is None:
            self.scene.positions_incompletes += 1
            return
        nom = self._separateur.join(str(v) for v in idents)
        entite = self._entites.get(nom)
        if entite is None:
            if nom in self._ignorees or len(self._entites) >= self.param.max_entites:
                if nom not in self._ignorees:
                    self._ignorees.add(nom)
                    self.scene.entites_ignorees += 1
                self.scene.positions_ignorees += 1
                return
            entite = self._entites[nom] = Entite(nom, Reduction(self.param.max_points), debut=t)
            self.scene.entites.append(entite)
        if entite.dernier is None or (self._coupure is not None and t - entite.dernier > self._coupure):
            if entite.reduction.raccorde:
                self.scene.coupures_ignorees += 1
            else:
                entite.segments += 1
        perdues = entite.reduction.ajouter((t, float(x), float(y), float(z), fichier, ligne, entite.segments))
        entite.segments -= perdues
        self.scene.coupures_ignorees += perdues
        entite.positions += 1
        entite.fin = entite.dernier = t
        distance = (float(x) ** 2 + float(y) ** 2) ** 0.5
        if distance > entite.portee:
            entite.portee = distance

    def _cone_lu(self, t: int, fichier: int, ligne: int, valeurs: Tuple[Any, ...]) -> None:
        if self._cone is None:
            return
        i_type, i_a1, i_a2, i_e1, i_e2 = self._cone
        angles = [valeurs[i] for i in (i_a1, i_a2, i_e1, i_e2)]
        type_ = valeurs[i_type] if i_type is not None else None
        if any(a is None for a in angles) or (i_type is not None and type_ is None):
            self.scene.cones_incomplets += 1
            return
        if len(self.scene.cones) >= self.param.max_cones:
            self.scene.cones_ignores += 1
            return
        cle = str(type_) if type_ is not None else None
        if cle is not None and cle not in self._types_vus:
            self._types_vus.add(cle)
            self.scene.types_cones.append((cle, cle, None))
        a1, a2, e1, e2 = (float(a) for a in angles)
        ident = valeurs[self._i_id] if self._i_id is not None else None
        ident = str(ident) if ident is not None else None
        self.scene.cones.append(Cone(t, cle, a1, a2, e1, e2, fichier, ligne, ident))
        if ident is not None and self._res is not None:
            self._en_attente[ident] = len(self.scene.cones) - 1  # un id réutilisé : le cône le plus récent
            self._file.append((t, ident, len(self.scene.cones) - 1))

    def _purger(self, t: int) -> None:
        """Oublie les cônes joués depuis plus longtemps que la garde : une réponse plus tardive sera orpheline."""
        while self._file and t - self._file[0][0] > self._garde:
            _, ident, indice = self._file.popleft()
            if self._en_attente.get(ident) == indice:
                del self._en_attente[ident]

    def _reponse(self, t: int, valeurs: Tuple[Any, ...]) -> None:
        i_id, i_val = self._res  # type: ignore[misc]
        ident, valeur = valeurs[i_id], valeurs[i_val]
        s = self.scene
        if valeur is None and self.index_resultats == self.index_cones:
            return  # règle partagée : une ligne de cône sans valeur n'est pas une réponse
        if ident is None or valeur is None:
            s.reponses_incompletes += 1
            return
        indice = self._en_attente.pop(str(ident), None)
        if indice is None:
            s.reponses_orphelines += 1
            return
        cle = str(valeur)
        if cle not in self._valeurs_vues:
            self._valeurs_vues.add(cle)
            s.valeurs_resultats.append((cle, cle, None))
        cone = s.cones[indice]
        delai = t - cone.t
        tardive = delai > self._fenetre
        s.cones[indice] = replace(cone, resultat=cle, delai=delai, tardive=tardive)
        s.reponses += 1
        s.reponses_tardives += tardive


def parametres(profil: Profil) -> ParamTrajectoires:
    if profil.trajectoires is None:
        raise ErreurConfig(
            SOURCE,
            [
                ErreurValidation(
                    "(profil)", "ce profil n'a pas de section « trajectories » (règle et champs des positions)"
                )
            ],
        )
    return profil.trajectoires


def demande(param: ParamTrajectoires, depuis: Optional[int] = None, jusqua: Optional[int] = None) -> DemandeExecution:
    """Règles et champs à lire : ceux des positions, puis ceux des cônes et de leurs réponses (sans doublon)."""
    p, c = param.positions, param.cones
    regles = [p.regle]
    champs = list(p.entite) + [p.x, p.y] + ([p.z] if p.z is not None else [])
    if c is not None:
        regles.append(c.regle)
        champs += ([c.type] if c.type is not None else []) + [
            c.azimut_debut,
            c.azimut_fin,
            c.elevation_debut,
            c.elevation_fin,
        ]
        champs += [c.id] if c.id is not None else []
        if c.resultats is not None:
            regles.append(c.resultats.regle)
            champs += [c.resultats.id, c.resultats.valeur]
    return DemandeExecution(tuple(dict.fromkeys(regles)), tuple(dict.fromkeys(champs)), depuis, jusqua)


def analyser(
    fichiers: Sequence[str],
    texte_profil: str,
    source_profil: str,
    reglages: Reglages = Reglages(),
    depuis: Optional[int] = None,
    jusqua: Optional[int] = None,
    arret: Optional[Callable[[], bool]] = None,
    progression: Optional[Callable[[Progression], None]] = None,
    avertir: Optional[Callable[[str], None]] = None,
) -> Tuple[Scene, Bilan]:
    """Lit les fichiers et rend la scène (trajectoires réduites, cônes) et le bilan de lecture.

    Annulée (`arret`) : la scène contient ce qui a été rangé, marquée `complet = False`."""
    from analyseur_logs.config import charger_profil_texte  # le profil est relu par `Analyse` ; ici, ses paramètres

    param = parametres(charger_profil_texte(texte_profil, source_profil))
    dem = demande(param, depuis, jusqua)
    with Analyse(
        fichiers,
        texte_profil,
        source_profil,
        reglages,
        arret=arret,
        progression=progression,
        avertir=avertir,
        execution=dem,
    ) as a:
        if a.calcul_execution is None:
            raise RuntimeError("analyse créée sans exécution de règles")
        index = {r.name: r.index for r in a.profil.rules}
        cones = param.cones
        resultats = cones.resultats if cones is not None else None
        collecteur = Collecteur(
            param,
            index[param.positions.regle],
            index[cones.regle] if cones is not None else None,
            a.calcul_execution.champs,
            a.fichiers,
            index[resultats.regle] if resultats is not None else None,
        )
        bilan = lire_sinon_avertir(a, avertir)
        if bilan.complet:
            for evenement in a.evenements():
                collecteur.ajouter(evenement)
        scene = collecteur.scene
        scene.complet = bilan.complet and a.complet
        return scene, bilan

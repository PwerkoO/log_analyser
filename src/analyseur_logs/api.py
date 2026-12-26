"""API JSON de l'interface web : une requête (méthode, chemin, paramètres, corps) -> une réponse.

Aucun réseau ici (`serveur` transmet, après le contrôle du `Gardien`) et aucune logique métier : chaque
route appelle les modules du moteur (`profils`, `config`, `demandes`, `travaux`, `vues_json`).

Routes :
  GET  /api/etat                     version, travail courant
  GET  /api/profils                  profils retrouvables par leur nom (SENTINELLE_PROFILS)
  POST /api/profil                   {"profile": nom ou chemin} -> profil vérifié, ou erreurs
  GET  /api/dossier?chemin=          contenu d'un dossier (dossiers puis fichiers, taille, date)
  POST /api/fichiers                 {files, recursive} -> fichiers dépliés (taille, date), total, problèmes par ligne
  POST /api/recherche                formulaire de recherche -> travail lancé (202), ou erreurs (400), ou occupé (409)
  GET  /api/travail                  état du travail courant (progression, messages, résultat)
  POST /api/travail/annuler          demande l'arrêt du travail courant
  GET  /api/resultats?debut=&n=      une page de résultats
  GET  /api/resultats/date?quand=    rang du premier résultat à cette date ou après
  GET  /api/entree?index=            entrée complète d'un résultat, relue dans le log
  GET  /api/export.csv               tous les résultats en CSV (téléchargement)
  POST /api/trajectoires             profil, fichiers, période -> lecture des trajectoires et cônes lancée (202)
  GET  /api/scene                    scène du dernier travail de trajectoires (points réduits, cônes, types)
  GET  /api/regles?profil=           règles du profil (en clair et en JSON), texte, modifiable ou non, catalogue
  POST /api/regles/verifier          {profil, regles | texte} -> profil recomposé validé (200) ou erreurs (422)
  POST /api/regles/enregistrer       {profil, sha256, regles | texte} -> fichier réécrit, copie .bak (200),
                                     conflit (409), lecture seule (403), erreurs (422)
  POST /api/anomalies                formulaire commun + anomaly_rules, count, no_incomplete, details -> travail (202)
  GET  /api/anomalies/page?regle=&debut=&n=   une page de détections (regle vide : toutes les règles)
  GET  /api/anomalies/date?regle=&quand=      rang de la première détection terminée à cette date ou après
  GET  /api/anomalies/entree?regle=&index=&k= k-ième entrée gardée de la détection, relue dans le log
  GET  /api/anomalies/export.csv?regle=       détections en CSV (mêmes colonnes que `anomalies --format csv`)
  POST /api/preanalyse               formulaire commun + checks, details -> pré-analyse lancée (202)
  GET  /api/preanalyse/entree?fichier=&ligne=  entrée citée par un verdict, relue dans le log
  GET  /api/preanalyse/export.csv    verdicts en CSV (comme `pre-analyse --format csv`)
  GET  /api/preanalyse/rapport.html  page HTML autonome des verdicts (comme `pre-analyse --format html`)
  POST /api/exporter                 {quoi, dossier, nom?, regle?} -> export écrit dans un dossier choisi (200),
                                     jamais par-dessus un fichier existant ; quoi : recherche, anomalies,
                                     preanalyse-csv, preanalyse-html ; nom vide : nom daté
  POST /api/regles/tester            {profil, regles | texte, regle, files, recursive, from, to} -> recherche
                                     de cette seule règle avec le profil en cours d'édition, lancée (202)
"""

import dataclasses
import datetime
import io
import os
import stat
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from analyseur_logs import __version__, avertissement_python
from analyseur_logs.config import ErreurConfig, Profil, charger_profil_texte, lire_profil
from analyseur_logs.detection import decoder_detection
from analyseur_logs.edition_profil import (
    Conflit,
    ErreurEdition,
    cible_modifiable,
    depuis_editeur,
    enregistrer,
    recomposer,
)
from analyseur_logs.export_fichier import ErreurExport, ecrire_sans_ecraser, nom_horodate
from analyseur_logs.inventaire import inventorier
from analyseur_logs.demandes import (
    SOURCE_FORMULAIRE,
    formulaire_anomalies,
    formulaire_fichiers,
    formulaire_preanalyse,
    formulaire_recherche,
    lire_date,
)
from analyseur_logs.ordre import Progression, Reglages
from analyseur_logs.parser import ErreurLecture
from analyseur_logs.pagination import Cahier
from analyseur_logs.profils import avertissement_ancienne_variable, lister_profils, raison_sans_profil, resoudre_profil
from analyseur_logs.rendu_html import page_html_preanalyse
from analyseur_logs.report import (
    ecrire_csv,
    ecrire_csv_detections,
    ecrire_csv_preanalyse,
    lignes_bilan_trajectoires,
    texte_progression,
)
from analyseur_logs.config import cles_des_regles, date_a_millisecondes
from analyseur_logs.ordre import noms_fichiers_courts
from analyseur_logs.relecture import RelectureAnnulee
from analyseur_logs.travaux import (
    Occupe,
    ResultatAnomalies,
    ResultatFerme,
    ResultatPreanalyse,
    ResultatRecherche,
    ResultatTrajectoires,
    Travail,
    Travaux,
    tache_anomalies,
    tache_preanalyse,
    tache_recherche,
    tache_trajectoires,
)
from analyseur_logs.vues_json import (
    catalogue_regles,
    regles_du_texte,
    vue_entree,
    vue_page,
    vue_page_anomalies,
    vue_profil,
    vue_regle,
    vue_regles,
    vue_resultat_anomalies,
    vue_resultat_preanalyse,
    vue_resultat_recherche,
    vue_scene,
)

TAILLE_PAGE_MAX = 1000  # lignes au plus par page demandée
TAILLE_PAGE_ANOMALIES = 500  # détections au plus par page (chacune peut porter jusqu'à 100 entrées)
EXEMPLES_TEST_REGLE = 20  # entrées montrées au plus quand on teste une règle (le compte, lui, est exact)
ENTREES_DOSSIER_MAX = 5000  # éléments listés au plus par dossier (le reste est signalé)
LOT_EXPORT = 1000  # enregistrements lus du cahier à la fois pendant l'export


@dataclasses.dataclass
class Reponse:
    """Réponse JSON (`donnees`) ou flux d'octets (`flux`, téléchargement)."""

    code: int
    donnees: Any = None
    flux: Optional[Iterator[bytes]] = None
    type_contenu: str = "application/json; charset=utf-8"
    en_tetes: List[Tuple[str, str]] = dataclasses.field(default_factory=list)


def _erreurs(erreur: ErreurConfig, code: int = 400) -> Reponse:
    return Reponse(
        code,
        {
            "message": "%s : valeur incorrecte" % erreur.source if erreur.erreurs else str(erreur),
            "erreurs": [{"champ": e.chemin, "message": e.message} for e in erreur.erreurs],
            "lignes": list(erreur.lignes()),
        },
    )


def _message(code: int, texte: str) -> Reponse:
    return Reponse(code, {"message": texte, "erreurs": []})


class ErreurParametre(Exception):
    """Requête inutilisable (paramètre d'URL, résultat absent) : `code` HTTP et message pour la page."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _entier(parametres: Mapping[str, List[str]], nom: str, defaut: Optional[int], minimum: int) -> int:
    valeurs = parametres.get(nom)
    if not valeurs:
        if defaut is None:
            raise ErreurParametre(400, "paramètre « %s » manquant" % nom)
        return defaut
    try:
        valeur = int(valeurs[0])
    except ValueError:
        raise ErreurParametre(400, "paramètre « %s » : entier attendu" % nom)
    if valeur < minimum:
        raise ErreurParametre(400, "paramètre « %s » : au moins %d" % (nom, minimum))
    return valeur


class Api:
    """Routes de l'interface ; un objet par serveur. `env` : variables d'environnement (profils, dossier
    d'accueil) ; `reglages` : processus, mémoire et dossier temporaire des analyses."""

    def __init__(
        self, env: Mapping[str, str], reglages: Reglages = Reglages(), travaux: Optional[Travaux] = None
    ) -> None:
        self.env = env
        self.reglages = reglages
        self.travaux = travaux if travaux is not None else Travaux()
        self._verrou_profils = threading.Lock()  # une seule réécriture de profil à la fois (serveur multi-threads)
        self.maintenant = datetime.datetime.now  # nom des copies .bak (remplacé dans les tests)
        self._routes = {
            ("GET", "/api/etat"): self.etat,
            ("GET", "/api/profils"): self.profils,
            ("POST", "/api/profil"): self.profil,
            ("GET", "/api/dossier"): self.dossier,
            ("POST", "/api/fichiers"): self.fichiers,
            ("POST", "/api/recherche"): self.recherche,
            ("GET", "/api/travail"): self.travail,
            ("POST", "/api/travail/annuler"): self.annuler,
            ("GET", "/api/resultats"): self.resultats,
            ("GET", "/api/resultats/date"): self.resultats_date,
            ("GET", "/api/entree"): self.entree,
            ("GET", "/api/export.csv"): self.export_csv,
            ("POST", "/api/trajectoires"): self.trajectoires,
            ("GET", "/api/scene"): self.scene,
            ("POST", "/api/anomalies"): self.anomalies,
            ("GET", "/api/anomalies/page"): self.anomalies_page,
            ("GET", "/api/anomalies/date"): self.anomalies_date,
            ("GET", "/api/anomalies/entree"): self.anomalies_entree,
            ("GET", "/api/anomalies/export.csv"): self.anomalies_export,
            ("POST", "/api/preanalyse"): self.preanalyse,
            ("GET", "/api/preanalyse/entree"): self.preanalyse_entree,
            ("GET", "/api/preanalyse/export.csv"): self.preanalyse_export,
            ("GET", "/api/preanalyse/rapport.html"): self.preanalyse_rapport,
            ("POST", "/api/exporter"): self.exporter,
            ("GET", "/api/regles"): self.regles,
            ("POST", "/api/regles/verifier"): self.regles_verifier,
            ("POST", "/api/regles/enregistrer"): self.regles_enregistrer,
            ("POST", "/api/regles/tester"): self.regles_tester,
        }  # type: Dict[Tuple[str, str], Callable[..., Reponse]]

    def connait(self, chemin: str) -> bool:
        return any(c == chemin for _, c in self._routes)

    def traiter(self, methode: str, chemin: str, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        """`corps` : JSON déjà décodé (POST) ou None. 404 inconnu, 405 mauvaise méthode."""
        route = self._routes.get((methode if methode != "HEAD" else "GET", chemin))
        if route is None:
            return _message(
                405 if self.connait(chemin) else 404, "méthode non permise" if self.connait(chemin) else "introuvable"
            )
        try:
            return route(parametres, corps)
        except ErreurParametre as erreur:
            return _message(erreur.code, str(erreur))
        except (ResultatFerme, RelectureAnnulee):  # une nouvelle recherche a remplacé ce résultat
            return _message(409, "résultat remplacé par une nouvelle recherche")

    def fermer(self, attente: Optional[float] = None) -> bool:
        """Annule le travail en cours et nettoie ses fichiers (arrêt du serveur)."""
        return self.travaux.fermer(attente)

    # ------------------------------------------------------------ général

    def etat(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        travail = self.travaux.courant
        return Reponse(
            200,
            {
                "version": __version__,
                "python": ".".join(str(n) for n in sys.version_info[:3]),
                "accueil": self._accueil(),
                "avertissements": self.avertissements(),
                "travail": None if travail is None else self._etat_travail(travail),
            },
        )

    def avertissements(self) -> List[str]:
        """Ce qui gêne l'usage de l'interface (version de Python, profils introuvables par leur nom) : affiché
        au terminal au lancement et en bandeau dans la page. N'empêche jamais de démarrer."""
        messages = [
            avertissement_python(sys.version_info),
            avertissement_ancienne_variable(self.env),
            raison_sans_profil(self.env),
        ]
        return [m for m in messages if m]

    def profils(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        return Reponse(
            200,
            {
                "profils": [
                    {"nom": nom, "chemin": chemin, "masque_par": masque}
                    for nom, chemin, masque in lister_profils(self.env)
                ]
            },
        )

    def profil(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        argument = corps.get("profile") if isinstance(corps, dict) else None
        if not isinstance(argument, str) or not argument.strip():
            return Reponse(
                400,
                {
                    "message": "profil manquant",
                    "erreurs": [{"champ": "profile", "message": "choisissez un profil JSON"}],
                },
            )
        try:
            chemin = resoudre_profil(argument.strip(), self.env)
            lu = lire_profil(chemin)
            profil = charger_profil_texte(lu.texte, chemin)
        except ErreurConfig as erreur:
            return _erreurs(erreur, 422)
        return Reponse(200, vue_profil(chemin, lu.sha256, profil))

    def _accueil(self) -> str:
        return self.env.get("HOME") or os.getcwd()

    def fichiers(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        """Inventaire des lignes « Fichiers » du formulaire, pour l'accueil (rien n'est lu dans les logs)."""
        lignes = corps.get("files") if isinstance(corps, dict) else None
        recursif = corps.get("recursive", False) if isinstance(corps, dict) else False
        if not isinstance(lignes, list) or not all(isinstance(l, str) for l in lignes):
            return _message(400, "files : liste de chemins attendue")
        if not isinstance(recursif, bool):
            return _message(400, "recursive : vrai ou faux attendu")
        return Reponse(200, inventorier(lignes, recursif))

    def dossier(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        demande = (parametres.get("chemin") or [""])[0].strip() or self._accueil()
        chemin = os.path.abspath(os.path.expanduser(demande))
        try:
            noms = os.listdir(chemin)
        except FileNotFoundError:
            return _message(404, "dossier introuvable : %s" % chemin)
        except NotADirectoryError:
            return _message(400, "ce n'est pas un dossier : %s" % chemin)
        except OSError as erreur:
            return _message(403, "dossier illisible : %s (%s)" % (chemin, erreur.strerror or erreur))
        elements = []  # type: List[Dict[str, Any]]
        for nom in sorted(noms, key=lambda n: (n.lower(), n))[:ENTREES_DOSSIER_MAX]:
            complet = os.path.join(chemin, nom)
            try:
                etat = os.stat(complet)
            except OSError:
                elements.append(
                    {
                        "nom": nom,
                        "chemin": complet,
                        "dossier": False,
                        "taille": None,
                        "modifie": None,
                        "illisible": True,
                    }
                )
                continue
            elements.append(
                {
                    "nom": nom,
                    "chemin": complet,
                    "dossier": stat.S_ISDIR(etat.st_mode),
                    "taille": etat.st_size if stat.S_ISREG(etat.st_mode) else None,
                    "modifie": time.strftime("%Y-%m-%d %H:%M", time.localtime(etat.st_mtime)),
                }
            )
        elements.sort(key=lambda e: not e["dossier"])  # tri stable : dossiers d'abord, chacun par nom
        parent = os.path.dirname(chemin)
        return Reponse(
            200,
            {
                "chemin": chemin,
                "parent": parent if parent != chemin else None,
                "elements": elements,
                "tronque": len(noms) > ENTREES_DOSSIER_MAX,
                "total": len(noms),
            },
        )

    # ------------------------------------------------------------ travaux

    def recherche(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        try:
            formulaire = formulaire_recherche(corps)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        try:
            chemin = resoudre_profil(formulaire.profil, self.env)
        except ErreurConfig as erreur:  # nom de profil qu'aucun dossier ne contient
            return _profil_introuvable(erreur)
        formulaire = dataclasses.replace(formulaire, profil=chemin)
        return self._lancer("recherche", tache_recherche, formulaire)

    def _lancer(self, nature: str, tache: Callable[[Any, Reglages, Any], Any], formulaire: Any) -> Reponse:
        """Lance `tache(formulaire, reglages, ctx)` en arrière-plan : 202 et l'état du travail, ou 409 si un
        autre travail tourne."""
        reglages = self.reglages
        try:
            travail = self.travaux.lancer(nature, lambda ctx: tache(formulaire, reglages, ctx))
        except Occupe as erreur:
            return _message(409, str(erreur))
        return Reponse(202, {"travail": self._etat_travail(travail)})

    def _etat_travail(self, travail: Travail) -> Dict[str, Any]:
        etat = travail.etat()
        etat["progression_texte"], etat["pourcent"] = _texte_progression(etat["progression"], etat["ecoule"])
        resultat = travail.resultat if travail.fini.is_set() else None
        if isinstance(resultat, ResultatRecherche):
            etat["resultat"] = vue_resultat_recherche(resultat)
        elif isinstance(resultat, ResultatPreanalyse):
            etat["resultat"] = vue_resultat_preanalyse(resultat)
        elif isinstance(resultat, ResultatAnomalies):
            etat["resultat"] = vue_resultat_anomalies(resultat)
        elif isinstance(resultat, ResultatTrajectoires):
            s = resultat.scene
            etat["resultat"] = {
                "entites": len(s.entites),
                "cones": len(s.cones),
                "complet": s.complet,
                "bilan": lignes_bilan_trajectoires(s, resultat.bilan),
            }
        else:
            etat["resultat"] = None
        return etat

    def travail(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        travail = self.travaux.courant
        return Reponse(200, {"travail": None if travail is None else self._etat_travail(travail)})

    def annuler(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        return Reponse(200, {"annulation": self.travaux.annuler()})

    # ------------------------------------------------------------ anomalies

    def anomalies(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        try:
            formulaire = formulaire_anomalies(corps)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        try:
            chemin = resoudre_profil(formulaire.commun.profil, self.env)
        except ErreurConfig as erreur:
            return _profil_introuvable(erreur)
        formulaire = dataclasses.replace(formulaire, commun=dataclasses.replace(formulaire.commun, profil=chemin))
        return self._lancer("anomalies", tache_anomalies, formulaire)

    def _anomalies(self, parametres: Mapping[str, List[str]]) -> Tuple[ResultatAnomalies, Optional[str]]:
        travail = self.travaux.courant
        if travail is None or not travail.fini.is_set() or not isinstance(travail.resultat, ResultatAnomalies):
            raise ErreurParametre(409, "aucun résultat d'anomalies disponible")
        resultat = travail.resultat
        regle = (parametres.get("regle") or [""])[0].strip() or None
        if regle is not None and regle not in resultat.regles:
            raise ErreurParametre(400, "règle « %s » absente de cette analyse" % regle)
        return resultat, regle

    def anomalies_page(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat, regle = self._anomalies(parametres)
        debut = _entier(parametres, "debut", 0, 0)
        n = min(_entier(parametres, "n", 200, 1), TAILLE_PAGE_ANOMALIES)
        return Reponse(200, vue_page_anomalies(resultat, regle, debut, resultat.page(regle, debut, n)))

    def anomalies_date(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat, regle = self._anomalies(parametres)
        texte = (parametres.get("quand") or [""])[0].strip()
        try:
            t = lire_date(texte, "quand", SOURCE_FORMULAIRE)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        return Reponse(200, {"index": resultat.aller_a_date(regle, t), "publies": resultat.publies(regle)})

    def anomalies_entree(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat, regle = self._anomalies(parametres)
        index = _entier(parametres, "index", None, 0)
        k = _entier(parametres, "k", 0, 0)
        trouvees = resultat.page(regle, index, 1)
        if not trouvees or k >= len(trouvees[0].entrees):
            return _message(404, "entrée %d de la détection %d introuvable" % (k, index))
        _, fichier, lineno = trouvees[0].entrees[k]
        try:
            lignes, tronquee = resultat.relire(fichier, lineno)
        except ErreurLecture as erreur:
            return _message(409, "relecture impossible : %s" % erreur)
        return Reponse(
            200,
            {
                "index": index,
                "k": k,
                "fichier": resultat.fichiers[fichier],
                "ligne": lineno,
                "lignes": list(lignes),
                "tronquee": tronquee,
                "max_lignes": resultat.profil.max_entry_lines,
            },
        )

    def anomalies_export(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat, regle = self._anomalies(parametres)
        cahier = resultat.cahier(regle)
        if cahier is None:
            return _message(409, "analyse sans liste de détections (comptage seulement)")
        flux = _flux_csv_detections(resultat, regle, cahier)
        premier = next(flux)
        return Reponse(
            200,
            flux=_reprendre(premier, flux),
            type_contenu="text/csv; charset=utf-8",
            en_tetes=[("Content-Disposition", 'attachment; filename="%s"' % nom_export(regle))],
        )

    # ------------------------------------------------------------ pré-analyse

    def preanalyse(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        try:
            formulaire = formulaire_preanalyse(corps)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        try:
            chemin = resoudre_profil(formulaire.commun.profil, self.env)
        except ErreurConfig as erreur:
            return _profil_introuvable(erreur)
        formulaire = dataclasses.replace(formulaire, commun=dataclasses.replace(formulaire.commun, profil=chemin))
        return self._lancer("preanalyse", tache_preanalyse, formulaire)

    def _preanalyse(self) -> ResultatPreanalyse:
        travail = self.travaux.courant
        if (
            travail is None
            or not travail.fini.is_set()
            or not isinstance(travail.resultat, ResultatPreanalyse)
            or travail.resultat.synthese is None
        ):
            raise ErreurParametre(409, "aucun résultat de pré-analyse disponible")
        return travail.resultat

    def preanalyse_entree(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat = self._preanalyse()
        fichier = _entier(parametres, "fichier", None, 0)
        ligne = _entier(parametres, "ligne", None, 1)
        if fichier >= len(resultat.fichiers):  # un indice des fichiers lus, jamais un chemin reçu
            return _message(404, "fichier %d inconnu" % fichier)
        try:
            lignes, tronquee = resultat.relire(fichier, ligne)
        except ErreurLecture as erreur:
            return _message(409, "relecture impossible : %s" % erreur)
        return Reponse(
            200,
            {
                "fichier": resultat.fichiers[fichier],
                "ligne": ligne,
                "lignes": list(lignes),
                "tronquee": tronquee,
                "max_lignes": resultat.profil.max_entry_lines,
            },
        )

    def preanalyse_export(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        return Reponse(
            200,
            flux=iter([_octets_csv_preanalyse(self._preanalyse().synthese)]),
            type_contenu="text/csv; charset=utf-8",
            en_tetes=[("Content-Disposition", 'attachment; filename="pre-analyse.csv"')],
        )

    def preanalyse_rapport(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        page = page_html_preanalyse(self._preanalyse().synthese)
        return Reponse(
            200,
            flux=iter([page.encode("utf-8", "replace")]),
            type_contenu="text/html; charset=utf-8",
            en_tetes=[("Content-Disposition", 'attachment; filename="pre-analyse.html"')],
        )

    # ------------------------------------------------------------ export dans un dossier choisi

    def _a_exporter(self, quoi: Any, regle: Any) -> Tuple[str, str, Iterator[bytes]]:
        """(préfixe du nom, extension, morceaux) du résultat courant ; lève `ErreurParametre`."""
        if quoi == "recherche":
            resultat = self._resultat()
            if resultat.cahier is None:
                raise ErreurParametre(409, "recherche sans liste de résultats (comptage seulement)")
            return "recherche", "csv", _flux_csv(resultat, resultat.cahier)
        if quoi == "anomalies":
            if regle is not None and not isinstance(regle, str):
                raise ErreurParametre(400, "« regle » : nom de règle (texte) attendu")
            ano, nom = self._anomalies({"regle": [regle or ""]})
            cahier = ano.cahier(nom)
            if cahier is None:
                raise ErreurParametre(409, "analyse sans liste de détections (comptage seulement)")
            return ("anomalies-" + nom if nom else "anomalies"), "csv", _flux_csv_detections(ano, nom, cahier)
        if quoi == "preanalyse-csv":
            return "pre-analyse", "csv", iter([_octets_csv_preanalyse(self._preanalyse().synthese)])
        if quoi == "preanalyse-html":
            return (
                "pre-analyse",
                "html",
                iter([page_html_preanalyse(self._preanalyse().synthese).encode("utf-8", "replace")]),
            )
        raise ErreurParametre(400, "« quoi » : recherche, anomalies, preanalyse-csv ou preanalyse-html attendu")

    def exporter(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        if not isinstance(corps, dict):
            raise ErreurParametre(400, "objet JSON attendu")
        dossier, nom = corps.get("dossier"), corps.get("nom") or ""
        if not isinstance(dossier, str) or not isinstance(nom, str):
            raise ErreurParametre(400, "« dossier » et « nom » : textes attendus")
        prefixe, extension, morceaux = self._a_exporter(corps.get("quoi"), corps.get("regle"))
        try:
            chemin, octets = ecrire_sans_ecraser(
                dossier, nom or nom_horodate(prefixe, extension, self.maintenant()), extension, morceaux
            )
        except ErreurExport as erreur:
            return _message(400, str(erreur))
        finally:
            fermer = getattr(morceaux, "close", None)
            if fermer is not None:
                fermer()  # libère la lecture du cahier même si l'écriture a échoué
        return Reponse(200, {"chemin": chemin, "octets": octets})

    # ------------------------------------------------------------ règles du profil

    def _ouvrir_profil(self, argument: Any) -> Tuple[str, str, Any]:
        """(argument, chemin, `ProfilLu`) du profil nommé dans la requête ; `ErreurParametre` sinon."""
        if not isinstance(argument, str) or not argument.strip():
            raise ErreurParametre(400, "choisissez un profil (formulaire du haut)")
        argument = argument.strip()
        try:
            chemin = resoudre_profil(argument, self.env)
            return argument, chemin, lire_profil(chemin)
        except ErreurConfig as erreur:
            raise ErreurParametre(422, " ".join(erreur.lignes()))

    @staticmethod
    def _valider(texte: str, chemin: str) -> Tuple[Optional[Profil], List[Dict[str, str]]]:
        try:
            return charger_profil_texte(texte, chemin), []
        except ErreurConfig as erreur:
            return None, [{"champ": e.chemin, "message": e.message} for e in erreur.erreurs] or [
                {"champ": "(fichier)", "message": " ".join(erreur.lignes())}
            ]

    def _vue_regles(self, argument: str, chemin: str, texte: str, sha256: str) -> Dict[str, Any]:
        profil, erreurs = self._valider(texte, chemin)
        cible, raison = cible_modifiable(argument, self.env)
        modifiable = cible is not None and not raison and os.path.realpath(cible) == os.path.realpath(chemin)
        vue = vue_regles(argument, chemin, texte, sha256, profil, erreurs, modifiable, raison)
        vue["catalogue"] = catalogue_regles()
        return vue

    def regles(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        argument, chemin, lu = self._ouvrir_profil((parametres.get("profil") or [""])[0])
        return Reponse(200, self._vue_regles(argument, chemin, lu.texte, lu.sha256))

    def _texte_edite(self, corps: Any) -> Tuple[str, str, Any, str]:
        """(argument, chemin, profil lu sur disque, texte proposé) : `texte` tel quel (JSON brut) ou `regles`
        de l'éditeur, converties puis recomposées dans le texte du fichier."""
        if not isinstance(corps, dict):
            raise ErreurParametre(400, "objet JSON attendu")
        argument, chemin, lu = self._ouvrir_profil(corps.get("profil"))
        if isinstance(corps.get("texte"), str):
            return argument, chemin, lu, corps["texte"]
        regles = corps.get("regles")
        if not isinstance(regles, list):
            raise ErreurParametre(400, "« regles » (liste) ou « texte » attendu")
        origine, _ = self._valider(lu.texte, chemin)  # types des champs ; profil invalide : types inconnus
        try:
            return argument, chemin, lu, recomposer(lu.texte, depuis_editeur(regles, origine))
        except ErreurEdition as erreur:
            raise ErreurParametre(422, "le fichier du profil n'est plus lisible (%s) : utilisez le JSON brut" % erreur)

    def regles_verifier(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        _, chemin, _, texte = self._texte_edite(corps)
        profil, erreurs = self._valider(texte, chemin)
        regles = regles_du_texte(texte)
        donnees = {
            "valide": profil is not None,
            "erreurs": erreurs,
            "texte": texte,
            "lisible": regles is not None,
            "regles": [vue_regle(i, r) for i, r in enumerate(regles or [])],
            "avertissements": ["%s : %s" % (a.chemin, a.message) for a in profil.avertissements] if profil else [],
        }
        if profil is None:
            donnees["message"] = "profil refusé : %d erreur(s)" % len(erreurs)
        return Reponse(200 if profil is not None else 422, donnees)

    def regles_enregistrer(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        argument, chemin, _, texte = self._texte_edite(corps)
        cible, raison = cible_modifiable(argument, self.env)
        if cible is None or raison or os.path.realpath(cible) != os.path.realpath(chemin):
            return _message(403, raison or "lecture seule")
        profil, erreurs = self._valider(texte, chemin)
        if profil is None:
            return Reponse(422, {"message": "profil refusé : rien n'est enregistré", "erreurs": erreurs})
        sha256 = corps.get("sha256")
        if not isinstance(sha256, str):
            raise ErreurParametre(400, "« sha256 » du profil ouvert attendu")
        with self._verrou_profils:
            try:
                empreinte, sauvegarde, avertissements = enregistrer(cible, texte, sha256, self.maintenant())
            except Conflit as erreur:
                return _message(409, str(erreur))
            except ErreurEdition as erreur:
                return _message(500, str(erreur))
        vue = self._vue_regles(argument, cible, texte[1:] if texte.startswith("\ufeff") else texte, empreinte)
        vue["sauvegarde"] = sauvegarde
        vue["avertissements"] = vue["avertissements"] + avertissements
        return Reponse(200, vue)

    def regles_tester(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        argument, chemin, _, texte = self._texte_edite(corps)
        regle = corps.get("regle")
        if not isinstance(regle, str) or not regle.strip():
            raise ErreurParametre(400, "« regle » : nom de la règle à tester attendu")
        profil, erreurs = self._valider(texte, chemin)
        if profil is None:
            return Reponse(422, {"message": "profil refusé : corrigez-le avant de tester", "erreurs": erreurs})
        demande = {k: corps[k] for k in ("files", "recursive", "from", "to") if k in corps}
        demande.update({"profile": argument, "rules": [regle.strip()], "limit": EXEMPLES_TEST_REGLE})
        try:
            formulaire = formulaire_recherche(demande)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        formulaire = dataclasses.replace(formulaire, profil=chemin, texte_profil=texte)
        return self._lancer("recherche", tache_recherche, formulaire)

    # ------------------------------------------------------------ résultats

    def _resultat(self) -> ResultatRecherche:
        travail = self.travaux.courant
        if travail is None or not travail.fini.is_set() or not isinstance(travail.resultat, ResultatRecherche):
            raise ErreurParametre(409, "aucun résultat de recherche disponible")
        return travail.resultat

    def resultats(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat = self._resultat()
        debut = _entier(parametres, "debut", 0, 0)
        n = min(_entier(parametres, "n", 200, 1), TAILLE_PAGE_MAX)
        return Reponse(200, vue_page(resultat, debut, resultat.page(debut, n)))

    def resultats_date(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat = self._resultat()
        texte = (parametres.get("quand") or [""])[0].strip()
        try:
            t = lire_date(texte, "quand", SOURCE_FORMULAIRE)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        return Reponse(200, {"index": resultat.aller_a_date(t)})

    def entree(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat = self._resultat()
        index = _entier(parametres, "index", None, 0)
        trouvees = resultat.page(index, 1)
        if not trouvees:
            return _message(404, "résultat %d introuvable" % index)
        t = trouvees[0]
        try:
            lignes, tronquee = resultat.entree_complete(t)
        except ErreurLecture as erreur:  # fichier déplacé ou illisible depuis la recherche
            return _message(409, "relecture impossible : %s" % erreur)
        return Reponse(200, vue_entree(resultat, index, t, lignes, tronquee, resultat.profil.max_entry_lines))

    def trajectoires(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        try:
            formulaire = formulaire_fichiers(corps)
        except ErreurConfig as erreur:
            return _erreurs(erreur)
        try:
            chemin = resoudre_profil(formulaire.profil, self.env)
            profil = charger_profil_texte(lire_profil(chemin).texte, chemin)
            if profil.trajectoires is None:
                return Reponse(
                    400,
                    {
                        "message": "profil sans trajectoires",
                        "erreurs": [{"champ": "profile", "message": "ce profil n'a pas de section « trajectories »"}],
                    },
                )
        except ErreurConfig as erreur:
            return Reponse(
                400,
                {
                    "message": "profil refusé",
                    "lignes": list(erreur.lignes()),
                    "erreurs": [{"champ": "profile", "message": " ; ".join(erreur.lignes())}],
                },
            )
        formulaire = dataclasses.replace(formulaire, profil=chemin)
        return self._lancer("trajectoires", tache_trajectoires, formulaire)

    def scene(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        travail = self.travaux.courant
        if travail is None or not travail.fini.is_set() or not isinstance(travail.resultat, ResultatTrajectoires):
            raise ErreurParametre(409, "aucune trajectoire lue : lancez d'abord la lecture des trajectoires")
        return Reponse(200, vue_scene(travail.resultat.scene))

    def export_csv(self, parametres: Mapping[str, List[str]], corps: Any) -> Reponse:
        resultat = self._resultat()
        if resultat.cahier is None:
            return _message(409, "recherche sans liste de résultats (comptage seulement)")
        flux = _flux_csv(resultat, resultat.cahier)
        premier = next(flux)  # ouvre la lecture tout de suite : un résultat déjà remplacé donne un 409
        return Reponse(
            200,
            flux=_reprendre(premier, flux),
            type_contenu="text/csv; charset=utf-8",
            en_tetes=[("Content-Disposition", 'attachment; filename="recherche.csv"')],
        )


def nom_export(regle: Optional[str]) -> str:
    """Nom du fichier CSV des détections, sûr dans un en-tête HTTP : lettres et chiffres ASCII, `-` et `_`
    seulement (un nom de règle accentué, avec espaces ou guillemets, est remplacé caractère par caractère)."""
    if not regle:
        return "anomalies.csv"
    return "anomalies-%s.csv" % "".join(c if (c.isascii() and c.isalnum()) or c in "-_" else "_" for c in regle)


def _reprendre(premier: bytes, suite: Iterator[bytes]) -> Iterator[bytes]:
    """`premier` puis `suite` ; fermer ce générateur ferme aussi `suite` (et libère sa lecture)."""
    yield premier
    yield from suite


def _texte_progression(p: Optional[Dict[str, Any]], ecoule: float) -> Tuple[str, Optional[int]]:
    """Ligne de progression (la même que dans le terminal) et pourcentage lu, pour la page."""
    if p is None:
        return "", None
    if p["phase"] != "lecture":
        return "tri et rangement des résultats : %d" % p["fusionnes"], None
    pourcent = min(100, int(100 * p["octets_lus"] / p["octets_total"])) if p["octets_total"] > 0 else None
    return texte_progression(Progression(**p), ecoule), pourcent


def _profil_introuvable(erreur: ErreurConfig) -> Reponse:
    """400 sur le champ `profile` : nom de profil qu'aucun dossier de `SENTINELLE_PROFILS` ne contient."""
    return Reponse(
        400,
        {
            "message": "profil introuvable",
            "lignes": list(erreur.lignes()),
            "erreurs": [{"champ": "profile", "message": " ".join(erreur.lignes())}],
        },
    )


def _octets_csv_preanalyse(synthese: Any) -> bytes:
    """CSV de la pré-analyse (petit : un verdict par contrôle), avec la BOM des tableurs."""
    tampon = io.StringIO()
    ecrire_csv_preanalyse(synthese, tampon)
    return ("\ufeff" + tampon.getvalue()).encode("utf-8", "replace")


def _par_lots(
    lecture: Any, page: Callable[[int, int], List[Any]], ecrire: Callable[[List[Any], io.StringIO, bool], int]
) -> Iterator[bytes]:
    """CSV par morceaux de `LOT_EXPORT` lignes, sans jamais tout garder en mémoire ; BOM pour les tableurs.

    Tout l'export se fait dans une seule `lecture` : une nouvelle analyse lancée pendant le téléchargement attend
    sa fin pour supprimer le cahier (`export_csv` ouvre la lecture avant d'envoyer les en-têtes). `page(debut, n)` :
    éléments décodés ; `ecrire(elements, tampon, entete)` : leurs lignes CSV (l'en-tête au premier lot seulement)."""
    with lecture:
        yield "\ufeff".encode("utf-8")
        debut, premier = 0, True
        while True:
            elements = page(debut, LOT_EXPORT)
            if not elements and not premier:
                return
            tampon = io.StringIO()
            ecrire(elements, tampon, premier)
            premier = False
            yield tampon.getvalue().encode("utf-8", "replace")
            if len(elements) < LOT_EXPORT:
                return
            debut += len(elements)


def _flux_csv_detections(resultat: ResultatAnomalies, regle: Optional[str], cahier: Cahier) -> Iterator[bytes]:
    """Détections en CSV par lots (`_par_lots`) ; avec « toutes les entrées », colonne `entrees` comme
    `anomalies --details --format csv`."""
    noms = noms_fichiers_courts(resultat.fichiers)
    avec_ms = date_a_millisecondes(resultat.profil)
    cles = cles_des_regles(resultat.profil)
    details = resultat.formulaire.details
    return _par_lots(
        resultat.lecture(),
        lambda debut, n: [decoder_detection(e) for e in cahier.page(debut, n)],
        lambda page, tampon, entete: ecrire_csv_detections(page, tampon, cles, noms, avec_ms, details, entete=entete),
    )


def _flux_csv(resultat: ResultatRecherche, cahier: Cahier) -> Iterator[bytes]:
    """Résultats de la recherche en CSV par lots (`_par_lots`)."""
    noms = noms_fichiers_courts(resultat.fichiers)
    avec_ms = date_a_millisecondes(resultat.profil)
    decoder = resultat.decodeur()
    return _par_lots(
        resultat.lecture(),
        lambda debut, n: [decoder(e) for e in cahier.page(debut, n)],
        lambda page, tampon, entete: ecrire_csv(
            page, tampon, noms, resultat.champs, resultat.types, avec_ms, entete=entete
        ),
    )

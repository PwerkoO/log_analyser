"""Serveur HTTP local de l'interface : **seul** module du paquet qui ouvre un port réseau.

Il écoute uniquement sur `127.0.0.1` (jamais `0.0.0.0`), ne fait aucune connexion sortante et aucune
résolution DNS (`server_bind` de `HTTPServer` appelle `socket.getfqdn`, qui peut bloquer en réseau fermé :
on ne l'appelle pas). Chaque requête passe d'abord par le `Gardien` de `securite_web` (hôte, origine, clé).

Aucune logique métier ici : les fichiers de `statique/` (liste blanche, lus par `pkgutil.get_data`, donc
aussi depuis le `.pyz`) et une API JSON réduite qui appelle les autres modules. Les statiques sont lus une
seule fois, au démarrage : la page servie est toujours de la même version que le code Python qui tourne
(une mise à jour du dépôt pendant que l'interface tourne ne s'applique qu'à la relance).
"""

import http.server
import json
import logging
import os
import pkgutil
import socketserver
import sys
import threading
import urllib.parse
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from analyseur_logs.api import Api
from analyseur_logs.journal import journal as _journal
from analyseur_logs.securite_web import (
    CHEMIN_OUVERTURE,
    EN_TETES_SECURITE,
    STATIQUES,
    TAILLE_MAX_CORPS,
    Gardien,
    Refus,
    chemin_statique,
    en_tetes_reponse,
)

journal = _journal()

ADRESSE = "127.0.0.1"
TYPE_JSON = "application/json; charset=utf-8"
TYPE_TEXTE = "text/plain; charset=utf-8"
TYPE_HTML = "text/html; charset=utf-8"
DELAI_CONNEXION = 30.0  # secondes : une connexion lente ou muette ne garde pas un thread indéfiniment

# Réponse de `/ouvrir` : une page (et non une redirection HTTP) qui recharge `/` depuis le serveur lui-même ;
# la navigation vient alors du même site et Chrome envoie le cookie `SameSite=Strict`, même quand l'ouverture
# a commencé par la page locale `file://` de `navigateur`.
PAGE_OUVERTE = (
    '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
    '<meta http-equiv="refresh" content="0;url=/"><title>Sentinelle</title></head>'
    '<body><a href="/">Continuer vers l\'interface</a></body></html>'
).encode("utf-8")


def lire_statique(nom: str) -> bytes:
    """Contenu d'un fichier de `statique/` de la liste blanche (KeyError sinon)."""
    if nom not in STATIQUES:
        raise KeyError(nom)
    donnees = pkgutil.get_data("analyseur_logs", "statique/" + nom)
    if donnees is None:
        raise FileNotFoundError(nom)
    return donnees


class StatiqueManquant(Exception):
    """Un fichier de `statique/` manque au paquet (installation incomplète) : message pour le terminal."""


def charger_statiques() -> Dict[str, bytes]:
    """Tous les fichiers de la liste blanche, lus d'un coup ; lève `StatiqueManquant` s'il en manque un."""
    statiques = {}  # type: Dict[str, bytes]
    for nom in STATIQUES:
        try:
            statiques[nom] = lire_statique(nom)
        except OSError as erreur:
            raise StatiqueManquant(
                "installation incomplète : statique/%s absent ou illisible (%s)" % (nom, erreur.strerror or erreur)
            ) from erreur
    return statiques


class ServeurLocal(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """`ThreadingHTTPServer` lié à `127.0.0.1`, sans résolution DNS ; porte le `Gardien` et l'état de l'interface."""

    daemon_threads = True  # une connexion restée ouverte n'empêche pas de quitter
    # SO_REUSEADDR : relancer aussitôt sur le même port après un arrêt (TIME_WAIT) ; sous Linux, il n'autorise
    # pas deux serveurs à écouter ensemble. SO_REUSEPORT (qui le permettrait) reste désactivé.
    allow_reuse_address = True
    allow_reuse_port = False  # jamais SO_REUSEPORT : un autre processus ne doit pas écouter le même port

    def __init__(
        self,
        port: int = 0,
        gardien: Optional[Gardien] = None,
        api: Optional[Api] = None,
        statiques: Optional[Mapping[str, bytes]] = None,
    ) -> None:
        # Avant d'ouvrir le port : un fichier manquant n'en prend aucun.
        self.statiques = dict(statiques) if statiques is not None else charger_statiques()
        self.api = api if api is not None else Api(os.environ)
        http.server.HTTPServer.__init__(self, (ADRESSE, port), Gestionnaire)
        reel = self.server_address[1]
        self.gardien = gardien if gardien is not None else Gardien(reel)
        if self.gardien.port != reel:
            self.server_close()
            raise ValueError("le gardien vise le port %d, le serveur écoute sur %d" % (self.gardien.port, reel))
        self.arret_demande = threading.Event()

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)  # sans `getfqdn` (DNS)
        self.server_name = ADRESSE
        self.server_port = self.server_address[1]

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Erreur hors du gestionnaire (connexion coupée...) : au journal, jamais de trace brute sur le terminal."""
        erreur = sys.exc_info()[1]
        journal.warning(
            "interface : connexion %s : %s : %s",
            client_address,
            type(erreur).__name__,
            erreur,
            exc_info=journal.isEnabledFor(logging.DEBUG),
        )

    def demander_arret(self) -> None:
        """Arrête `serve_forever` depuis un autre thread (une requête ne peut pas attendre son propre arrêt)."""
        if not self.arret_demande.is_set():
            self.arret_demande.set()
            threading.Thread(target=self.shutdown, name="arret-serveur", daemon=True).start()


class Gestionnaire(http.server.BaseHTTPRequestHandler):
    """Une requête : contrôle du gardien, puis page, fichier statique ou API."""

    server_version = "sentinelle"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = DELAI_CONNEXION
    server = None  # type: Any   # ServeurLocal (annotation pour mypy)

    # --- journal : rien sur la sortie d'erreur (le terminal reste lisible) ---
    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        """Méthode, chemin sans la requête (`?jeton=...` n'entre jamais dans le journal) et code."""
        chemin = urllib.parse.urlsplit(self.path).path if hasattr(self, "path") else "-"
        journal.debug("interface : %s %s %s", getattr(self, "command", "-"), chemin, code)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (signature imposée)
        journal.debug("interface : " + format, *args)

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002
        journal.warning("interface : " + format, *args)

    # --- méthodes HTTP ---
    def do_GET(self) -> None:
        self._traiter("GET")

    def do_HEAD(self) -> None:
        self._traiter("HEAD")

    def do_POST(self) -> None:
        self._traiter("POST")

    def _traiter(self, methode: str) -> None:
        url = urllib.parse.urlsplit(self.path)
        chemin = url.path
        refus = self.server.gardien.controler(
            methode,
            chemin,
            {
                "Host": self.headers.get("Host"),
                "Origin": self.headers.get("Origin"),
                "Cookie": self.headers.get("Cookie"),
            },
        )
        if refus is None and self.headers.get("Transfer-Encoding"):  # corps découpé : jamais envoyé par l'interface
            refus = Refus(411, "Transfer-Encoding non pris en charge")
        if refus is not None:
            journal.info("interface : %s %s refusé (%s)", methode, chemin, refus.raison)
            self.close_connection = True  # un corps non lu ne doit pas être pris pour la requête suivante
            self._repondre(refus.code, TYPE_TEXTE, ("refusé : %s\n" % refus.raison).encode("utf-8"), methode)
            return
        try:
            if methode == "POST":
                self._post(chemin)
            else:
                self._get(chemin, url.query, methode)
        except Exception as erreur:  # filet : une erreur de l'interface ne tue pas le serveur
            journal.error("interface : %s %s : %s : %s", methode, chemin, type(erreur).__name__, erreur, exc_info=True)
            self._json(500, {"message": "erreur interne (voir le journal)", "erreurs": []}, methode)

    def _get(self, chemin: str, requete: str, methode: str) -> None:
        if chemin == CHEMIN_OUVERTURE and methode == "GET":  # HEAD ne consomme pas le jeton
            self._ouvrir(requete)
        elif chemin == "/" or chemin == "/index.html":
            self._fichier("index.html", methode)
        elif chemin.startswith("/statique/"):
            nom = chemin_statique(chemin)
            if nom is None:
                self._repondre(404, TYPE_TEXTE, b"introuvable\n", methode)
            else:
                self._fichier(nom, methode)
        elif chemin.startswith("/api/"):
            self._api(methode, chemin, requete, None)
        else:
            self._repondre(404, TYPE_TEXTE, b"introuvable\n", methode)

    def _post(self, chemin: str) -> None:
        corps = self._lire_corps()
        if corps is None:
            return
        if chemin == "/api/quitter":
            self._json(200, {"arret": True}, "POST")
            self.close_connection = True
            self.server.demander_arret()
            return
        try:
            donnees = json.loads(corps.decode("utf-8")) if corps.strip() else None
        except (UnicodeDecodeError, ValueError):
            self._json(400, {"message": "corps JSON invalide", "erreurs": []}, "POST")
            return
        self._api("POST", chemin, "", donnees)

    def _api(self, methode: str, chemin: str, requete: str, donnees: Any) -> None:
        # `%E9` seul (nom de fichier non UTF-8, voir `encoderChemin` dans app.js) : même forme que `os.fsdecode`
        parametres = urllib.parse.parse_qs(requete, errors="surrogateescape")
        reponse = self.server.api.traiter(methode, chemin, parametres, donnees)
        if reponse.flux is None:
            self._json(reponse.code, reponse.donnees, methode, reponse.en_tetes)
        else:
            self._flux(reponse.code, reponse.type_contenu, reponse.flux, methode, reponse.en_tetes)

    def _ouvrir(self, requete: str) -> None:
        """Échange le jeton d'ouverture contre le cookie, puis renvoie vers `/` (la clé ne reste pas dans l'URL)."""
        jeton = urllib.parse.parse_qs(requete).get("jeton", [""])[0]
        gardien = self.server.gardien
        if gardien.echanger_jeton(jeton):
            journal.info("interface : ouverte")
            self._repondre(200, TYPE_HTML, PAGE_OUVERTE, "GET", [("Set-Cookie", gardien.en_tete_cookie())])
        elif gardien.cookie_valide(self.headers.get("Cookie")):  # page rechargée : déjà ouverte
            self._repondre(200, TYPE_HTML, PAGE_OUVERTE, "GET")
        else:
            journal.warning("interface : jeton d'ouverture refusé (invalide ou déjà utilisé)")
            self.close_connection = True
            self._repondre(
                403,
                TYPE_TEXTE,
                "refusé : jeton d'ouverture invalide ou déjà utilisé ; relancez « sentinelle interface »\n".encode(
                    "utf-8"
                ),
                "GET",
            )

    def _lire_corps(self) -> Optional[bytes]:
        try:
            longueur = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            longueur = -1
        if longueur < 0 or longueur > TAILLE_MAX_CORPS:
            self.close_connection = True
            self._json(
                413 if longueur > 0 else 400,
                {"message": "corps de requête invalide ou trop grand", "erreurs": []},
                "POST",
            )
            return None
        return self.rfile.read(longueur) if longueur else b""

    # --- réponses ---
    def _fichier(self, nom: str, methode: str) -> None:
        self._repondre(200, STATIQUES[nom], self.server.statiques[nom], methode)

    def _json(self, code: int, donnees: Any, methode: str, autres: Optional[List[Tuple[str, str]]] = None) -> None:
        # ASCII : un nom de fichier non UTF-8 (demi-caractère `\udce9` en Python) passe et revient tel quel
        self._repondre(code, TYPE_JSON, json.dumps(donnees).encode("ascii"), methode, autres)

    def _flux(
        self, code: int, type_contenu: str, morceaux: Iterator[bytes], methode: str, autres: List[Tuple[str, str]]
    ) -> None:
        """Réponse de longueur inconnue (export) : la fin de la connexion marque la fin du corps."""
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", type_contenu)
        for nom, valeur in EN_TETES_SECURITE + tuple(autres):
            self.send_header(nom, valeur)
        self.send_header("Connection", "close")
        self.end_headers()
        if methode == "HEAD":
            return
        try:
            for morceau in morceaux:
                self.wfile.write(morceau)
        except (BrokenPipeError, ConnectionResetError):  # téléchargement annulé dans Chrome
            journal.info("interface : téléchargement interrompu par le navigateur")
        except Exception as erreur:  # en-têtes déjà partis : on coupe, le fichier reçu est incomplet
            journal.error("interface : export interrompu : %s : %s", type(erreur).__name__, erreur, exc_info=True)
        finally:
            fermer = getattr(
                morceaux, "close", None
            )  # libère la lecture du résultat (cahier) sans attendre le ramasse-miettes
            if fermer is not None:
                fermer()

    def _repondre(
        self, code: int, type_contenu: str, corps: bytes, methode: str, autres: Optional[List[Tuple[str, str]]] = None
    ) -> None:
        self.send_response(code)
        for nom, valeur in en_tetes_reponse(type_contenu, len(corps), autres):
            self.send_header(nom, valeur)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if methode != "HEAD" and corps:
            self.wfile.write(corps)

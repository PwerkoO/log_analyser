"""Règles de sécurité de l'interface web locale : clé d'accès, contrôle de `Host` et `Origin`, en-têtes.

Logique pure, sans réseau : `serveur.py` lui soumet chaque requête et applique la décision.

Menaces visées (le serveur écoute sur `127.0.0.1` d'une VM partagée) :
- un autre utilisateur de la VM qui se connecte au port : sans la clé (cookie), tout est refusé ;
- une page web ouverte dans le même Chrome (rebinding DNS, requête inter-sites) : `Host` doit être
  `127.0.0.1:PORT` ou `localhost:PORT`, et une requête qui modifie quelque chose (POST) doit porter une
  `Origin` du serveur lui-même ; le cookie est `SameSite=Strict` et `HttpOnly`.

La clé n'apparaît jamais dans une URL : Chrome reçoit un **jeton d'ouverture** à usage unique
(`/ouvrir?jeton=...`) que le serveur échange contre le cookie, puis redirige vers `/`.
"""

import hmac
import secrets
from typing import Dict, List, Mapping, Optional, Tuple

NOM_COOKIE = "analyseur_cle"
CHEMIN_OUVERTURE = "/ouvrir"
TAILLE_MAX_CORPS = 1024 * 1024  # corps d'une requête POST de l'interface (JSON), en octets

# Fichiers de `statique/` servis tels quels : liste blanche (nom -> type MIME), rien d'autre n'est lu.
STATIQUES = {
    "index.html": "text/html; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "trajectoires.js": "text/javascript; charset=utf-8",
    "regles.js": "text/javascript; charset=utf-8",
    "anomalies.js": "text/javascript; charset=utf-8",
    "preanalyse.js": "text/javascript; charset=utf-8",
    "accueil.js": "text/javascript; charset=utf-8",
}  # type: Dict[str, str]

POLITIQUE_CONTENU = "; ".join(
    (
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

EN_TETES_SECURITE = (
    ("Content-Security-Policy", POLITIQUE_CONTENU),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("X-Frame-Options", "DENY"),
)  # type: Tuple[Tuple[str, str], ...]

METHODES_SURES = ("GET", "HEAD")


def nouvelle_cle() -> str:
    """Valeur aléatoire de 256 bits, sûre pour un cookie ou une URL."""
    return secrets.token_urlsafe(32)


def lire_cookie(en_tete: Optional[str], nom: str = NOM_COOKIE) -> Optional[str]:
    """Valeur du cookie `nom` dans un en-tête `Cookie` (« a=1; b=2 »), ou None."""
    if not en_tete:
        return None
    for morceau in en_tete.split(";"):
        cle, egal, valeur = morceau.strip().partition("=")
        if egal and cle.strip() == nom:
            return valeur.strip()
    return None


def chemin_statique(chemin: str) -> Optional[str]:
    """Nom du fichier de `statique/` demandé par `/statique/<nom>` s'il est dans la liste blanche, sinon None."""
    prefixe = "/statique/"
    if not chemin.startswith(prefixe):
        return None
    nom = chemin[len(prefixe) :]
    return nom if nom in STATIQUES else None


class Refus(object):
    """Requête refusée : code HTTP et raison courte (jamais de détail utile à un attaquant)."""

    __slots__ = ("code", "raison")

    def __init__(self, code: int, raison: str) -> None:
        self.code = code
        self.raison = raison

    def __repr__(self) -> str:
        return "Refus(%d, %r)" % (self.code, self.raison)


class Gardien(object):
    """Décide, pour chaque requête, si elle est admise. Un gardien par serveur, pour un port donné.

    `cle` (cookie) et `jeton` (ouverture) sont tirés au hasard si on ne les donne pas ; les tests les fixent.
    """

    def __init__(self, port: int, cle: Optional[str] = None, jeton: Optional[str] = None) -> None:
        if not 0 < port < 65536:
            raise ValueError("port invalide : %r" % port)
        self.port = port
        self.cle = cle if cle is not None else nouvelle_cle()
        self._jeton = jeton if jeton is not None else nouvelle_cle()  # type: Optional[str]
        self.hotes = ("127.0.0.1:%d" % port, "localhost:%d" % port)
        self.origines = tuple("http://" + h for h in self.hotes)

    @property
    def url_ouverture(self) -> str:
        """URL à donner à Chrome (une seule fois) ; vide quand le jeton a déjà servi."""
        if self._jeton is None:
            return ""
        return "http://127.0.0.1:%d%s?jeton=%s" % (self.port, CHEMIN_OUVERTURE, self._jeton)

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d/" % self.port

    @property
    def jeton_utilise(self) -> bool:
        return self._jeton is None

    def echanger_jeton(self, jeton: Optional[str]) -> bool:
        """Vrai (une seule fois) si `jeton` est le jeton d'ouverture ; il est alors consommé."""
        attendu = self._jeton
        if attendu is None or not jeton:
            return False
        if not hmac.compare_digest(jeton.encode("utf-8"), attendu.encode("utf-8")):
            return False
        self._jeton = None
        return True

    def cookie_valide(self, en_tete_cookie: Optional[str]) -> bool:
        valeur = lire_cookie(en_tete_cookie)
        return valeur is not None and hmac.compare_digest(valeur.encode("utf-8"), self.cle.encode("utf-8"))

    def en_tete_cookie(self) -> str:
        """`Set-Cookie` : cookie de session (effacé à la fermeture de Chrome), invisible du JS, jamais inter-sites."""
        return "%s=%s; Path=/; HttpOnly; SameSite=Strict" % (NOM_COOKIE, self.cle)

    def controler(self, methode: str, chemin: str, en_tetes: Mapping[str, Optional[str]]) -> Optional[Refus]:
        """None si la requête est admise, sinon le refus. `en_tetes` : `Host`, `Origin`, `Cookie` (clés exactes).

        Ordre : `Host` (rebinding DNS), puis `Origin` (requête venue d'une autre page), puis la clé. Seule la
        page d'ouverture (GET) se passe de cookie : elle porte le jeton, vérifié par le serveur.
        """
        if en_tetes.get("Host") not in self.hotes:
            return Refus(421, "hôte refusé")
        origine = en_tetes.get("Origin")
        if methode in METHODES_SURES:
            if origine is not None and origine not in self.origines:
                return Refus(403, "origine refusée")
        elif origine not in self.origines:  # POST : l'origine est obligatoire
            return Refus(403, "origine refusée")
        if chemin == CHEMIN_OUVERTURE and methode == "GET":
            return None
        if not self.cookie_valide(en_tetes.get("Cookie")):
            return Refus(403, "clé absente ou invalide")
        return None


def en_tetes_reponse(
    type_contenu: str, longueur: int, autres: Optional[List[Tuple[str, str]]] = None
) -> List[Tuple[str, str]]:
    """En-têtes d'une réponse : type, longueur, sécurité, puis `autres` (cookie, redirection...)."""
    resultat = [("Content-Type", type_contenu), ("Content-Length", str(longueur))]
    resultat.extend(EN_TETES_SECURITE)
    resultat.extend(autres or [])
    return resultat

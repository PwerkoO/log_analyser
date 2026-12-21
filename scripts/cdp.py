"""Client minimal du protocole DevTools de Chrome, par tubes (`--remote-debugging-pipe`), bibliothèque standard.

Outil de développement (pas dans le paquet) : `scripts/essai_navigateur.py` s'en sert pour piloter un Chrome sans
fenêtre. Aucun socket ni port : Chrome lit les commandes sur son descripteur 3 et écrit les réponses sur le 4,
chaque message JSON étant terminé par un octet nul. On s'attache à une page en mode « flatten » (`sessionId`).
"""
import base64
import json
import os
import select
import time
from typing import Any, Dict, List, Optional, Tuple

SEPARATEUR = b"\0"


class ErreurCdp(Exception):
    """Réponse d'erreur de Chrome, exception dans la page, délai dépassé ou tube fermé."""


def encoder_message(message: Dict[str, Any]) -> bytes:
    """Message JSON tel que Chrome l'attend sur son tube : UTF-8 puis un octet nul."""
    return json.dumps(message, ensure_ascii=False).encode("utf-8") + SEPARATEUR


def decouper_messages(tampon: bytes) -> Tuple[List[Dict[str, Any]], bytes]:
    """Messages complets de `tampon` et reste (début d'un message pas encore terminé)."""
    morceaux = tampon.split(SEPARATEUR)
    return [json.loads(m.decode("utf-8")) for m in morceaux[:-1] if m], morceaux[-1]


class ClientCdp:
    """Commandes vers Chrome (`ecriture`) et réponses ou événements de Chrome (`lecture`), descripteurs bruts."""

    def __init__(self, ecriture: int, lecture: int, delai: float = 30.0) -> None:
        self.ecriture, self.lecture, self.delai = ecriture, lecture, delai
        self.session = None   # type: Optional[str]
        self.exceptions = []  # type: List[str]   # erreurs JS non rattrapées de la page
        self.console = []  # type: List[str]      # console.error / console.warn de la page
        self._numero = 0
        self._tampon = b""
        self._recus = []  # type: List[Dict[str, Any]]

    def fermer(self) -> None:
        """Ferme les deux tubes (Chrome, qui lit le sien jusqu'à la fin, s'arrête alors de lui-même)."""
        for fd in (self.ecriture, self.lecture):
            try:
                os.close(fd)
            except OSError:
                pass

    # ---------------------------------------------------------------- transport

    def _envoyer(self, message: Dict[str, Any]) -> None:
        donnees = encoder_message(message)
        while donnees:
            donnees = donnees[os.write(self.ecriture, donnees):]

    def _suivant(self, fin: float) -> Dict[str, Any]:
        while not self._recus:
            reste = fin - time.monotonic()
            if reste <= 0:
                raise ErreurCdp("pas de réponse de Chrome dans le délai")
            pret, _, _ = select.select([self.lecture], [], [], reste)
            if not pret:
                continue
            morceau = os.read(self.lecture, 1 << 20)
            if not morceau:
                raise ErreurCdp("Chrome a fermé le tube (arrêté ?)")
            messages, self._tampon = decouper_messages(self._tampon + morceau)
            self._recus.extend(messages)
        return self._recus.pop(0)

    def _evenement(self, message: Dict[str, Any]) -> None:
        methode, params = message.get("method"), message.get("params", {})
        if methode == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {})
            self.exceptions.append(details.get("exception", {}).get("description") or details.get("text", "?"))
        elif methode == "Runtime.consoleAPICalled" and params.get("type") in ("error", "warning"):
            self.console.append(" ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", [])))

    def appel(self, methode: str, session: bool = True, delai: Optional[float] = None, **params: Any) -> Dict[str, Any]:
        """Résultat de la commande `methode` (sur la page attachée si `session`) ; lève `ErreurCdp`."""
        self._numero += 1
        message = {"id": self._numero, "method": methode, "params": params}   # type: Dict[str, Any]
        if session and self.session is not None:
            message["sessionId"] = self.session
        self._envoyer(message)
        fin = time.monotonic() + (self.delai if delai is None else delai)
        while True:
            recu = self._suivant(fin)
            if recu.get("id") == self._numero:
                if "error" in recu:
                    raise ErreurCdp("%s : %s" % (methode, recu["error"].get("message", recu["error"])))
                return recu.get("result", {})
            if "method" in recu:
                self._evenement(recu)

    # ---------------------------------------------------------------- page

    def ouvrir_page(self, largeur: int = 1400, hauteur: int = 900) -> None:
        """Nouvel onglet vide, attaché ; Runtime et Page activés (exceptions et console collectées)."""
        cible = self.appel("Target.createTarget", session=False, url="about:blank")["targetId"]
        self.session = self.appel("Target.attachToTarget", session=False, targetId=cible, flatten=True)["sessionId"]
        self.appel("Runtime.enable")
        self.appel("Page.enable")
        self.appel("Emulation.setDeviceMetricsOverride", width=largeur, height=hauteur, deviceScaleFactor=1,
                   mobile=False)

    def naviguer(self, url: str, delai: float = 20.0) -> None:
        self.appel("Page.navigate", url=url)
        self.attendre("document.readyState === 'complete' && location.href !== 'about:blank'", delai)

    def evaluer(self, expression: str, delai: Optional[float] = None) -> Any:
        """Valeur de `expression` (une promesse est attendue) ; une exception JS lève `ErreurCdp`."""
        resultat = self.appel("Runtime.evaluate", delai=delai, expression=expression, awaitPromise=True,
                              returnByValue=True)
        if "exceptionDetails" in resultat:
            details = resultat["exceptionDetails"]
            raise ErreurCdp("exception JS : %s" % (details.get("exception", {}).get("description")
                                                   or details.get("text", "?")))
        return resultat.get("result", {}).get("value")

    def attendre(self, expression: str, delai: float = 15.0, pas: float = 0.1) -> Any:
        """Première valeur vraie de `expression`, sondée tous les `pas` ; lève `ErreurCdp` après `delai`."""
        fin = time.monotonic() + delai
        while True:
            valeur = self.evaluer(expression)
            if valeur:
                return valeur
            if time.monotonic() >= fin:
                raise ErreurCdp("délai dépassé (%.0f s) : %s" % (delai, expression))
            time.sleep(pas)

    def capture(self, chemin: str, clip: Optional[Dict[str, float]] = None) -> int:
        """PNG de la page (ou du rectangle `clip` : x, y, width, height) ; rend la taille en octets."""
        params = {"format": "png"}   # type: Dict[str, Any]
        if clip is not None:
            params["clip"] = dict(clip, scale=1)
        donnees = base64.b64decode(self.appel("Page.captureScreenshot", **params)["data"])
        with open(chemin, "wb") as f:
            f.write(donnees)
        return len(donnees)

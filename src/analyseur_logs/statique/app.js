// Interface locale d'analyseur-logs : aucune logique métier ici, seulement l'affichage des réponses de l'API.
// Le texte reçu n'est inséré que par textContent (jamais innerHTML).
"use strict";

function api(chemin, options) {
  return fetch(chemin, Object.assign({ credentials: "same-origin", cache: "no-store" }, options || {}))
    .then(function (reponse) {
      if (!reponse.ok) { throw new Error("réponse " + reponse.status); }
      return reponse.json();
    });
}

function afficherEtat(texte, enErreur) {
  var etat = document.getElementById("etat");
  etat.textContent = texte;
  etat.classList.toggle("erreur", !!enErreur);
}

function quitter() {
  var bouton = document.getElementById("quitter");
  bouton.disabled = true;
  api("/api/quitter", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
    .then(function () { afficherEtat("Serveur arrêté : vous pouvez fermer cette fenêtre."); })
    .catch(function (e) { bouton.disabled = false; afficherEtat("Arrêt impossible : " + e.message, true); });
}

document.addEventListener("DOMContentLoaded", function () {
  document.getElementById("quitter").addEventListener("click", quitter);
  api("/api/etat")
    .then(function (e) {
      document.getElementById("version").textContent = "version " + e.version + " · Python " + e.python;
      afficherEtat("Connecté.");
    })
    .catch(function (e) { afficherEtat("Serveur injoignable : " + e.message, true); });
});

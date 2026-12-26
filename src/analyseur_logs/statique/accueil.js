// Onglet Accueil : le formulaire commun déplié (profil, fichiers, période), l'inventaire des fichiers choisis
// (dépliés par le serveur : POST /api/fichiers, taille et date, total, problèmes par ligne), le dernier résultat
// de chaque onglet (gardé dans le navigateur) et des raccourcis vers les onglets. Aucune logique métier ici.
// Texte inséré par textContent seulement. Utilise les outils d'app.js ($, poster, element, vider, taille,
// choisirOnglet, CLE_MEMOIRE), chargé avant ce fichier.
"use strict";

window.Accueil = (function () {
  var ONGLETS_RESULTAT = [
    { nom: "recherche", libelle: "Recherche" },
    { nom: "anomalies", libelle: "Anomalies" },
    { nom: "preanalyse", libelle: "Pré-analyse" },
    { nom: "trajectoires", libelle: "Trajectoires" }
  ];
  var LISTES_MAX = 12;   // fichiers montrés avant « … et N autres »
  var demande = 0;       // deux inventaires rapprochés : seul le dernier compte
  var attente = null;    // minuterie de la saisie des fichiers
  var enCours = false;   // un inventaire à la fois : une saisie pendant le parcours en relance un seul, après
  var aRefaire = false;

  function cleResultats() { return CLE_MEMOIRE + ".resultats"; }

  function resultatsRetenus() {
    var valeurs = null;
    try { valeurs = JSON.parse(localStorage.getItem(cleResultats()) || "null"); } catch (e) { valeurs = null; }
    return valeurs && typeof valeurs === "object" ? valeurs : {};
  }

  function deuxChiffres(n) { return (n < 10 ? "0" : "") + n; }

  function quandTexte(ms) {
    var d = new Date(ms), maintenant = new Date();
    var heure = deuxChiffres(d.getHours()) + ":" + deuxChiffres(d.getMinutes());
    if (d.toDateString() === maintenant.toDateString()) { return "aujourd'hui " + heure; }
    return deuxChiffres(d.getDate()) + "/" + deuxChiffres(d.getMonth() + 1) + " " + heure;
  }

  // ------------------------------------------------------------------ dernier résultat de chaque onglet

  // Appelé par app.js à la fin d'un travail (terminé ou arrêté). Un même travail revu (rechargement de la page,
  // suivi répété) garde sa date de départ : `cle` l'identifie (numéro et durée du travail).
  function noter(nature, cle, texte, profil) {
    if (!texte) { return; }
    var valeurs = resultatsRetenus(), avant = valeurs[nature];
    if (avant && avant.cle === cle && avant.texte === texte) { return; }
    valeurs[nature] = { cle: cle, texte: texte, profil: profil || "", quand: Date.now() };
    try { localStorage.setItem(cleResultats(), JSON.stringify(valeurs)); } catch (e) { /* stockage indisponible */ }
    afficherResultats();
  }

  function afficherResultats() {
    var liste = $("ac-resultats"), valeurs = resultatsRetenus();
    vider(liste);
    ONGLETS_RESULTAT.forEach(function (o) {
      var v = valeurs[o.nom];
      var b = element("button", null, "ac-resultat" + (v ? "" : " vide"));
      b.type = "button";
      b.dataset.aller = o.nom;
      var tete = element("span", null, "ac-resultat-tete");
      tete.appendChild(element("span", o.libelle, "ac-resultat-onglet"));
      if (v) { tete.appendChild(element("span", quandTexte(v.quand) + (v.profil ? " · " + v.profil : ""), "discret")); }
      b.appendChild(tete);
      b.appendChild(element("span", v ? v.texte : "pas encore lancé", "ac-resultat-texte"));
      b.title = "ouvrir l'onglet " + o.libelle;
      var li = element("li");
      li.appendChild(b);
      liste.appendChild(li);
    });
  }

  // ------------------------------------------------------------------ inventaire des fichiers choisis

  function lignesFichiers() { return $("fichiers").value.split("\n"); }

  function inventorier() {
    var lignes = lignesFichiers();
    var numero = ++demande;
    var bilan = $("ac-bilan");
    if (!lignes.some(function (l) { return l.trim(); })) {
      bilan.textContent = "aucun fichier choisi : ajoutez un fichier, un dossier ou un motif ci-dessus";
      vider($("ac-fichiers"));
      vider($("ac-problemes"));
      return Promise.resolve(null);
    }
    if (enCours) { aRefaire = true; return Promise.resolve(null); }
    enCours = true;
    bilan.textContent = "recherche des fichiers…";
    return poster("/api/fichiers", { files: lignes, recursive: $("recursif").checked }).then(function (d) {
      if (numero === demande) { montrerInventaire(d); }
      return d;
    }).catch(function (e) {
      if (numero === demande) { bilan.textContent = e.message; }
    }).then(function (d) {
      enCours = false;
      if (aRefaire) { aRefaire = false; return inventorier(); }
      return d;
    });
  }

  function montrerInventaire(d) {
    $("ac-bilan").textContent = d.nombre === 0 ? "aucun fichier trouvé"
      : (d.partiel ? "plus de " : "") + d.nombre + (d.nombre > 1 ? " fichiers · " : " fichier · ") + taille(d.octets) +
        (d.partiel ? " (compte arrêté là)" : "");
    var liste = $("ac-fichiers");
    vider(liste);
    d.fichiers.slice(0, LISTES_MAX).forEach(function (f) {
      var li = element("li", null, "ac-fichier");
      var coupure = Math.max(f.chemin.lastIndexOf("/"), f.chemin.lastIndexOf("\\"));
      var chemin = element("span", null, "ac-chemin");
      chemin.appendChild(element("span", f.chemin.slice(coupure + 1)));
      if (coupure > 0) { chemin.appendChild(element("span", f.chemin.slice(0, coupure), "ac-dossier")); }
      li.appendChild(chemin);
      li.appendChild(element("span", taille(f.taille) + " · " + f.modifie, "discret"));
      li.title = f.chemin;
      liste.appendChild(li);
    });
    var autres = d.nombre - Math.min(d.fichiers.length, LISTES_MAX);
    if (autres > 0) { liste.appendChild(element("li", "… et " + autres + " autre(s)", "discret ac-fichier")); }
    var problemes = $("ac-problemes");
    vider(problemes);
    d.problemes.forEach(function (p) { problemes.appendChild(element("p", p.ligne + " : " + p.message, "avertissement")); });
  }

  function planifier() {
    if (attente) { clearTimeout(attente); }
    attente = setTimeout(function () { attente = null; if (!$("onglet-accueil").hidden) { inventorier(); } }, 600);
  }

  // Appelé par choisirOnglet("accueil").
  function ouvrir() {
    afficherResultats();
    inventorier();
  }

  function brancher() {
    $("ac-verifier").addEventListener("click", inventorier);
    $("fichiers").addEventListener("input", planifier);
    $("recursif").addEventListener("change", planifier);
    $("onglet-accueil").addEventListener("click", function (ev) {
      var cible = ev.target.closest("[data-aller]");
      if (cible) { choisirOnglet(cible.dataset.aller); }
    });
  }

  document.addEventListener("DOMContentLoaded", brancher);
  return { ouvrir: ouvrir, noter: noter, inventorier: inventorier };
})();

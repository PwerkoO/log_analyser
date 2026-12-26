// Interface locale d'sentinelle. Aucune logique métier ici : la page envoie le formulaire à l'API,
// suit le travail et affiche les réponses. Le texte reçu n'est inséré que par textContent (jamais en HTML).
"use strict";

var TAILLE_PAGE = 200;
var INTERVALLE_SUIVI = 300;       // ms entre deux demandes d'état pendant une analyse
var CLE_MEMOIRE = "analyseur-logs.formulaire";

var ECHECS_SUIVI_MAX = 5;          // erreurs réseau tolérées d'affilée avant d'abandonner le suivi

var etat = { total: 0, debut: 0, choisi: null, suivi: null, colonnes: [], echecs: 0, demandePage: 0, sceneChargee: 0 };

// Chaque nature de travail a sa zone d'affichage (bouton, barre, progression, messages) ; un seul travail à la fois.
var ZONES = {
  recherche: { barre: "barre", progression: "progression", messages: "messages" },
  trajectoires: { barre: "traj-barre", progression: "traj-progression", messages: "traj-messages" },
  anomalies: { barre: "ano-barre", progression: "ano-progression", messages: "ano-messages" },
  preanalyse: { barre: "pa-barre", progression: "pa-progression", messages: "pa-messages" }
};
function zone(nature) { return ZONES[nature] || ZONES.recherche; }

function $(id) { return document.getElementById(id); }

function api(chemin, options) {
  var reglages = Object.assign({ credentials: "same-origin", cache: "no-store" }, options || {});
  return fetch(chemin, reglages).then(function (reponse) {
    return reponse.json().catch(function () { return {}; }).then(function (donnees) {
      if (!reponse.ok) {
        if (reponse.status === 404 && donnees.message === "introuvable") {
          // Route inconnue : la page (relue sur le disque) est plus récente que le serveur, lancé avant une mise à jour.
          donnees.message = "le serveur ne connaît pas cette action (" + chemin.split("?")[0] + ") : il a été lancé " +
            "avant une mise à jour de l'outil ; arrêtez l'interface (Ctrl+C ou « Quitter ») et relancez-la";
        }
        var erreur = new Error(donnees.message || ("réponse " + reponse.status));
        erreur.donnees = donnees;
        erreur.code = reponse.status;
        throw erreur;
      }
      return donnees;
    });
  });
}

function poster(chemin, donnees) {
  return api(chemin, { method: "POST", headers: { "Content-Type": "application/json" },
                       body: JSON.stringify(donnees || {}) });
}

function element(nom, texte, classe) {
  var e = document.createElement(nom);
  if (texte !== undefined && texte !== null) { e.textContent = String(texte); }
  if (classe) { e.className = classe; }
  return e;
}

function vider(e) { while (e.firstChild) { e.removeChild(e.firstChild); } }

// ------------------------------------------------------------------ mémoire du formulaire (ce navigateur)

var CHAMPS_MEMORISES = ["profil", "fichiers", "depuis", "jusqua", "regex", "condition", "limite"];

// Choix tirés du profil (champ, règles, colonnes) : retenus ici, appliqués quand le profil est vérifié.
var choixRetenus = { dans: "", regles: [], colonnes: [] };
var profilCourant = null;   // dernière vue du profil vérifié (`vues_json.vue_profil`)

function listeRetenue(valeur) {
  if (Array.isArray(valeur)) { return valeur.filter(function (v) { return typeof v === "string"; }); }
  if (typeof valeur === "string") {   // ancienne mémoire : texte séparé par des virgules
    return valeur.split(",").map(function (v) { return v.trim(); }).filter(function (v) { return v; });
  }
  return [];
}

function memoriser() {
  var valeurs = { recursif: $("recursif").checked, ignorerCasse: $("ignorer-casse").checked,
                  dans: $("dans").value, regles: reglesCochees(), colonnes: colonnesChoisies(),
                  avance: $("avance").open };
  CHAMPS_MEMORISES.forEach(function (id) { valeurs[id] = $(id).value; });
  try { localStorage.setItem(CLE_MEMOIRE, JSON.stringify(valeurs)); } catch (e) { /* stockage indisponible */ }
}

function restaurer() {
  var valeurs = null;
  try { valeurs = JSON.parse(localStorage.getItem(CLE_MEMOIRE) || "null"); } catch (e) { valeurs = null; }
  if (!valeurs) { return; }
  CHAMPS_MEMORISES.forEach(function (id) { if (typeof valeurs[id] === "string") { $(id).value = valeurs[id]; } });
  $("recursif").checked = !!valeurs.recursif;
  $("ignorer-casse").checked = !!valeurs.ignorerCasse;
  $("avance").open = !!valeurs.avance || !!$("condition").value.trim();
  choixRetenus = { dans: typeof valeurs.dans === "string" ? valeurs.dans : "",
                   regles: listeRetenue(valeurs.regles), colonnes: listeRetenue(valeurs.colonnes) };
}

// ------------------------------------------------------------------ listes du formulaire Recherche

function reglesCochees() {
  return Array.prototype.slice.call(document.querySelectorAll("#regles input:checked"))
    .map(function (c) { return c.value; });
}

function colonnesChoisies() {
  return Array.prototype.slice.call($("colonnes").children).map(function (e) { return e.dataset.colonne; });
}

function ajouterColonne(nom) {
  if (!nom || colonnesChoisies().indexOf(nom) >= 0) { return; }
  var etiquette = element("span", null, "etiquette");
  etiquette.dataset.colonne = nom;   // pas data-champ : réservé aux messages d'erreur (vidés au lancement)
  etiquette.appendChild(element("span", nom));
  var retirer = element("button", "×");
  retirer.type = "button";
  retirer.title = "retirer la colonne " + nom;
  retirer.addEventListener("click", function () { etiquette.remove(); majColonnesVides(); memoriser(); });
  etiquette.appendChild(retirer);
  $("colonnes").appendChild(etiquette);
  majColonnesVides();
}

// Colonnes montrées sans choix : celles que calcule `config.champs_par_defaut` (règles cochées, sinon profil).
function colonnesParDefaut(p) {
  var regles = reglesCochees();
  if (!regles.length) {
    return p.champs_recherche.length ? p.champs_recherche.join(", ") : "première ligne de l'entrée";
  }
  var champs = [];
  regles.forEach(function (nom) {
    (p.champs_regles[nom] || []).forEach(function (c) { if (champs.indexOf(c) < 0) { champs.push(c); } });
  });
  return champs.concat(["entrée"]).join(", ");
}

function majColonnesVides() {
  if (profilCourant) { $("colonnes").dataset.defaut = "défaut : " + colonnesParDefaut(profilCourant); }
  var vide = !$("colonnes").children.length;
  $("colonnes").dataset.vide = vide ? ($("colonnes").dataset.defaut || "colonnes du profil") : "";
}

// Remplit les listes à partir du profil vérifié ; garde les choix encore valables (retenus ou en cours).
function remplirListes(p) {
  profilCourant = p;
  var dans = $("dans").options.length > 1 ? $("dans").value : choixRetenus.dans;
  var regles = $("regles").querySelector("input") ? reglesCochees() : choixRetenus.regles;
  var colonnes = $("colonnes").children.length ? colonnesChoisies() : choixRetenus.colonnes;

  var selDans = $("dans");
  while (selDans.options.length > 1) { selDans.remove(1); }
  p.champs_types.forEach(function (c) {
    if (c.type === "str" && c.nom !== "_raw") { selDans.appendChild(element("option", c.nom)); }
  });
  selDans.value = Array.prototype.some.call(selDans.options, function (o) { return o.value === dans; }) ? dans : "";

  var zone = $("regles");
  vider(zone);
  p.regles_entree.forEach(function (nom) {
    var c = element("input");
    c.type = "checkbox";
    c.value = nom;
    c.checked = regles.indexOf(nom) >= 0;
    var l = element("label", null, "case");
    l.appendChild(c);
    l.appendChild(document.createTextNode(" " + nom));
    zone.appendChild(l);
  });
  zone.appendChild(element("span", p.regles_entree.length ? "aucune cochée : toutes les entrées"
                                                          : "aucune règle d'entrée dans ce profil", "discret"));
  if (p.regles_anomalies.length) {   // fenêtres et séquences : pas des critères de recherche, dire où elles sont
    var renvoi = element("span", "fenêtres et séquences (" + p.regles_anomalies.join(", ") + ") : ", "discret");
    var lien = element("button", "onglet Anomalies", "lien");
    lien.type = "button";
    lien.addEventListener("click", function () { choisirOnglet("anomalies"); });
    renvoi.appendChild(lien);
    zone.appendChild(renvoi);
  }

  var ajout = $("colonnes-ajout");
  while (ajout.options.length > 1) { ajout.remove(1); }
  p.champs_types.forEach(function (c) { ajout.appendChild(element("option", c.nom + " (" + c.type + ")")).value = c.nom; });
  vider($("colonnes"));
  colonnes.forEach(function (nom) { if (p.champs.indexOf(nom) >= 0) { ajouterColonne(nom); } });
  majColonnesVides();
}

// ------------------------------------------------------------------ erreurs par champ

var CHAMP_VERS_SAISIE = { profile: "profil", files: "fichiers", from: "depuis", to: "jusqua", regex: "regex",
                          ignore_case: "ignorer-casse", "in": "dans", rules: "regles", match: "condition",
                          fields: "colonnes", limit: "limite", anomaly_rules: "ano-regles",
                          no_incomplete: "ano-sans-incomplets", checks: "pa-controles", details: "pa-details" };

function effacerErreurs() {
  document.querySelectorAll("[data-champ]").forEach(function (p) {
    if (p.id !== "etat-profil") { p.textContent = ""; }
  });
  document.querySelectorAll(".champ-en-erreur").forEach(function (e) { e.classList.remove("champ-en-erreur"); });
  vider($("messages"));
  vider($("traj-messages"));
}

function racineChamp(chemin) {
  var m = /^[a-z_]+/.exec(chemin || "");
  return m ? m[0] : "";
}

function montrerErreurs(donnees, idMessages) {
  var restantes = [];
  (donnees.erreurs || []).forEach(function (e) {
    var racine = racineChamp(e.champ);
    var aide = document.querySelector('[data-champ="' + racine + '"]');
    if (aide) {
      if (aide.classList.contains("ok")) { aide.textContent = ""; }   // remplace « ✓ profil valide »
      aide.classList.remove("ok");
      aide.textContent = (aide.textContent ? aide.textContent + " ; " : "") +
        (e.champ !== racine ? e.champ + " : " : "") + e.message;
      var saisie = $(CHAMP_VERS_SAISIE[racine]);
      if (saisie) { saisie.classList.add("champ-en-erreur"); }
      if (aide.closest("details")) { aide.closest("details").open = true; }   // erreur dans « Avancé » : visible
    } else {
      restantes.push(e.champ + " : " + e.message);
    }
  });
  if (!(donnees.erreurs || []).length) { restantes.push(donnees.message || "erreur"); }
  restantes.forEach(function (texte) { $(idMessages || "messages").appendChild(element("p", texte, "erreur")); });
}

// ------------------------------------------------------------------ profil

function chargerProfils() {
  api("/api/profils").then(function (d) {
    var liste = $("liste-profils");
    vider(liste);
    d.profils.forEach(function (p) {
      var option = element("option");
      option.value = p.nom;
      option.label = p.chemin;
      liste.appendChild(option);
    });
  }).catch(function () { /* sans dossier de profils : saisie libre */ });
}

function verifierProfil() {
  var aide = $("etat-profil");
  aide.classList.remove("ok");
  aide.textContent = "vérification…";
  $("profil").classList.remove("champ-en-erreur");
  return poster("/api/profil", { profile: $("profil").value }).then(function (p) {
    aide.classList.add("ok");
    aide.textContent = "✓ profil valide (« " + p.nom + " », " + p.regles.length + " règle(s)) — " + p.chemin +
      (p.avertissements.length ? " — " + p.avertissements.length + " avertissement(s) : " + p.avertissements.join(" ; ") : "");
    remplirListes(p);
  }).catch(function (e) {
    aide.textContent = "✗ " + ((e.donnees && e.donnees.lignes && e.donnees.lignes.join(" ; ")) || e.message);
    $("profil").classList.add("champ-en-erreur");
  });
}

// ------------------------------------------------------------------ explorateur de dossiers

function taille(octets) {
  if (octets === null || octets === undefined) { return ""; }
  var unites = [["Go", 1073741824], ["Mo", 1048576], ["Ko", 1024]];
  for (var i = 0; i < unites.length; i++) {
    if (octets >= unites[i][1]) { return (octets / unites[i][1]).toFixed(1).replace(".", ",") + " " + unites[i][0]; }
  }
  return octets + " o";
}

function ouvrirDossier(chemin) {
  $("dossier-message").textContent = "";
  return api("/api/dossier?chemin=" + encodeURIComponent(chemin || "")).then(function (d) {
    $("dossier-chemin").value = d.chemin;
    $("dossier-parent").disabled = !d.parent;
    $("dossier-parent").dataset.chemin = d.parent || "";
    var corps = $("dossier-elements");
    vider(corps);
    d.elements.forEach(function (e) {
      var tr = element("tr", null, e.dossier ? "dossier" : "");
      var caseTd = element("td");
      if (!e.dossier) {
        var caseACocher = element("input");
        caseACocher.type = "checkbox";
        caseACocher.dataset.chemin = e.chemin;
        caseACocher.setAttribute("aria-label", "choisir " + e.nom);
        caseTd.appendChild(caseACocher);
      }
      tr.appendChild(caseTd);
      var nom = element("td", e.dossier ? e.nom + "/" : e.nom);
      nom.addEventListener("click", function () {
        if (e.dossier) { ouvrirDossier(e.chemin); }
        else { var c = caseTd.firstChild; if (c) { c.checked = !c.checked; } }
      });
      tr.appendChild(nom);
      tr.appendChild(element("td", taille(e.taille), "nombre"));
      tr.appendChild(element("td", e.modifie || (e.illisible ? "illisible" : "")));
      corps.appendChild(tr);
    });
    if (d.tronque) {
      $("dossier-message").textContent = d.total + " éléments : seuls les " + d.elements.length +
        " premiers sont listés (tapez un motif dans Fichiers, par exemple " + d.chemin + "/app-*.log)";
    }
    try { localStorage.setItem(CLE_MEMOIRE + ".dossier", d.chemin); } catch (e2) { /* rien */ }
  }).catch(function (e) { $("dossier-message").textContent = e.message; });
}

// ------------------------------------------------------------------ export dans un dossier choisi
// Un seul panneau pour tous les exports ; le serveur écrit le fichier (`POST /api/exporter`), sans jamais
// remplacer un fichier existant, et rend le chemin écrit, affiché dans `retour` (zone de l'onglet).

var exportEnCours = null;   // { quoi, regle, retour } de l'export que le panneau prépare

function ouvrirDossierExport(chemin) {
  $("export-dossier-message").textContent = "";
  return api("/api/dossier?chemin=" + encodeURIComponent(chemin || "")).then(function (d) {
    $("export-dossier").value = d.chemin;
    $("export-parent").disabled = !d.parent;
    $("export-parent").dataset.chemin = d.parent || "";
    var corps = $("export-elements");
    vider(corps);
    d.elements.forEach(function (e) {
      var tr = element("tr", null, e.dossier ? "dossier" : "discret");
      var nom = element("td", e.dossier ? e.nom + "/" : e.nom);
      if (e.dossier) { nom.addEventListener("click", function () { ouvrirDossierExport(e.chemin); }); }
      tr.appendChild(nom);
      tr.appendChild(element("td", taille(e.taille), "nombre"));
      tr.appendChild(element("td", e.modifie || ""));
      corps.appendChild(tr);
    });
    if (d.tronque) {
      $("export-dossier-message").textContent = d.total + " éléments : seuls les " + d.elements.length + " premiers sont listés";
    }
  }).catch(function (e) { $("export-dossier-message").textContent = e.message; });
}

// options : quoi (recherche, anomalies, preanalyse-csv, preanalyse-html), regle, extension, retour (id).
function ouvrirExport(options) {
  exportEnCours = options;
  $("export-titre").textContent = options.titre || "Exporter";
  $("export-nom").value = "";
  $("export-nom").placeholder = "automatique : " + (options.prefixe || options.quoi) + "-AAAA-MM-JJ-HHMM." + options.extension;
  $("export-erreur").textContent = "";
  $("export-ok").disabled = false;
  var dernier = "";
  try { dernier = localStorage.getItem(CLE_MEMOIRE + ".dossier-export") || ""; } catch (e) { dernier = ""; }
  ouvrirDossierExport(dernier).then(function () {
    if (dernier && $("export-dossier-message").textContent) { ouvrirDossierExport(""); }   // dossier disparu
  });
  $("export").showModal();
}

function exporterIci() {
  var o = exportEnCours, dossier = $("export-dossier").value.trim();
  if (!o) { return; }
  $("export-erreur").textContent = "";
  $("export-ok").disabled = true;
  $("export-ok").textContent = "écriture…";
  poster("/api/exporter", { quoi: o.quoi, regle: o.regle || null, dossier: dossier, nom: $("export-nom").value.trim() })
    .then(function (d) {
      try { localStorage.setItem(CLE_MEMOIRE + ".dossier-export", dossier); } catch (e) { /* rien */ }
      $("export").close();
      $(o.retour).textContent = "✓ " + taille(d.octets) + " écrits dans " + d.chemin;
    })
    .catch(function (e) { $("export-erreur").textContent = (e.donnees && e.donnees.message) || e.message; })
    .then(function () { $("export-ok").disabled = false; $("export-ok").textContent = "Exporter ici"; });
}

function ajouterFichiers(chemins) {
  var actuels = $("fichiers").value.split("\n").map(function (l) { return l.trim(); }).filter(Boolean);
  chemins.forEach(function (c) { if (actuels.indexOf(c) < 0) { actuels.push(c); } });
  $("fichiers").value = actuels.join("\n");
  memoriser();
  $("explorateur").hidden = true;   // fichiers ajoutés : l'explorateur se referme (« Parcourir… » le rouvre)
  $("fichiers").dispatchEvent(new Event("input"));   // efface une erreur affichée sous Fichiers
}

// ------------------------------------------------------------------ formulaire commun replié en une ligne

function replierJeu(oui) {
  if (oui) { majResume(); }
  $("jeu").hidden = oui;
  $("jeu-resume").hidden = !oui;
}

function majResume() {
  var fichiers = $("fichiers").value.split("\n").map(function (l) { return l.trim(); }).filter(Boolean);
  var depuis = $("depuis").value.trim(), jusqua = $("jusqua").value.trim();
  var zone = $("resume-texte");
  vider(zone);
  zone.appendChild(element("strong", "Profil "));
  zone.appendChild(document.createTextNode(($("profil").value.trim() || "—") + " · "));
  zone.appendChild(element("strong", "Fichiers "));
  zone.appendChild(document.createTextNode((fichiers.length === 1 ? fichiers[0] : fichiers.length ? fichiers.length + " fichiers ou dossiers" : "—") + " · "));
  zone.appendChild(element("strong", "Période "));
  zone.appendChild(document.createTextNode(depuis || jusqua ? (depuis || "début") + " → " + (jusqua || "fin") : "tout"));
  zone.title = fichiers.join("\n");
}

var ONGLETS = ["accueil", "recherche", "anomalies", "preanalyse", "trajectoires", "regles"];

function ongletActif() {
  return ONGLETS.filter(function (nom) { return !$("onglet-" + nom).hidden; })[0] || "recherche";
}

function basculerExplorateur() {
  var explorateur = $("explorateur");
  explorateur.hidden = !explorateur.hidden;
  if (!explorateur.hidden) {
    var dernier = "";
    try { dernier = localStorage.getItem(CLE_MEMOIRE + ".dossier") || ""; } catch (e) { dernier = ""; }
    ouvrirDossier(dernier);
  }
}

// ------------------------------------------------------------------ recherche et suivi du travail

function formulaire(compter) {
  var limite = $("limite").value.trim();
  var nombre = limite === "" ? null : Number(limite);
  return {
    profile: $("profil").value,
    files: $("fichiers").value.split("\n"),
    recursive: $("recursif").checked,
    from: $("depuis").value,
    to: $("jusqua").value,
    regex: $("regex").value,
    ignore_case: $("ignorer-casse").checked,
    "in": $("dans").value,
    rules: reglesCochees(),
    match: $("condition").value,
    fields: colonnesChoisies(),
    limit: limite === "" ? null : (Number.isInteger(nombre) ? nombre : -1),
    count: !!compter
  };
}

function lancer(compter) {
  if ($("lancer").disabled) { return; }   // double clic : une seule demande
  effacerErreurs();
  memoriser();
  occupe(true);
  etat.ongletLancement = "recherche";
  $("annuler").disabled = true;
  poster("/api/recherche", formulaire(compter)).then(function (d) {
    $("resultats").hidden = true;
    replierJeu(true);
    suivre(d.travail);
  }).catch(function (e) { occupe(false); replierJeu(false); montrerErreurs(e.donnees || { message: e.message }); });
}

function occupe(oui, nature) {
  $("lancer").disabled = oui;
  $("compter").disabled = oui;
  $("traj-lancer").disabled = oui;
  $("ano-lancer").disabled = $("ano-compter").disabled = oui;
  $("pa-lancer").disabled = oui;
  $("pa-annuler").disabled = !oui;
  $("pa-barre").hidden = !(oui && zone(nature) === ZONES.preanalyse);
  $("annuler").disabled = !oui;
  $("traj-annuler").disabled = !oui;
  $("ano-annuler").disabled = !oui;
  $("barre").hidden = !(oui && zone(nature) === ZONES.recherche);
  $("traj-barre").hidden = !(oui && zone(nature) === ZONES.trajectoires);
  $("ano-barre").hidden = !(oui && zone(nature) === ZONES.anomalies);
}

function suivre(travail) {
  if (etat.suivi) { clearTimeout(etat.suivi); etat.suivi = null; }
  afficherTravail(travail);
  if (travail && travail.statut === "en_cours") {
    etat.suivi = setTimeout(function () {
      api("/api/travail").then(function (d) { etat.echecs = 0; suivre(d.travail); })
        .catch(function (e) {
          etat.echecs += 1;
          if (etat.echecs < ECHECS_SUIVI_MAX) { suivre(travail); return; }   // l'analyse continue côté serveur
          $(zone(travail.nature).progression).textContent = "suivi impossible : " + e.message + " (rechargez la page pour le reprendre)";
          occupe(false);
        });
    }, INTERVALLE_SUIVI);
  }
}

function afficherTravail(travail) {
  if (!travail) { occupe(false); return; }
  var enCours = travail.statut === "en_cours", z = zone(travail.nature);
  occupe(enCours, travail.nature);
  var barre = $(z.barre);
  if (travail.pourcent === null || travail.pourcent === undefined) { barre.removeAttribute("value"); }
  else { barre.value = travail.pourcent; }
  $(z.progression).textContent = enCours
    ? (travail.annulation_demandee ? "annulation…" : (travail.progression_texte || "démarrage…"))
    : ({ termine: "terminé", annule: "annulé", erreur: "échec" }[travail.statut] || travail.statut) +
      " en " + travail.ecoule.toFixed(1).replace(".", ",") + " s";
  var messages = $(z.messages);
  vider(messages);
  travail.messages.forEach(function (m) { messages.appendChild(element("p", m, "erreur")); });
  travail.avertissements.forEach(function (m) { messages.appendChild(element("p", m, "avertissement")); });
  if (travail.statut === "erreur") { replierJeu(false); }   // corriger le profil, les fichiers ou la période
  if (enCours || !travail.resultat) { return; }
  noterResultat(travail);
  if (travail.nature === "trajectoires") { montrerTrajectoires(travail); }
  else if (travail.nature === "anomalies") { if (window.Anomalies) { window.Anomalies.montrer(travail); } }
  else if (travail.nature === "preanalyse") { if (window.Preanalyse) { window.Preanalyse.montrer(travail); } }
  else { montrerResultat(travail.resultat); }
}

// Une ligne pour le cadre « Derniers résultats » de l'Accueil : la première phrase du bilan du travail.
function noterResultat(travail) {
  if (!window.Accueil) { return; }
  var res = travail.resultat;
  var texte = travail.nature === "preanalyse" ? res.verdict : (res.bilan && res.bilan[0]);
  // un verdict de pré-analyse arrêtée le dit déjà (« non conclue »)
  if (texte && travail.statut === "annule" && travail.nature !== "preanalyse") { texte += " (analyse arrêtée)"; }
  // numéro + durée : après un redémarrage du serveur, les numéros repartent à 1
  window.Accueil.noter(travail.nature, travail.numero + "/" + travail.ecoule, texte, $("profil").value.trim());
}

function montrerTrajectoires(travail) {
  var messages = $("traj-messages");
  travail.resultat.bilan.forEach(function (l, i) { messages.appendChild(element("p", l, i ? "avertissement" : "")); });
  if (etat.sceneChargee === travail.numero || !window.Trajectoires) { return; }
  etat.sceneChargee = travail.numero;
  if (etat.ongletLancement === "trajectoires") { choisirOnglet("trajectoires"); }   // pas au rechargement de la page
  window.Trajectoires.charger().catch(function (e) { messages.appendChild(element("p", "vue 3D impossible : " + e.message, "erreur")); });
}

function lancerTrajectoires() {
  if ($("traj-lancer").disabled) { return; }
  effacerErreurs();
  memoriser();
  occupe(true, "trajectoires");
  etat.ongletLancement = "trajectoires";
  $("traj-annuler").disabled = true;
  poster("/api/trajectoires", formulaire(false)).then(function (d) { replierJeu(true); suivre(d.travail); })
    .catch(function (e) { occupe(false); replierJeu(false); montrerErreurs(e.donnees || { message: e.message }, "traj-messages"); });
}

function choisirOnglet(nom) {
  document.querySelectorAll("#onglets .onglet").forEach(function (b) {
    var actif = b.dataset.onglet === nom;
    b.classList.toggle("actif", actif);
    b.setAttribute("aria-selected", String(actif));
    if (actif) { $("titre-onglet").textContent = b.textContent.trim(); }   // titre de la barre du haut
  });
  ONGLETS.forEach(function (n) { $("onglet-" + n).hidden = n !== nom; });
  // Formulaire commun : déplié sur l'Accueil ; ailleurs replié en une ligne (« Modifier » ramène à l'Accueil,
  // une erreur sur le profil, les fichiers ou la période le déplie sur place).
  replierJeu(nom !== "accueil");
  if (nom === "accueil" && window.Accueil) { window.Accueil.ouvrir(); }
  document.body.classList.toggle("mode-traj", nom === "trajectoires");   // pleine hauteur, sans défilement
  if (nom === "trajectoires" && window.Trajectoires) { window.Trajectoires.rafraichir(); }
  if (nom === "regles" && window.Regles) { window.Regles.ouvrir(false); }   // profil du formulaire commun
  if (nom === "anomalies" && window.Anomalies) { window.Anomalies.ouvrir(); }
  if (nom === "preanalyse" && window.Preanalyse) { window.Preanalyse.ouvrir(); }
  try { localStorage.setItem(CLE_MEMOIRE + ".onglet", nom); } catch (e) { /* rien */ }
}

function montrerResultat(resultat) {
  etat.total = resultat.publies;
  etat.colonnes = resultat.colonnes;
  $("bilan").textContent = resultat.bilan[0] || "";
  var messages = $("messages");
  resultat.bilan.slice(1).forEach(function (l) { messages.appendChild(element("p", l, "avertissement")); });
  $("resultats").hidden = resultat.compte_seulement;
  $("exporter").hidden = resultat.compte_seulement || resultat.publies === 0;
  $("exporter-retour").textContent = "";
  if (resultat.compte_seulement) { return; }
  var entetes = $("entetes");
  vider(entetes);
  resultat.colonnes.forEach(function (c) { entetes.appendChild(element("th", c)); });
  fermerDetail();
  chargerPage(0);
}

function chargerPage(debut) {
  debut = Math.max(0, Math.min(debut, Math.max(0, etat.total - 1)));
  debut = debut - (debut % TAILLE_PAGE);
  var numero = ++etat.demandePage;   // clics rapides : seule la dernière page demandée s'affiche
  return api("/api/resultats?debut=" + debut + "&n=" + TAILLE_PAGE).then(function (d) {
    if (numero !== etat.demandePage) { return; }
    etat.debut = d.debut;
    var corps = $("lignes");
    vider(corps);
    d.lignes.forEach(function (l) {
      var tr = element("tr");
      tr.dataset.index = l.index;
      if (etat.choisi === l.index) { tr.classList.add("choisi"); }
      tr.appendChild(element("td", l.date));
      tr.appendChild(element("td", l.fichier + ":" + l.ligne));
      l.valeurs.forEach(function (v) { tr.appendChild(element("td", v)); });
      tr.addEventListener("click", function () { montrerEntree(l.index, l.fichier + ":" + l.ligne); });
      corps.appendChild(tr);
    });
    var fin = Math.min(d.debut + d.lignes.length, etat.total);
    $("position").textContent = etat.total === 0 ? "aucun résultat" :
      (d.debut + 1) + "–" + fin + " sur " + etat.total;
    $("premiere").disabled = $("precedente").disabled = d.debut === 0;
    $("suivante").disabled = $("derniere").disabled = fin >= etat.total;
  }).catch(function (e) { $("position").textContent = e.message; });
}

function allerADate() {
  var quand = $("aller-date").value.trim();
  if (!quand) { return; }
  api("/api/resultats/date?quand=" + encodeURIComponent(quand)).then(function (d) {
    etat.choisi = d.index < etat.total ? d.index : null;
    chargerPage(d.index);
  }).catch(function (e) {
    var d = e.donnees;
    $("position").textContent = (d && d.erreurs && d.erreurs.length) ? d.erreurs[0].message : e.message;
  });
}

function montrerEntree(index, titre) {
  etat.choisi = index;
  document.querySelectorAll("#lignes tr").forEach(function (tr) {
    tr.classList.toggle("choisi", Number(tr.dataset.index) === index);
  });
  $("detail").hidden = false;
  $("detail-titre").textContent = titre;
  $("detail-texte").textContent = "relecture de l'entrée…";
  api("/api/entree?index=" + index).then(function (d) {
    var texte = d.lignes.join("\n");
    if (d.tronquee) { texte += "\n… (entrée coupée à " + d.max_lignes + " lignes, réglage max_entry_lines du profil)"; }
    $("detail-titre").textContent = d.fichier + ":" + d.ligne;
    $("detail-texte").textContent = texte;
  }).catch(function (e) { $("detail-texte").textContent = e.message; });
}

function fermerDetail() {
  etat.choisi = null;
  $("detail").hidden = true;
  document.querySelectorAll("#lignes tr.choisi").forEach(function (tr) { tr.classList.remove("choisi"); });
}

// ------------------------------------------------------------------ quitter

function quitter() {
  $("quitter").disabled = true;
  poster("/api/quitter", {})
    .then(function () {
      $("connexion").textContent = "serveur arrêté : vous pouvez fermer cette fenêtre";
      document.querySelectorAll("main button, main input, main textarea").forEach(function (e) { e.disabled = true; });
    })
    .catch(function (e) { $("quitter").disabled = false; $("connexion").textContent = "arrêt impossible : " + e.message; });
}

// ------------------------------------------------------------------ démarrage

document.addEventListener("DOMContentLoaded", function () {
  restaurer();
  $("quitter").addEventListener("click", quitter);
  $("verifier").addEventListener("click", verifierProfil);
  $("profil").addEventListener("change", function () { memoriser(); if ($("profil").value.trim()) { verifierProfil(); } });
  $("parcourir").addEventListener("click", basculerExplorateur);
  $("fermer-explorateur").addEventListener("click", basculerExplorateur);
  $("export-parent").addEventListener("click", function () { ouvrirDossierExport($("export-parent").dataset.chemin); });
  $("export-aller").addEventListener("click", function () { ouvrirDossierExport($("export-dossier").value); });
  $("export-dossier").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") { ev.preventDefault(); ouvrirDossierExport($("export-dossier").value); }
  });
  $("export-nom").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { exporterIci(); } });
  $("export-ok").addEventListener("click", exporterIci);
  $("export-annuler").addEventListener("click", function () { $("export").close(); });
  $("exporter").addEventListener("click", function () {
    ouvrirExport({ quoi: "recherche", extension: "csv", titre: "Exporter les résultats en CSV", retour: "exporter-retour" });
  });
  $("dossier-aller").addEventListener("click", function () { ouvrirDossier($("dossier-chemin").value); });
  $("dossier-chemin").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") { ouvrirDossier($("dossier-chemin").value); }
  });
  $("dossier-parent").addEventListener("click", function () { ouvrirDossier($("dossier-parent").dataset.chemin); });
  $("ajouter-selection").addEventListener("click", function () {
    var coches = Array.prototype.slice.call(document.querySelectorAll("#dossier-elements input:checked"));
    ajouterFichiers(coches.map(function (c) { return c.dataset.chemin; }));
    coches.forEach(function (c) { c.checked = false; });
  });
  $("ajouter-dossier").addEventListener("click", function () { ajouterFichiers([$("dossier-chemin").value]); });
  $("lancer").addEventListener("click", function () { lancer(false); });
  $("colonnes-ajout").addEventListener("change", function () {
    ajouterColonne($("colonnes-ajout").value);
    $("colonnes-ajout").value = "";
    memoriser();
  });
  $("regles").addEventListener("change", function () { majColonnesVides(); memoriser(); });
  $("dans").addEventListener("change", memoriser);
  $("compter").addEventListener("click", function () { lancer(true); });
  // Une erreur sous un champ disparaît dès qu'on modifie ce champ (sinon elle reste jusqu'au prochain lancement).
  Object.keys(CHAMP_VERS_SAISIE).forEach(function (champ) {
    var saisie = $(CHAMP_VERS_SAISIE[champ]), aide = document.querySelector('[data-champ="' + champ + '"]');
    if (!saisie || !aide || aide.id === "etat-profil") { return; }
    saisie.addEventListener("input", function () {
      saisie.classList.remove("champ-en-erreur");
      aide.textContent = "";
    });
  });
  $("traj-lancer").addEventListener("click", lancerTrajectoires);
  $("resume-modifier").addEventListener("click", function () { choisirOnglet("accueil"); $("profil").focus(); });
  $("resume-lire").addEventListener("click", function () {
    var actif = ongletActif();
    if (actif === "trajectoires") { lancerTrajectoires(); }
    else if (actif === "regles") { replierJeu(false); $("profil").focus(); }
    else if (actif === "anomalies") { window.Anomalies.lancer(false); }
    else if (actif === "preanalyse") { window.Preanalyse.lancer(); }
    else { lancer(false); }
  });
  $("traj-annuler").addEventListener("click", function () {
    $("traj-annuler").disabled = true;
    poster("/api/travail/annuler", {}).catch(function (e) { $("traj-progression").textContent = e.message; });
  });
  $("onglets").addEventListener("click", function (ev) {
    var b = ev.target.closest(".onglet");
    if (b) { choisirOnglet(b.dataset.onglet); }
  });
  var ongletRetenu = null;
  try { ongletRetenu = localStorage.getItem(CLE_MEMOIRE + ".onglet"); } catch (e) { ongletRetenu = null; }
  choisirOnglet(ongletRetenu && ONGLETS.indexOf(ongletRetenu) >= 0 ? ongletRetenu : "accueil");
  $("annuler").addEventListener("click", function () {
    $("annuler").disabled = true;
    poster("/api/travail/annuler", {}).catch(function (e) { $("progression").textContent = e.message; });
  });
  document.querySelectorAll(".grille input").forEach(function (saisie) {
    saisie.addEventListener("keydown", function (ev) { if (ev.key === "Enter" && !$("lancer").disabled) { lancer(false); } });
  });
  $("premiere").addEventListener("click", function () { chargerPage(0); });
  $("precedente").addEventListener("click", function () { chargerPage(etat.debut - TAILLE_PAGE); });
  $("suivante").addEventListener("click", function () { chargerPage(etat.debut + TAILLE_PAGE); });
  $("derniere").addEventListener("click", function () { chargerPage(etat.total - 1); });
  $("aller").addEventListener("click", allerADate);
  $("aller-date").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { allerADate(); } });
  $("fermer-detail").addEventListener("click", fermerDetail);

  api("/api/etat").then(function (e) {
    $("version").textContent = "version " + e.version + " · Python " + e.python;
    var bandeau = $("avertissements");   // textes du serveur (Api.avertissements), affichés tels quels
    vider(bandeau);
    (e.avertissements || []).forEach(function (m) { bandeau.appendChild(element("p", "⚠ " + m)); });
    bandeau.hidden = !bandeau.children.length;
    $("connexion").textContent = "";
    if (e.travail) { suivre(e.travail); }   // page rechargée pendant une analyse : on reprend le suivi
  }).catch(function (e) { $("connexion").textContent = "serveur injoignable : " + e.message; });
  chargerProfils();
  if ($("profil").value.trim()) { verifierProfil(); }
});

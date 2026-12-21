// Onglet Pré-analyse : ce que fait `analyseur-logs pre-analyse` (contrôles « interdit » et « attendu » du profil,
// un verdict OK / KO / INCERTAIN par contrôle), sur le formulaire commun. Aucune logique métier ici : le serveur
// lit, vérifie et rend les textes de la CLI ; la page les affiche et relit au clic une entrée citée. Texte inséré
// par textContent seulement. Suivi du travail par app.js (suivre, afficherTravail), qui appelle
// `Preanalyse.montrer` à la fin ; outils d'app.js : $, api, poster, element, vider.
"use strict";

window.Preanalyse = (function () {
  var CLE_CONTROLES = "analyseur-logs.preanalyse.controles";   // contrôles décochés, par profil
  var p = { profil: null, controles: [], resultat: null, choisi: null };

  function decoches() {
    try { return JSON.parse(localStorage.getItem(CLE_CONTROLES) || "{}"); } catch (e) { return {}; }
  }

  function retenirDecoches() {
    var tous = decoches();
    tous[p.profil] = Array.prototype.filter.call(document.querySelectorAll("#pa-controles input"), function (c) { return !c.checked; })
      .map(function (c) { return c.value; });
    try { localStorage.setItem(CLE_CONTROLES, JSON.stringify(tous)); } catch (e) { /* stockage indisponible */ }
  }

  // ------------------------------------------------------------------ contrôles du profil (relus à chaque affichage)

  function ouvrir() {
    var profil = $("profil").value.trim();
    if (!profil) { return; }
    var zone = $("pa-controles");
    poster("/api/profil", { profile: profil }).then(function (v) {
      if (profil !== $("profil").value.trim()) { return; }   // profil changé entre-temps : réponse périmée
      p.profil = profil;
      p.controles = v.controles.map(function (c) { return c.nom; });
      var sans = decoches()[profil] || [];
      vider(zone);
      v.controles.forEach(function (c) {
        var boite = element("input");
        boite.type = "checkbox";
        boite.value = c.nom;
        boite.checked = sans.indexOf(c.nom) < 0;
        var l = element("label", null, "case");
        l.title = c.type + (c.description ? " — " + c.description : "");
        l.appendChild(boite);
        l.appendChild(document.createTextNode(" " + c.nom));
        zone.appendChild(l);
      });
      if (!v.controles.length) {
        zone.appendChild(element("span", "ce profil n'a pas de section « preanalyse » (voir le guide, §12 de la grammaire)", "discret"));
      }
      $("pa-lancer").disabled = !v.controles.length;
    }).catch(function (e) {
      p.profil = null;
      vider(zone);
      zone.appendChild(element("span", "profil : " + e.message, "erreur"));
    });
  }

  function controlesCoches() {
    return Array.prototype.filter.call(document.querySelectorAll("#pa-controles input"), function (c) { return c.checked; })
      .map(function (c) { return c.value; });
  }

  // ------------------------------------------------------------------ lancement (suivi par app.js)

  function lancer() {
    if ($("pa-lancer").disabled) { return; }   // double clic, ou travail en cours
    var choisis = controlesCoches();
    effacerErreurs();
    vider($("pa-messages"));
    if (p.controles.length && !choisis.length) {
      $("pa-messages").appendChild(element("p", "cochez au moins un contrôle", "erreur"));
      return;
    }
    memoriser();
    var f = formulaire(false), details = $("pa-details").value.trim(), n = Number(details);
    var corps = { profile: f.profile, files: f.files, recursive: f.recursive, from: f.from, to: f.to,
                  checks: choisis.length === p.controles.length ? [] : choisis,   // [] : tous
                  details: details === "" ? null : (Number.isInteger(n) ? n : -1) };
    occupe(true, "preanalyse");
    etat.ongletLancement = "preanalyse";
    $("pa-annuler").disabled = true;
    poster("/api/preanalyse", corps).then(function (d) {
      $("pa-resultats").hidden = true;
      replierJeu(true);
      suivre(d.travail);
    }).catch(function (e) { occupe(false); replierJeu(false); montrerErreurs(e.donnees || { message: e.message }, "pa-messages"); });
  }

  // ------------------------------------------------------------------ verdicts

  function montrer(travail) {
    $("pa-exporter-retour").textContent = "";
    var res = travail.resultat;
    p.resultat = res;
    p.choisi = null;
    $("pa-verdict").textContent = res.verdict;
    $("pa-periode").textContent = res.periode;
    $("pa-rapport").hidden = $("pa-exporter").hidden = !res.conclu;
    var corps = $("pa-lignes");
    vider(corps);
    res.controles.forEach(function (c, i) {
      var tr = element("tr");
      var statut = element("td");
      statut.appendChild(element("span", c.statut, "pa-statut pa-" + c.statut));
      tr.appendChild(statut);
      tr.appendChild(element("td", c.nom));
      tr.appendChild(element("td", c.type));
      var resultat = element("td", c.resume);
      if (c.description) { resultat.appendChild(element("div", c.description, "pa-description")); }
      tr.appendChild(resultat);
      tr.title = c.details.length ? "cliquer pour le détail" : "";
      tr.tabIndex = 0;   // utilisable au clavier : Entrée ou Espace ouvre le détail
      tr.addEventListener("click", function () { montrerDetail(i, tr); });
      tr.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); montrerDetail(i, tr); }
      });
      corps.appendChild(tr);
    });
    $("pa-detail").hidden = true;
    $("pa-resultats").hidden = false;
    if (etat.ongletLancement === "preanalyse" && typeof choisirOnglet === "function") { choisirOnglet("preanalyse"); }
    var premier = res.controles.filter(function (c) { return c.statut !== "OK" && c.details.length; })[0];
    if (premier) { montrerDetail(res.controles.indexOf(premier), corps.children[res.controles.indexOf(premier)]); }
  }

  function montrerDetail(i, tr) {
    var c = p.resultat.controles[i];
    p.choisi = i;
    document.querySelectorAll("#pa-lignes tr.choisi").forEach(function (x) { x.classList.remove("choisi"); });
    tr.classList.add("choisi");
    $("pa-detail-titre").textContent = "[" + c.statut + "] " + c.nom + " · " + c.type;
    $("pa-detail-lignes").textContent = c.details.length ? c.details.join("\n") : "rien à signaler pour ce contrôle";
    var liste = $("pa-positions");
    vider(liste);
    c.positions.forEach(function (pos) {
      var li = element("li");
      var b = element("button", pos.date + "  " + pos.nom + ":" + pos.ligne);
      b.type = "button";
      b.title = (pos.texte ? pos.texte + " — " : "") + "afficher l'entrée complète, relue dans le log";
      b.addEventListener("click", function () { montrerEntree(pos); });
      li.appendChild(b);
      liste.appendChild(li);
    });
    $("pa-entree").hidden = true;
    $("pa-detail").hidden = false;
  }

  function montrerEntree(pos) {
    var pre = $("pa-entree");
    pre.hidden = false;
    pre.textContent = "lecture…";
    api("/api/preanalyse/entree?fichier=" + pos.fichier + "&ligne=" + pos.ligne).then(function (d) {
      pre.textContent = d.fichier + ":" + d.ligne + "\n\n" + d.lignes.join("\n") +
        (d.tronquee ? "\n[… entrée tronquée à " + d.max_lignes + " lignes]" : "");
    }).catch(function (e) { pre.textContent = e.message; });
  }

  function brancher() {
    $("pa-lancer").addEventListener("click", lancer);
    $("pa-annuler").addEventListener("click", function () {
      $("pa-annuler").disabled = true;
      poster("/api/travail/annuler", {}).catch(function (e) { $("pa-progression").textContent = e.message; });
    });
    $("pa-controles").addEventListener("change", retenirDecoches);
    $("pa-details").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { lancer(); } });
    $("pa-fermer-detail").addEventListener("click", function () { $("pa-detail").hidden = true; });
    $("pa-exporter").addEventListener("click", function () {
      ouvrirExport({ quoi: "preanalyse-csv", extension: "csv", prefixe: "pre-analyse", retour: "pa-exporter-retour",
                     titre: "Exporter les verdicts en CSV" });
    });
    $("pa-rapport").addEventListener("click", function () {
      ouvrirExport({ quoi: "preanalyse-html", extension: "html", prefixe: "pre-analyse", retour: "pa-exporter-retour",
                     titre: "Enregistrer le rapport HTML" });
    });
    $("profil").addEventListener("change", function () { if (!$("onglet-preanalyse").hidden) { ouvrir(); } });
  }

  document.addEventListener("DOMContentLoaded", brancher);
  return { ouvrir: ouvrir, lancer: lancer, montrer: montrer };
})();

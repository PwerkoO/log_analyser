// Onglet Pré-analyse : ce que fait `analyseur-logs pre-analyse` (contrôles « interdit » et « attendu » du profil,
// un verdict OK / KO / INCERTAIN par contrôle), sur le formulaire commun. Aucune logique métier ici : le serveur
// lit, vérifie et rend les textes de la CLI ; la page les affiche et relit au clic une entrée citée. Texte inséré
// par textContent seulement. Suivi du travail par app.js (suivre, afficherTravail), qui appelle
// `Preanalyse.montrer` à la fin ; outils d'app.js : $, api, poster, element, vider.
"use strict";

window.Preanalyse = (function () {
  var CLE_CONTROLES = "analyseur-logs.preanalyse.controles";   // contrôles décochés, par profil
  var p = { profil: null, controles: [], resultat: null };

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

  var ORDRE_STATUT = { KO: 0, INCERTAIN: 1, OK: 2 };

  // une ligne par contrôle (KO et INCERTAIN d'abord, ordre du profil ensuite) : verdict, ce que vérifie le
  // contrôle, pourquoi ; un clic la déplie sur place pour montrer ses cas, et un clic sur un cas relit l'entrée
  function montrer(travail) {
    $("pa-exporter-retour").textContent = "";
    var res = travail.resultat;
    p.resultat = res;
    $("pa-verdict").textContent = res.verdict;
    $("pa-periode").textContent = res.periode;
    $("pa-rapport").hidden = $("pa-exporter").hidden = !res.conclu;
    var liste = $("pa-lignes");
    vider(liste);
    var tries = res.controles.map(function (c, i) { return { c: c, i: i }; }).sort(function (a, b) {
      return (ORDRE_STATUT[a.c.statut] - ORDRE_STATUT[b.c.statut]) || (a.i - b.i);
    });
    var premier = null;
    tries.forEach(function (x) {
      var li = ligneControle(x.c);
      liste.appendChild(li);
      if (!premier && x.c.statut !== "OK" && x.c.groupes.length) { premier = li; }
    });
    $("pa-resultats").hidden = false;
    if (etat.ongletLancement === "preanalyse" && typeof choisirOnglet === "function") { choisirOnglet("preanalyse"); }
    if (premier) { deplier(premier, true); }
  }

  function ligneControle(c) {
    var li = element("li", null, "pa-controle pa-bord-" + c.statut);
    var tete = element("button", null, "pa-tete");
    tete.type = "button";
    tete.appendChild(element("span", c.statut, "pa-statut pa-" + c.statut));
    var texte = element("span", null, "pa-texte");
    var titre = element("span", c.titre, "pa-titre");
    texte.appendChild(titre);
    if (c.titre !== c.nom) { texte.appendChild(element("span", c.nom, "pa-nom")); }
    texte.appendChild(element("span", c.raison, "pa-raison"));
    tete.appendChild(texte);
    var corps = element("div", null, "pa-corps");
    corps.hidden = true;
    if (c.groupes.length) {
      tete.appendChild(element("span", "▸", "pa-fleche"));
      tete.setAttribute("aria-expanded", "false");
      tete.title = "afficher les cas";
      tete.addEventListener("click", function () { deplier(li, corps.hidden); });
      remplirCorps(corps, c);
    } else {
      tete.classList.add("pa-sans-cas");
      tete.disabled = true;
    }
    li.appendChild(tete);
    li.appendChild(corps);
    return li;
  }

  function deplier(li, ouvrir) {
    var tete = li.querySelector(".pa-tete"), corps = li.querySelector(".pa-corps");
    corps.hidden = !ouvrir;
    tete.setAttribute("aria-expanded", ouvrir ? "true" : "false");
    tete.title = ouvrir ? "replier" : "afficher les cas";
    li.classList.toggle("ouvert", ouvrir);
  }

  function remplirCorps(corps, c) {
    var entree = element("pre", null, "pa-entree");
    entree.hidden = true;
    c.groupes.forEach(function (g) {
      corps.appendChild(element("p", g.titre, "discret pa-groupe"));
      var table = element("table", null, "pa-cas");
      var tbody = element("tbody");
      g.lignes.forEach(function (cas) {
        var tr = element("tr");
        tr.appendChild(element("td", cas.date, "mono"));
        tr.appendChild(element("td", cas.lieu, "mono"));
        tr.appendChild(element("td", cas.texte, "mono pa-cas-texte"));
        if (cas.fichier !== undefined) {
          tr.tabIndex = 0;   // utilisable au clavier : Entrée ou Espace relit l'entrée
          tr.title = "afficher l'entrée complète, relue dans le log";
          var ouvrir = function () {
            corps.querySelectorAll("tr.choisi").forEach(function (x) { x.classList.remove("choisi"); });
            tr.classList.add("choisi");
            montrerEntree(cas, entree);
          };
          tr.addEventListener("click", ouvrir);
          tr.addEventListener("keydown", function (ev) {
            if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ouvrir(); }
          });
        }
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      var cadre = element("div", null, "tableau pa-tableau-cas");
      cadre.appendChild(table);
      corps.appendChild(cadre);
      if (g.reste) { corps.appendChild(element("p", g.reste, "discret")); }
    });
    corps.appendChild(entree);
  }

  function montrerEntree(cas, pre) {
    pre.hidden = false;
    pre.textContent = "lecture…";
    api("/api/preanalyse/entree?fichier=" + cas.fichier + "&ligne=" + cas.ligne).then(function (d) {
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

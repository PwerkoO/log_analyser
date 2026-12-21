// Onglet Anomalies : ce que fait `analyseur-logs anomalies` (rafales des fenêtres, suivis, manques et incomplets
// des séquences), sur le formulaire commun. Aucune logique métier ici : la page choisit les règles et les options,
// le serveur lit, détecte, range les détections par date de fin et rend des pages déjà mises en texte (les mêmes
// textes que dans le terminal). Texte inséré par textContent seulement. Le suivi du travail passe par app.js
// (suivre, afficherTravail), qui appelle `Anomalies.montrer` à la fin ; outils d'app.js : $, api, poster, element, vider.
"use strict";

window.Anomalies = (function () {
  var CLE_REGLES = "analyseur-logs.anomalies.regles";   // règles décochées, par profil
  var a = { profil: null, regles: [], resultat: null, filtre: "", debut: 0, total: 0, choisi: null, demande: 0 };

  function decochees() {
    try { return JSON.parse(localStorage.getItem(CLE_REGLES) || "{}"); } catch (e) { return {}; }
  }

  function retenirDecochees() {
    var toutes = decochees();
    toutes[a.profil] = Array.prototype.filter.call(document.querySelectorAll("#ano-regles input"), function (c) { return !c.checked; })
      .map(function (c) { return c.value; });
    try { localStorage.setItem(CLE_REGLES, JSON.stringify(toutes)); } catch (e) { /* stockage indisponible */ }
  }

  // ------------------------------------------------------------------ règles du profil

  function ouvrir() {
    var profil = $("profil").value.trim();
    if (!profil) { return; }   // relu à chaque affichage : des règles ont pu changer dans l'onglet Règles
    var zone = $("ano-regles");
    poster("/api/profil", { profile: profil }).then(function (p) {
      if (profil !== $("profil").value.trim()) { return; }   // profil changé entre-temps : réponse périmée
      a.profil = profil;
      a.regles = p.regles_anomalies;
      var sans = decochees()[profil] || [];
      vider(zone);
      a.regles.forEach(function (nom) {
        var c = element("input");
        c.type = "checkbox";
        c.value = nom;
        c.checked = sans.indexOf(nom) < 0;
        var l = element("label", null, "case");
        l.appendChild(c);
        l.appendChild(document.createTextNode(" " + nom));
        zone.appendChild(l);
      });
      if (!a.regles.length) {
        zone.appendChild(element("span", "ce profil n'a ni fenêtre ni séquence : rien à détecter (voir l'onglet Règles)", "discret"));
      }
      $("ano-lancer").disabled = $("ano-compter").disabled = !a.regles.length;
    }).catch(function (e) {
      a.profil = null;
      vider(zone);
      zone.appendChild(element("span", "profil : " + e.message, "erreur"));
    });
  }

  function reglesCochees() {
    return Array.prototype.filter.call(document.querySelectorAll("#ano-regles input"), function (c) { return c.checked; })
      .map(function (c) { return c.value; });
  }

  // ------------------------------------------------------------------ lancement (suivi par app.js)

  function lancer(compter) {
    if ($("ano-lancer").disabled) { return; }   // double clic, ou travail en cours
    var choisies = reglesCochees();
    effacerErreurs();
    vider($("ano-messages"));
    if (a.regles.length && !choisies.length) {
      $("ano-messages").appendChild(element("p", "cochez au moins une règle", "erreur"));
      return;
    }
    memoriser();
    var f = formulaire(false);
    var corps = { profile: f.profile, files: f.files, recursive: f.recursive, from: f.from, to: f.to,
                  anomaly_rules: choisies.length === a.regles.length ? [] : choisies,   // [] : toutes
                  count: !!compter, no_incomplete: $("ano-sans-incomplets").checked, details: $("ano-details").checked };
    occupe(true, "anomalies");
    etat.ongletLancement = "anomalies";
    $("ano-annuler").disabled = true;
    poster("/api/anomalies", corps).then(function (d) {
      $("ano-resultats").hidden = true;
      replierJeu(true);
      suivre(d.travail);
    }).catch(function (e) { occupe(false); replierJeu(false); montrerErreurs(e.donnees || { message: e.message }, "ano-messages"); });
  }

  // ------------------------------------------------------------------ résultat

  function montrer(travail) {
    $("ano-exporter-retour").textContent = "";
    var res = travail.resultat;
    a.resultat = res;
    a.filtre = "";
    a.choisi = null;
    var bilan = $("ano-bilan");
    vider(bilan);
    res.bilan.forEach(function (l, i) { bilan.appendChild(element("p", l, i ? "avertissement" : "")); });
    if (res.partiel) { bilan.appendChild(element("p", "analyse arrêtée : liste partielle", "avertissement")); }
    afficherFiltres();
    $("ano-navigation").hidden = res.compte_seulement;
    $("ano-detail").hidden = true;
    $("ano-resultats").hidden = false;
    if (etat.ongletLancement === "anomalies" && typeof choisirOnglet === "function") { choisirOnglet("anomalies"); }
    if (!res.compte_seulement) { chargerPage(0); }
  }

  function afficherFiltres() {
    var zone = $("ano-filtres"), res = a.resultat;
    vider(zone);
    var toutes = res.compte_seulement ? res.regles.reduce(function (n, r) { return n + r.detections; }, 0) : res.publies;
    var choix = [{ nom: "", texte: "Toutes (" + toutes + ")" }].concat(res.regles.map(function (r) {
      var texte = r.nom + " (" + (res.compte_seulement ? r.detections : r.publies) + ")";
      if (r.incomplets) { texte += " · " + r.incomplets + " incomplet(s)"; }
      if (r.pertes) { texte += " · état plein " + r.pertes + " fois"; }
      return { nom: r.nom, texte: texte, titre: r.detections + " détection(s), " + r.incomplets + " incomplet(s)" };
    }));
    choix.forEach(function (c) {
      var b = element("button", c.texte);
      b.type = "button";
      b.setAttribute("aria-pressed", String(c.nom === a.filtre));
      b.classList.toggle("choisi", c.nom === a.filtre);
      if (c.titre) { b.title = c.titre; }
      b.disabled = res.compte_seulement && !c.nom;
      b.addEventListener("click", function () {
        if (res.compte_seulement) { return; }
        a.filtre = c.nom;
        a.choisi = null;
        $("ano-detail").hidden = true;
        afficherFiltres();
        chargerPage(0);
      });
      zone.appendChild(b);
    });
  }

  function totalFiltre() {
    if (!a.filtre) { return a.resultat.publies; }
    return a.resultat.regles.filter(function (r) { return r.nom === a.filtre; })[0].publies;
  }

  function chargerPage(debut) {
    a.total = totalFiltre();
    debut = Math.max(0, Math.min(debut, Math.max(0, a.total - 1)));
    debut = debut - (debut % TAILLE_PAGE);
    var numero = ++a.demande;   // clics rapides : seule la dernière page demandée s'affiche
    api("/api/anomalies/page?regle=" + encodeURIComponent(a.filtre) + "&debut=" + debut + "&n=" + TAILLE_PAGE).then(function (d) {
      if (numero !== a.demande) { return; }
      a.debut = d.debut;
      var corps = $("ano-lignes");
      vider(corps);
      d.lignes.forEach(function (l) {
        var tr = element("tr");
        if (a.choisi === l.index) { tr.classList.add("choisi"); }
        tr.appendChild(element("td", l.debut));
        tr.appendChild(element("td", l.fin));
        tr.appendChild(element("td", l.regle));
        var type = element("td");
        type.appendChild(element("span", l.genre, "ano-genre ano-" + l.genre));
        tr.appendChild(type);
        tr.appendChild(element("td", l.cle));
        tr.appendChild(element("td", l.description));
        var premiere = l.entrees[0], derniere = l.entrees[l.entrees.length - 1];
        tr.appendChild(element("td", !premiere ? "" : premiere.fichier + ":" + premiere.ligne +
          (l.entrees.length > 1 ? (l.genre === "rafale" ? " … " : " → ") + derniere.fichier + ":" + derniere.ligne : "")));
        tr.addEventListener("click", function () { montrerDetail(l, tr); });
        corps.appendChild(tr);
      });
      var fin = Math.min(d.debut + d.lignes.length, a.total);
      $("ano-position").textContent = a.total === 0 ? "aucune détection" : (d.debut + 1) + "–" + fin + " sur " + a.total;
      $("ano-premiere").disabled = $("ano-precedente").disabled = d.debut === 0;
      $("ano-suivante").disabled = $("ano-derniere").disabled = fin >= a.total;
      $("ano-exporter").hidden = a.total === 0;
    }).catch(function (e) { $("ano-position").textContent = e.message; });
  }

  function allerADate() {
    var quand = $("ano-aller-date").value.trim();
    if (!quand) { return; }
    api("/api/anomalies/date?regle=" + encodeURIComponent(a.filtre) + "&quand=" + encodeURIComponent(quand)).then(function (d) {
      if (d.index >= d.publies) { $("ano-position").textContent = "aucune détection terminée à cette date ou après"; return; }
      a.choisi = d.index;
      chargerPage(d.index);
    }).catch(function (e) { $("ano-position").textContent = e.message; });
  }

  function montrerDetail(l, tr) {
    a.choisi = l.index;
    document.querySelectorAll("#ano-lignes tr.choisi").forEach(function (x) { x.classList.remove("choisi"); });
    tr.classList.add("choisi");
    $("ano-detail-titre").textContent = l.genre + " · " + l.regle + (l.cle ? " · " + l.cle : "") + " · " + l.description;
    var liste = $("ano-detail-entrees");
    vider(liste);
    l.entrees.forEach(function (e, k) {
      if (l.omises && k === l.entrees.length - 1) { liste.appendChild(element("li", "… et " + l.omises + " autre(s)", "discret")); }
      var li = element("li");
      var b = element("button", e.date + "  " + e.fichier + ":" + e.ligne);
      b.type = "button";
      b.title = "afficher l'entrée complète, relue dans le log";
      b.addEventListener("click", function () { montrerEntree(l.index, k); });
      li.appendChild(b);
      liste.appendChild(li);
    });
    $("ano-detail-texte").hidden = true;
    $("ano-detail").hidden = false;
    $("ano-detail").scrollIntoView({ block: "nearest" });
  }

  function montrerEntree(index, k) {
    var pre = $("ano-detail-texte");
    pre.hidden = false;
    pre.textContent = "lecture…";
    api("/api/anomalies/entree?regle=" + encodeURIComponent(a.filtre) + "&index=" + index + "&k=" + k).then(function (d) {
      pre.textContent = d.fichier + ":" + d.ligne + "\n\n" + d.lignes.join("\n") +
        (d.tronquee ? "\n[… entrée tronquée à " + d.max_lignes + " lignes]" : "");
    }).catch(function (e) { pre.textContent = e.message; });
  }

  function brancher() {
    $("ano-lancer").addEventListener("click", function () { lancer(false); });
    $("ano-compter").addEventListener("click", function () { lancer(true); });
    $("ano-annuler").addEventListener("click", function () {
      $("ano-annuler").disabled = true;
      poster("/api/travail/annuler", {}).catch(function (e) { $("ano-progression").textContent = e.message; });
    });
    $("ano-regles").addEventListener("change", retenirDecochees);
    $("ano-premiere").addEventListener("click", function () { chargerPage(0); });
    $("ano-precedente").addEventListener("click", function () { chargerPage(a.debut - TAILLE_PAGE); });
    $("ano-suivante").addEventListener("click", function () { chargerPage(a.debut + TAILLE_PAGE); });
    $("ano-derniere").addEventListener("click", function () { chargerPage(a.total - 1); });
    $("ano-aller").addEventListener("click", allerADate);
    $("ano-aller-date").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { allerADate(); } });
    $("ano-fermer-detail").addEventListener("click", function () { $("ano-detail").hidden = true; });
    $("ano-exporter").addEventListener("click", function () {
      ouvrirExport({ quoi: "anomalies", regle: a.filtre || null, extension: "csv", retour: "ano-exporter-retour",
                     prefixe: a.filtre ? "anomalies-" + a.filtre : "anomalies",
                     titre: "Exporter les détections" + (a.filtre ? " de « " + a.filtre + " »" : "") + " en CSV" });
    });
    $("profil").addEventListener("change", function () { if (!$("onglet-anomalies").hidden) { ouvrir(); } });
  }

  document.addEventListener("DOMContentLoaded", brancher);
  return { ouvrir: ouvrir, lancer: lancer, montrer: montrer };
})();

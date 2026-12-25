// Onglet Règles : voir, modifier, ajouter, supprimer et tester les règles du profil. Aucune logique métier ici :
// la page assemble du JSON ; le serveur convertit les valeurs saisies selon le type du champ, valide le profil
// (mêmes messages et chemins que `sentinelle check`) et l'écrit (copie .bak). Les opérateurs, types et
// modèles de règle viennent du catalogue envoyé par le serveur. Texte inséré par textContent seulement.
// Utilise les outils d'app.js ($, api, poster, element, vider), chargé avant ce fichier.
"use strict";

window.Regles = (function () {
  var r = {
    vue: null,          // dernière réponse de GET /api/regles (ou de l'enregistrement)
    regles: [],         // règles courantes, en JSON de la grammaire
    resumes: [],        // leur résumé en français : lignes « libellé : texte » et pastilles (calculé par le serveur)
    erreurs: [],        // erreurs de validation du profil courant [{champ, message}]
    texte: "",          // texte complet correspondant (recomposé par le serveur)
    modifie: false,
    brut: false,        // mode « JSON brut »
    choisi: -1,         // règle ouverte dans l'éditeur
    suivi: null         // minuterie du suivi d'un test
  };

  function catalogue() { return r.vue ? r.vue.catalogue : { operateurs: [], logiques: [], types: [], unites: [], modeles: {}, libelles_kind: {} }; }
  function kindDe(regle) { return regle && typeof regle === "object" && typeof regle.kind === "string" ? regle.kind : "entry"; }
  function nomDe(regle) { return regle && typeof regle.name === "string" ? regle.name : ""; }
  function libelleKind(kind) { return catalogue().libelles_kind[kind] || kind; }

  function messages(liste, id, classe) {
    var zone = $(id);
    vider(zone);
    liste.forEach(function (m) { zone.appendChild(element("p", m, classe || "")); });
  }

  function profilDemande() { return $("profil").value.trim(); }

  // ------------------------------------------------------------------ ouverture

  function ouvrir(force) {
    var profil = profilDemande();
    $("rg-vide").hidden = !!profil;
    if (!profil) { montrer(false); return; }
    if (!force && r.vue && r.vue.profil === profil) { return; }   // déjà ouvert : modifications gardées
    if (r.modifie && !window.confirm("Abandonner les modifications non enregistrées de « " + r.vue.profil + " » ?")) {
      $("profil").value = r.vue.profil;
      return;
    }
    messages([], "rg-messages");
    $("rg-etat").textContent = "lecture…";
    api("/api/regles?profil=" + encodeURIComponent(profil)).then(function (vue) {
      charger(vue);
    }).catch(function (e) {
      r.vue = null; r.modifie = false;
      montrer(false);
      $("rg-etat").textContent = "";
      messages([e.message], "rg-messages", "erreur");
    });
  }

  function charger(vue) {
    r.vue = vue;
    r.regles = vue.regles.map(function (x) { return x.json; });
    r.resumes = vue.regles.map(function (x) { return x.resume; });
    r.erreurs = vue.erreurs;
    r.texte = vue.texte;
    r.modifie = false;
    r.brut = !vue.lisible;
    if (r.brut) { $("rg-texte").value = r.texte; }
    fermerEditeur();
    montrer(true);
    var msg = [];
    if (!vue.lisible) { msg.push("Le fichier n'est pas du JSON lisible : corrigez-le en JSON brut."); }
    if (!vue.modifiable) { msg.push(vue.raison); }
    messages(msg.concat(vue.avertissements), "rg-messages", "avertissement");
    afficher();   // ajoute les erreurs de validation sous ces messages
  }

  // Barre du bas : état des modifications ; en lecture seule, pourquoi le bouton Enregistrer est grisé.
  function majModifie() {
    var texte = r.modifie ? "Modifications non enregistrées" : "Aucune modification";
    if (!r.vue.modifiable) { texte += " — " + r.vue.raison; }
    $("rg-modifie").textContent = texte;
    $("rg-modifie").classList.toggle("avertissement", r.modifie || !r.vue.modifiable);
  }

  function majColonnes() {
    var visibles = Array.prototype.filter.call($("rg-corps").children, function (e) { return !e.hidden; });
    $("rg-corps").classList.toggle("seul", visibles.length < 2);
  }

  function montrer(oui) {
    $("rg-corps").hidden = !oui;
    $("rg-barre").hidden = !oui;
  }

  // ------------------------------------------------------------------ état général et liste

  function afficher() {
    var v = r.vue;
    $("rg-titre").textContent = "Règles du profil « " + v.profil + " »";
    $("rg-etat").textContent = v.chemin + (v.modifiable ? "" : " — lecture seule") + " · " + r.regles.length + " règle(s)";
    $("rg-bascule-brut").setAttribute("aria-pressed", String(r.brut));
    $("rg-bascule-brut").classList.toggle("choisi", r.brut);
    $("rg-brut").hidden = !r.brut;
    $("rg-liste").parentNode.hidden = r.brut;
    if (r.brut) { fermerEditeur(); }
    $("rg-enregistrer").disabled = !v.modifiable || !r.modifie || r.erreurs.length > 0;
    $("rg-enregistrer").title = !v.modifiable ? v.raison
      : (r.erreurs.length ? "corrigez d'abord les erreurs signalées" : "");
    $("rg-abandonner").disabled = !r.modifie;
    majModifie();
    afficherErreursGenerales();
    if (!r.brut) { afficherListe(); }
    majColonnes();
  }

  function erreursDe(i) {
    var prefixe = "rules[" + i + "]";
    return r.erreurs.filter(function (e) { return e.champ === prefixe || e.champ.indexOf(prefixe + ".") === 0 || e.champ.indexOf(prefixe + "[") === 0; });
  }

  function afficherErreursGenerales() {
    var zone = $("rg-messages");
    zone.querySelectorAll(".rg-general").forEach(function (p) { p.remove(); });
    var generales = r.erreurs.filter(function (e) { return r.brut || !/^rules\[\d+\]/.test(e.champ); });
    generales.forEach(function (e) { zone.appendChild(element("p", e.champ + " : " + e.message, "erreur rg-general")); });
    if (!r.erreurs.length && r.modifie) { zone.appendChild(element("p", "✓ profil valide (pas encore enregistré)", "ok rg-general")); }
  }

  // Résumé d'une carte : « retient : … » (ou seuil, A, B…), puis les champs extraits en pastilles « nom · type ».
  // Le détail d'un champ (source, regex) est au survol ; un clic ouvre l'éditeur sur ce champ.
  function resume(i) {
    var bloc = element("div", null, "rg-resume");
    var res = r.resumes[i] || { lignes: [], pastilles: [] };
    res.lignes.forEach(function (l) {
      var p = element("p", null, "rg-ligne");
      p.appendChild(element("span", l.libelle, "rg-libelle"));
      p.appendChild(element("span", l.texte, "rg-texte-ligne"));
      bloc.appendChild(p);
    });
    if (res.pastilles.length) {
      var zone = element("div", null, "rg-pastilles");
      zone.appendChild(element("span", "extrait", "rg-libelle"));
      res.pastilles.forEach(function (c, k) {
        var b = element("button", null, "rg-pastille");
        b.type = "button";
        b.appendChild(element("span", c.nom, "rg-p-nom"));
        b.appendChild(element("span", c.type, "rg-p-type"));
        b.title = c.detail + " — cliquer pour le modifier";
        b.addEventListener("click", function (ev) { ev.stopPropagation(); ouvrirEditeur(i, k); });
        zone.appendChild(b);
      });
      bloc.appendChild(zone);
    }
    return bloc;
  }

  function bouton(texte, titre, action) {
    var b = element("button", texte);
    b.type = "button";
    b.title = titre;
    b.addEventListener("click", function (ev) { ev.stopPropagation(); action(); });
    return b;
  }

  function afficherListe() {
    var liste = $("rg-liste");
    vider(liste);
    if (!r.regles.length) { liste.appendChild(element("p", "Aucune règle : ajoutez-en une ci-dessous.", "discret")); }
    r.regles.forEach(function (regle, i) {
      var carte = element("div", null, "rg-regle");
      var erreurs = erreursDe(i);
      carte.classList.toggle("en-erreur", erreurs.length > 0);
      carte.classList.toggle("choisie", i === r.choisi);
      var tete = element("div", null, "ligne rg-tete");
      tete.appendChild(element("span", libelleKind(kindDe(regle)), "rg-kind"));
      tete.appendChild(element("strong", nomDe(regle) || "(sans nom)"));
      tete.appendChild(element("span", null, "espace"));
      var haut = bouton("↑", "monter (les règles s'appliquent dans l'ordre)", function () { deplacer(i, -1); });
      haut.disabled = i === 0;
      var bas = bouton("↓", "descendre", function () { deplacer(i, 1); });
      bas.disabled = i === r.regles.length - 1;
      tete.appendChild(haut);
      tete.appendChild(bas);
      tete.appendChild(bouton("Supprimer", "retirer cette règle du profil", function () { supprimer(i); }));
      carte.appendChild(tete);
      carte.appendChild(resume(i));
      erreurs.forEach(function (e) { carte.appendChild(element("p", e.champ + " : " + e.message, "erreur")); });
      carte.title = "cliquer pour ouvrir la règle dans l'éditeur";
      carte.addEventListener("click", function () { ouvrirEditeur(i); });
      liste.appendChild(carte);
    });
  }

  // ------------------------------------------------------------------ modifications (toujours revérifiées)

  // Envoie les règles (ou le texte brut) au serveur : il les convertit, les recompose et les valide.
  var numeroVerification = 0;
  function verifier(corps, apres) {
    corps.profil = r.vue.profil;
    var numero = ++numeroVerification;   // deux vérifications rapprochées : seule la dernière compte
    return poster("/api/regles/verifier", corps)
      .catch(function (e) {
        if (e.code === 422 && e.donnees && e.donnees.texte !== undefined) { return e.donnees; }
        throw e;
      })
      .then(function (d) {
        if (numero !== numeroVerification) { return d; }
        r.erreurs = d.erreurs;
        r.texte = d.texte;
        if (d.lisible) {
          r.regles = d.regles.map(function (x) { return x.json; });
          r.resumes = d.regles.map(function (x) { return x.resume; });
        }
        if (apres) { apres(d); }
        afficher();
        return d;
      })
      .catch(function (e) { messages([e.message], "rg-messages", "erreur"); });
  }

  function changer(regles, apres) {
    r.modifie = true;
    return verifier({ regles: regles }, apres);
  }

  function deplacer(i, sens) {
    var regles = r.regles.slice(), j = i + sens;
    if (j < 0 || j >= regles.length) { return; }
    var x = regles[i]; regles[i] = regles[j]; regles[j] = x;
    if (r.choisi === i) { r.choisi = j; } else if (r.choisi === j) { r.choisi = i; }
    changer(regles);
  }

  function supprimer(i) {
    if (!window.confirm("Supprimer la règle « " + nomDe(r.regles[i]) + " » ? (rien n'est écrit avant « Enregistrer »)")) { return; }
    var regles = r.regles.slice();
    regles.splice(i, 1);
    if (r.choisi === i) { fermerEditeur(); } else if (r.choisi > i) { r.choisi -= 1; }
    changer(regles);
  }

  function ajouter(kind) {
    var modele = JSON.parse(JSON.stringify(catalogue().modeles[kind]));
    var noms = r.regles.map(nomDe), base = modele.name, n = 2;
    while (noms.indexOf(modele.name) >= 0) { modele.name = base + "-" + n; n += 1; }
    var regles = r.regles.concat([modele]);
    changer(regles, function () { ouvrirEditeur(regles.length - 1); });
  }

  // ------------------------------------------------------------------ éditeur d'une règle

  // champ : rang d'un champ extrait à mettre sous le curseur (clic sur sa pastille), sinon rien.
  function ouvrirEditeur(i, champ) {
    r.choisi = i;
    var regle = r.regles[i], kind = kindDe(regle);
    $("rg-editeur").hidden = false;
    $("rg-editeur-titre").textContent = libelleKind(kind) + " « " + nomDe(regle) + " »";
    var formulaire = kind === "entry" && regle && typeof regle === "object";
    $("rg-formulaire").hidden = !formulaire;
    $("rg-nom").parentNode.hidden = !formulaire;
    $("rg-zone-json").hidden = formulaire;
    $("rg-tester").hidden = !formulaire;
    $("rg-nom").value = nomDe(regle);
    messages([], "rg-editeur-messages");
    $("rg-test").hidden = true;
    $("rg-test-etat").textContent = "";
    if (formulaire) {
      var extraits = $("rg-extraits");   // d'abord : les conditions proposent aussi ces champs
      vider(extraits);
      var champs = regle.fields && typeof regle.fields === "object" ? regle.fields : {};
      Object.keys(champs).forEach(function (nom) { extraits.appendChild(ligneExtrait(nom, champs[nom])); });
      var arbre = $("rg-arbre");
      vider(arbre);
      arbre.appendChild(construireRacine(regle.match));
    } else {
      $("rg-json").value = JSON.stringify(regle, null, 2);
    }
    afficherListe();
    majColonnes();
    $("rg-editeur").scrollIntoView({ block: "nearest" });
    var ligne = typeof champ === "number" && formulaire ? $("rg-extraits").children[champ] : null;
    if (ligne) {
      ligne.scrollIntoView({ block: "nearest" });
      ligne.querySelector(".rg-x-regex").focus();
    }
  }

  function fermerEditeur() {
    r.choisi = -1;
    $("rg-editeur").hidden = true;
    arreterSuivi();
    majColonnes();
  }

  // Règle telle qu'elle est dans l'éditeur : seulement les champs saisis. Le serveur (`depuis_editeur`) en fait
  // une règle de la grammaire : valeurs typées, groupes simplifiés, action posée ou retirée selon les champs extraits.
  function regleEditee() {
    var origine = r.regles[r.choisi];
    if (!$("rg-zone-json").hidden) {
      try { return JSON.parse($("rg-json").value); } catch (e) { throw new Error("JSON de la règle illisible : " + e.message); }
    }
    var neuf = { name: $("rg-nom").value.trim(), match: lireNoeud($("rg-arbre").firstChild), fields: lireExtraits() };
    var sortie = { _editeur: true };   // ordre des clés d'origine conservé (texte du fichier le plus stable possible)
    Object.keys(origine).forEach(function (k) { sortie[k] = k in neuf ? neuf[k] : origine[k]; });
    Object.keys(neuf).forEach(function (k) { if (!(k in sortie)) { sortie[k] = neuf[k]; } });
    return sortie;
  }

  function reglesAvecEdition() {
    var regles = r.regles.slice();
    regles[r.choisi] = regleEditee();
    return regles;
  }

  function appliquer() {
    var regles;
    try { regles = reglesAvecEdition(); } catch (e) { messages([e.message], "rg-editeur-messages", "erreur"); return; }
    var i = r.choisi;
    changer(regles, function (d) {
      var erreurs = d.lisible ? erreursDe(i) : d.erreurs;
      if (!erreurs.length) { ouvrirEditeur(i); }   // valeurs telles que le serveur les a converties
      messages(erreurs.length ? erreurs.map(function (e) { return e.champ + " : " + e.message; })
                              : ["✓ appliqué ; « Enregistrer dans le fichier » pour l'écrire"],
               "rg-editeur-messages", erreurs.length ? "erreur" : "ok");
    });
  }

  // ---- conditions : groupes (TOUTES / AU MOINS UNE / PAS) et feuilles (champ · opérateur · valeur)

  function champsConnus() {
    var connus = r.vue.champs_types.map(function (c) { return { nom: c.nom, type: c.type }; });
    lireExtraits(true).forEach(function (c) {
      if (!connus.some(function (k) { return k.nom === c.nom; })) { connus.push(c); }
    });
    return connus;
  }

  function typeChamp(nom) {
    if (!nom) { return catalogue().type_texte; }   // toute l'entrée
    var c = champsConnus().filter(function (k) { return k.nom === nom; })[0];
    return c ? c.type : "?";
  }

  function operateurDe(noeud) {
    var ops = catalogue().operateurs.map(function (o) { return o.op; });
    return Object.keys(noeud).filter(function (k) { return ops.indexOf(k) >= 0; })[0] || "";
  }

  function construireRacine(match) {
    var estGroupe = match && typeof match === "object" && (Array.isArray(match.all) || Array.isArray(match.any) || "not" in match);
    return estGroupe ? construire(match, true) : groupe("all", match && typeof match === "object" ? [match] : [], true);
  }

  function construire(noeud, racine) {
    if (noeud && typeof noeud === "object") {
      if (Array.isArray(noeud.all)) { return groupe("all", noeud.all, racine); }
      if (Array.isArray(noeud.any)) { return groupe("any", noeud.any, racine); }
      if ("not" in noeud) { return groupe("not", [noeud.not], racine); }
    }
    return feuille(noeud && typeof noeud === "object" ? noeud : {});
  }

  function groupe(type, enfants, racine) {
    var div = element("div", null, "rg-groupe");
    div.dataset.genre = "groupe";
    var tete = element("div", null, "ligne rg-groupe-tete");
    var choix = element("select");
    choix.setAttribute("aria-label", "type du groupe de conditions");
    catalogue().logiques.forEach(function (l) {
      var o = element("option", l.libelle);
      o.value = l.op;
      choix.appendChild(o);
    });
    choix.value = type;
    choix.className = "rg-type-groupe";
    tete.appendChild(choix);
    var corps = element("div", null, "rg-enfants");
    tete.appendChild(bouton("+ condition", "ajouter une condition à ce groupe", function () { corps.appendChild(feuille({})); }));
    tete.appendChild(bouton("+ groupe", "ajouter un sous-groupe (OU dans un ET, par exemple)", function () { corps.appendChild(groupe("any", [], false)); }));
    if (!racine) { tete.appendChild(bouton("×", "retirer ce groupe", function () { div.remove(); })); }
    div.appendChild(tete);
    enfants.forEach(function (e) { corps.appendChild(construire(e, false)); });
    div.appendChild(corps);
    return div;
  }

  function feuille(noeud) {
    var div = element("div", null, "ligne rg-feuille");
    div.dataset.genre = "feuille";
    var op = operateurDe(noeud);
    var entree = catalogue().champ_entree;
    var champ = typeof noeud.field === "string" && noeud.field !== entree ? noeud.field : "";
    var valeur = op ? noeud[op] : "";

    var selChamp = element("select", null, "rg-champ");
    selChamp.setAttribute("aria-label", "champ testé");
    var tout = element("option", "le texte (toute l'entrée)");
    tout.value = "";
    selChamp.appendChild(tout);
    var connus = champsConnus();
    if (champ && !connus.some(function (c) { return c.nom === champ; })) { connus.push({ nom: champ, type: "?" }); }
    connus.forEach(function (c) {
      if (c.nom === entree) { return; }
      var o = element("option", c.nom + " (" + c.type + ")");
      o.value = c.nom;
      selChamp.appendChild(o);
    });
    selChamp.value = champ;

    var selOp = element("select", null, "rg-op");
    selOp.setAttribute("aria-label", "opérateur");
    var zoneValeur = element("span", null, "rg-valeur");
    var casse = element("label", null, "case rg-casse");
    var caseCasse = element("input");
    caseCasse.type = "checkbox";
    caseCasse.checked = noeud.ignore_case === true;
    casse.appendChild(caseCasse);
    casse.appendChild(document.createTextNode(" sans casse"));

    function texteValeur(v) {
      if (Array.isArray(v)) { return v.map(function (x) { return typeof x === "string" ? x : JSON.stringify(x); }).join("\n"); }
      if (typeof v === "string") { return v; }
      return v === undefined || v === null ? "" : JSON.stringify(v);
    }
    var texte = texteValeur(valeur);

    function majOperateurs() {
      var type = typeChamp(selChamp.value), courant = selOp.value || op;
      vider(selOp);
      catalogue().operateurs.forEach(function (o) {
        if (type !== "?" && o.types.indexOf(type) < 0) { return; }
        var opt = element("option", o.libelle);
        opt.value = o.op;
        selOp.appendChild(opt);
      });
      if (courant && !Array.prototype.some.call(selOp.options, function (o) { return o.value === courant; })) {
        var garde = element("option", courant + " (inadapté au champ)");   // la validation l'expliquera
        garde.value = courant;
        selOp.appendChild(garde);
      }
      selOp.value = courant || selOp.options[0].value;
      majValeur();
    }

    function majValeur() {
      var operateur = catalogue().operateurs.filter(function (x) { return x.op === selOp.value; })[0] || {};
      var ancien = zoneValeur.firstChild;
      if (ancien) { texte = ancien.value; }
      vider(zoneValeur);
      var saisie;
      if (operateur.saisie === "oui_non") {
        saisie = element("select");
        [["true", "présent"], ["false", "absent"]].forEach(function (p) { var x = element("option", p[1]); x.value = p[0]; saisie.appendChild(x); });
        saisie.value = texte === "false" ? "false" : "true";
      } else if (operateur.saisie === "liste") {
        saisie = element("textarea");
        saisie.rows = 3;
        saisie.value = texte;
      } else {
        saisie = element("input");
        saisie.spellcheck = false;
        saisie.value = texte;
      }
      saisie.placeholder = operateur.exemple || "valeur";
      saisie.className = "rg-saisie";
      saisie.setAttribute("aria-label", "valeur");
      zoneValeur.appendChild(saisie);
      var type = typeChamp(selChamp.value);
      casse.hidden = !((type === catalogue().type_texte || type === "?") && operateur.casse);
    }

    selChamp.addEventListener("change", majOperateurs);
    selOp.addEventListener("change", majValeur);
    div.appendChild(selChamp);
    div.appendChild(selOp);
    div.appendChild(zoneValeur);
    div.appendChild(casse);
    div.appendChild(bouton("×", "retirer cette condition", function () { div.remove(); }));
    majOperateurs();
    return div;
  }

  function lireNoeud(div) {
    if (div.dataset.genre === "feuille") {
      var saisie = div.querySelector(".rg-saisie"), casse = div.querySelector(".rg-casse");
      return { feuille: { field: div.querySelector(".rg-champ").value, op: div.querySelector(".rg-op").value,
                          valeur: saisie ? saisie.value : "", ignore_case: !casse.hidden && casse.querySelector("input").checked } };
    }
    return { groupe: { op: div.querySelector(".rg-type-groupe").value,
                       enfants: Array.prototype.slice.call(div.querySelector(".rg-enfants").children).map(lireNoeud) } };
  }

  // ---- champs extraits (action « extract »)

  function ligneExtrait(nom, def) {
    def = def && typeof def === "object" ? def : {};
    var div = element("div", null, "ligne rg-extrait");
    var saisieNom = element("input", null, "rg-x-nom");
    saisieNom.value = nom;
    saisieNom.placeholder = "nom";
    saisieNom.setAttribute("aria-label", "nom du champ extrait");
    var source = element("select", null, "rg-x-source");
    source.setAttribute("aria-label", "lu dans");
    var tout = element("option", "lu dans le texte");
    tout.value = "";
    source.appendChild(tout);
    var entree = catalogue().champ_entree;
    var noms = r.vue.champs_types.map(function (c) { return c.nom; }).filter(function (n) { return n !== entree; });
    if (def.source && def.source !== entree && noms.indexOf(def.source) < 0) { noms.push(def.source); }
    noms.forEach(function (n) { var o = element("option", "lu dans " + n); o.value = n; source.appendChild(o); });
    source.value = def.source && def.source !== entree ? def.source : "";
    var regex = element("input", null, "rg-x-regex");
    regex.value = typeof def.regex === "string" ? def.regex : "";
    regex.placeholder = "regex avec (?P<v>…)";
    regex.spellcheck = false;
    regex.setAttribute("aria-label", "regex de lecture");
    var type = element("select", null, "rg-x-type");
    type.setAttribute("aria-label", "type");
    catalogue().types.forEach(function (t) { var o = element("option", t.libelle); o.value = t.type; type.appendChild(o); });
    type.value = typeof def.type === "string" ? def.type : catalogue().type_texte;
    var option = element("span", null, "rg-x-option");
    function majOption() {
      vider(option);
      var t = type.value, s;
      if (t === "duration") {
        s = element("select");
        catalogue().unites.forEach(function (u) { var o = element("option", "en " + u); o.value = u; s.appendChild(o); });
        s.value = def.unit || catalogue().defauts_extraits.unit;
        s.dataset.cle = "unit";
      } else if (t === "float") {
        s = element("select");
        [[".", "point décimal"], [",", "virgule décimale"]].forEach(function (p) { var o = element("option", p[1]); o.value = p[0]; s.appendChild(o); });
        s.value = def.decimal || catalogue().defauts_extraits.decimal;
        s.dataset.cle = "decimal";
      } else if (t === "date") {
        s = element("input");
        s.placeholder = "format (%Y-%m-%d %H:%M:%S), vide = celui du profil";
        s.value = def.format || "";
        s.dataset.cle = "format";
      }
      if (s) {
        s.className = "rg-x-valeur";
        s.dataset.present = String(def[s.dataset.cle] !== undefined);   // défaut non écrit s'il était absent
        option.appendChild(s);
      }
    }
    type.addEventListener("change", majOption);
    majOption();
    [saisieNom, source, regex, type, option].forEach(function (e) { div.appendChild(e); });
    div.appendChild(bouton("×", "retirer ce champ", function () { div.remove(); }));
    return div;
  }

  // `types` : liste {nom, type} seulement (pour proposer ces champs dans les conditions).
  function lireExtraits(types) {
    var lignes = Array.prototype.slice.call($("rg-extraits").children);
    if (types) {
      return lignes.map(function (l) { return { nom: l.querySelector(".rg-x-nom").value.trim(), type: l.querySelector(".rg-x-type").value }; })
        .filter(function (c) { return c.nom; });
    }
    var champs = {};
    lignes.forEach(function (l) {
      var nom = l.querySelector(".rg-x-nom").value.trim();
      if (!nom) { return; }
      var def = {}, source = l.querySelector(".rg-x-source").value, option = l.querySelector(".rg-x-valeur");
      if (source) { def.source = source; }
      def.regex = l.querySelector(".rg-x-regex").value;
      def.type = l.querySelector(".rg-x-type").value;
      var defaut = option ? catalogue().defauts_extraits[option.dataset.cle] : undefined;
      if (option && option.value.trim() && !(option.dataset.present !== "true" && option.value === defaut)) {
        def[option.dataset.cle] = option.value;
      }
      champs[nom] = def;
    });
    return champs;
  }

  // ------------------------------------------------------------------ tester une règle

  function arreterSuivi() {
    if (r.suivi) { clearTimeout(r.suivi); r.suivi = null; }
    $("rg-tester").disabled = false;
    $("rg-tester-annuler").hidden = true;
  }

  function tester() {
    var regles;
    try { regles = reglesAvecEdition(); } catch (e) { messages([e.message], "rg-editeur-messages", "erreur"); return; }
    var f = formulaire(false);   // fichiers et période du formulaire commun (app.js)
    messages([], "rg-editeur-messages");
    $("rg-test").hidden = true;
    $("rg-tester").disabled = true;
    $("rg-test-etat").textContent = "lancement…";
    poster("/api/regles/tester", { profil: r.vue.profil, regles: regles, regle: $("rg-nom").value.trim(),
                                   files: f.files, recursive: f.recursive, from: f.from, to: f.to })
      .then(function (d) { $("rg-tester-annuler").hidden = false; suivreTest(d.travail); })
      .catch(function (e) {
        arreterSuivi();
        $("rg-test-etat").textContent = "";
        var d = e.donnees || {};
        messages((d.erreurs && d.erreurs.length ? d.erreurs.map(function (x) { return x.champ + " : " + x.message; }) : [e.message]),
                 "rg-editeur-messages", "erreur");
      });
  }

  function suivreTest(travail) {
    if (travail.statut === "en_cours") {
      $("rg-test-etat").textContent = travail.annulation_demandee ? "arrêt…" : (travail.progression_texte || "lecture…");
      r.suivi = setTimeout(function () {
        api("/api/travail").then(function (d) { if (d.travail) { suivreTest(d.travail); } else { arreterSuivi(); } })
          .catch(function (e) { arreterSuivi(); $("rg-test-etat").textContent = "suivi impossible : " + e.message; });
      }, INTERVALLE_SUIVI);
      return;
    }
    arreterSuivi();
    messages(travail.messages, "rg-editeur-messages", "erreur");
    if (travail.statut !== "termine" || !travail.resultat) {
      $("rg-test-etat").textContent = { annule: "test arrêté", erreur: "test impossible" }[travail.statut] || travail.statut;
      return;
    }
    var res = travail.resultat;
    $("rg-test-etat").textContent = res.retenues + " entrée(s) retenue(s) par cette règle" +
      (res.retenues > res.total ? " ; les " + res.total + " premières :" : "");
    if (!res.total) { return; }
    api("/api/resultats?debut=0&n=" + res.total).then(function (page) {
      var entetes = $("rg-test-entetes"), corps = $("rg-test-lignes");
      vider(entetes);
      vider(corps);
      res.colonnes.forEach(function (c) { entetes.appendChild(element("th", c)); });
      page.lignes.forEach(function (l) {
        var tr = element("tr");
        tr.appendChild(element("td", l.date, "date"));
        tr.appendChild(element("td", l.fichier + ":" + l.ligne));
        l.valeurs.forEach(function (v) { tr.appendChild(element("td", v)); });
        corps.appendChild(tr);
      });
      $("rg-test").hidden = false;
    }).catch(function (e) { messages([e.message], "rg-editeur-messages", "erreur"); });
  }

  // ------------------------------------------------------------------ JSON brut, vérification, enregistrement

  function basculerBrut() {
    if (!r.vue) { return; }
    if (!r.brut) {
      $("rg-texte").value = r.texte;
      r.brut = true;
      afficher();
      return;
    }
    if (!r.vue.lisible && !r.modifie) { return; }   // fichier illisible : rester en JSON brut
    if ($("rg-texte").value === r.texte) { r.brut = false; afficher(); return; }
    r.modifie = true;
    verifier({ texte: $("rg-texte").value }, function (d) {
      if (d.lisible) { r.brut = false; }
      else { messages(["Texte illisible : corrigez-le avant de revenir à la liste."], "rg-messages", "erreur"); }
    });
  }

  function corpsCourant() {
    if (r.brut) { return { texte: $("rg-texte").value }; }
    return { regles: r.regles };
  }

  function verifierTout() {
    if (!r.vue) { return; }
    messages([], "rg-messages");
    if (r.brut && $("rg-texte").value !== r.texte) { r.modifie = true; }
    verifier(corpsCourant(), function (d) {
      if (!d.erreurs.length) { messages(["✓ profil valide"].concat(d.avertissements), "rg-messages", "ok"); }
    });
  }

  function enregistrer() {
    if (!r.vue || !r.vue.modifiable) { return; }
    var corps = corpsCourant();
    corps.profil = r.vue.profil;
    corps.sha256 = r.vue.sha256;
    $("rg-enregistrer").disabled = true;
    poster("/api/regles/enregistrer", corps).then(function (vue) {
      var brut = r.brut;
      charger(vue);
      r.brut = brut || !vue.lisible;
      if (r.brut) { $("rg-texte").value = r.texte; }
      afficher();
      messages(["✓ enregistré dans " + vue.chemin, "ancienne version gardée : " + vue.sauvegarde].concat(vue.avertissements),
               "rg-messages", "ok");
      if (typeof verifierProfil === "function") { verifierProfil(); }   // listes de l'onglet Recherche à jour
    }).catch(function (e) {
      var d = e.donnees || {};
      if (d.erreurs && d.erreurs.length) { r.erreurs = d.erreurs; }
      messages([e.message], "rg-messages", "erreur");
      afficher();
    });
  }

  function abandonner() {
    if (!window.confirm("Abandonner toutes les modifications non enregistrées ?")) { return; }
    r.modifie = false;
    ouvrir(true);
  }

  function brancher() {
    $("rg-recharger").addEventListener("click", function () {
      if (r.modifie && !window.confirm("Relire le fichier et perdre les modifications non enregistrées ?")) { return; }
      r.modifie = false;
      ouvrir(true);
    });
    $("rg-bascule-brut").addEventListener("click", basculerBrut);
    $("rg-texte").addEventListener("input", function () {
      if (!r.modifie) { r.modifie = true; majModifie(); $("rg-enregistrer").disabled = !r.vue.modifiable; $("rg-abandonner").disabled = false; }
    });
    document.querySelectorAll(".rg-ajouter").forEach(function (b) { b.addEventListener("click", function () { ajouter(b.dataset.kind); }); });
    $("rg-fermer").addEventListener("click", function () { fermerEditeur(); afficherListe(); });
    $("rg-appliquer").addEventListener("click", appliquer);
    $("rg-ajout-extrait").addEventListener("click", function () { $("rg-extraits").appendChild(ligneExtrait("", { type: catalogue().type_texte })); });
    $("rg-tester").addEventListener("click", tester);
    $("rg-tester-annuler").addEventListener("click", function () {
      poster("/api/travail/annuler", {}).catch(function (e) { $("rg-test-etat").textContent = e.message; });
    });
    $("rg-verifier").addEventListener("click", verifierTout);
    $("rg-enregistrer").addEventListener("click", enregistrer);
    $("rg-abandonner").addEventListener("click", abandonner);
    $("profil").addEventListener("change", function () { if (!$("onglet-regles").hidden) { ouvrir(false); } });
    window.addEventListener("beforeunload", function (ev) {
      if (r.modifie) { ev.preventDefault(); ev.returnValue = ""; }   // règles modifiées non enregistrées
    });
  }

  document.addEventListener("DOMContentLoaded", brancher);
  return { ouvrir: ouvrir, modifie: function () { return r.modifie; } };
})();

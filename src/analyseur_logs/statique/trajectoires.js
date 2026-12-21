// Vue 3D des trajectoires et des cônes (onglet Trajectoires). Aucune logique métier : la scène vient de /api/scene
// (points déjà réduits par le serveur, cônes, types et couleurs du profil). Texte inséré par textContent seulement.
// Repère : X est, Y nord, Z haut ; azimut depuis le nord dans le sens horaire, élévation depuis l'horizontale (degrés).
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const RAD = Math.PI / 180;
  const FOV = 0.8, DEMI_2D = 0.36, RECUL = 2.6;
  const TANGAGE_MIN = 0.08, TANGAGE_MAX = 1.55;   // la caméra ne passe jamais sous le sol
  const DISPARITION = 10;                         // s sans position : l'entité n'a plus de tête affichée
  const FOND = [0x0b / 255, 0x0f / 255, 0x14 / 255];
  const HAUTEUR_LIGNE = 40;                       // px d'une ligne de la liste des cônes (liste virtuelle)
  const COULEURS_TYPES = ["#ffb547", "#4fd1c5", "#f472b6", "#a78bfa", "#facc15", "#60a5fa", "#fb7185", "#34d399"];
  // Réponses des cônes (section cones.results du profil) : couleurs des valeurs sans couleur au profil.
  const COULEURS_RESULTATS = ["#3fb950", "#9bd44a", "#e3d04a", "#f0a03c", "#b48cff", "#e06c9f", "#f85149", "#60a5fa"];
  const CLE_SANS = "\u0000rien", CLE_SANS_ID = "\u0000sans-id";   // jamais une valeur lue
  const ATTENTE = { cle: "\u0000attente", nom: "En attente…", css: "#d8dfe9", couleur: [0.85, 0.87, 0.91], symbole: "…" };
  function symboleResultat(cle) { const n = Number(cle); return Number.isInteger(n) && n >= 1 && n <= 20 ? String.fromCharCode(0x2460 + n - 1) : "●"; }
  const CLE_PANNEAU = "analyseur-logs.vue3d.panneau";
  const ECHELLE_TEMPS = 10000;                    // pas du curseur de temps (attribut max de #v3-temps)
  const PLAFOND_2D_MOUVEMENT = 1500;               // idem pendant la lecture ou un déplacement
  const PLAFOND_2D = 4000;                       // points dessinés au plus par trait sans WebGL (le dernier toujours)

  // ---------- Outils ----------
  function hslVersRgb(h, s, l) {
    const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
    const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
    return [f(0), f(8), f(4)];
  }
  function hexVersRgb(hex) { return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255); }
  const rgbCss = (c, a) => "rgba(" + c.map((v) => Math.round(v * 255)).join(",") + "," + (a === undefined ? 1 : a) + ")";
  const deux = (n) => String(n).padStart(2, "0");
  function formaterDate(ms) {
    const d = new Date(ms);
    return d.getUTCFullYear() + "-" + deux(d.getUTCMonth() + 1) + "-" + deux(d.getUTCDate()) + " " + deux(d.getUTCHours()) +
      ":" + deux(d.getUTCMinutes()) + ":" + deux(d.getUTCSeconds()) + "." + String(d.getUTCMilliseconds()).padStart(3, "0");
  }
  const nombreFr = (n, dec) => n.toLocaleString("fr-FR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  function distanceTexte(km) {
    const a = Math.abs(km), signe = km < 0 ? "−" : "";
    if (a < 1e-9) return "0";
    if (a < 1) return signe + Math.round(a * 1000) + " m";
    if (a < 10) return signe + nombreFr(Math.round(a * 100) / 100, 2).replace(/,?0+$/, "") + " km";
    return signe + Math.round(a).toLocaleString("fr-FR") + " km";
  }
  function pasRond(x) { const p = Math.pow(10, Math.floor(Math.log10(x))), m = x / p; return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p; }
  const normaliser = (a) => ((a % 360) + 360) % 360;
  const azimutDe = (x, y) => normaliser(Math.atan2(x, y) / RAD);
  function dernierAvant(T, v) {   // plus grand k avec T[k] <= v, -1 s'il n'y en a pas
    let bas = 0, haut = T.length - 1, k = -1;
    while (bas <= haut) { const m = (bas + haut) >> 1; if (T[m] <= v) { k = m; bas = m + 1; } else haut = m - 1; }
    return k;
  }

  // ---------- Données : la scène du serveur, en km et en secondes depuis le début ----------
  let d = null;
  function preparer(scene) {
    const f = scene.unite === "m" ? 0.001 : 1;
    const n = scene.entites.length, offset = new Int32Array(n + 1);
    for (let i = 0; i < n; i++) offset[i + 1] = offset[i] + scene.entites[i].t.length;
    const pos = new Float32Array(offset[n] * 3), T = [], seg = [], segments = [], couleurs = [], css = [], portee = [];
    let porteeMax = 0;
    scene.entites.forEach((e, i) => {
      const m = e.t.length, t = new Float64Array(m), s = new Int32Array(m), morceaux = [];
      for (let k = 0; k < m; k++) {
        const o = (offset[i] + k) * 3;
        pos[o] = e.x[k] * f; pos[o + 1] = e.y[k] * f; pos[o + 2] = e.z[k] * f;
        t[k] = e.t[k] / 1000; s[k] = e.segment[k];
        if (k === 0 || s[k] !== s[k - 1]) morceaux.push([k, k]); else morceaux[morceaux.length - 1][1] = k;
      }
      T.push(t); seg.push(s); segments.push(morceaux);
      const rgb = hslVersRgb((i * 137.508 + 190) % 360, 0.7, 0.62);
      couleurs.push(rgb); css.push(rgbCss(rgb));
      portee.push(e.portee * f); porteeMax = Math.max(porteeMax, e.portee * f);
    });
    const c = scene.cones, types = [], parCle = Object.create(null);   // un type peut s'appeler « constructor »
    const prises = scene.types_cones.filter((ty) => ty.couleur).map((ty) => ty.couleur.toLowerCase());
    const libres = COULEURS_TYPES.filter((hex) => prises.indexOf(hex) < 0);   // couleurs des types sans couleur au profil
    function type(cle, libelle, couleur) {
      if (parCle[cle]) return parCle[cle];
      const hex = couleur || libres.shift() || COULEURS_TYPES[types.length % COULEURS_TYPES.length];
      const ty = { cle: cle, nom: libelle, couleur: hexVersRgb(hex), css: hex, nombre: 0 };
      types.push(ty); parCle[cle] = ty;
      return ty;
    }
    for (const ty of scene.types_cones) type(ty.cle, ty.libelle, ty.couleur);
    const cones = [];
    for (let k = 0; k < c.t.length; k++) {
      const ty = c.type[k] === null ? type("", "Cônes", null) : parCle[c.type[k]] || type(c.type[k], c.type[k], null);
      ty.nombre++;
      cones.push({ t: c.t[k] / 1000, type: ty.cle, az1: c.az1[k], az2: c.az2[k], el1: c.el1[k], el2: c.el2[k],
                   fichier: c.fichier[k], ligne: c.ligne[k], id: c.id ? c.id[k] : null, res: c.resultat ? c.resultat[k] : null,
                   delai: c.delai_ms ? c.delai_ms[k] : null, tardive: c.tardive ? c.tardive[k] : false });
    }
    const resultats = preparerResultats(scene.resultats, cones);
    for (let k = 0; k < cones.length;) {   // cônes joués au même instant : rang et nombre, pour le signaler
      let m = k;
      while (m + 1 < cones.length && cones[m + 1].t === cones[k].t) m++;
      for (let j = k; j <= m; j++) { cones[j].rang = j - k + 1; cones[j].simultanes = m - k + 1; }
      k = m + 1;
    }
    const porteeCone = c.portee !== null ? c.portee * f : null;
    return {
      n: n, noms: scene.entites.map((e) => e.nom), nombres: scene.entites.map((e) => e.positions), offset: offset, pos: pos,
      T: T, seg: seg, segments: segments, couleurs: couleurs, css: css, portee: portee,
      lignes: scene.entites.map((e) => e.ligne), fichiersPts: scene.entites.map((e) => e.fichier),
      fichiers: scene.noms_fichiers, debutMs: scene.debut_ms, duree: Math.max(scene.duree_ms / 1000, 0.001),
      cones: cones, types: types, parCle: parCle, porteeCone: porteeCone, affichageCone: c.affichage_s || 1, resultats: resultats,
      cadre: Math.max(porteeMax, porteeCone || 0, 1), axe: pasRond(Math.max(porteeMax, porteeCone || 0, 1) * 1.1),
    };
  }

  // Valeurs de réponse (libellé, couleur, symbole) et clé de réponse de chaque cône : valeur, « rien trouvé » ou « sans id ».
  function preparerResultats(r, cones) {
    if (!r) return null;
    const prises = r.valeurs.filter((v) => v.couleur).map((v) => v.couleur.toLowerCase());
    const libres = COULEURS_RESULTATS.filter((hex) => prises.indexOf(hex) < 0), parCle = Object.create(null);
    const valeur = (cle, nom, hex, symbole) => {
      const v = { cle: cle, nom: nom, css: hex, couleur: hexVersRgb(hex), symbole: symbole, nombre: 0, tardives: 0 };
      parCle[cle] = v;
      return v;
    };
    const valeurs = r.valeurs.map((v) => valeur(v.cle, v.libelle, v.couleur || libres.shift() || "#d8dfe9", symboleResultat(v.cle)));
    const sans = valeur(CLE_SANS, r.sans_reponse.libelle, r.sans_reponse.couleur || "#6e7b8f", "—");
    const sansId = valeur(CLE_SANS_ID, "Sans id", "#8592a6", "·");
    for (const c of cones) {
      c.cleRes = c.id === null ? CLE_SANS_ID : c.res !== null ? c.res : CLE_SANS;
      if (!parCle[c.cleRes]) valeurs.push(valeur(c.cleRes, c.cleRes, libres.shift() || "#d8dfe9", symboleResultat(c.cleRes)));
      parCle[c.cleRes].nombre++;
    }
    return { fenetre: r.fenetre_ms, parCle: parCle, sans: sans, ordre: valeurs.concat([sans, sansId]).filter((v) => v.nombre),
             tardives: cones.filter((c) => c.tardive).length, orphelines: r.orphelines, incompletes: r.incompletes };
  }

  // ---------- État ----------
  const camera = { lacet: -1.9, tangage: 0.5, distance: 700, cible: [0, 0, 0] };
  let t = 0, enLecture = false, selection = null, mode2D = false, visibles = [];
  let matrice = null, vue = null, oeil = [0, 0, 1], largeur = 1, hauteur = 1, dpr = 1;
  let typesAffiches = new Set(), cacheCones = new Map();
  let resAffiches = new Set(), tardivesSeules = false;   // filtres des réponses, combinés à ceux des types
  let choisi = -1;   // cône choisi (liste, Précédent, Suivant) : seul affiché avec ceux du même instant, jusqu'à la lecture
  const images = [];
  const durees = { dessin: 0, textes: 0, page: 0, intervalle: 0 };   // ms par image, moyenne glissante (diagnostic de fluidité)
  let derniereImage = null;
  function lisser(cle, v) { durees[cle] = durees[cle] ? durees[cle] * 0.9 + v * 0.1 : v; }

  function plage(i) {   // { debut, fin, frac, actif } des points visibles au temps t, ou null avant la 1re position
    const T = d.T[i];
    if (!T.length || t < T[0]) return null;
    const fin = dernierAvant(T, t), trainee = parseFloat($("v3-trainee").value);
    let debut = trainee > 0 ? dernierAvant(T, t - trainee) + 1 : 0;
    if (debut > fin) debut = fin;
    const suite = fin + 1 < T.length && d.seg[i][fin + 1] === d.seg[i][fin];
    const frac = suite ? (t - T[fin]) / Math.max(T[fin + 1] - T[fin], 1e-9) : 0;
    return { debut: debut, fin: fin, frac: frac, actif: suite || t - T[fin] <= DISPARITION };
  }
  function point(i, k) { const o = (d.offset[i] + k) * 3; return [d.pos[o], d.pos[o + 1], d.pos[o + 2]]; }
  function tete(i, r) {
    const a = point(i, r.fin);
    if (!r.frac) return a;
    const b = point(i, r.fin + 1), f = r.frac;
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
  }
  const coneAffiche = (c) => typesAffiches.has(c.type) && (!d.resultats || (resAffiches.has(c.cleRes) && (!tardivesSeules || c.tardive)));
  // Réponse d'un cône à l'instant t : en attente pendant la fenêtre, puis sa valeur, sinon « rien trouvé » (une réponse
  // tardive remplace « rien trouvé » à son arrivée). Cône choisi (liste, Précédent, Suivant) : sa réponse finale.
  function etatCone(c) {
    const R = d.resultats;
    if (!R || c.id === null) return null;
    if (choisi >= 0) return R.parCle[c.cleRes];
    const age = (t - c.t) * 1000;
    if (c.res !== null && age >= c.delai) return R.parCle[c.res];
    return age < R.fenetre ? ATTENTE : R.sans;
  }
  function teinteCone(c) {
    const e = $("v3-par-resultat").checked ? etatCone(c) : null;
    return e ? e.couleur : d.parCle[c.type].couleur;
  }
  function texteDelai(c) { return nombreFr(c.delai, 0) + " ms" + (c.tardive ? " ⚠ tardive" : ""); }
  function dureeCone() { return $("v3-duree-cone").value === "log" ? d.affichageCone : d.affichageCone * parseFloat($("v3-vitesse").value); }
  function memeInstant(k) {   // le cône k et ceux joués au même instant que lui
    const c = d.cones[k], debut = k - c.rang + 1;
    return d.cones.slice(debut, debut + c.simultanes);
  }
  function conesActifs() {
    if (choisi >= 0) {
      if (!enLecture && Math.abs(t - d.cones[choisi].t) < 0.001) return memeInstant(choisi).filter(coneAffiche);
      choisi = -1;   // lecture relancée ou curseur déplacé : retour aux cônes joués pendant « Reste affiché »
    }
    const duree = dureeCone(), actifs = [];
    let k = dernierConeAvant(t, false);
    for (; k >= 0 && d.cones[k].t > t - duree; k--) if (coneAffiche(d.cones[k])) actifs.push(d.cones[k]);
    return actifs.reverse();
  }
  function opaciteCone(c) { const age = (t - c.t) / dureeCone(); return age < 0.66 ? 1 : Math.max(0, (1 - age) / 0.34); }

  // ---------- Géométrie d'un cône ----------
  function direction(azDeg, elDeg, r) {
    const a = azDeg * RAD, e = elDeg * RAD;
    return [r * Math.cos(e) * Math.sin(a), r * Math.cos(e) * Math.cos(a), r * Math.sin(e)];
  }
  function geometrieCone(c) {
    const R = d.porteeCone, a1 = c.az1, a2 = c.az2 < c.az1 ? c.az2 + 360 : c.az2;
    const NA = Math.max(4, Math.ceil((a2 - a1) / 3)), NE = Math.max(2, Math.ceil(Math.abs(c.el2 - c.el1) / 3));
    const P = (i, k) => direction(a1 + (a2 - a1) * i / NA, c.el1 + (c.el2 - c.el1) * k / NE, R);
    const tri = [], lignes = [], O = [0, 0, 0], bords = [[], [], [], []];
    for (let i = 0; i < NA; i++) for (let k = 0; k < NE; k++) tri.push(...P(i, k), ...P(i + 1, k), ...P(i + 1, k + 1), ...P(i, k), ...P(i + 1, k + 1), ...P(i, k + 1));
    for (let k = 0; k <= NE; k++) { bords[0].push(P(0, k)); bords[1].push(P(NA, k)); }
    for (let i = 0; i <= NA; i++) { bords[2].push(P(i, 0)); bords[3].push(P(i, NE)); }
    for (const b of bords) for (let m = 0; m + 1 < b.length; m++) { tri.push(...O, ...b[m], ...b[m + 1]); lignes.push(...b[m], ...b[m + 1]); }
    for (const coin of [P(0, 0), P(NA, 0), P(0, NE), P(NA, NE)]) lignes.push(...O, ...coin);
    return { triangles: new Float32Array(tri), lignes: new Float32Array(lignes), bords: bords };
  }
  function geometrie(c) {
    if (!cacheCones.has(c)) {
      if (cacheCones.size > 200) cacheCones.clear();   // mémoire bornée en lecture rapide
      cacheCones.set(c, geometrieCone(c));
    }
    return cacheCones.get(c);
  }

  // ---------- Matrices ----------
  function perspective(fovy, aspect, proche, loin) {
    const f = 1 / Math.tan(fovy / 2), nf = 1 / (proche - loin);
    return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (loin + proche) * nf, -1, 0, 0, 2 * loin * proche * nf, 0]);
  }
  function orthographique(demiH, aspect, profondeur) {
    return new Float32Array([1 / (demiH * aspect), 0, 0, 0, 0, 1 / demiH, 0, 0, 0, 0, -1 / profondeur, 0, 0, 0, 0, 1]);
  }
  function regarder(o, c, h) {
    let zx = o[0] - c[0], zy = o[1] - c[1], zz = o[2] - c[2], l = Math.hypot(zx, zy, zz); zx /= l; zy /= l; zz /= l;
    let xx = h[1] * zz - h[2] * zy, xy = h[2] * zx - h[0] * zz, xz = h[0] * zy - h[1] * zx;
    l = Math.hypot(xx, xy, xz); xx /= l; xy /= l; xz /= l;
    const yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
    return new Float32Array([xx, yx, zx, 0, xy, yy, zy, 0, xz, yz, zz, 0,
      -(xx * o[0] + xy * o[1] + xz * o[2]), -(yx * o[0] + yy * o[1] + yz * o[2]), -(zx * o[0] + zy * o[1] + zz * o[2]), 1]);
  }
  function multiplier(a, b) {
    const r = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let l = 0; l < 4; l++) { let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + l] * b[c * 4 + k]; r[c * 4 + l] = s; }
    return r;
  }
  function calculerMatrice() {
    const c = camera, profondeur = d.axe * 4 + c.distance;
    if (mode2D) {
      vue = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -c.cible[0], -c.cible[1], 0, 1]);
      matrice = multiplier(orthographique(c.distance * DEMI_2D, largeur / hauteur, profondeur), vue);
      return;
    }
    const cp = Math.cos(c.tangage);
    oeil = [c.cible[0] + c.distance * cp * Math.cos(c.lacet), c.cible[1] + c.distance * cp * Math.sin(c.lacet), c.distance * Math.sin(c.tangage)];
    vue = regarder(oeil, c.cible, [0, 0, 1]);
    matrice = multiplier(perspective(FOV, largeur / hauteur, c.distance * 0.01, c.distance * 2 + profondeur * 2), vue);
  }
  function solSous(px, py) {   // point du sol (z = 0) sous un pixel, ou null au-dessus de l'horizon
    const nx = (px / largeur) * 2 - 1, ny = 1 - (py / hauteur) * 2;
    if (mode2D) return [camera.cible[0] + nx * camera.distance * DEMI_2D * largeur / hauteur, camera.cible[1] + ny * camera.distance * DEMI_2D, 0];
    const th = Math.tan(FOV / 2), asp = largeur / hauteur;
    const dir = [0, 1, 2].map((a) => -vue[a * 4 + 2] + vue[a * 4] * nx * th * asp + vue[a * 4 + 1] * ny * th);
    if (dir[2] > -1e-6) return null;
    const s = -oeil[2] / dir[2];
    return [oeil[0] + s * dir[0], oeil[1] + s * dir[1], 0];
  }

  // ---------- Grille et repères ----------
  const NB_DEMI = 16;
  let grilleCache = null;
  function calculerGrille() {
    const sol = solSous(largeur / 2, hauteur / 2) || [camera.cible[0], camera.cible[1], 0];
    const demi = mode2D ? camera.distance * DEMI_2D : Math.hypot(sol[0] - oeil[0], sol[1] - oeil[1], oeil[2]) * Math.tan(FOV / 2);
    const pas = pasRond(2 * demi / 8), cx = Math.round(sol[0] / pas) * pas, cy = Math.round(sol[1] / pas) * pas;
    const cle = pas + "|" + cx + "|" + cy;
    if (grilleCache && grilleCache.cle === cle) return grilleCache;
    const fines = [], fortes = [], e = NB_DEMI * pas, L = d.axe, cercle = [], R = d.porteeCone;
    for (let k = -NB_DEMI; k <= NB_DEMI; k++) {
      const x = cx + k * pas, y = cy + k * pas;
      (Math.round(x / pas) % 5 === 0 ? fortes : fines).push(x, cy - e, 0, x, cy + e, 0);
      (Math.round(y / pas) % 5 === 0 ? fortes : fines).push(cx - e, y, 0, cx + e, y, 0);
    }
    if (R) for (let k = 0; k < 180; k++) {
      const a = k / 180 * Math.PI * 2, b = (k + 1) / 180 * Math.PI * 2;
      cercle.push(R * Math.sin(a), R * Math.cos(a), 0, R * Math.sin(b), R * Math.cos(b), 0);
    }
    grilleCache = { cle: cle, pas: pas, cx: cx, cy: cy, dansGL: false, groupes: [
      { couleur: [0.12, 0.15, 0.2], points: new Float32Array(fines) },
      { couleur: [0.22, 0.27, 0.36], points: new Float32Array(fortes) },
      { couleur: [0.9, 0.35, 0.35], points: new Float32Array([-L, 0, 0, L, 0, 0]) },
      { couleur: [0.35, 0.8, 0.4], points: new Float32Array([0, -L, 0, 0, L, 0]) },
      { couleur: [0.4, 0.6, 1.0], points: new Float32Array([0, 0, 0, 0, 0, L * 0.4]), z: true },
      { couleur: [0.55, 0.42, 0.2], points: new Float32Array(cercle), cercle: true },
    ] };
    return grilleCache;
  }
  function groupeAffiche(g) { return g.cercle ? $("v3-cercle").checked : $("v3-grille").checked && !(mode2D && g.z); }

  // ---------- WebGL ----------
  let gl = null, attrP = 0, uni = {}, tampons = {}, nomRendu = "indisponible", ctx = null, ctxTexte = null;
  function initGL() {
    const canvas = $("v3-gl");
    try { gl = canvas.getContext("webgl", { antialias: true }) || canvas.getContext("experimental-webgl"); } catch (e) { gl = null; }
    if (!gl) return;
    const vs = "attribute vec3 p; uniform mat4 m; uniform float taille; void main(){ gl_Position = m * vec4(p, 1.0); gl_PointSize = taille; }";
    const fs = "precision mediump float; uniform vec3 couleur; uniform float rond; uniform float alpha;" +
      "void main(){ if (rond > 0.5) { vec2 q = gl_PointCoord - 0.5; if (dot(q, q) > 0.25) discard; } gl_FragColor = vec4(couleur, alpha); }";
    const compiler = (type, src) => {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    const prog = gl.createProgram();
    gl.attachShader(prog, compiler(gl.VERTEX_SHADER, vs)); gl.attachShader(prog, compiler(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(prog); gl.useProgram(prog);
    attrP = gl.getAttribLocation(prog, "p");
    for (const nom of ["m", "taille", "couleur", "rond", "alpha"]) uni[nom] = gl.getUniformLocation(prog, nom);
    gl.enableVertexAttribArray(attrP);
    for (const nom of ["traces", "grille", "tetes", "cone"]) tampons[nom] = gl.createBuffer();
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    nomRendu = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
  }
  function dessinerGL(grille, cones) {
    const canvas = $("v3-gl");
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(FOND[0], FOND[1], FOND[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (mode2D) gl.disable(gl.DEPTH_TEST); else gl.enable(gl.DEPTH_TEST);
    gl.disable(gl.BLEND); gl.depthMask(true);
    gl.uniformMatrix4fv(uni.m, false, matrice);
    gl.uniform1f(uni.rond, 0); gl.uniform1f(uni.taille, 1); gl.uniform1f(uni.alpha, 1);
    gl.bindBuffer(gl.ARRAY_BUFFER, tampons.grille);
    if (!grille.dansGL) {
      let total = 0;
      for (const g of grille.groupes) { g.premier = total; g.nombre = g.points.length / 3; total += g.nombre; }
      const tout = new Float32Array(Math.max(total, 1) * 3);
      for (const g of grille.groupes) tout.set(g.points, g.premier * 3);
      gl.bufferData(gl.ARRAY_BUFFER, tout, gl.DYNAMIC_DRAW);
      grille.dansGL = true;
    }
    gl.vertexAttribPointer(attrP, 3, gl.FLOAT, false, 0, 0);
    for (const g of grille.groupes) if (g.nombre && groupeAffiche(g)) { gl.uniform3fv(uni.couleur, g.couleur); gl.drawArrays(gl.LINES, g.premier, g.nombre); }
    gl.bindBuffer(gl.ARRAY_BUFFER, tampons.traces);
    gl.vertexAttribPointer(attrP, 3, gl.FLOAT, false, 0, 0);
    const tetes = [], couleursTetes = [];
    for (let i = 0; i < d.n; i++) {
      if (!visibles[i]) continue;
      const r = plage(i);
      if (!r) continue;
      gl.uniform3fv(uni.couleur, d.couleurs[i]);
      for (const [a, b] of d.segments[i]) {
        const lo = Math.max(a, r.debut), hi = Math.min(b, r.fin);
        if (hi > lo) gl.drawArrays(gl.LINE_STRIP, d.offset[i] + lo, hi - lo + 1);
      }
      if (r.actif) { tetes.push(...tete(i, r)); couleursTetes.push(d.couleurs[i]); }
    }
    gl.enable(gl.BLEND); gl.depthMask(false);
    gl.bindBuffer(gl.ARRAY_BUFFER, tampons.cone);
    for (const c of cones) {
      const geo = geometrie(c), a = opaciteCone(c);
      gl.uniform3fv(uni.couleur, teinteCone(c));
      gl.bufferData(gl.ARRAY_BUFFER, geo.triangles, gl.DYNAMIC_DRAW);
      gl.vertexAttribPointer(attrP, 3, gl.FLOAT, false, 0, 0);
      gl.uniform1f(uni.alpha, 0.16 * a); gl.drawArrays(gl.TRIANGLES, 0, geo.triangles.length / 3);
      gl.bufferData(gl.ARRAY_BUFFER, geo.lignes, gl.DYNAMIC_DRAW);
      gl.vertexAttribPointer(attrP, 3, gl.FLOAT, false, 0, 0);
      gl.uniform1f(uni.alpha, 0.85 * a); gl.drawArrays(gl.LINES, 0, geo.lignes.length / 3);
    }
    gl.depthMask(true); gl.disable(gl.BLEND); gl.uniform1f(uni.alpha, 1);
    gl.disable(gl.DEPTH_TEST);
    if (selection) { tetes.push(...point(selection.i, selection.k)); couleursTetes.push(null); }
    if (tetes.length) {
      gl.bindBuffer(gl.ARRAY_BUFFER, tampons.tetes);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(tetes), gl.DYNAMIC_DRAW);
      gl.vertexAttribPointer(attrP, 3, gl.FLOAT, false, 0, 0);
      gl.uniform1f(uni.rond, 1);
      for (let j = 0; j < couleursTetes.length; j++) {
        gl.uniform1f(uni.taille, (couleursTetes[j] ? 8 : 13) * dpr);
        gl.uniform3fv(uni.couleur, couleursTetes[j] || [1, 1, 1]);
        gl.drawArrays(gl.POINTS, j, 1);
      }
    }
  }

  // ---------- Canvas 2D (si WebGL manque) ----------
  function versClip(x, y, z) {
    const m = matrice;
    return [m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13], m[3] * x + m[7] * y + m[11] * z + m[15]];
  }
  function projeter(x, y, z) {
    const c = versClip(x, y, z);
    if (c[2] <= 1e-6) return null;
    return [(c[0] / c[2] * 0.5 + 0.5) * largeur, (0.5 - c[1] / c[2] * 0.5) * hauteur];
  }
  function dessiner2D(grille, cones) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = rgbCss(FOND); ctx.fillRect(0, 0, largeur, hauteur);
    ctx.lineWidth = 1;
    for (const g of grille.groupes) {
      if (!groupeAffiche(g)) continue;
      ctx.strokeStyle = rgbCss(g.couleur); ctx.beginPath();
      for (let o = 0; o < g.points.length; o += 6) {
        const a = projeter(g.points[o], g.points[o + 1], g.points[o + 2]), b = projeter(g.points[o + 3], g.points[o + 4], g.points[o + 5]);
        if (a && b) { ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
      }
      ctx.stroke();
    }
    ctx.lineWidth = 1.5;   // sans WebGL : traits un peu plus épais, visibles à grande échelle
    // Pendant la lecture ou un déplacement, moins de points par trait : l'image suivante arrive vite.
    const plafond = enLecture || mouvement ? PLAFOND_2D_MOUVEMENT : PLAFOND_2D;
    const m = matrice, P = d.pos, demiL = largeur * 0.5, demiH = hauteur * 0.5;
    for (let i = 0; i < d.n; i++) {
      if (!visibles[i]) continue;
      const r = plage(i);
      if (!r) continue;
      ctx.strokeStyle = d.css[i];
      for (const [a, b] of d.segments[i]) {
        const lo = Math.max(a, r.debut), hi = Math.min(b, r.fin);
        if (hi <= lo) continue;
        ctx.beginPath();
        let premier = true;
        const pas = Math.max(1, Math.ceil((hi - lo) / plafond));   // fluidité : au plus `plafond` points par trait
        for (let k = lo; k <= hi; k = k + pas > hi && k < hi ? hi : k + pas) {
          const o = (d.offset[i] + k) * 3, x = P[o], y = P[o + 1], z = P[o + 2];   // projection sur place (même calcul que projeter)
          const w = m[3] * x + m[7] * y + m[11] * z + m[15];
          if (w <= 1e-6) { premier = true; continue; }
          const sx = ((m[0] * x + m[4] * y + m[8] * z + m[12]) / w + 1) * demiL;
          const sy = (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / w) * demiH;
          if (premier) { ctx.moveTo(sx, sy); premier = false; } else ctx.lineTo(sx, sy);
        }
        ctx.stroke();
      }
      if (r.actif) {
        const q = tete(i, r), p = projeter(q[0], q[1], q[2]);
        if (p) { ctx.fillStyle = d.css[i]; ctx.beginPath(); ctx.arc(p[0], p[1], 4, 0, Math.PI * 2); ctx.fill(); }
      }
    }
    for (const c of cones) {
      const geo = geometrie(c), a = opaciteCone(c), O = projeter(0, 0, 0), teinte = teinteCone(c);
      ctx.fillStyle = rgbCss(teinte, 0.12 * a); ctx.strokeStyle = rgbCss(teinte, 0.85 * a);
      for (const bord of geo.bords) {
        const pts = bord.map((q) => projeter(q[0], q[1], q[2]));
        if (!O || pts.some((p) => !p)) continue;
        ctx.beginPath(); ctx.moveTo(O[0], O[1]);
        for (const p of pts) ctx.lineTo(p[0], p[1]);
        ctx.closePath(); ctx.fill(); ctx.stroke();
      }
    }
    if (selection) {
      const q = point(selection.i, selection.k), p = projeter(q[0], q[1], q[2]);
      if (p) { ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(p[0], p[1], 6, 0, Math.PI * 2); ctx.fill(); }
    }
  }

  // ---------- Textes : graduations, repères, noms, flèches hors champ ----------
  function dansEcran(p, marge) { return p && p[0] >= marge && p[0] <= largeur - marge && p[1] >= marge && p[1] <= hauteur - marge; }
  function ecrire(txt, p, couleur, alignement) { ctxTexte.fillStyle = couleur; ctxTexte.textAlign = alignement || "left"; ctxTexte.fillText(txt, p[0], p[1]); }
  function dessinerTextes(grille, cones) {
    ctxTexte.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (ctxTexte !== ctx) ctxTexte.clearRect(0, 0, largeur, hauteur);   // sans WebGL : textes sur la même toile, déjà peinte
    ctxTexte.textBaseline = "middle";
    if ($("v3-grille").checked) {
      ctxTexte.font = "11px system-ui, sans-serif";
      const e = NB_DEMI * grille.pas, boites = [];
      const yLab = Math.max(grille.cy - e, Math.min(grille.cy + e, 0)), xLab = Math.max(grille.cx - e, Math.min(grille.cx + e, 0));
      const graduer = (txt, x, y, al) => {
        const w = ctxTexte.measureText(txt).width + 8, h = 14, x0 = al === "center" ? x - w / 2 : x - 4;
        for (const b of boites) if (x0 < b[0] + b[2] && b[0] < x0 + w && y - h / 2 < b[1] + h && b[1] < y + h / 2) return;
        boites.push([x0, y - h / 2, w]); ecrire(txt, [x, y], "#66738a", al);
      };
      for (let k = -NB_DEMI; k <= NB_DEMI; k++) {
        const x = grille.cx + k * grille.pas, y = grille.cy + k * grille.pas;
        if (Math.round(x / grille.pas) % 2 === 0 && Math.abs(x) > grille.pas * 1e-6) { const p = projeter(x, yLab, 0); if (dansEcran(p, 20)) graduer(distanceTexte(x), p[0], p[1] + 9, "center"); }
        if (Math.round(y / grille.pas) % 2 === 0 && Math.abs(y) > grille.pas * 1e-6) { const p = projeter(xLab, y, 0); if (dansEcran(p, 20)) graduer(distanceTexte(y), p[0] + 5, p[1], "left"); }
      }
      ctxTexte.font = "600 12px system-ui, sans-serif";
      const L = d.axe * 1.03, reperes = [["X (est)", [L, 0, 0], "#e65a5a"], ["Y (nord)", [0, L, 0], "#5acc66"], ["0, 0, 0", [0, 0, 0], "#8592a6"]];
      if (!mode2D) reperes.push(["Z", [0, 0, L * 0.4], "#6699ff"]);
      for (const [txt, p3, c] of reperes) { const p = projeter(p3[0], p3[1], p3[2]); if (dansEcran(p, 0)) ecrire(txt, [p[0] + 5, p[1] - 8], c); }
    }
    if ($("v3-cercle").checked && d.porteeCone) {
      const R = d.porteeCone, n = projeter(0, R * 1.04, 0), lab = projeter(R * 0.7071, R * 0.7071, 0);
      ctxTexte.font = "600 12px monospace";
      if (dansEcran(n, 0)) ecrire("N", n, "#ffb547", "center");
      ctxTexte.font = "11px monospace";
      if (dansEcran(lab, 0)) ecrire(distanceTexte(R), [lab[0] + 6, lab[1]], "#a8813f");
    }
    ctxTexte.font = "600 11px monospace";
    for (const c of cones) {
      const a1 = c.az1, a2 = c.az2 < c.az1 ? c.az2 + 360 : c.az2, m = direction((a1 + a2) / 2, Math.max(c.el1, c.el2), d.porteeCone * 1.05);
      const p = projeter(m[0], m[1], m[2]), ty = d.parCle[c.type];
      if (!dansEcran(p, 10)) continue;
      const a = opaciteCone(c), e = etatCone(c);
      ctxTexte.font = "600 11px monospace";
      ecrire(ty.nom.toLowerCase() + (c.id !== null ? " #" + c.id : "") + (c.simultanes > 1 ? " (" + c.rang + "/" + c.simultanes + ")" : "") +
             " · az " + nombreFr(c.az1, 1) + "→" + nombreFr(c.az2, 1) + "°", p, rgbCss(teinteCone(c), a), "center");
      if (!e) continue;
      // Deuxième ligne : pastille et réponse, dans la couleur de la réponse (pointillé : en attente).
      const txt = e.symbole + " " + e.nom + (c.res !== null && e.cle === c.res ? " · " + texteDelai(c) : "");
      ctxTexte.font = "600 12px system-ui, sans-serif";
      const w = ctxTexte.measureText(txt).width, x0 = p[0] - w / 2, y = p[1] + 16;
      ctxTexte.fillStyle = "rgba(11,15,20," + (0.75 * a) + ")";
      ctxTexte.fillRect(x0 - 20, y - 9, w + 28, 18);
      ctxTexte.beginPath(); ctxTexte.arc(x0 - 10, y, 5, 0, Math.PI * 2);
      if (e === ATTENTE) { ctxTexte.strokeStyle = rgbCss(e.couleur, a); ctxTexte.setLineDash([2, 2]); ctxTexte.stroke(); ctxTexte.setLineDash([]); }
      else { ctxTexte.fillStyle = rgbCss(e.couleur, a); ctxTexte.fill(); }
      ecrire(txt, [x0, y], rgbCss(e.couleur, a), "left");
    }
    ctxTexte.font = "12px system-ui, sans-serif";
    for (let i = 0; i < d.n; i++) {
      if (!visibles[i]) continue;
      const r = plage(i);
      if (!r || !r.actif) continue;
      const q = tete(i, r), c = versClip(q[0], q[1], q[2]);
      const visible = c[2] > 1e-6 && Math.abs(c[0] / c[2]) <= 1 && Math.abs(c[1] / c[2]) <= 1;
      if (visible) { if ($("v3-noms").checked) { const p = projeter(q[0], q[1], q[2]); ecrire(d.noms[i], [p[0] + 8, p[1] - 9], d.css[i]); } }
      else if ($("v3-hors-champ").checked) dessinerFleche(i, q, c);
    }
  }
  function dessinerFleche(i, q, c) {
    const w = Math.max(Math.abs(c[2]), 1e-9);
    let dx = c[0] / w, dy = -c[1] / w;
    if (c[2] < 0) { dx = -dx; dy = -dy; }
    const l = Math.hypot(dx, dy);
    if (l < 1e-9) { dx = 0; dy = 1; } else { dx /= l; dy /= l; }
    const marge = 30, s = Math.min((largeur / 2 - marge) / Math.max(Math.abs(dx), 1e-9), (hauteur / 2 - marge) / Math.max(Math.abs(dy), 1e-9));
    const px = largeur / 2 + dx * s, py = hauteur / 2 + dy * s;
    ctxTexte.fillStyle = d.css[i];
    ctxTexte.beginPath(); ctxTexte.moveTo(px + dx * 12, py + dy * 12); ctxTexte.lineTo(px - dy * 7, py + dx * 7); ctxTexte.lineTo(px + dy * 7, py - dx * 7);
    ctxTexte.closePath(); ctxTexte.fill();
    const cib = camera.cible;
    ecrire(d.noms[i] + " · " + distanceTexte(Math.hypot(q[0] - cib[0], q[1] - cib[1])), [px - dx * 14, py - dy * 16], d.css[i],
           dx > 0.4 ? "right" : dx < -0.4 ? "left" : "center");
  }

  // ---------- Panneau : date, cône actif, entités ----------
  function texteDate(s) { return formaterDate(d.debutMs + s * 1000); }
  function majPanneau(cones) {
    $("v3-date").textContent = texteDate(t);
    $("v3-temps").value = Math.round(t / d.duree * ECHELLE_TEMPS);
    const zone = $("v3-cone-actif");
    if (!d.porteeCone) return;
    zone.classList.toggle("actif", cones.length > 0);
    zone.classList.toggle("plusieurs", cones.length > 1 || cones.some((c) => c.simultanes > 1));
    zone.classList.toggle("avec-reponses", !!d.resultats);
    zone.textContent = texteCones(cones);
  }
  function texteCones(cones) {   // hauteur fixe (CSS) : un titre, puis les 2 cônes les plus récents sur 2 lignes chacun
    if (!cones.length) return typesAffiches.size && (!d.resultats || resAffiches.size) ? "Aucun cône actif." : "Aucun cône affiché (voir les filtres).";
    const nom = choisi >= 0 ? "cône choisi" : "cône actif", ensemble = cones.every((c) => c.t === cones[0].t);
    const montres = cones.slice(-2);
    let titre = cones.length === 1 ? nom.charAt(0).toUpperCase() + nom.slice(1) : cones.length + " " + nom.replace(" ", "s ") + "s";
    if (ensemble && cones.length > 1) titre += " au même instant";
    if (cones.length > montres.length) titre += " · " + montres.length + " plus récents";
    const lignes = [titre];
    for (const c of montres) {
      const e = etatCone(c);
      lignes.push("▸ " + d.parCle[c.type].nom.toLowerCase() + (c.id !== null ? " #" + c.id : "") +
                  (c.simultanes > 1 ? "  " + c.rang + "/" + c.simultanes + " même instant" : ""));
      if (d.resultats) lignes.push(e ? "  → " + e.symbole + " " + e.nom + (c.res !== null && e.cle === c.res ? " · " + texteDelai(c) : "") : "  (sans id : pas de réponse)");
      lignes.push(
                  "  az " + nombreFr(c.az1, 1) + "→" + nombreFr(c.az2, 1) + "° · él " + nombreFr(c.el1, 1) + "→" + nombreFr(c.el2, 1) + "°");
    }
    return lignes.join("\n");
  }

  // ---------- Liste des cônes joués (virtuelle) et filtres par type ----------
  let filtres = [], courant = -1, cleFiltre = null, listeAJour = true;   // null : filtres jamais calculés (une clé vide est valide)
  function dernierConeAvant(temps, seulementAffiches) {   // indice du dernier cône joué à `temps` ou avant
    let bas = 0, haut = d.cones.length - 1, k = -1;
    while (bas <= haut) { const m = (bas + haut) >> 1; if (d.cones[m].t <= temps + 1e-9) { k = m; bas = m + 1; } else haut = m - 1; }
    if (seulementAffiches) while (k >= 0 && !coneAffiche(d.cones[k])) k--;
    return k;
  }
  function suivantApres(k) { for (let m = k + 1; m < d.cones.length; m++) if (coneAffiche(d.cones[m])) return m; return -1; }
  function allerAuCone(k) {
    if (k < 0 || k >= d.cones.length) return;
    arreterLecture();
    courant = k;   // deux cônes au même instant : la navigation garde celui qu'on a choisi
    listeAJour = false;   // la ligne surlignée change même si `courant` vaut déjà k
    choisi = k;    // le cône choisi seul (et ceux du même instant), pas ceux joués juste avant
    t = Math.min(d.duree, d.cones[k].t + 1e-4);   // juste après la ligne : le cône est affiché
    demander();
  }
  function construireFiltres() {
    const zone = $("v3-filtres");
    zone.textContent = "";
    const bouton = (nom, cle, css, nombre) => {
      const b = document.createElement("button"), n = document.createElement("span");
      b.type = "button"; b.dataset.cle = cle === null ? "*" : cle;
      if (css) { b.style.setProperty("--teinte", css); const p = document.createElement("span"); p.className = "v3-pastille"; b.append(p); }
      n.className = "v3-compte-type"; n.textContent = String(nombre);
      b.append(document.createTextNode(nom), n);
      zone.append(b);
    };
    bouton("Tous", null, null, d.cones.length);
    for (const ty of d.types) if (ty.nombre) bouton(ty.nom, ty.cle, ty.css, ty.nombre);
  }
  // Onglets des réponses : « Tous », une pastille par valeur présente, « rien trouvé », « sans id », « ⚠ tardives ».
  function construireFiltresRes() {
    const zone = $("v3-filtres-res"), R = d.resultats;
    zone.textContent = "";
    zone.hidden = !R;
    if (!R) return;
    const bouton = (nom, cle, css, classe, titre) => {
      const b = document.createElement("button"), n = document.createElement("span");
      b.type = "button"; b.dataset.res = cle;
      if (classe) b.className = classe;
      if (titre) b.title = titre;
      if (css) { b.style.setProperty("--teinte", css); const p = document.createElement("span"); p.className = "v3-pastille"; b.append(p); }
      n.className = "v3-compte-type";
      b.append(document.createTextNode(nom), n);
      zone.append(b);
    };
    bouton("Tous", "*", null, null, null);
    for (const v of R.ordre) {
      bouton((v.cle === CLE_SANS || v.cle === CLE_SANS_ID ? "" : v.symbole + " ") + v.nom, v.cle, v.css, null,
             v.cle === CLE_SANS ? "aucune réponse dans les " + nombreFr(R.fenetre, 0) + " ms" : v.cle === CLE_SANS_ID ? "cône sans id : aucune réponse ne peut s'y rattacher" : null);
    }
    if (R.tardives) bouton("⚠ Tardives", "!tardives", null, "v3-tardives", "seulement les réponses arrivées après " + nombreFr(R.fenetre, 0) + " ms");
  }
  function majFiltres() {
    const cle = Array.from(typesAffiches).sort().join("\u0001") + "\u0002" + Array.from(resAffiches).sort().join("\u0001") + "\u0002" + tardivesSeules;
    if (cle === cleFiltre) return false;
    cleFiltre = cle;
    const presents = d.types.filter((ty) => ty.nombre), R = d.resultats;
    const resOk = (c) => !R || (resAffiches.has(c.cleRes) && (!tardivesSeules || c.tardive));
    for (const b of $("v3-filtres").querySelectorAll("button")) {
      const actif = b.dataset.cle === "*" ? presents.every((ty) => typesAffiches.has(ty.cle)) : typesAffiches.has(b.dataset.cle);
      b.setAttribute("aria-pressed", String(actif));
      if (R) {   // compte : cônes de ce type parmi les réponses choisies
        let n = 0;
        for (const c of d.cones) if ((b.dataset.cle === "*" || c.type === b.dataset.cle) && resOk(c)) n++;
        b.querySelector(".v3-compte-type").textContent = String(n);
      }
    }
    if (R) for (const b of $("v3-filtres-res").querySelectorAll("button")) {
      const r = b.dataset.res;
      b.setAttribute("aria-pressed", String(r === "!tardives" ? tardivesSeules : r === "*" ? R.ordre.every((v) => resAffiches.has(v.cle)) : resAffiches.has(r)));
      let n = 0;   // compte : cônes de cette réponse parmi les types choisis
      for (const c of d.cones) {
        if (!typesAffiches.has(c.type)) continue;
        if (r === "!tardives" ? c.tardive : (r === "*" || c.cleRes === r) && (!tardivesSeules || c.tardive)) n++;
      }
      b.querySelector(".v3-compte-type").textContent = String(n);
    }
    filtres = [];
    for (let k = 0; k < d.cones.length; k++) if (coneAffiche(d.cones[k])) filtres.push(k);
    $("v3-evenements").firstChild.style.height = (filtres.length * HAUTEUR_LIGNE) + "px";
    dessinerListe();
    return true;
  }
  function dessinerListe() {
    const liste = $("v3-evenements"), plan = liste.firstChild;
    while (plan.firstChild) plan.removeChild(plan.firstChild);
    if (!filtres.length) {
      const vide = document.createElement("div");
      vide.className = "v3-vide";
      vide.textContent = !d.cones.length ? "Aucun cône dans ces fichiers." : typesAffiches.size ? "Aucun cône ne correspond aux filtres choisis." :
        "Aucun type de cône sélectionné : cliquez sur un onglet ou sur « Tous ».";
      plan.appendChild(vide);
      return;
    }
    const premier = Math.max(0, Math.floor(liste.scrollTop / HAUTEUR_LIGNE) - 4);
    const dernier = Math.min(filtres.length - 1, premier + Math.ceil(liste.clientHeight / HAUTEUR_LIGNE) + 8);
    for (let r = premier; r <= dernier; r++) {
      const k = filtres[r], c = d.cones[k], ty = d.parCle[c.type];
      const b = document.createElement("button"), tete = document.createElement("span"), h = document.createElement("span");
      const badge = document.createElement("span"), a = document.createElement("span");
      b.type = "button"; b.setAttribute("role", "listitem"); b.dataset.k = k;
      b.style.position = "absolute"; b.style.top = (r * HAUTEUR_LIGNE) + "px"; b.style.height = HAUTEUR_LIGNE + "px";
      b.style.setProperty("--teinte", ty.css);
      if (k === courant) b.classList.add("courant");
      tete.className = "v3-tete";
      h.textContent = texteDate(c.t).slice(11, 23);
      badge.className = "v3-badge"; badge.style.color = ty.css; badge.textContent = ty.nom;
      tete.append(h, badge);
      if (c.simultanes > 1) {   // plusieurs cônes joués au même instant : signalé sur chaque ligne
        const meme = document.createElement("span");
        meme.className = "v3-simultane";
        meme.textContent = c.rang + "/" + c.simultanes;
        meme.title = c.simultanes + " cônes joués au même instant";
        tete.append(meme);
      }
      a.className = "v3-angles";
      if (d.resultats && c.id !== null) {   // réponse finale du cône (début de la 2e ligne) et son délai (à droite)
        const e = d.resultats.parCle[c.cleRes], res = document.createElement("span");
        res.className = "v3-resultat"; res.style.color = e.css; res.textContent = e.symbole + " " + e.nom + " ";
        a.append(res);
        if (c.res !== null) {
          const delai = document.createElement("span");
          delai.className = "v3-delai" + (c.tardive ? " tard" : "");
          delai.textContent = nombreFr(c.delai, 0) + " ms" + (c.tardive ? " ⚠" : "");
          if (c.tardive) delai.title = "réponse arrivée après " + nombreFr(d.resultats.fenetre, 0) + " ms";
          tete.append(delai);
        }
      }
      a.append((c.id !== null ? "#" + c.id + " · " : "") + "az " + nombreFr(c.az1, 1) + "→" + nombreFr(c.az2, 1) + "° · él " + nombreFr(c.el1, 1) + "→" + nombreFr(c.el2, 1) +
        "° · " + d.fichiers[c.fichier] + ":" + c.ligne);
      b.append(tete, a);
      plan.appendChild(b);
    }
  }
  function majEvenements() {
    if (!d.cones.length) return;
    const change = majFiltres();
    let k = dernierConeAvant(t, true);
    if (courant >= 0 && courant < k && d.cones[courant].t === d.cones[k].t && coneAffiche(d.cones[courant])) k = courant;
    let joues = 0;
    { let bas = 0, haut = filtres.length - 1; while (bas <= haut) { const m = (bas + haut) >> 1; if (filtres[m] <= k) { joues = m + 1; bas = m + 1; } else haut = m - 1; } }
    $("v3-compte").textContent = joues + " cône(s) joué(s) sur " + filtres.length + " à cet instant" +
      (filtres.length < d.cones.length ? " (" + (d.cones.length - filtres.length) + " masqué(s))" : "");
    if (k === courant && !change && listeAJour) return;
    courant = k; listeAJour = true;
    if (k >= 0) {   // garde la ligne courante visible dans la liste
      const liste = $("v3-evenements"), haut = (joues - 1) * HAUTEUR_LIGNE;
      if (haut < liste.scrollTop || haut + HAUTEUR_LIGNE > liste.scrollTop + liste.clientHeight) liste.scrollTop = haut - liste.clientHeight / 2;
    }
    dessinerListe();
  }

  // ---------- Bilan des réponses : type × réponse ; un clic sur une case ne garde que ces cônes ----------
  function construireBilan() {
    const R = d.resultats, table = $("v3-bilan");
    $("v3-bloc-bilan").hidden = !R;
    table.textContent = "";
    if (!R) return;
    const cols = R.ordre.map((v) => v.cle).concat(R.tardives ? ["!tardives"] : []);
    const tr0 = document.createElement("tr"), th0 = document.createElement("th");
    th0.textContent = "type"; tr0.append(th0);
    for (const k of cols) {
      const th = document.createElement("th"), v = R.parCle[k];
      th.textContent = v ? v.symbole : "⚠";
      th.title = v ? v.nom : "réponses tardives";
      th.style.color = v ? v.css : "#f0a03c";
      tr0.append(th);
    }
    table.append(tr0);
    const ligne = (nom, ty) => {
      const tr = document.createElement("tr"), td0 = document.createElement("td");
      td0.textContent = nom;
      if (ty) td0.style.color = d.parCle[ty].css; else tr.className = "total";
      tr.append(td0);
      for (const k of cols) {
        let n = 0;
        for (const c of d.cones) if ((!ty || c.type === ty) && (k === "!tardives" ? c.tardive : c.cleRes === k)) n++;
        const td = document.createElement("td");
        td.textContent = String(n);
        td.className = n ? "clic" : "zero";
        if (n) {
          td.title = (ty ? d.parCle[ty].nom : "tous les types") + " · " + (R.parCle[k] ? R.parCle[k].nom : "réponses tardives") + " : " + n + " cône(s)";
          td.addEventListener("click", () => {
            typesAffiches = new Set(ty ? [ty] : d.types.map((x) => x.cle));
            resAffiches = new Set(k === "!tardives" ? R.ordre.map((v) => v.cle) : [k]);
            tardivesSeules = k === "!tardives";
            allerAuCone(suivantApres(-1));
            demander();
          });
        }
        tr.append(td);
      }
      table.append(tr);
    };
    for (const ty of d.types) if (ty.nombre) ligne(ty.nom, ty.cle);
    ligne("Total", null);
    $("v3-bilan-note").textContent = "Réponses orphelines (id d'aucun cône en attente) : " + R.orphelines +
      (R.incompletes ? " · réponses incomplètes : " + R.incompletes : "") + ". Fenêtre : " + nombreFr(R.fenetre, 0) + " ms.";
  }
  function toutAfficher() {
    typesAffiches = new Set(d.types.map((ty) => ty.cle));
    resAffiches = new Set(d.resultats ? d.resultats.ordre.map((v) => v.cle) : []);
    tardivesSeules = false;
    demander();
  }

  // ---------- Boucle ----------
  let enAttente = false, dernierInstant = null, mouvement = false;
  function demander() { if (d && !enAttente) { enAttente = true; requestAnimationFrame(boucle); } }
  function boucle(instant) {
    enAttente = false;
    if (!d || cachee()) { dernierInstant = null; return; }   // reprise sans saut de temps au retour sur l'onglet
    const dt = dernierInstant === null ? 0 : Math.min(0.1, (instant - dernierInstant) / 1000);
    dernierInstant = instant;
    if (enLecture) {
      t += dt * parseFloat($("v3-vitesse").value);
      if (t >= d.duree) { t = d.duree; arreterLecture(); }
    }
    const t0 = performance.now();
    calculerMatrice();
    const grille = calculerGrille(), cones = d.porteeCone ? conesActifs() : [];
    if (gl) dessinerGL(grille, cones); else dessiner2D(grille, cones);
    const t1 = performance.now();
    dessinerTextes(grille, cones);
    const t2 = performance.now();
    majPanneau(cones);
    majEvenements();
    $("v3-echelle").textContent = "grille : " + distanceTexte(grille.pas) + " par case";
    const maintenant = performance.now();
    lisser("dessin", t1 - t0); lisser("textes", t2 - t1); lisser("page", maintenant - t2);
    if (derniereImage !== null && maintenant - derniereImage < 500) lisser("intervalle", maintenant - derniereImage);
    derniereImage = maintenant;
    images.push(maintenant);
    while (images.length && maintenant - images[0] > 1000) images.shift();
    if (enLecture || mouvement) demander(); else dernierInstant = null;
  }
  function cachee() { return $("vue3d").hidden || $("onglet-trajectoires").hidden; }
  function redimensionner() {
    if (cachee()) return;   // taille nulle quand l'onglet est caché : on mesurera au retour
    const s = $("v3-scene").getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    largeur = Math.max(1, s.width); hauteur = Math.max(1, s.height);
    for (const id of ["v3-gl", "v3-c2d", "v3-texte"]) { const c = $(id); c.width = Math.round(largeur * dpr); c.height = Math.round(hauteur * dpr); }
    grilleCache = null;
    demander();
  }
  function marquerLecture(oui) {
    enLecture = oui;
    $("v3-lecture").classList.toggle("en-pause", oui);
    $("v3-lecture-texte").textContent = oui ? "Pause" : "Lecture";
  }
  function arreterLecture() { marquerLecture(false); }
  function cadrer() {
    camera.cible = [0, 0, 0]; camera.distance = d.cadre * RECUL;
    if (!mode2D) { camera.lacet = -1.9; camera.tangage = 0.5; }
    demander();
  }
  function choisirMode(mode) {
    mode2D = mode === "2d";
    for (const b of $("v3-modes").querySelectorAll("button")) b.classList.toggle("actif", b.dataset.mode === mode);
    $("v3-aide").textContent = mode2D
      ? "Vue de dessus (X est, Y nord) · Glisser : déplacer · Molette : zoom sous la souris · Clic : point · Double-clic : recadrer"
      : "Glisser : déplacer · Clic droit ou Maj + glisser : tourner · Molette : zoom sous la souris · Clic : point · Double-clic : recadrer";
    grilleCache = null;
    demander();
  }
  function choisirPoint(m) {
    let meilleur = 100, trouve = null;
    for (let i = 0; i < d.n; i++) {
      if (!visibles[i]) continue;
      const r = plage(i);
      if (!r) continue;
      for (let k = r.debut; k <= r.fin; k++) {
        const q = point(i, k), p = projeter(q[0], q[1], q[2]);
        if (!p) continue;
        const d2 = (p[0] - m[0]) ** 2 + (p[1] - m[1]) ** 2;
        if (d2 < meilleur) { meilleur = d2; trouve = { i: i, k: k }; }
      }
    }
    selection = trouve;
    const info = $("v3-info");
    if (!trouve) { info.hidden = true; demander(); return; }
    const q = point(trouve.i, trouve.k);
    info.textContent = d.noms[trouve.i] + "\n" + texteDate(d.T[trouve.i][trouve.k]) +
      "\nx = " + nombreFr(q[0], 3) + " km\ny = " + nombreFr(q[1], 3) + " km\nz = " + nombreFr(q[2], 3) + " km" +
      "\nazimut " + nombreFr(azimutDe(q[0], q[1]), 1) + "° · " + distanceTexte(Math.hypot(q[0], q[1])) + " de l'origine" +
      "\n" + d.fichiers[d.fichiersPts[trouve.i][trouve.k]] + ":" + d.lignes[trouve.i][trouve.k];
    info.hidden = false;
    const s = $("v3-scene").getBoundingClientRect();
    info.style.left = Math.max(0, Math.min(m[0] + 14, s.width - 280)) + "px";
    info.style.top = Math.max(0, Math.min(m[1] + 14, s.height - 150)) + "px";
    demander();
  }

  // ---------- Entités ----------
  function construireEntites() {
    const liste = $("v3-entites");
    liste.textContent = "";
    for (let i = 0; i < d.n; i++) {
      const l = document.createElement("label"), c = document.createElement("input"), p = document.createElement("span"), a = document.createElement("span");
      c.type = "checkbox"; c.checked = true; c.id = "v3-entite-" + i;
      c.addEventListener("change", () => { visibles[i] = c.checked; demander(); });
      p.className = "v3-pastille"; p.style.background = d.css[i];
      a.className = "v3-alt"; a.dataset.i = i;
      l.title = d.nombres[i] + " position(s) lue(s), " + d.T[i].length + " affichée(s)";
      l.append(c, p, document.createTextNode(d.noms[i]), a);
      liste.append(l);
    }
  }
  setInterval(() => {
    if (!d || cachee()) return;
    for (const a of $("v3-entites").querySelectorAll(".v3-alt")) {
      const i = +a.dataset.i, r = plage(i);
      a.textContent = r && r.actif ? "z " + nombreFr(tete(i, r)[2], 1) + " km" : "—";
    }
    const recentes = images.length && performance.now() - images[images.length - 1] < 1100;
    const logiciel = /swiftshader|llvmpipe|software|softpipe/i.test(nomRendu);
    $("v3-mesures").textContent = "images/s  " + (recentes ? images.length : "– (au repos)") + "\nrendu     " +
      (gl ? (logiciel ? "WebGL logiciel" : "WebGL matériel") : "Canvas 2D (sans WebGL)") +
      (recentes ? "\ndessin    " + nombreFr(durees.dessin, 1) + " ms\ntextes    " + nombreFr(durees.textes, 1) + " ms" +
        "\npanneau   " + nombreFr(durees.page, 1) + " ms\nimage     " + nombreFr(durees.intervalle, 1) + " ms" : "") +
      "\ntoile     " + Math.round(largeur * dpr) + " × " + Math.round(hauteur * dpr) + " px (×" + nombreFr(dpr, 2) + ")";
  }, 300);

  // ---------- Événements de la page ----------
  let pret = false;
  function brancher() {
    if (pret) return;
    pret = true;
    ctx = $("v3-c2d").getContext("2d", { alpha: false }); ctxTexte = $("v3-texte").getContext("2d");
    try { initGL(); } catch (e) { gl = null; nomRendu = "erreur : " + e.message; }
    $("v3-gl").hidden = !gl; $("v3-c2d").hidden = !!gl;
    if (!gl) { ctxTexte = ctx; $("v3-texte").hidden = true; }   // un seul calque opaque : moins de pixels à composer
    const plan = document.createElement("div");
    plan.style.position = "relative";
    $("v3-evenements").appendChild(plan);
    $("v3-evenements").addEventListener("scroll", () => { if (d && d.cones.length) dessinerListe(); });
    $("v3-evenements").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) allerAuCone(+b.dataset.k); });
    $("v3-filtres").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const presents = d.types.filter((ty) => ty.nombre).map((ty) => ty.cle);
      if (b.dataset.cle === "*") {
        const tout = presents.every((c) => typesAffiches.has(c));
        typesAffiches = new Set(tout ? [] : presents);
      } else if (typesAffiches.has(b.dataset.cle)) typesAffiches.delete(b.dataset.cle);
      else typesAffiches.add(b.dataset.cle);
      demander();
    });
    $("v3-filtres-res").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b || !d.resultats) return;
      const r = b.dataset.res, toutes = d.resultats.ordre.map((v) => v.cle);
      if (r === "!tardives") tardivesSeules = !tardivesSeules;
      else if (r === "*") resAffiches = new Set(toutes.every((k) => resAffiches.has(k)) ? [] : toutes);
      else if (resAffiches.has(r)) resAffiches.delete(r);
      else resAffiches.add(r);
      demander();
    });
    $("v3-tout-afficher").addEventListener("click", (e) => { e.preventDefault(); if (d) toutAfficher(); });
    for (const [id, pas] of [["v3-moins10", -0.01], ["v3-plus10", 0.01]]) {   // pas à pas : l'attente, puis la réponse
      $(id).addEventListener("click", () => { if (!d) return; arreterLecture(); t = Math.max(0, Math.min(d.duree, t + pas)); demander(); });
    }
    $("v3-precedent").addEventListener("click", () => {
      let k = dernierConeAvant(t, true);
      if (courant >= 0 && t - d.cones[courant].t < 0.001) k = courant;
      if (k >= 0 && t - d.cones[k].t < 0.001) {   // déjà sur ce cône : le précédent (même s'il est au même instant)
        do { k--; } while (k >= 0 && !coneAffiche(d.cones[k]));
      }
      allerAuCone(k);
    });
    $("v3-suivant").addEventListener("click", () => {
      const k = courant >= 0 && t - d.cones[courant].t < 0.001 ? courant : dernierConeAvant(t, true);
      allerAuCone(suivantApres(k));
    });
    $("v3-lecture").addEventListener("click", () => {
      if (enLecture) { arreterLecture(); return; }
      if (t >= d.duree) t = 0;
      marquerLecture(true); demander();
    });
    $("v3-temps").addEventListener("input", () => { t = $("v3-temps").value / ECHELLE_TEMPS * d.duree; demander(); });
    for (const id of ["v3-grille", "v3-noms", "v3-hors-champ", "v3-cercle", "v3-trainee", "v3-duree-cone", "v3-vitesse", "v3-par-resultat"]) $(id).addEventListener("change", demander);
    $("v3-cadrer").addEventListener("click", cadrer);
    $("v3-modes").addEventListener("click", (e) => { if (e.target.dataset.mode) choisirMode(e.target.dataset.mode); });
    // Souris : comme une carte. Glisser déplace le sol sous la souris ; clic droit ou Maj tourne ; molette zoome sous la souris.
    const scene = $("v3-scene");
    let glisse = null, minuterie = null;
    const positionDans = (e) => { const s = scene.getBoundingClientRect(); return [e.clientX - s.left, e.clientY - s.top]; };
    scene.addEventListener("contextmenu", (e) => e.preventDefault());
    scene.addEventListener("pointerdown", (e) => {
      if (!d) return;
      const p = positionDans(e);
      glisse = { p: p, p0: p, tourner: e.button === 2 || e.shiftKey, bouge: false };
      scene.setPointerCapture(e.pointerId); scene.classList.add("glisse");
    });
    scene.addEventListener("pointermove", (e) => {
      if (!glisse) return;
      const p = positionDans(e), dx = p[0] - glisse.p[0], dy = p[1] - glisse.p[1];
      if (Math.abs(p[0] - glisse.p0[0]) + Math.abs(p[1] - glisse.p0[1]) > 3) { glisse.bouge = true; mouvement = true; }
      if (glisse.tourner && !mode2D) {
        camera.lacet -= dx * 0.008;
        camera.tangage = Math.max(TANGAGE_MIN, Math.min(TANGAGE_MAX, camera.tangage + dy * 0.008));
      } else {
        const avant = solSous(glisse.p[0], glisse.p[1]), apres = solSous(p[0], p[1]);
        if (avant && apres) { camera.cible[0] += avant[0] - apres[0]; camera.cible[1] += avant[1] - apres[1]; }
      }
      glisse.p = p;
      calculerMatrice();
      demander();
    });
    scene.addEventListener("pointerup", (e) => {
      if (glisse && !glisse.bouge && e.button === 0) choisirPoint(positionDans(e));
      glisse = null; mouvement = false; scene.classList.remove("glisse"); demander();
    });
    scene.addEventListener("wheel", (e) => {
      if (!d) return;
      e.preventDefault();
      const facteur = Math.exp(e.deltaY * 0.0012), p = positionDans(e), g = solSous(p[0], p[1]);
      const nouvelle = Math.max(0.01, Math.min(50000, camera.distance * facteur)), f = nouvelle / camera.distance;
      if (g) { camera.cible[0] = g[0] + (camera.cible[0] - g[0]) * f; camera.cible[1] = g[1] + (camera.cible[1] - g[1]) * f; }
      camera.distance = nouvelle;
      mouvement = true; clearTimeout(minuterie);
      minuterie = setTimeout(() => { mouvement = false; demander(); }, 200);
      demander();
    }, { passive: false });
    scene.addEventListener("pointercancel", () => { glisse = null; mouvement = false; scene.classList.remove("glisse"); demander(); });
    scene.addEventListener("dblclick", () => { selection = null; $("v3-info").hidden = true; cadrer(); });
    // Panneau : largeur réglable (retenue par le navigateur) et repliable.
    const vue3d = $("vue3d"), poignee = $("v3-poignee");
    const poser = (px, retenir) => {
      const l = Math.round(Math.max(220, Math.min(vue3d.getBoundingClientRect().width * 0.6, px)));
      vue3d.style.setProperty("--v3-largeur", l + "px");
      if (retenir) { try { localStorage.setItem(CLE_PANNEAU, String(l)); } catch (e) { /* stockage indisponible */ } }
    };
    try { const l = parseFloat(localStorage.getItem(CLE_PANNEAU) || ""); if (l > 0) vue3d.style.setProperty("--v3-largeur", l + "px"); } catch (e) { /* rien */ }
    let depart = null;
    poignee.addEventListener("pointerdown", (e) => {
      depart = { x: e.clientX, l: $("v3-panneau").getBoundingClientRect().width };
      poignee.setPointerCapture(e.pointerId); poignee.classList.add("glisse"); e.preventDefault();
    });
    poignee.addEventListener("pointermove", (e) => { if (depart) poser(depart.l + e.clientX - depart.x, false); });
    const finir = () => { if (depart) { depart = null; poignee.classList.remove("glisse"); poser($("v3-panneau").getBoundingClientRect().width, true); } };
    poignee.addEventListener("pointerup", finir);
    poignee.addEventListener("pointercancel", finir);
    poignee.addEventListener("dblclick", () => poser(300, true));
    poignee.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); poser($("v3-panneau").getBoundingClientRect().width + (e.key === "ArrowLeft" ? -20 : 20), true); }
    });
    $("v3-replier").addEventListener("click", () => {
      const replie = vue3d.classList.toggle("replie");
      $("v3-replier").textContent = replie ? "››" : "‹‹";
      $("v3-replier").title = replie ? "Afficher le panneau" : "Replier le panneau";
    });
    // Plein écran : celui du navigateur si permis, sinon la vue couvre la fenêtre (plein cadre) ; Échap revient.
    const majPlein = () => {
      const plein = document.fullscreenElement === vue3d || vue3d.classList.contains("plein-cadre");
      $("v3-plein-ecran").textContent = plein ? "Quitter le plein écran" : "Plein écran";
      redimensionner();
    };
    $("v3-plein-ecran").addEventListener("click", () => {
      if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); return; }
      if (vue3d.classList.contains("plein-cadre")) { vue3d.classList.remove("plein-cadre"); majPlein(); return; }
      const cadre = () => { vue3d.classList.add("plein-cadre"); majPlein(); };
      if (vue3d.requestFullscreen) Promise.resolve(vue3d.requestFullscreen()).catch(cadre); else cadre();
    });
    document.addEventListener("fullscreenchange", majPlein);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && vue3d.classList.contains("plein-cadre")) { vue3d.classList.remove("plein-cadre"); majPlein(); }
    });
    if (window.ResizeObserver) new ResizeObserver(redimensionner).observe(scene);
    window.addEventListener("resize", redimensionner);
  }

  // ---------- Entrée publique : charger la scène du dernier travail ----------
  function afficher(scene) {
    brancher();
    d = preparer(scene);
    if (gl) {   // les traces sont lues dans ce tampon par drawArrays : une fois par scène
      gl.bindBuffer(gl.ARRAY_BUFFER, tampons.traces);
      gl.bufferData(gl.ARRAY_BUFFER, d.pos, gl.STATIC_DRAW);
    }
    visibles = new Array(d.n).fill(true);
    typesAffiches = new Set(d.types.map((ty) => ty.cle));
    resAffiches = new Set(d.resultats ? d.resultats.ordre.map((v) => v.cle) : []); tardivesSeules = false;
    cacheCones = new Map(); grilleCache = null; selection = null; courant = -1; choisi = -1; cleFiltre = null; t = 0;
    $("v3-info").hidden = true;
    $("v3-bloc-cones").hidden = !d.porteeCone;
    construireEntites();
    construireFiltres();
    construireFiltresRes();
    construireBilan();
    $("v3-case-resultat").hidden = !d.resultats;
    $("vue3d").hidden = false;
    $("traj-vide").hidden = true;
    choisirMode(mode2D ? "2d" : "3d");
    cadrer();
    redimensionner();
  }
  function charger() {
    return fetch("/api/scene", { credentials: "same-origin", cache: "no-store" })
      .then((r) => r.json().then((corps) => { if (!r.ok) throw new Error(corps.message || ("réponse " + r.status)); return corps; }))
      .then(afficher);
  }
  window.Trajectoires = { charger: charger, rafraichir: () => { if (d) { redimensionner(); } } };
})();

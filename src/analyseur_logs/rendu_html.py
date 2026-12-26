"""Rapport HTML autonome : un seul fichier, CSS en ligne, aucun JavaScript, aucune ressource externe.

Le contenu des logs n'est pas fiable. Défenses, du plus au moins important :
- **Tout texte** passe par `_t` : caractères de contrôle et marques bidirectionnelles remplacés
  (`report.nettoyer`), puis `html.escape(quote=True)`. Les nombres sont formatés par le code.
- Aucun attribut (`href`, `src`, `style`, `on*`, `id`) n'est construit à partir du log ; le texte du log
  n'apparaît que comme contenu d'éléments (`<td>`, `<li>`, `<title>` SVG).
- Une politique de sécurité de contenu (`<meta http-equiv="Content-Security-Policy">`) interdit tout
  script et toute ressource externe : même si un échappement manquait, le navigateur ne chargerait rien.
- Barres et séries sont des `<rect>` SVG en ligne, aux coordonnées calculées en nombres.
"""

import html
from typing import List, Tuple

from analyseur_logs.moteur import horodatage_de
from analyseur_logs.report import (
    cle_texte,
    compte_texte,
    description_detection,
    entree_texte,
    fin_texte,
    format_case,
    nettoyer,
    position_texte,
    raison_verdict,
    titre_controle,
    formater_date,
    formater_duree,
    formater_valeur,
    lignes_bilan_synthese,
)
from analyseur_logs.preanalyse import OK, SynthesePreanalyse, Verdict, resume
from analyseur_logs.provenance import Provenance
from analyseur_logs.stats import PERCENTILES, Frequences, Resume, Serie
from analyseur_logs.synthese import Synthese

CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"
LIGNES_REPLIEES = 200  # au-delà, un tableau est replié dans un <details>
LARGEUR_SVG = 1000
HAUTEUR_SVG = 120

STYLE = """
:root{--fond:#fafafa;--texte:#1d1d1f;--doux:#6e6e73;--ligne:#d2d2d7;--accent:#2f6fdb;--carte:#fff;--alerte:#b4231a;--ok:#1a7f37;--attention:#9a6700}
@media (prefers-color-scheme:dark){:root{--fond:#16161a;--texte:#ececf0;--doux:#9a9aa5;--ligne:#34343c;--accent:#6ea2ff;--carte:#1f1f25;--alerte:#ff7b72;--ok:#56d364;--attention:#e3b341}}
.ok{color:var(--ok)}.ko{color:var(--alerte)}.incertain{color:var(--attention)}
*{box-sizing:border-box}
body{margin:0;background:var(--fond);color:var(--texte);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:70rem;margin:0 auto;padding:1.5rem 16px 4rem}
h1{font-size:1.6rem;margin:0 0 .25rem}h2{font-size:1.2rem;margin:2.2rem 0 .6rem;border-bottom:1px solid var(--ligne);padding-bottom:.3rem}
h3{font-size:1rem;margin:1.4rem 0 .4rem}
p,ul{margin:.4rem 0}.doux{color:var(--doux)}.alerte{color:var(--alerte)}
section,details{background:var(--carte);border:1px solid var(--ligne);border-radius:8px;padding:.6rem 1rem;margin:.8rem 0}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{text-align:left;padding:.25rem .6rem;border-bottom:1px solid var(--ligne);vertical-align:top}
th{color:var(--doux);font-weight:600}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
td.mono,.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.85rem;word-break:break-all}
svg{display:block;width:100%;height:auto;max-height:10rem}.barre{fill:var(--accent)}
.fond-barre{width:7rem}summary{cursor:pointer;color:var(--doux)}
@media (max-width:40rem){main{padding-inline:12px}th,td{padding:.25rem .3rem}}
"""


def _t(texte: object) -> str:
    """Texte du log (ou du profil) échappé : le seul chemin vers le HTML pour du texte non fiable."""
    return html.escape(nettoyer(str(texte)), quote=True)


def _barre(part: float) -> str:
    """Barre horizontale (0..1) en SVG ; coordonnées calculées en nombres."""
    largeur = max(0.0, min(1.0, part)) * 100.0
    return (
        '<svg class="fond-barre" viewBox="0 0 100 10" role="img" aria-hidden="true">'
        '<rect class="barre" x="0" y="1" width="%.1f" height="8" rx="2"></rect></svg>' % largeur
    )


def _tableau(entetes: List[Tuple[str, bool]], lignes: List[str]) -> str:
    """`entetes` : (texte, aligné à droite) ; `lignes` : HTML déjà échappé des <tr>."""
    tete = "".join(['<th class="n">%s</th>' % _t(h) if droite else "<th>%s</th>" % _t(h) for h, droite in entetes])
    corps = "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (tete, "".join(lignes))
    if len(lignes) > LIGNES_REPLIEES:
        return "<details><summary>%d lignes (afficher)</summary>%s</details>" % (len(lignes), corps)
    return corps


def _cellule(texte: object, classe: str = "") -> str:
    return "<td%s>%s</td>" % (' class="%s"' % classe if classe else "", _t(texte))


def _bloc_frequences(nom: str, f: Frequences, type_: str, top: int) -> str:
    titre = "<h3>%s</h3>" % _t(nom)
    resume = "%d valeur(s) comptée(s)" % f.total
    resume += (
        " — plus de %d valeurs distinctes : comptes approchés (≈ n ± e)" % f.max_keys
        if f.approx
        else ", %d distincte(s)" % f.distinctes()
    )
    classees = f.top(top)
    lignes = []
    for valeur, n in classees:
        part = n / f.total if f.total else 0.0
        lignes.append(
            "<tr>%s%s%s<td>%s</td></tr>"
            % (
                _cellule(formater_valeur(type_, valeur)),
                _cellule(compte_texte(f, n), "n"),
                _cellule("%.1f %%" % (100 * part), "n"),
                _barre(part),
            )
        )
    notes = []
    reste = f.distinctes() - len(classees)
    if reste > 0:
        notes.append("… et %d autre(s) valeur(s)" % reste)
    if f.sans_valeur:
        notes.append("sans valeur : %d" % f.sans_valeur)
    corps = _tableau([("valeur", False), ("compte", True), ("part", True), ("", False)], lignes) if lignes else ""
    return '%s<p class="doux">%s</p>%s%s' % (
        titre,
        _t(resume),
        corps,
        '<p class="doux">%s</p>' % _t(" ; ".join(notes)) if notes else "",
    )


def _bloc_resume(nom: str, r: Resume, type_: str) -> str:
    titre = "<h3>%s</h3>" % _t(nom)
    en_tete = "%d valeur(s)" % r.n + (", %d sans valeur" % r.sans_valeur if r.sans_valeur else "")
    if not r.n:
        return '%s<p class="doux">%s</p>' % (titre, _t(en_tete))
    type_q = "float" if type_ == "int" else type_
    lignes = [
        "<tr>%s%s</tr>" % (_cellule(nom_stat), _cellule(valeur, "n"))
        for nom_stat, valeur in [
            ("min", formater_valeur(type_, r.minimum)),
            ("max", formater_valeur(type_, r.maximum)),
            ("moyenne", formater_valeur(type_q, r.moyenne())),
        ]
        + [("p%d ≈" % q, formater_valeur(type_q, r.percentile(q))) for q in PERCENTILES]
    ]
    return '%s<p class="doux">%s</p>%s' % (titre, _t(en_tete), _tableau([("mesure", False), ("valeur", True)], lignes))


def _graphique_serie(serie: Serie) -> str:
    cases, complete = serie.lignes()
    if not cases:
        return '<p class="doux">aucune entrée datée</p>'
    plus_grand = max(n for _, n in cases) or 1
    largeur = LARGEUR_SVG / len(cases)
    barres = []
    for i, (debut, n) in enumerate(cases):
        h = HAUTEUR_SVG * n / plus_grand
        barres.append(
            '<rect class="barre" x="%.2f" y="%.2f" width="%.2f" height="%.2f"><title>%s : %d</title></rect>'
            % (i * largeur, HAUTEUR_SVG - h, max(largeur - 0.5, 0.3), h, _t(format_case(debut, serie.pas)), n)
        )
    return (
        '<svg viewBox="0 0 %d %d" role="img" aria-label="entrées par case de temps" preserveAspectRatio="none">%s</svg>'
        % (LARGEUR_SVG, HAUTEUR_SVG, "".join(barres))
    )


def _bloc_serie(serie: Serie) -> str:
    cases, complete = serie.lignes()
    note = "pas de %s, %d case(s)" % (_duree_pas(serie), len(cases))
    if not complete:
        note += " — série creuse : intervalle trop grand pour être complété par des zéros"
    lignes = ["<tr>%s%s</tr>" % (_cellule(format_case(debut, serie.pas)), _cellule(n, "n")) for debut, n in cases]
    plafond = ""
    if serie.hors_plafond:
        plafond = '<p class="alerte">%s</p>' % _t(
            "%d entrée(s) dans des cases au-delà du plafond de %d cases : "
            "augmenter le pas (--by) ou max_buckets" % (serie.hors_plafond, serie.max_buckets)
        )
    return '<h3>Série par pas de temps</h3><p class="doux">%s</p>%s%s%s' % (
        _t(note),
        _graphique_serie(serie),
        plafond,
        _tableau([("début de case", False), ("entrées", True)], lignes) if lignes else "",
    )


def _duree_pas(serie: Serie) -> str:
    return formater_duree(serie.pas / 1e6)


def _bloc_regles_entree(syn: Synthese) -> str:
    if not syn.regles_entree:
        return '<p class="doux">aucune règle d\'entrée dans ce profil</p>'
    lignes = ["<tr>%s%s</tr>" % (_cellule(nom), _cellule(syn.selections.get(nom, 0), "n")) for nom in syn.regles_entree]
    return _tableau([("règle", False), ("entrées retenues", True)], lignes)


def _bloc_anomalies(syn: Synthese) -> str:
    if not syn.regles_anomalies:
        return '<p class="doux">aucune règle de fenêtre ni de séquence dans ce profil</p>'
    parties = []  # type: List[str]
    for nom in syn.regles_anomalies:
        total = syn.totaux.get(nom, 0)
        parties.append('<h3>%s</h3><p class="doux">%d détection(s)</p>' % (_t(nom), total))
        liste = syn.detections.get(nom, [])
        if liste:
            parties.append(_tableau_detections(syn, liste))
        if syn.tronquees(nom):
            parties.append(
                '<p class="doux">%s</p>'
                % _t(
                    "… et %d autre(s) (liste complète : analyseur_logs anomalies "
                    "--rule %s --format csv)" % (syn.tronquees(nom), nom)
                )
            )
        incomplets = syn.incomplets.get(nom, [])
        if syn.totaux_incomplets.get(nom, 0):
            parties.append(
                '<p class="doux">%d incomplet(s) : délai encore ouvert à la fin des fichiers (non comptés '
                "comme détections)</p>" % syn.totaux_incomplets[nom]
            )
            parties.append(_tableau_detections(syn, incomplets))
    return "".join(parties)


def _tableau_detections(syn: Synthese, liste: list) -> str:
    lignes = []
    for d in liste:
        debut = formater_date(horodatage_de(d.debut), syn.avec_ms)
        localisation = (
            " → ".join([entree_texte(e, syn.fichiers_courts) for e in d.entrees])
            if d.nb_entrees <= 2
            else "%s … %s"
            % (entree_texte(d.entrees[0], syn.fichiers_courts), entree_texte(d.entrees[-1], syn.fichiers_courts))
        )
        lignes.append(
            "<tr>%s%s%s%s%s</tr>"
            % (
                _cellule(debut),
                _cellule(fin_texte(d, syn.avec_ms)),
                _cellule(cle_texte(d, syn.cles, syn.avec_ms)),
                _cellule(description_detection(d)),
                _cellule(localisation, "mono"),
            )
        )
    return _tableau(
        [("début", False), ("fin", False), ("clé", False), ("description", False), ("entrées", False)], lignes
    )


def _bloc_provenance(p: Provenance) -> str:
    """Section « Provenance » : de quoi refaire la même exécution (tout le texte est échappé)."""
    lignes = [
        "<tr><th>%s</th>%s</tr>" % (_t(nom), _cellule(valeur, classe))
        for nom, valeur, classe in [
            ("outil", "%s (Python %s)" % (p.outil, p.python), ""),
            ("généré le", p.genere_le, ""),
            ("profil", "%s (grammaire %d)" % (p.profil, p.grammaire), "mono"),
            ("empreinte SHA-256 du profil", p.profil_sha256, "mono"),
            ("dossier", p.dossier, "mono"),
            ("commande", p.commande, "mono"),
        ]
    ]
    fichiers = [
        "<tr>%s%s%s</tr>" % (_cellule(f.chemin, "mono"), _cellule(f.octets, "n"), _cellule(f.modifie or "—"))
        for f in p.fichiers
    ]
    return "<table><tbody>%s</tbody></table>%s" % (
        "".join(lignes),
        _tableau([("fichier", False), ("octets", True), ("modifié le", False)], fichiers),
    )


def page_html(syn: Synthese) -> str:
    """Page HTML complète, autonome."""
    titre = "Rapport — %s" % syn.profil
    fichiers = ", ".join(syn.fichiers_courts)
    bilan = "".join(["<li>%s</li>" % _t(ligne) for ligne in lignes_bilan_synthese(syn)])
    stats = []  # type: List[str]
    for nom in syn.params.count_by:
        stats.append(_bloc_frequences(nom, syn.agregat.frequences[nom], syn.types[nom], syn.params.top))
    for nom in syn.params.summary:
        stats.append(_bloc_resume(nom, syn.agregat.resumes[nom], syn.types[nom]))
    if syn.agregat.serie is not None:
        stats.append(_bloc_serie(syn.agregat.serie))
    generateur = (
        '<meta name="generator" content="%s">' % html.escape(syn.provenance.outil, quote=True)
        if syn.provenance is not None
        else ""
    )
    comptes = "%d entrée(s) comptée(s)" % syn.agregat.entrees + (
        ", dont %d sans date valide (hors série)" % syn.agregat.sans_date if syn.agregat.sans_date else ""
    )
    corps = (
        '<h1>%s</h1><p class="doux">%d fichier(s) : <span class="mono">%s</span></p>'
        "<h2>Bilan</h2><section><ul>%s</ul></section>"
        "<h2>Statistiques</h2><section><p>%s</p>%s</section>"
        "<h2>Règles d'entrée — %d règle(s)</h2><section>%s</section>"
        "<h2>Anomalies — %d détection(s)</h2><section>%s</section>%s"
        % (
            _t(titre),
            len(syn.bilan.fichiers),
            _t(fichiers),
            bilan,
            _t(comptes),
            "".join(stats),
            len(syn.regles_entree),
            _bloc_regles_entree(syn),
            syn.total_detections(),
            _bloc_anomalies(syn),
            "<h2>Provenance</h2><section>%s</section>" % _bloc_provenance(syn.provenance)
            if syn.provenance is not None
            else "",
        )
    )
    return _enveloppe(titre, generateur, corps)


def _enveloppe(titre: str, generateur: str, corps: str) -> str:
    """Page complète : en-tête (CSP, titre, style) et `corps` déjà échappé."""
    return (
        '<!DOCTYPE html>\n<html lang="fr"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="%s">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "%s"
        "<title>%s</title><style>%s</style></head><body><main>%s</main></body></html>\n"
        % (html.escape(CSP, quote=True), generateur, _t(titre), STYLE, corps)
    )


def _bloc_verdict(v: Verdict) -> str:
    c = v.controle
    statut = v.statut.lower()
    nom = ('<br><span class="doux mono">%s</span>' % _t(c.name)) if c.description else ""
    return '<tr><td class="%s"><strong>%s</strong></td><td><strong>%s</strong>%s</td>%s</tr>' % (
        statut,
        _t(v.statut),
        _t(titre_controle(v)),
        nom,
        _cellule(raison_verdict(v)),
    )


def _details_verdict(syn: SynthesePreanalyse, v: Verdict) -> str:
    parties = ['<h3>[%s] %s</h3><p class="doux">%s</p>' % (_t(v.statut), _t(titre_controle(v)), _t(raison_verdict(v)))]
    if v.cas:
        lignes = [
            "<tr>%s%s%s</tr>"
            % (
                _cellule(formater_date(horodatage_de(t), syn.avec_ms)),
                _cellule("%s:%d" % (syn.fichiers_courts[fichier], ligne), "mono"),
                _cellule(extrait, "mono"),
            )
            for t, fichier, ligne, extrait in v.cas
        ]
        parties.append(_tableau([("date", False), ("entrée", False), ("texte", False)], lignes))
    if v.detections:
        parties.append(_tableau_detections(syn, v.detections))  # type: ignore[arg-type]
    if v.plus_longs:
        lignes = [
            "<tr>%s%s%s</tr>"
            % (
                _cellule(formater_duree(duree / 1e6), "n"),
                _cellule(position_texte(de, syn.fichiers_courts, syn.avec_ms, True)),
                _cellule(position_texte(a, syn.fichiers_courts, syn.avec_ms, False)),
            )
            for duree, de, a in v.plus_longs
        ]
        parties.append('<p class="doux">%d silence(s), les plus longs</p>' % v.trous)
        parties.append(_tableau([("durée", True), ("de", False), ("à", False)], lignes))
    if v.reste:
        parties.append(
            '<p class="doux">%s</p>'
            % _t(
                "… et %d autre(s) (liste complète : sentinelle pre-analyse "
                "--only %s --details N --format csv)" % (v.reste, v.controle.name)
            )
        )
    return "".join(parties)


def page_html_preanalyse(syn: SynthesePreanalyse) -> str:
    """Page HTML autonome de la pré-analyse : tableau des verdicts, puis le détail des contrôles non OK."""
    titre = "Pré-analyse — %s" % syn.profil
    ok, ko, incertain = resume(syn.verdicts)
    resume_texte = "%d KO, %d OK%s sur %d contrôle(s)" % (
        ko,
        ok,
        ", %d INCERTAIN" % incertain if incertain else "",
        len(syn.verdicts),
    )
    periode = ""
    if syn.periode is not None and syn.periode[0] is not None and syn.periode[1] is not None:
        periode = "Période : %s → %s, %d fichier(s), %d entrée(s)" % (
            formater_date(horodatage_de(syn.periode[0]), syn.avec_ms),
            formater_date(horodatage_de(syn.periode[1]), syn.avec_ms),
            len(syn.fichiers_courts),
            syn.entrees,
        )
    lignes = [_bloc_verdict(v) for v in syn.verdicts]
    details = "".join([_details_verdict(syn, v) for v in syn.verdicts if v.statut != OK])
    generateur = (
        '<meta name="generator" content="%s">' % html.escape(syn.provenance.outil, quote=True)
        if syn.provenance is not None
        else ""
    )
    corps = '<h1>%s</h1><p class="doux">%s</p><h2>Verdict : %s</h2><section>%s</section>%s%s' % (
        _t(titre),
        _t(periode),
        _t(resume_texte),
        _tableau([("verdict", False), ("contrôle", False), ("raison", False)], lignes),
        "<h2>Détail</h2><section>%s</section>" % details if details else "",
        "<h2>Provenance</h2><section>%s</section>" % _bloc_provenance(syn.provenance)
        if syn.provenance is not None
        else "",
    )
    return _enveloppe(titre, generateur, corps)

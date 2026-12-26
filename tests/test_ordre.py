"""Tests de analyseur_logs.ordre : préparation des fichiers, agrégation, flux trié multi-fichiers."""

import datetime
import json
import os
import shutil
import tempfile
import types
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from analyseur_logs import moteur, ordre
from analyseur_logs.config import ErreurConfig, charger_profil_texte, lire_texte_profil
from analyseur_logs.matchers import compiler_profil
from analyseur_logs.moteur import analyser_fichier, microsecondes
from analyseur_logs.ordre import (
    Analyse,
    Progression,
    Reglages,
    agreger,
    capacite_tampon,
    elargir_dossiers,
    lire_sinon_avertir,
    preparer_fichiers,
    processus_effectifs,
    traiter_fichier,
)
from analyseur_logs.parser import ArretStrict, ErreurLecture, NonReconnu, Statistiques
from analyseur_logs.recherche import DemandeRecherche, Limiteur, Recherche
from analyseur_logs.stats import DemandeStats
from analyseur_logs.suites import DossierSession, ErreurTri

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(RACINE, "tests", "fixtures")
EXEMPLE = os.path.join(RACINE, "profiles", "exemple.json")
SEQ = Reglages(processus=1)


def fixture(nom: str) -> str:
    return os.path.join(FIXTURES, nom)


def texte_exemple(**extra: Any) -> str:
    donnees = json.loads(lire_texte_profil(EXEMPLE))
    donnees.update(extra)
    return json.dumps(donnees)


def lignes_de(nom: str) -> List[str]:
    with open(fixture(nom), encoding="utf-8", newline="") as f:
        return f.read().splitlines(True)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.texte = texte_exemple()

    def chemin(self, nom: str) -> str:
        return os.path.join(self.tmp.name, nom)

    def copie(self, nom: str, source: str) -> str:
        chemin = self.chemin(nom)
        shutil.copyfile(fixture(source), chemin)
        return chemin

    def ecrire(self, nom: str, lignes: List[str]) -> str:
        chemin = self.chemin(nom)
        with open(chemin, "w", encoding="utf-8", newline="") as f:
            f.writelines(lignes)
        return chemin

    def analyse(self, chemins: List[str], reglages: Reglages = SEQ, texte: Optional[str] = None, **kw: Any) -> Analyse:
        return Analyse(chemins, self.texte if texte is None else texte, "exemple", reglages, **kw)

    def flux(self, chemins: List[str], reglages: Reglages = SEQ) -> Tuple[List[Any], Any]:
        with self.analyse(chemins, reglages) as a:
            bilan = a.lire()
            return list(a.evenements()), bilan

    def reference(self, chemins: List[str]) -> List[Any]:
        """Événements de chaque fichier (index = rang du chemin absolu trié), triés sur (t, fichier, ligne, règle)."""
        profil = charger_profil_texte(self.texte, "exemple")
        tous = []  # type: List[Any]
        for i, chemin in enumerate(sorted(os.path.abspath(c) for c in chemins)):
            analyser_fichier(chemin, profil, fichier=i, sortie=tous.append)
        return sorted(tous, key=lambda e: e[:4])

    def strict(self) -> str:
        return texte_exemple(unmatched="strict")


# ------------------------------------------------------------ preparer_fichiers


class TestPreparerFichiers(Base):
    def test_liste_vide(self) -> None:
        self.assertEqual(preparer_fichiers([]), ((), []))

    def test_tri_par_chemin_absolu(self) -> None:
        b, a, c = self.copie("b.log", "simple.log"), self.copie("a.log", "simple.log"), self.copie("c.log", "vide.log")
        fichiers, avert = preparer_fichiers([c, b, a])
        self.assertEqual(fichiers, (a, b, c))
        self.assertEqual(avert, [])

    def test_chemin_relatif_rendu_absolu(self) -> None:
        a = self.copie("a.log", "simple.log")
        fichiers, _ = preparer_fichiers([os.path.relpath(a)])
        self.assertEqual(fichiers, (a,))

    def test_doublon_meme_chemin(self) -> None:
        a = self.copie("a.log", "simple.log")
        fichiers, avert = preparer_fichiers([a, a])
        self.assertEqual(fichiers, (a,))
        self.assertEqual(len(avert), 1)
        self.assertIn(a, avert[0])

    def test_doublon_lien_symbolique(self) -> None:
        a = self.copie("a.log", "simple.log")
        lien = self.chemin("z-lien.log")
        try:
            os.symlink(a, lien)
        except (OSError, NotImplementedError):
            self.skipTest("liens symboliques indisponibles")
        fichiers, avert = preparer_fichiers([a, lien])
        self.assertEqual(fichiers, (a,))
        self.assertEqual(len(avert), 1)
        self.assertIn(lien, avert[0])

    def test_doublon_lien_physique(self) -> None:
        a = self.copie("a.log", "simple.log")
        lien = self.chemin("b.log")
        try:
            os.link(a, lien)
        except (OSError, NotImplementedError):
            self.skipTest("liens physiques indisponibles")
        fichiers, avert = preparer_fichiers([lien, a])
        self.assertEqual(len(fichiers), 1)
        self.assertEqual(len(avert), 1)

    def test_introuvable(self) -> None:
        absent = self.chemin("absent.log")
        with self.assertRaises(ErreurLecture) as ctx:
            preparer_fichiers([self.copie("a.log", "simple.log"), absent])
        self.assertEqual(ctx.exception.source, "(fichiers)")
        self.assertIn(absent, str(ctx.exception))
        self.assertIn("introuvable", str(ctx.exception))

    def test_tous_les_illisibles_sont_listes(self) -> None:
        absent = self.chemin("absent.log")
        with self.assertRaises(ErreurLecture) as ctx:
            preparer_fichiers([absent, self.tmp.name, fixture("simple.log")])
        message = str(ctx.exception)
        self.assertIn("2 fichier(s) illisible(s)", message)
        self.assertIn(absent, message)
        self.assertIn(self.tmp.name, message)
        self.assertIn("dossier", message)
        self.assertNotIn("simple.log", message)

    def test_analyse_refuse_fichier_introuvable(self) -> None:
        with self.assertRaises(ErreurLecture):
            self.analyse([self.chemin("absent.log")])


class TestIdentiteDesFichiers(Base):
    def stat(self, ino: int, dev: int = 1, taille: int = 5, mtime_ns: int = 10) -> Any:
        return types.SimpleNamespace(st_ino=ino, st_dev=dev, st_size=taille, st_mtime_ns=mtime_ns, st_mode=0o100644)

    def avec(self, etats: dict) -> tuple:
        a, b = self.copie("a.log", "simple.log"), self.copie("b.log", "simple.log")
        reel = os.stat

        def faux(chemin: str, *args: Any, **kw: Any) -> Any:
            return etats.get(os.path.basename(chemin)) or reel(chemin, *args, **kw)

        with mock.patch("analyseur_logs.ordre.os.stat", faux):
            return preparer_fichiers([a, b])

    def test_inode_nul_fichiers_distincts_gardes(self) -> None:
        fichiers, avertissements = self.avec({"a.log": self.stat(0), "b.log": self.stat(0)})
        self.assertEqual(len(fichiers), 2)
        self.assertEqual(avertissements, [])

    def test_meme_inode_mais_taille_ou_date_differente_garde_les_deux(self) -> None:
        fichiers, _ = self.avec({"a.log": self.stat(7, taille=5), "b.log": self.stat(7, taille=6)})
        self.assertEqual(len(fichiers), 2)
        fichiers, _ = self.avec({"a.log": self.stat(7, mtime_ns=10), "b.log": self.stat(7, mtime_ns=20)})
        self.assertEqual(len(fichiers), 2)

    def test_meme_fichier_donne_deux_fois_ecarte(self) -> None:
        a = self.copie("a.log", "simple.log")
        lien = self.chemin("lien.log")
        os.symlink(a, lien)
        fichiers, avertissements = preparer_fichiers([a, lien, a])
        self.assertEqual(len(fichiers), 1)
        self.assertEqual(len(avertissements), 2)

    def test_inode_nul_meme_chemin_reel_ecarte(self) -> None:
        a = self.copie("a.log", "simple.log")
        lien = self.chemin("lien.log")
        os.symlink(a, lien)
        reel = os.stat
        with mock.patch(
            "analyseur_logs.ordre.os.stat",
            lambda c, *x, **k: self.stat(0) if os.path.basename(c) in ("a.log", "lien.log") else reel(c, *x, **k),
        ):
            fichiers, avertissements = preparer_fichiers([a, lien])
        self.assertEqual(len(fichiers), 1)
        self.assertEqual(len(avertissements), 1)


class TestElargirDossiers(Base):
    def arbre(self) -> str:
        racine = self.chemin("logs")
        os.mkdir(racine)
        for nom in ("b.log", "a.log", "C.LOG", "app.log.1", "rapport.html", "notes.txt", ".cache.log"):
            self.ecrire(os.path.join("logs", nom), ["x\n"])
        for dossier in ("serveurA", ".cache", "dossier.log", "vide"):  # « dossier.log » : un dossier au nom de log
            os.mkdir(os.path.join(racine, dossier))
        self.ecrire(os.path.join("logs", "serveurA", "app.log"), ["x\n"])
        self.ecrire(os.path.join("logs", ".cache", "cache.log"), ["x\n"])
        return racine

    def noms(self, chemins: List[str], racine: str) -> List[str]:
        return [os.path.relpath(c, racine) for c in chemins]

    def test_dossier_les_log_dans_l_ordre_sans_cache_ni_sous_dossier(self) -> None:
        racine = self.arbre()
        self.assertEqual(self.noms(elargir_dossiers([racine]), racine), ["C.LOG", "a.log", "b.log"])

    def test_include_repetable_et_sans_casse(self) -> None:
        racine = self.arbre()
        self.assertEqual(
            self.noms(elargir_dossiers([racine], ["*.log*"]), racine), ["C.LOG", "a.log", "app.log.1", "b.log"]
        )
        self.assertEqual(self.noms(elargir_dossiers([racine], ["A.LOG", "*.txt"]), racine), ["a.log", "notes.txt"])

    def test_joker_non_developpe_par_le_shell(self) -> None:
        racine = self.arbre()
        motif = os.path.join(racine, "[ab].log")
        self.assertEqual(self.noms(elargir_dossiers([motif]), racine), ["a.log", "b.log"])
        introuvable = os.path.join(racine, "zz*.log")
        self.assertEqual(elargir_dossiers([introuvable]), [introuvable])  # l'erreur de lecture suivra

    def test_recursif_sans_dossiers_caches(self) -> None:
        racine = self.arbre()
        self.assertEqual(
            self.noms(elargir_dossiers([racine], recursif=True), racine),
            ["C.LOG", "a.log", "b.log", os.path.join("serveurA", "app.log")],
        )

    def test_fichiers_donnes_tels_quels_et_melange(self) -> None:
        racine = self.arbre()
        texte = os.path.join(racine, "notes.txt")
        resultat = elargir_dossiers([texte, racine], recursif=False)
        self.assertEqual(resultat[0], texte)  # un fichier explicite n'est pas filtré
        self.assertEqual(len(resultat), 4)
        self.assertEqual(
            elargir_dossiers(["inexistant.log"]), ["inexistant.log"]
        )  # l'erreur vient de preparer_fichiers

    def test_dossier_sans_fichier_voulu(self) -> None:
        racine = self.arbre()
        with self.assertRaises(ErreurLecture) as ctx:
            elargir_dossiers([os.path.join(racine, "vide")])
        self.assertIn("aucun fichier correspondant à *.log", str(ctx.exception))
        self.assertIn("--include et --recursive", str(ctx.exception))
        with self.assertRaises(ErreurLecture) as ctx:
            elargir_dossiers([racine], ["*.csv"], recursif=True)
        self.assertNotIn("--recursive", str(ctx.exception))

    def test_dossier_illisible(self) -> None:
        racine = self.arbre()
        fermé = os.path.join(racine, "serveurA")
        os.chmod(fermé, 0)
        self.addCleanup(os.chmod, fermé, 0o755)
        if os.access(fermé, os.R_OK):
            self.skipTest("droits non appliqués (root ou système de fichiers sans droits)")
        with self.assertRaises(ErreurLecture) as ctx:
            elargir_dossiers([fermé])
        self.assertIn("dossier illisible", str(ctx.exception))

    def test_dossier_vide_et_doublons_traites_par_preparer(self) -> None:
        racine = self.arbre()
        fichiers, avertissements = preparer_fichiers(elargir_dossiers([racine, os.path.join(racine, "a.log")]))
        self.assertEqual(len(fichiers), 3)
        self.assertEqual(len(avertissements), 1)


class TestAvertirDossierRestant(Base):
    def test_avertit_si_le_dossier_temporaire_reste(self) -> None:
        messages = []  # type: List[str]
        with self.analyse([fixture("simple.log")], avertir=messages.append) as a:
            a.lire()
            a.session = mock.Mock(fermer=mock.Mock(return_value="dossier temporaire non supprimé : /x"))
        self.assertEqual(messages, ["dossier temporaire non supprimé : /x"])

    def test_silencieux_sinon(self) -> None:
        messages = []  # type: List[str]
        with self.analyse([fixture("simple.log")], avertir=messages.append) as a:
            a.lire()
        self.assertEqual(messages, [])
        with self.analyse([fixture("simple.log")]) as a:  # sans rappel : rien ne plante
            a.session = mock.Mock(fermer=mock.Mock(return_value="reste"))


class TestPurgeAuDemarrage(Base):
    def test_orphelin_supprime_et_signale_dans_le_bilan(self) -> None:
        orphelin = os.path.join(self.tmp.name, "analyseur-logs-vieux")
        os.mkdir(orphelin)
        with open(os.path.join(orphelin, "pid"), "w", encoding="utf-8") as f:
            f.write("999999\n\n%s\n" % os.uname().nodename)
        with self.analyse([fixture("simple.log")], Reglages(processus=1, dossier=self.tmp.name)) as a:
            bilan = a.lire()
        self.assertFalse(os.path.exists(orphelin))
        self.assertTrue(any("1 dossier(s) temporaire(s) abandonné(s)" in w for w in bilan.avertissements))

    def test_rien_a_purger_pas_d_avertissement(self) -> None:
        with self.analyse([fixture("simple.log")], Reglages(processus=1, dossier=self.tmp.name)) as a:
            bilan = a.lire()
        self.assertEqual(bilan.avertissements, [])


# --------------------------------------------------------------------- agreger


def stats(source: str, **kw: Any) -> Statistiques:
    s = Statistiques(source)
    for nom, valeur in kw.items():
        setattr(s, nom, valeur)
    return s


class TestAgreger(unittest.TestCase):
    def test_compteurs_sommes(self) -> None:
        a = stats(
            "a",
            lignes=10,
            entrees=5,
            tronquees=1,
            desordre=2,
            octets_lus=100,
            octets_total=100,
            evenements=3,
            non_reconnus={"orpheline": 1, "date": 0, "niveau": 2},
            invalides={"duree": 1},
            selections={"r1": 4},
            sans_cle={"f": 1},
        )
        b = stats(
            "b",
            lignes=7,
            entrees=4,
            tronquees=2,
            desordre=1,
            octets_lus=50,
            octets_total=60,
            evenements=2,
            non_reconnus={"orpheline": 3, "date": 1, "niveau": 0},
            invalides={"duree": 2, "cpu": 1},
            selections={"r1": 1, "r2": 9},
            sans_cle={"g": 2},
        )
        total, elements = agreger([a, b], 10)
        self.assertEqual(total.source, "(2 fichiers)")
        self.assertEqual((total.lignes, total.entrees, total.tronquees, total.desordre), (17, 9, 3, 3))
        self.assertEqual((total.octets_lus, total.octets_total, total.evenements), (150, 160, 5))
        self.assertEqual(total.non_reconnus, {"orpheline": 4, "date": 1, "niveau": 2})
        self.assertEqual(total.invalides, {"duree": 3, "cpu": 1})
        self.assertEqual(total.selections, {"r1": 5, "r2": 9})
        self.assertEqual(total.sans_cle, {"f": 1, "g": 2})
        self.assertEqual(elements, [])

    def test_sans_date_somme(self) -> None:
        total, _ = agreger([stats("a", sans_date=2), stats("b", sans_date=3)], 10)
        self.assertEqual(total.sans_date, 5)

    def test_horodatage_max_est_le_plus_grand(self) -> None:
        petit, grand = datetime.datetime(2026, 1, 1), datetime.datetime(2026, 1, 2)
        total, _ = agreger(
            [
                stats("a", horodatage_max=petit),
                stats("b"),
                stats("c", horodatage_max=grand),
                stats("d", horodatage_max=petit),
            ],
            10,
        )
        self.assertEqual(total.horodatage_max, grand)
        total, _ = agreger([stats("a"), stats("b")], 10)
        self.assertIsNone(total.horodatage_max)

    def test_horodatage_min_est_le_plus_petit(self) -> None:
        petit, grand = datetime.datetime(2026, 1, 1), datetime.datetime(2026, 1, 2)
        total, _ = agreger(
            [
                stats("a", horodatage_min=grand),
                stats("b"),
                stats("c", horodatage_min=petit),
                stats("d", horodatage_min=grand),
            ],
            10,
        )
        self.assertEqual(total.horodatage_min, petit)
        total, _ = agreger([stats("a"), stats("b")], 10)
        self.assertIsNone(total.horodatage_min)

    def test_entrees_non_modifiees(self) -> None:
        a = stats("a", selections={"r": 1})
        agreger([a, a], 10)
        self.assertEqual(a.selections, {"r": 1})

    def test_elements_plafonnes_au_total(self) -> None:
        def nr(n: int) -> NonReconnu:
            return NonReconnu(n, "orpheline", "d", "x")

        a = stats("a", elements=[nr(1), nr(2), nr(3)])
        b = stats("b", elements=[nr(4), nr(5), nr(6)])
        total, elements = agreger([a, b], 4)
        self.assertEqual(elements, [(0, nr(1)), (0, nr(2)), (0, nr(3)), (1, nr(4))])
        self.assertEqual(agreger([a, b], 0)[1], [])

    def test_source_singulier_et_vide(self) -> None:
        self.assertEqual(agreger([stats("a")], 5)[0].source, "(1 fichier)")
        self.assertEqual(agreger([], 5)[0].source, "(0 fichier)")


# ------------------------------------------------------- réglages et capacités


class TestOctetsTotal(Base):
    def test_somme_des_tailles(self) -> None:
        a = self.ecrire("a.log", ["x\n"])
        b = self.ecrire("b.log", ["yyyy\n"])
        with Analyse([a, b], self.texte, "exemple", SEQ) as analyse:
            self.assertEqual(analyse.octets_total(), os.path.getsize(a) + os.path.getsize(b))

    def test_calcule_une_seule_fois(self) -> None:
        a = self.ecrire("a.log", ["x\n"])
        with Analyse([a], self.texte, "exemple", SEQ) as analyse:
            with mock.patch.object(ordre, "_taille", return_value=7) as taille:
                self.assertEqual(analyse.octets_total(), 7)
                self.assertEqual(analyse.octets_total(), 7)
            self.assertEqual(taille.call_count, 1)

    def test_fichier_disparu_vaut_zero(self) -> None:
        a = self.ecrire("a.log", ["x\n"])
        b = self.ecrire("b.log", ["yy\n"])
        with Analyse([a, b], self.texte, "exemple", SEQ) as analyse:
            os.remove(b)
            self.assertEqual(analyse.octets_total(), os.path.getsize(a))

    def test_fichier_vide(self) -> None:
        a = self.ecrire("a.log", [])
        with Analyse([a], self.texte, "exemple", SEQ) as analyse:
            self.assertEqual(analyse.octets_total(), 0)


class TestReglagesCalculs(unittest.TestCase):
    def test_capacite_minimum(self) -> None:
        self.assertEqual(capacite_tampon(1, 1), ordre.CAPACITE_MIN)
        self.assertEqual(capacite_tampon(0, 4), ordre.CAPACITE_MIN)

    def test_capacite_divisee_par_processus(self) -> None:
        memoire = 10**10
        unite = ordre.OCTETS_PAR_EVENEMENT * ordre.MARGE_MEMOIRE * ordre.FACTEUR_PIC
        self.assertEqual(capacite_tampon(memoire, 1), int(memoire / unite))
        self.assertEqual(capacite_tampon(memoire, 4), int(memoire / (4 * unite)))
        self.assertEqual(capacite_tampon(memoire, 0), capacite_tampon(memoire, 1))

    def test_processus_explicite_borne_par_les_fichiers(self) -> None:
        self.assertEqual(processus_effectifs(1, 5), 1)
        self.assertEqual(processus_effectifs(8, 3), 3)
        self.assertEqual(processus_effectifs(3, 0), 1)

    def test_processus_automatique(self) -> None:
        for n in (0, 1, 2, 10):
            self.assertTrue(1 <= processus_effectifs(0, n) <= max(n, 1))
            self.assertLessEqual(processus_effectifs(0, n), ordre.PROCESSUS_MAX)


# -------------------------------------------------------------- traiter_fichier


class TestTraiterFichier(Base):
    def setUp(self) -> None:
        super().setUp()
        self.profil = charger_profil_texte(self.texte, "exemple")
        self.predicats = compiler_profil(self.profil)
        self.session = DossierSession(self.tmp.name)
        self.addCleanup(self.session.fermer)

    def traiter(self, chemin: str, profil: Any = None, capacite: int = 10000) -> Any:
        profil = profil or self.profil
        return traiter_fichier(3, chemin, profil, compiler_profil(profil), capacite, 10000, self.session, None, None)

    def test_intervalle_et_rien_sur_disque(self) -> None:
        r = self.traiter(fixture("rafale.log"))
        self.assertEqual(r.index, 3)
        self.assertTrue(r.complet)
        self.assertIsNone(r.erreur)
        self.assertEqual(r.suites, [])
        self.assertEqual(len(r.memoire), 25)
        self.assertEqual(r.stats.evenements, 25)
        self.assertEqual(
            r.intervalle,
            (microsecondes(self.horo("2026-10-28 18:00:00")), microsecondes(self.horo("2026-10-28 18:01:01"))),
        )
        self.assertTrue(all(e[1] == 3 for e in r.memoire))
        self.assertFalse(self.session.cree)
        self.assertEqual(os.listdir(self.tmp.name), [])

    @staticmethod
    def horo(texte: str) -> Any:
        import datetime

        return datetime.datetime.strptime(texte, "%Y-%m-%d %H:%M:%S")

    def test_fichier_vide_sans_intervalle(self) -> None:
        r = self.traiter(fixture("vide.log"))
        self.assertIsNone(r.intervalle)
        self.assertEqual(r.memoire, [])
        self.assertTrue(r.complet)

    def test_intervalle_avec_debordement(self) -> None:
        r = self.traiter(fixture("rafale.log"), capacite=4)
        self.assertTrue(self.session.cree)
        self.assertTrue(r.suites)
        self.assertEqual(r.intervalle[0], microsecondes(self.horo("2026-10-28 18:00:00")))
        self.assertEqual(r.intervalle[1], microsecondes(self.horo("2026-10-28 18:01:01")))

    def test_erreur_strict_capturee_avec_stats_partielles(self) -> None:
        profil = charger_profil_texte(self.strict(), "strict")
        r = self.traiter(fixture("orphelines.log"), profil)
        self.assertIsInstance(r.erreur, ArretStrict)
        self.assertFalse(r.complet)
        self.assertGreaterEqual(r.stats.lignes, 1)
        self.assertIsNone(r.intervalle)

    def test_erreur_lecture_capturee(self) -> None:
        r = self.traiter(self.chemin("absent.log"))
        self.assertIsInstance(r.erreur, ErreurLecture)
        self.assertFalse(r.complet)


# --------------------------------------------------------------------- Analyse


class TestFluxTrie(Base):
    def test_plusieurs_fixtures_egal_reference(self) -> None:
        chemins = [fixture(n) for n in ("simple.log", "sequence.log", "rafale.log", "vide.log", "multilignes.log")]
        evenements, bilan = self.flux(chemins)
        self.assertEqual(evenements, self.reference(chemins))
        self.assertTrue(bilan.complet)
        self.assertEqual(bilan.evenements, len(evenements))
        self.assertEqual(bilan.fichiers, tuple(sorted(chemins)))

    def test_sequence_coupee_en_deux_rangee_a_l_envers(self) -> None:
        lignes = lignes_de("sequence.log")
        # la fin dans le fichier de plus petit nom : les heures reculent d'un fichier à l'autre
        a = self.ecrire("a.log", lignes[7:])
        b = self.ecrire("b.log", lignes[:7])
        evenements, bilan = self.flux([b, a])
        self.assertEqual(evenements, self.reference([a, b]))
        self.assertEqual(evenements, sorted(evenements, key=lambda e: e[:4]))
        self.assertTrue(evenements)
        self.assertEqual(bilan.fichiers, (a, b))
        # le début (fichier b = numéro 1) passe avant la fin (fichier a = numéro 0)
        self.assertEqual(evenements[0][1], 1)
        self.assertEqual(evenements[-1][1], 0)

    def test_rafale_en_double_copie_departagee_par_fichier(self) -> None:
        a = self.copie("a.log", "rafale.log")
        b = self.copie("b.log", "rafale.log")
        evenements, _ = self.flux([b, a])
        self.assertEqual(len(evenements), 50)
        self.assertEqual(evenements, self.reference([a, b]))
        par_entree = {}  # type: Dict[Any, List[int]]
        for e in evenements:
            par_entree.setdefault((e[0], e[2], e[3]), []).append(e[1])
        self.assertEqual(len(par_entree), 25)
        self.assertTrue(all(v == [0, 1] for v in par_entree.values()))

    def test_horodatages_egaux_departages_par_fichier_puis_ligne(self) -> None:
        texte = ["2026-10-28 18:00:00 [ERROR] h %s\n" % m for m in ("x", "y")]
        a = self.ecrire("a.log", texte)
        b = self.ecrire("b.log", texte)
        evenements, _ = self.flux([a, b])
        self.assertEqual([(e[1], e[2]) for e in evenements], [(0, 1), (0, 2), (1, 1), (1, 2)])
        self.assertEqual(len({e[0] for e in evenements}), 1)

    def test_debordement_force_meme_flux_qu_en_memoire(self) -> None:
        a = self.copie("a.log", "rafale.log")
        b = self.copie("b.log", "sequence.log")
        c = self.copie("c.log", "rafale.log")
        attendu, _ = self.flux([a, b, c])
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse([a, b, c], reglages) as an:
                an.lire()
                self.assertTrue(an.session.cree)
                self.assertEqual(len(os.listdir(dossier)), 1)
                self.assertEqual(list(an.evenements()), attendu)
        self.assertEqual(attendu, self.reference([a, b, c]))
        self.assertEqual(os.listdir(dossier), [])

    def deborde(self, dossier: str) -> Analyse:
        a, b = self.copie("a.log", "rafale.log"), self.copie("b.log", "rafale.log")
        return self.analyse([a, b], Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier))

    def test_dossier_supprime_apres_exception_dans_le_with(self) -> None:
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.assertRaises(KeyError):
                with self.deborde(dossier) as a:
                    a.lire()
                    self.assertEqual(len(os.listdir(dossier)), 1)
                    raise KeyError("x")
        self.assertEqual(os.listdir(dossier), [])

    def test_dossier_supprime_apres_break_du_consommateur(self) -> None:
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.deborde(dossier) as a:
                a.lire()
                for i, _ in enumerate(a.evenements()):
                    if i == 4:
                        break
        self.assertEqual(os.listdir(dossier), [])

    def test_rien_sur_disque_quand_tout_tient(self) -> None:
        with self.analyse(
            [fixture("rafale.log"), fixture("sequence.log")], Reglages(processus=1, dossier=self.tmp.name)
        ) as a:
            a.lire()
            list(a.evenements())
            self.assertFalse(a.session.cree)
            self.assertEqual(os.listdir(self.tmp.name), [])

    def test_fichiers_tous_vides(self) -> None:
        chemins = [self.copie("a.log", "vide.log"), self.copie("b.log", "vide.log")]
        evenements, bilan = self.flux(chemins)
        self.assertEqual(evenements, [])
        self.assertTrue(bilan.complet)
        self.assertEqual(bilan.evenements, 0)
        self.assertEqual(bilan.intervalles, [None, None])
        self.assertEqual(bilan.total.source, "(2 fichiers)")

    def test_un_fichier_vide_parmi_d_autres(self) -> None:
        chemins = [self.copie("a.log", "vide.log"), self.copie("b.log", "rafale.log")]
        evenements, bilan = self.flux(chemins)
        self.assertEqual(len(evenements), 25)
        self.assertEqual(evenements, self.reference(chemins))
        self.assertIsNone(bilan.intervalles[0])
        self.assertIsNotNone(bilan.intervalles[1])
        self.assertEqual({e[1] for e in evenements}, {1})

    def test_aucun_fichier(self) -> None:
        with self.analyse([], Reglages(processus=1, dossier=self.tmp.name)) as a:
            bilan = a.lire()
            self.assertEqual(list(a.evenements()), [])
            self.assertFalse(a.session.cree)
        self.assertTrue(bilan.complet)
        self.assertEqual(bilan.fichiers, ())
        self.assertEqual(bilan.par_fichier, [])
        self.assertEqual(bilan.evenements, 0)
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_bilan_fichiers_intervalles_avertissements(self) -> None:
        b, a = self.copie("b.log", "rafale.log"), self.copie("a.log", "sequence.log")
        _, bilan = self.flux([b, a, b])
        self.assertEqual(bilan.fichiers, (a, b))
        self.assertEqual([s.source for s in bilan.par_fichier], [a, b])
        self.assertEqual(len(bilan.avertissements), 1)
        self.assertIn(b, bilan.avertissements[0])
        self.assertEqual(len(bilan.intervalles), 2)
        for bas, haut in bilan.intervalles:
            self.assertLessEqual(bas, haut)
        self.assertEqual(bilan.total.evenements, sum(s.evenements for s in bilan.par_fichier))
        self.assertEqual(bilan.total.lignes, 14 + 26)

    def test_elements_non_reconnus_avec_index_du_fichier(self) -> None:
        a = self.copie("a.log", "orphelines.log")
        b = self.copie("b.log", "niveaux.log")
        with self.analyse([b, a]) as an:
            bilan = an.lire()
        self.assertTrue(bilan.elements)
        self.assertEqual([i for i, _ in bilan.elements], sorted(i for i, _ in bilan.elements))
        self.assertEqual({i for i, _ in bilan.elements}, {0, 1})
        self.assertEqual(len(bilan.elements), sum(len(s.elements) for s in bilan.par_fichier))

    def test_elements_plafonnes(self) -> None:
        a = self.copie("a.log", "orphelines.log")
        b = self.copie("b.log", "orphelines.log")
        with self.analyse([a, b], texte=texte_exemple(unmatched_limit=3)) as an:
            bilan = an.lire()
        self.assertEqual(len(bilan.elements), 3)

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "nécessite /proc/self/fd")
    def test_pas_de_descripteur_ouvert_apres_analyse(self) -> None:
        avant = len(os.listdir("/proc/self/fd"))
        a, b = self.copie("a.log", "rafale.log"), self.copie("b.log", "sequence.log")
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            self.flux([a, b], Reglages(processus=1, memoire=1, fusion_max=2, dossier=self.tmp.name))
        self.assertEqual(len(os.listdir("/proc/self/fd")), avant)


class TestFluxUneFois(Base):
    """Régression : evenements() ne se rappelle pas (la fusion consomme les suites)."""

    def trois_fichiers(self) -> List[str]:
        return [
            self.copie("a.log", "rafale.log"),
            self.copie("b.log", "sequence.log"),
            self.copie("c.log", "rafale.log"),
        ]

    def test_deuxieme_appel_apres_flux_consomme(self) -> None:
        with self.analyse([fixture("rafale.log")]) as a:
            a.lire()
            self.assertTrue(list(a.evenements()))
            with self.assertRaises(RuntimeError):
                list(a.evenements())

    def test_deuxieme_appel_avec_fusion_par_passes(self) -> None:
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse(self.trois_fichiers(), reglages) as a:
                a.lire()
                self.assertGreaterEqual(sum(len(r.suites) for r in a.resultats), 3)
                self.assertTrue(list(a.evenements()))
                with self.assertRaises(RuntimeError):
                    list(a.evenements())  # et non une ErreurTri tardive (suites supprimées)

    def test_deuxieme_appel_sans_consommer_le_premier(self) -> None:
        with self.analyse([fixture("rafale.log")]) as a:
            a.lire()
            premier = a.evenements()  # générateur non démarré : rien n'est encore demandé
            next(premier)
            with self.assertRaises(RuntimeError):
                next(a.evenements())
            premier.close()

    def test_abandon_du_premier_flux_puis_second_appel(self) -> None:
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse(self.trois_fichiers(), reglages) as a:
                a.lire()
                for _ in a.evenements():
                    break
                with self.assertRaises(RuntimeError):
                    list(a.evenements())

    def test_lire_deux_fois_refuse_et_flux_intact(self) -> None:
        # une seconde lecture doublerait l'usage disque : refusée, le flux reste correct
        chemins = [fixture("rafale.log"), fixture("sequence.log")]
        attendu = self.reference(chemins)
        with self.analyse(chemins) as a:
            a.lire()
            with self.assertRaises(RuntimeError):
                a.lire()
            self.assertEqual(list(a.evenements()), attendu)


class TestLimiteur(unittest.TestCase):
    def evenement(self, t: int, ligne: int = 1) -> Any:
        return (t, 0, ligne, 5, 0, ())

    def test_garde_les_plus_anciens_dans_l_ordre(self) -> None:
        limiteur = Limiteur(3)
        for t in (50, 10, 40, 20, 30, 60):
            limiteur.ajouter(self.evenement(t))
        self.assertEqual([e[0] for e in limiteur.gardes()], [10, 20, 30])

    def test_moins_d_evenements_que_la_limite(self) -> None:
        limiteur = Limiteur(5)
        limiteur.ajouter(self.evenement(2))
        limiteur.ajouter(self.evenement(1))
        self.assertEqual([e[0] for e in limiteur.gardes()], [1, 2])
        self.assertEqual(Limiteur(1).gardes(), [])

    def test_meme_heure_departagee_par_la_ligne(self) -> None:
        limiteur = Limiteur(2)
        for ligne in (7, 3, 9, 5):
            limiteur.ajouter(self.evenement(100, ligne))
        self.assertEqual([e[2] for e in limiteur.gardes()], [3, 5])

    def test_memoire_bornee(self) -> None:
        limiteur = Limiteur(10)
        for t in range(10000, 0, -1):
            limiteur.ajouter(self.evenement(t))
        self.assertEqual(len(limiteur._tas), 10)
        self.assertEqual([e[0] for e in limiteur.gardes()], list(range(1, 11)))


class TestRecherche(Base):
    def trois(self) -> List[str]:
        return [
            self.copie("a.log", "rafale.log"),
            self.copie("b.log", "sequence.log"),
            self.copie("c.log", "simple.log"),
        ]

    def reference_recherche(self, chemins: List[str], demande: DemandeRecherche) -> List[Any]:
        profil = charger_profil_texte(self.texte, "exemple")
        recherche = Recherche(profil, demande)
        tous = []  # type: List[Any]
        for i, chemin in enumerate(sorted(os.path.abspath(c) for c in chemins)):
            analyser_fichier(chemin, profil, fichier=i, sortie=tous.append, collecte=recherche.etape, multi=False)
        return [recherche.decoder(e) for e in sorted(tous, key=lambda e: e[:4])]

    def trouver(self, chemins: List[str], demande: DemandeRecherche, reglages: Reglages = SEQ) -> Tuple[List[Any], Any]:
        with self.analyse(chemins, reglages, recherche=demande) as a:
            bilan = a.lire()
            return list(a.trouvailles()), bilan

    def test_ordre_global_sur_plusieurs_fichiers(self) -> None:
        chemins = self.trois()
        demande = DemandeRecherche(champs=("level", "host"))
        trouvees, bilan = self.trouver(chemins, demande)
        self.assertEqual(trouvees, self.reference_recherche(chemins, demande))
        self.assertEqual(len(trouvees), bilan.evenements)
        ordre_attendu = sorted(trouvees, key=lambda t: (t.t, t.fichier, t.lineno))
        self.assertEqual(trouvees, ordre_attendu)
        self.assertGreater(len({t.fichier for t in trouvees}), 1)

    def test_uniquement_les_evenements_de_la_recherche(self) -> None:
        chemins = self.trois()
        with self.analyse(chemins, recherche=DemandeRecherche()) as a:
            a.lire()
            regles = {e[3] for e in a.evenements()}
        self.assertEqual(regles, {len(a.profil.rules)})

    def test_debordement_sur_disque_meme_resultat(self) -> None:
        chemins = self.trois()
        demande = DemandeRecherche(champs=("host",))
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse(
                chemins, Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier), recherche=demande
            ) as a:
                a.lire()
                self.assertTrue(a.session.cree)
                trouvees = list(a.trouvailles())
        self.assertEqual(trouvees, self.reference_recherche(chemins, demande))
        self.assertEqual(os.listdir(dossier), [])

    def test_sans_date_cumule_dans_le_bilan(self) -> None:
        chemins = [self.copie("a.log", "dates_invalides.log"), self.copie("b.log", "dates_invalides.log")]
        trouvees, bilan = self.trouver(chemins, DemandeRecherche(match={"regex": "ERROR"}))
        self.assertEqual(bilan.total.sans_date, 10)
        self.assertEqual(len(trouvees), 2)

    def test_fichiers_vides(self) -> None:
        trouvees, bilan = self.trouver([self.copie("a.log", "vide.log")], DemandeRecherche())
        self.assertEqual((trouvees, bilan.evenements), ([], 0))

    def test_critere_invalide_leve_a_la_creation(self) -> None:
        with self.assertRaises(ErreurConfig):
            self.analyse(self.trois(), recherche=DemandeRecherche(match={"regex": "("}))

    def test_limite_equivaut_a_tout_trier_puis_couper(self) -> None:
        desordre = self.ecrire(
            "d.log", lignes_de("simple.log")[5:] + lignes_de("simple.log")[:5]
        )  # fichier dans le désordre
        chemins = self.trois() + [desordre]
        complet, _ = self.trouver(chemins, DemandeRecherche())
        for n in (1, 2, 5, len(complet), len(complet) + 10):
            limitees, _ = self.trouver(chemins, DemandeRecherche(limite=n))
            self.assertEqual(limitees[:n], complet[:n], n)
            self.assertGreaterEqual(len(limitees), min(n, len(complet)))

    def test_limite_par_fichier_garde_au_plus_n(self) -> None:
        chemins = self.trois()
        limitees, bilan = self.trouver(chemins, DemandeRecherche(limite=2))
        self.assertLessEqual(len(limitees), 2 * len(chemins))
        self.assertGreater(bilan.evenements, len(limitees))  # le compteur compte tout ce qui a été trouvé

    def test_limite_n_ecrit_rien_sur_disque(self) -> None:
        # tampon de 40 événements (10 gardés en mémoire pour tous les fichiers) : sans limite, ça déborde
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        cree = []  # type: List[bool]
        with mock.patch.object(ordre, "CAPACITE_MIN", 40):
            for demande in (DemandeRecherche(), DemandeRecherche(limite=2)):
                with self.analyse(
                    self.trois(), Reglages(processus=1, memoire=1, dossier=dossier), recherche=demande
                ) as a:
                    a.lire()
                    list(a.trouvailles())
                    cree.append(a.session.cree)
        self.assertEqual(cree, [True, False])

    def test_limite_trop_grande_pour_le_tampon_repasse_par_le_tri(self) -> None:
        chemins = self.trois()
        complet, _ = self.trouver(chemins, DemandeRecherche())
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse(
                chemins,
                Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier),
                recherche=DemandeRecherche(limite=9),
            ) as a:
                a.lire()
                self.assertTrue(a.session.cree)
                self.assertEqual(list(a.trouvailles())[:9], complet[:9])

    def test_compter_ne_trie_ni_n_ecrit(self) -> None:
        chemins = [self.copie("a.log", "rafale.log"), self.copie("b.log", "rafale.log")]
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            with self.analyse(chemins, reglages, recherche=DemandeRecherche()) as a:
                attendu = a.lire().evenements
                self.assertTrue(a.session.cree)  # sans compter, le même tampon minuscule déborde sur disque
            self.assertGreater(attendu, 3)
            with self.analyse(chemins, reglages, recherche=DemandeRecherche(compter=True)) as a:
                bilan = a.lire()
                self.assertEqual(bilan.evenements, attendu)
                self.assertFalse(a.session.cree)
                self.assertEqual(os.listdir(dossier), [])
                self.assertEqual(a.resultats[0].suites, [])
                self.assertEqual(a.resultats[0].memoire, [])
                with self.assertRaises(RuntimeError):
                    list(a.trouvailles())

    def test_avertissement_du_dossier_temporaire_dans_le_bilan(self) -> None:
        chemins = [self.copie("a.log", "rafale.log"), self.copie("b.log", "rafale.log")]
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, fusion_max=2, dossier=dossier)
        with (
            mock.patch.object(ordre, "CAPACITE_MIN", 3),
            mock.patch("analyseur_logs.suites.diagnostiquer_dossier", return_value=["dossier en mémoire"]),
        ):
            with self.analyse(chemins, reglages) as a:
                bilan = a.lire()
        self.assertEqual(bilan.avertissements.count("dossier en mémoire"), 1)  # deux fichiers, un seul message
        with self.analyse(
            [chemins[0]], Reglages(processus=1, dossier=dossier)
        ) as a:  # rien ne déborde : pas de diagnostic
            self.assertNotIn("dossier en mémoire", a.lire().avertissements)

    def test_compter_avec_limite_compte_tout(self) -> None:
        chemins = [self.copie("a.log", "rafale.log")]
        with self.analyse(chemins, recherche=DemandeRecherche()) as a:
            attendu = a.lire().evenements
        with self.analyse(chemins, recherche=DemandeRecherche(compter=True, limite=2)) as a:
            self.assertEqual(a.lire().evenements, attendu)

    def test_compter_fichier_vide(self) -> None:
        vide = self.ecrire("vide.log", [])
        with self.analyse([vide], recherche=DemandeRecherche(compter=True)) as a:
            self.assertEqual(a.lire().evenements, 0)

    def test_trouvailles_exige_une_recherche(self) -> None:
        with self.analyse(self.trois()) as a:
            a.lire()
            with self.assertRaises(RuntimeError):
                list(a.trouvailles())

    def test_taille_d_evenement_selon_les_champs(self) -> None:
        sans = self.analyse(self.trois())
        trois = self.analyse(self.trois(), recherche=DemandeRecherche(champs=("level", "host", "message")))
        self.addCleanup(sans.session.fermer)
        self.addCleanup(trois.session.fermer)
        self.assertEqual(sans.octets_evenement, ordre.OCTETS_PAR_EVENEMENT)
        self.assertEqual(trois.octets_evenement, ordre.OCTETS_PAR_EVENEMENT + 3 * ordre.OCTETS_PAR_CHAMP)

    def test_capacite_diminue_avec_la_taille(self) -> None:
        gros = 10**9
        self.assertLess(capacite_tampon(gros, 1, 600), capacite_tampon(gros, 1))


STATS = DemandeStats(DemandeRecherche(), {"count_by": ["level", "host"], "summary": ["duree"], "by": "1h"})


class TestStats(Base):
    def trois(self) -> List[str]:
        return [
            self.copie("a.log", "rafale.log"),
            self.copie("b.log", "sequence.log"),
            self.copie("c.log", "simple.log"),
        ]

    def agreger(self, chemins: List[str], reglages: Reglages = SEQ, demande: DemandeStats = STATS) -> Tuple[Any, Any]:
        with self.analyse(chemins, reglages, stats=demande) as a:
            bilan = a.lire()
            return bilan, a

    def test_somme_des_fichiers(self) -> None:
        bilan, _ = self.agreger(self.trois())
        agregat = bilan.agregat
        self.assertEqual(agregat.entrees, bilan.total.entrees)
        self.assertEqual(sum(n for _, n in agregat.frequences["level"].top(50)), bilan.total.entrees)
        seul, _ = self.agreger([self.copie("d.log", "simple.log")])
        self.assertEqual(seul.agregat.resumes["duree"].n, 4)

    def test_aucun_evenement_ni_disque(self) -> None:
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 3):
            bilan, a = self.agreger(self.trois(), Reglages(processus=1, memoire=1, dossier=dossier))
            self.assertEqual((bilan.evenements, a.session.cree, os.listdir(dossier)), (0, False, []))

    def test_agregats_liberes_apres_fusion(self) -> None:
        _, a = self.agreger(self.trois())
        self.assertTrue(all(r.agregat is None for r in a.resultats))

    def test_fichiers_dans_le_desordre_meme_resultat(self) -> None:
        chemins = self.trois()
        un, _ = self.agreger(chemins)
        deux, _ = self.agreger(list(reversed(chemins)))  # les numéros viennent du chemin absolu trié
        self.assertEqual(un.agregat.frequences["host"].top(50), deux.agregat.frequences["host"].top(50))
        self.assertEqual(un.agregat.serie.cases, deux.agregat.serie.cases)

    def test_sans_stats_pas_d_agregat(self) -> None:
        with self.analyse(self.trois()) as a:
            self.assertIsNone(a.lire().agregat)

    def test_recherche_et_stats_refusees_ensemble(self) -> None:
        with self.assertRaises(ValueError):
            self.analyse(self.trois(), recherche=DemandeRecherche(), stats=STATS)

    def test_parametres_invalides_leves_a_la_creation(self) -> None:
        with self.assertRaises(ErreurConfig):
            self.analyse(self.trois(), stats=DemandeStats(DemandeRecherche(), {"count_by": ["nope"]}))

    def test_filtre_explicite_garde_les_evenements(self) -> None:
        # `report` : statistiques et événements d'anomalies dans la même lecture
        with self.analyse(self.trois(), stats=STATS, filtre=moteur.FiltreMulti(None)) as a:
            bilan = a.lire()
            self.assertGreater(bilan.evenements, 0)
            self.assertGreater(bilan.agregat.entrees, 0)
            self.assertGreater(len(list(a.evenements())), 0)


class TestMemoireBornee(Base):
    def test_formule_capacite(self) -> None:
        facteur = ordre.OCTETS_PAR_EVENEMENT * ordre.MARGE_MEMOIRE * ordre.FACTEUR_PIC
        for memoire, p in ((1, 1), (10**6, 1), (10**9, 3), (10**10, 4)):
            self.assertEqual(capacite_tampon(memoire, p), max(ordre.CAPACITE_MIN, int(memoire / (p * facteur))))

    def test_sequentiel_memoire_gardee_bornee_puis_disque(self) -> None:
        chemins = [
            self.copie("a.log", "rafale.log"),
            self.copie("b.log", "sequence.log"),
            self.copie("c.log", "rafale.log"),
        ]
        dossier = self.chemin("temp")
        os.mkdir(dossier)
        reglages = Reglages(processus=1, memoire=1, dossier=dossier)
        with mock.patch.object(ordre, "CAPACITE_MIN", 40):
            with self.analyse(chemins, reglages) as a:
                a.lire()
                restant = 40 // 4
                garde = 0
                disque = 0
                for r in a.resultats:
                    garde += len(r.memoire)
                    disque += len(r.suites)
                    self.assertLessEqual(garde, restant)
                    # les fichiers qui dépassent le budget restant écrivent sur disque
                self.assertTrue(a.session.cree)
                self.assertGreater(disque, 0)
                self.assertEqual(list(a.evenements()), self.reference(chemins))


class TestEtatEtErreurs(Base):
    def test_evenements_avant_lire(self) -> None:
        with self.analyse([fixture("rafale.log")]) as a:
            with self.assertRaises(RuntimeError):
                list(a.evenements())

    def test_profil_invalide(self) -> None:
        with self.assertRaises(ErreurConfig):
            self.analyse([fixture("simple.log")], texte="{")
        with self.assertRaises(ErreurConfig):
            self.analyse([fixture("simple.log")], texte="")

    def test_dossier_temporaire_inexistant(self) -> None:
        with self.assertRaises(ErreurTri) as ctx:
            self.analyse([fixture("simple.log")], Reglages(processus=1, dossier=self.chemin("absent")))
        self.assertIn("absent", str(ctx.exception))

    def test_strict_dans_deux_fichiers_l_erreur_du_premier(self) -> None:
        a = self.copie("a.log", "orphelines.log")
        b = self.copie("b.log", "orphelines.log")
        with self.analyse([b, a], texte=self.strict()) as an:
            with self.assertRaises(ArretStrict) as ctx:
                an.lire()
            self.assertEqual(ctx.exception.source, a)
            self.assertEqual(len(an.resultats), 1)
            self.assertGreaterEqual(an.resultats[0].stats.lignes, 1)
            with self.assertRaises(RuntimeError):
                list(an.evenements())

    def test_strict_apres_un_fichier_sain(self) -> None:
        a = self.copie("a.log", "rafale.log")
        b = self.copie("b.log", "orphelines.log")
        c = self.copie("c.log", "orphelines.log")
        with self.analyse([c, b, a], texte=self.strict()) as an:
            with self.assertRaises(ArretStrict) as ctx:
                an.lire()
            self.assertEqual(ctx.exception.source, b)
            self.assertEqual([r.index for r in an.resultats], [0, 1])
            self.assertTrue(an.resultats[0].complet)
            self.assertEqual(an.resultats[0].stats.evenements, 25)
            self.assertIsNotNone(an.resultats[1].erreur)

    def test_fichier_disparu_avant_la_lecture(self) -> None:
        a, b = self.copie("a.log", "rafale.log"), self.copie("b.log", "rafale.log")
        with self.analyse([a, b]) as an:
            os.remove(b)
            with self.assertRaises(ErreurLecture) as ctx:
                an.lire()
            self.assertIn(b, str(ctx.exception))


class TestAnnulation(Base):
    def test_arret_avant_de_commencer(self) -> None:
        with self.analyse([fixture("rafale.log"), fixture("sequence.log")], arret=lambda: True) as a:
            bilan = a.lire()
            self.assertFalse(bilan.complet)
            self.assertFalse(a.complet)
            with self.assertRaises(RuntimeError):
                list(a.evenements())

    def test_arret_pendant_evenements(self) -> None:
        etat = {"arret": False}
        with mock.patch.object(moteur, "CADENCE_ARRET", 2):
            with self.analyse([fixture("rafale.log"), fixture("sequence.log")], arret=lambda: etat["arret"]) as a:
                self.assertTrue(a.lire().complet)
                etat["arret"] = True
                flux = list(a.evenements())
                self.assertEqual(len(flux), 2)
                self.assertFalse(a.complet)
                with self.assertRaises(RuntimeError):
                    list(a.evenements())

    def test_arret_pendant_la_lecture(self) -> None:
        etat = {"appels": 0}

        def arret() -> bool:
            etat["appels"] += 1
            return etat["appels"] > 3

        with mock.patch.object(moteur, "CADENCE_ARRET", 2):
            with self.analyse([fixture("rafale.log")], arret=arret) as a:
                bilan = a.lire()
                self.assertFalse(bilan.complet)
                with self.assertRaises(RuntimeError):
                    list(a.evenements())


class TestProgression(Base):
    def test_phase_lecture(self) -> None:
        chemins = [fixture("rafale.log"), fixture("sequence.log")]
        recus = []  # type: List[Progression]
        with mock.patch.object(moteur, "CADENCE_ARRET", 2):
            with self.analyse(chemins, progression=lambda p: recus.append(Progression(**p.__dict__))) as a:
                a.lire()
        self.assertTrue(recus)
        taille = sum(os.path.getsize(c) for c in chemins)
        for p in recus:
            self.assertEqual(p.phase, "lecture")
            self.assertEqual(p.fichiers_total, 2)
            self.assertEqual(p.octets_total, taille)
            self.assertLessEqual(p.octets_lus, taille)
        self.assertEqual(recus[-1].fichiers_finis, 1)
        self.assertEqual([p.entrees for p in recus], sorted(p.entrees for p in recus))

    def test_phase_fusion(self) -> None:
        recus = []  # type: List[Progression]
        with mock.patch.object(moteur, "CADENCE_ARRET", 10):
            with self.analyse([fixture("rafale.log")], progression=recus.append) as a:
                a.lire()
                n = len(list(a.evenements()))
        fusion = [p for p in recus if p.phase == "fusion"]
        self.assertEqual(n, 25)
        self.assertEqual([p.fusionnes for p in fusion], [10, 20])
        self.assertTrue(all(p.evenements == 25 and p.fichiers_total == 1 for p in fusion))

    def test_sans_progression_sans_erreur(self) -> None:
        with mock.patch.object(moteur, "CADENCE_ARRET", 2):
            self.flux([fixture("rafale.log")])


class TestExemplesBilan(Base):
    def deux_fichiers(self) -> List[str]:
        a = self.copie("a.log", "orphelines.log")
        b = self.copie("b.log", "niveaux.log")
        c = self.ecrire("c.log", ["orpheline finale"])
        return [c, b, a]

    def test_exemple_du_premier_fichier_dans_l_ordre(self) -> None:
        chemins = self.deux_fichiers()
        with self.analyse(chemins) as an:
            bilan = an.lire()
        self.assertEqual([s.source for s in bilan.par_fichier], sorted(chemins))
        self.assertEqual(bilan.par_fichier[0].exemples["orpheline"].ligne, 1)
        self.assertEqual(bilan.par_fichier[2].exemples["orpheline"].extrait, "orpheline finale")
        self.assertEqual(bilan.par_fichier[2].exemples["orpheline"].ligne, 1)
        self.assertEqual(bilan.par_fichier[1].exemples["niveau"].ligne, 2)

    def test_equivalence_sequentiel_et_parallele(self) -> None:
        chemins = self.deux_fichiers()
        resultats = []
        for reglages in (SEQ, Reglages(processus=2)):
            with self.analyse(chemins, reglages) as an:
                bilan = an.lire()
            resultats.append([s.exemples for s in bilan.par_fichier])
        self.assertTrue(resultats[0][0])
        self.assertEqual(resultats[0], resultats[1])

    def test_strict_ne_plante_pas_sur_l_exemple(self) -> None:
        a = self.copie("a.log", "orphelines.log")
        with self.assertRaises(ArretStrict):
            with self.analyse([a], texte=self.strict()) as an:
                an.lire()

    def test_fichier_vide_sans_exemple(self) -> None:
        with self.analyse([self.copie("v.log", "vide.log")]) as an:
            bilan = an.lire()
        self.assertEqual(bilan.par_fichier[0].exemples, {})


class TestLireSinonAvertir(unittest.TestCase):
    class Fausse:
        def __init__(self, erreur: Optional[BaseException]) -> None:
            self.erreur, self.avertissements = erreur, ["profil : avertissement"]

        def lire(self) -> str:
            if self.erreur is not None:
                raise self.erreur
            return "bilan"

    def test_lecture_reussie_sans_avertir(self) -> None:
        recus = []  # type: List[str]
        self.assertEqual(lire_sinon_avertir(self.Fausse(None), recus.append), "bilan")  # type: ignore[arg-type]
        self.assertEqual(recus, [])  # le bilan les porte déjà

    def test_lecture_en_echec_avertit_puis_relance(self) -> None:
        recus = []  # type: List[str]
        with self.assertRaises(ErreurLecture):
            lire_sinon_avertir(self.Fausse(ErreurLecture("a.log", "illisible")), recus.append)  # type: ignore[arg-type]
        self.assertEqual(recus, ["profil : avertissement"])
        with self.assertRaises(KeyboardInterrupt):  # sans `avertir` : rien à appeler
            lire_sinon_avertir(self.Fausse(KeyboardInterrupt()), None)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()

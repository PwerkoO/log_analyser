"""Tests de analyseur_logs.suites : suites sur disque, tri externe, fusion."""
import dataclasses
import gc
import heapq
import marshal
import os
import pickle
import random
import stat
import tempfile
import unittest
from typing import Any, Callable, List, Optional, Tuple
from unittest import mock

from analyseur_logs import suites
from analyseur_logs.suites import (DossierSession, EcrivainSuite, ErreurTri, Suite, TrieurFichier,
                                   diagnostiquer_dossier, fusionner, lire_suite, processus_vivant, purger_orphelins,
                                   type_de_montage)

Ev = Tuple[Any, ...]
FD = "/proc/self/fd"


def ev(t: int, n: int, fichier: int = 0, regle: int = 0, role: Any = 0, cle: Any = ()) -> Ev:
    return (t, fichier, n, regle, role, cle)


def cle_tri(e: Ev) -> Tuple[Any, ...]:
    return e[:4]


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session = DossierSession(self.tmp.name)
        self.addCleanup(self.session.fermer)

    def suite(self, evenements: List[Ev], prefixe: str = "t") -> Suite:
        ecrivain = EcrivainSuite(self.session.nouveau(prefixe))
        ecrivain.ecrire(evenements)
        return ecrivain.fermer()


def nb_fd() -> int:
    gc.collect()   # un descripteur laissé ouvert par un test plus ancien ne doit pas se fermer pendant la mesure
    return len(os.listdir(FD))


class TestDossierSession(Base):
    def test_rien_cree_sans_ecriture(self) -> None:
        self.assertFalse(self.session.cree)
        self.assertEqual(os.listdir(self.tmp.name), [])
        self.session.fermer()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_nouveau_cree_dossier_prive(self) -> None:
        chemin = self.session.nouveau("a")
        dossier = os.path.dirname(chemin)
        self.assertTrue(self.session.cree)
        self.assertTrue(os.path.isdir(dossier))
        self.assertEqual(os.path.dirname(dossier), self.tmp.name)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)

    def test_noms_distincts(self) -> None:
        noms = {self.session.nouveau("a") for _ in range(5)}
        noms.add(self.session.nouveau("b"))
        self.assertEqual(len(noms), 6)
        self.assertEqual(len({os.path.dirname(n) for n in noms}), 1)

    def test_fermer_supprime_tout_et_idempotent(self) -> None:
        self.suite([ev(1, 1)])
        dossier = os.path.dirname(self.session.nouveau("x"))
        self.session.fermer()
        self.assertFalse(os.path.exists(dossier))
        self.assertFalse(self.session.cree)
        self.session.fermer()

    def test_fermer_rend_none_si_tout_est_supprime(self) -> None:
        self.session.nouveau("x")
        self.assertIsNone(self.session.fermer())
        self.assertIsNone(self.session.fermer())

    def test_fermer_avertit_si_le_dossier_reste(self) -> None:
        dossier = os.path.dirname(self.session.nouveau("x"))

        def refuser(chemin: str, onerror: Any = None, onexc: Any = None, **kw: Any) -> None:
            if onexc is not None:   # Python 3.12 et suivants
                onexc(os.rmdir, chemin, OSError("verrouillé"))
            else:
                onerror(os.rmdir, chemin, (OSError, OSError("verrouillé"), None))

        with mock.patch("analyseur_logs.suites.shutil.rmtree", refuser):
            message = self.session.fermer()
        self.assertIsNotNone(message)
        self.assertIn(dossier, message or "")
        self.assertIn("verrouillé", message or "")
        self.assertIn("prochain lancement", message or "")
        self.assertNotIn("rm ", message or "")
        self.assertFalse(self.session.cree)
        self.assertIsNone(self.session.fermer())

    def test_parent_inexistant(self) -> None:
        parent = os.path.join(self.tmp.name, "absent")
        session = DossierSession(parent)
        with self.assertRaises(ErreurTri) as ctx:
            session.nouveau("a")
        self.assertIn(parent, str(ctx.exception))
        self.assertFalse(session.cree)


class TestErreurTri(unittest.TestCase):
    def test_picklable(self) -> None:
        e = ErreurTri("fichier abîmé : /x/y é")
        e2 = pickle.loads(pickle.dumps(e))
        self.assertIsInstance(e2, ErreurTri)
        self.assertEqual(str(e2), str(e))
        self.assertEqual(e2.args, e.args)


def signature(valeur: Any) -> Any:
    """Valeur accompagnée de son type, récursivement (distingue 2 de 2.0)."""
    if isinstance(valeur, tuple):
        return ("tuple", tuple(signature(v) for v in valeur))
    return (type(valeur).__name__, repr(valeur))


class TestSuiteAllerRetour(Base):
    def test_types_exacts(self) -> None:
        evenements = [
            ev(-5, 1, role=3, cle=("é€漢", 2, 2.0, None, (), 2 ** 70)),
            ev(2, 2, cle=(2,)),
            ev(2 ** 70, 3, cle=(2.0, -0.0, "")),
            ev(2 ** 70 + 1, 4, cle=((None,), (1, (2.5,)))),
        ]
        s = self.suite(evenements)
        relus = list(lire_suite(s))
        self.assertEqual(relus, evenements)
        self.assertEqual(signature(relus), signature(evenements))
        self.assertIsInstance(relus[0], tuple)
        self.assertEqual(relus[1][5][0].__class__, int)
        self.assertEqual(relus[2][5][0].__class__, float)

    def test_premier_dernier_n(self) -> None:
        evenements = [ev(1, 1, fichier=2, regle=3), ev(4, 2), ev(9, 3, fichier=1, regle=7)]
        s = self.suite(evenements)
        self.assertEqual(s.n, 3)
        self.assertEqual(s.premier, (1, 2, 1, 3))
        self.assertEqual(s.dernier, (9, 1, 3, 7))

    def test_suite_vide(self) -> None:
        ecrivain = EcrivainSuite(self.session.nouveau("v"))
        ecrivain.ecrire([])
        s = ecrivain.fermer()
        self.assertEqual(s.n, 0)
        self.assertEqual(list(lire_suite(s)), [])

    def test_fermer_deux_fois(self) -> None:
        ecrivain = EcrivainSuite(self.session.nouveau("v"))
        ecrivain.ecrire([ev(1, 1)])
        self.assertEqual(ecrivain.fermer(), ecrivain.fermer())

    def test_limites_de_bloc(self) -> None:
        for n in (0, 1, 2, 3, 5):
            with self.subTest(n=n):
                evenements = [ev(i, i) for i in range(n)]
                with mock.patch.object(suites, "BLOC", 2):
                    s = self.suite(evenements)
                    self.assertEqual(s.n, n)
                    self.assertEqual(list(lire_suite(s)), evenements)

    def test_ecriture_en_plusieurs_appels(self) -> None:
        ecrivain = EcrivainSuite(self.session.nouveau("m"))
        with mock.patch.object(suites, "BLOC", 2):
            ecrivain.ecrire([ev(1, 1), ev(2, 2), ev(3, 3)])
            ecrivain.ecrire([ev(4, 4)])
        s = ecrivain.fermer()
        self.assertEqual((s.n, s.premier, s.dernier), (4, (1, 0, 1, 0), (4, 0, 4, 0)))
        self.assertEqual([e[0] for e in lire_suite(s)], [1, 2, 3, 4])

    def test_lecture_paresseuse_un_bloc_a_la_fois(self) -> None:
        with mock.patch.object(suites, "BLOC", 2):
            s = self.suite([ev(i, i) for i in range(6)])
        appels = []  # type: List[int]
        reel = marshal.load

        def espion(f: Any) -> Any:
            appels.append(1)
            return reel(f)

        with mock.patch.object(suites.marshal, "load", espion):
            flux = lire_suite(s)
            self.assertEqual(appels, [])
            next(flux)
            self.assertEqual(len(appels), 1)
            next(flux)
            self.assertEqual(len(appels), 1)
            next(flux)
            self.assertEqual(len(appels), 2)
            flux.close()

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_epuisement(self) -> None:
        s = self.suite([ev(i, i) for i in range(3)])
        avant = nb_fd()
        flux = lire_suite(s)
        next(flux)
        self.assertEqual(nb_fd(), avant + 1)
        list(flux)
        self.assertEqual(nb_fd(), avant)

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_close(self) -> None:
        s = self.suite([ev(i, i) for i in range(3)])
        avant = nb_fd()
        flux = lire_suite(s)
        next(flux)
        flux.close()
        self.assertEqual(nb_fd(), avant)


class TestFichierAbime(Base):
    def assertAbime(self, s: Suite) -> None:
        with self.assertRaises(ErreurTri) as ctx:
            list(lire_suite(s))
        self.assertIn(s.chemin, str(ctx.exception))

    def test_entete_faux(self) -> None:
        s = self.suite([ev(1, 1), ev(2, 2)])
        with open(s.chemin, "r+b") as f:
            f.write(b"XXXXXXXX")
        self.assertAbime(s)

    def test_fichier_vide(self) -> None:
        s = self.suite([ev(1, 1)])
        open(s.chemin, "wb").close()
        self.assertAbime(s)

    def test_tronque_au_milieu_d_un_bloc(self) -> None:
        with mock.patch.object(suites, "BLOC", 2):
            s = self.suite([ev(i, i) for i in range(4)])
        taille = os.path.getsize(s.chemin)
        with open(s.chemin, "r+b") as f:
            f.truncate(taille - 5)
        self.assertAbime(s)

    def test_tronque_entre_deux_blocs(self) -> None:
        with mock.patch.object(suites, "BLOC", 2):
            s = self.suite([ev(i, i) for i in range(4)])
        with open(s.chemin, "rb") as f:
            contenu = f.read()
        un_bloc = len(suites.ENTETE) + len(marshal.dumps([ev(0, 0), ev(1, 1)], 4))
        with open(s.chemin, "wb") as f:
            f.write(contenu[:un_bloc])
        self.assertAbime(s)

    def test_nombre_different(self) -> None:
        s = self.suite([ev(1, 1), ev(2, 2)])
        self.assertAbime(dataclasses.replace(s, n=3))
        self.assertAbime(dataclasses.replace(s, n=1))

    def test_contenu_corrompu(self) -> None:
        s = self.suite([ev(1, 1), ev(2, 2)])
        with open(s.chemin, "ab") as f:
            f.write(b"\xff\xff\xff\xff")
        self.assertAbime(s)

    def test_fichier_supprime(self) -> None:
        s = self.suite([ev(1, 1)])
        os.remove(s.chemin)
        self.assertAbime(s)

    def test_ecriture_impossible(self) -> None:
        with self.assertRaises(ErreurTri) as ctx:
            EcrivainSuite(os.path.join(self.tmp.name, "absent", "x.suite"))
        self.assertIn("absent", str(ctx.exception))


class TestBlocInattenduEtES(Base):
    """Régression : un bloc non-liste ou une erreur d'E/S donne une ErreurTri, fichier refermé."""

    def suite_avec_bloc(self, bloc: Any) -> Suite:
        s = self.suite([ev(1, 1)])
        with open(s.chemin, "wb") as f:
            f.write(suites.ENTETE + marshal.dumps(bloc, 4))
        return s

    def test_bloc_entier(self) -> None:
        s = self.suite_avec_bloc(42)
        with self.assertRaises(ErreurTri) as ctx:
            list(lire_suite(s))
        self.assertIn("bloc inattendu", str(ctx.exception))
        self.assertIn(s.chemin, str(ctx.exception))

    def test_bloc_tuple(self) -> None:
        s = self.suite_avec_bloc((ev(1, 1),))
        with self.assertRaises(ErreurTri) as ctx:
            list(lire_suite(s))
        self.assertIn("bloc inattendu", str(ctx.exception))

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_bloc_inattendu(self) -> None:
        s = self.suite_avec_bloc(42)
        avant = nb_fd()
        with self.assertRaises(ErreurTri):
            list(lire_suite(s))
        self.assertEqual(nb_fd(), avant)

    def test_oserror_pendant_load(self) -> None:
        s = self.suite([ev(1, 1)])
        with mock.patch.object(suites.marshal, "load", side_effect=OSError("E/S")):
            with self.assertRaises(ErreurTri) as ctx:
                list(lire_suite(s))
        self.assertIn("E/S", str(ctx.exception))
        self.assertIn(s.chemin, str(ctx.exception))

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_fichier_referme_apres_oserror(self) -> None:
        s = self.suite([ev(1, 1)])
        avant = nb_fd()
        with mock.patch.object(suites.marshal, "load", side_effect=OSError("E/S")):
            with self.assertRaises(ErreurTri):
                list(lire_suite(s))
        self.assertEqual(nb_fd(), avant)


def motif(nom: str, n: int) -> List[Ev]:
    """Événements dans l'ordre du fichier (lineno croissant)."""
    if nom == "trie":
        ts = [i for i in range(n)]
    elif nom == "inverse":
        ts = [n - i for i in range(n)]
    elif nom == "permutation":
        ts = [(i * 7919) % n for i in range(n)]
    elif nom == "retard":
        ts = [i + 100 for i in range(n)]
        if n:
            ts[n // 2] = 0
    elif nom == "egalites":
        ts = [5] * n
    else:
        raise ValueError(nom)
    return [ev(t, i, cle=(i,)) for i, t in enumerate(ts)]


MOTIFS = ("trie", "inverse", "permutation", "retard", "egalites")
TAILLES = (0, 1, 3, 4, 5, 200)


class TestTrieurFichier(Base):
    def trieur(self, capacite: int = 4, fichier: int = 0) -> TrieurFichier:
        return TrieurFichier(capacite, self.session, fichier)

    def alimenter(self, trieur: TrieurFichier, evenements: List[Ev]) -> None:
        for e in evenements:
            trieur.ajouter(e)

    def test_sortie_triee_pour_tous_les_motifs(self) -> None:
        for nom in MOTIFS:
            for n in TAILLES:
                for garder in (0, 10 ** 6):
                    with self.subTest(motif=nom, n=n, garder_max=garder):
                        evenements = motif(nom, n)
                        t = self.trieur()
                        with mock.patch.object(suites, "BLOC", 3):
                            self.alimenter(t, evenements)
                            sur_disque, memoire = t.terminer(garder)
                            sortie = list(fusionner(sur_disque, [memoire], self.session))
                        self.assertEqual(sortie, sorted(evenements, key=cle_tri))
                        self.assertEqual(t.recus, n)

    def evenements_a_cle(self, n: int, longueur: int) -> List[Ev]:
        return [ev((i * 7919) % 1000, i, cle=("k" * longueur,)) for i in range(n)]

    def test_taille_evenement_mesuree(self) -> None:
        petit = suites.taille_evenement(ev(1, 1, cle=("a",)))
        gros = suites.taille_evenement(ev(1, 1, cle=("a" * 5000,)))
        self.assertGreater(gros - petit, 4900)
        self.assertGreater(petit, 150)
        self.assertEqual(suites.taille_evenement(ev(1, 1)), suites.taille_evenement(ev(1, 1)))

    def test_budget_en_octets_fait_deborder_plus_tot_les_gros_evenements(self) -> None:
        capacite, nominal, n = 10000, 250, 4000
        petit = TrieurFichier(capacite, self.session, 0, capacite * nominal)
        self.alimenter(petit, self.evenements_a_cle(n, 5))
        self.assertGreater(petit.capacite, 8000)       # à peine plus lourds que l'estimation de 250 octets
        self.assertFalse(self.session.cree)            # 4 000 petits événements tiennent dans le tampon
        gros = TrieurFichier(capacite, self.session, 1, capacite * nominal)
        self.alimenter(gros, self.evenements_a_cle(n, 2000))
        self.assertLess(gros.capacite, 1500)           # ~2 Ko chacun : le tampon de 2,5 Mo en contient ~1 200
        self.assertGreaterEqual(gros.capacite, suites.CAPACITE_PLANCHER)
        self.assertTrue(self.session.cree)             # les mêmes 4 000 gros événements ont débordé sur disque
        gros.abandonner()

    def test_budget_en_octets_tri_toujours_exact(self) -> None:
        evenements = self.evenements_a_cle(5000, 3000)
        t = TrieurFichier(10000, self.session, 0, 10000 * 250)
        self.alimenter(t, evenements)
        sur_disque, memoire = t.terminer(0)
        self.assertGreater(len(sur_disque), 0)
        self.assertEqual(list(fusionner(sur_disque, [memoire], self.session)), sorted(evenements, key=cle_tri))

    def test_plancher_pour_des_evenements_enormes(self) -> None:
        t = TrieurFichier(10000, self.session, 0, 10000 * 250)
        self.alimenter(t, self.evenements_a_cle(300, 200_000))
        self.assertEqual(t.capacite, suites.CAPACITE_PLANCHER)

    def test_sans_budget_ou_petite_capacite_rien_n_est_mesure(self) -> None:
        t = TrieurFichier(10000, self.session, 0)
        self.alimenter(t, self.evenements_a_cle(600, 5000))
        self.assertEqual(t.capacite, 10000)   # sans budget : comportement inchangé
        t = TrieurFichier(4, self.session, 0, 4 * 250)   # capacité de test minuscule : jamais au-dessus de la nominale
        self.alimenter(t, self.evenements_a_cle(600, 5000))
        self.assertEqual(t.capacite, 4)
        t.abandonner()

    def test_egalites_de_t_gardent_l_ordre_du_fichier(self) -> None:
        evenements = motif("egalites", 50)
        t = self.trieur()
        self.alimenter(t, evenements)
        sur_disque, memoire = t.terminer(0)
        sortie = list(fusionner(sur_disque, [memoire], self.session))
        self.assertEqual([e[2] for e in sortie], list(range(50)))

    def test_un_retard_isole_donne_deux_suites(self) -> None:
        evenements = motif("retard", 40)
        t = self.trieur()
        self.alimenter(t, evenements)
        sur_disque, memoire = t.terminer(0)
        self.assertEqual(memoire, [])
        self.assertEqual(len(sur_disque), 2)
        self.assertEqual(sum(s.n for s in sur_disque), 40)
        self.assertEqual(sur_disque[1].n, 1)

    def test_fichier_trie_une_seule_suite(self) -> None:
        t = self.trieur()
        self.alimenter(t, motif("trie", 100))
        sur_disque, _ = t.terminer(0)
        self.assertEqual(len(sur_disque), 1)
        self.assertEqual(sur_disque[0].n, 100)

    def test_rien_ecrit_si_tout_tient(self) -> None:
        t = self.trieur()
        self.alimenter(t, motif("inverse", 3))
        sur_disque, memoire = t.terminer(3)
        self.assertEqual(sur_disque, [])
        self.assertEqual(len(memoire), 3)
        self.assertFalse(self.session.cree)
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_reste_plus_grand_que_garder_max_ecrit(self) -> None:
        t = self.trieur()
        self.alimenter(t, motif("inverse", 3))
        sur_disque, memoire = t.terminer(2)
        self.assertEqual(memoire, [])
        self.assertEqual(sum(s.n for s in sur_disque), 3)
        self.assertTrue(self.session.cree)

    def test_debordement_ecrit_sur_disque_et_vide_la_memoire(self) -> None:
        t = self.trieur()
        self.alimenter(t, motif("permutation", 200))
        sur_disque, memoire = t.terminer(10 ** 6)
        self.assertEqual(memoire, [])
        self.assertTrue(sur_disque)
        self.assertEqual(sum(s.n for s in sur_disque), 200)
        self.assertTrue(self.session.cree)

    def test_tampon_borne(self) -> None:
        t = self.trieur(4)
        maxi = 0
        for e in motif("permutation", 200):
            t.ajouter(e)
            maxi = max(maxi, len(t._tampon))
        t.abandonner()
        self.assertLessEqual(maxi, 4)

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_abandonner_referme_le_fichier(self) -> None:
        avant = nb_fd()
        t = self.trieur()
        self.alimenter(t, motif("trie", 5))
        self.assertEqual(nb_fd(), avant + 1)
        t.abandonner()
        self.assertEqual(nb_fd(), avant)
        t.abandonner()
        self.assertEqual(nb_fd(), avant)

    def test_capacite_minimale(self) -> None:
        t = self.trieur(0)
        evenements = motif("inverse", 10)
        self.alimenter(t, evenements)
        sur_disque, memoire = t.terminer(0)
        self.assertEqual(list(fusionner(sur_disque, [memoire], self.session)),
                         sorted(evenements, key=cle_tri))


class TestFusionner(Base):
    def fusion(self, sources: List[Any], memoire: Optional[List[List[Ev]]] = None,
               **kw: Any) -> List[Ev]:
        return list(fusionner(sources, memoire or [], self.session, **kw))

    def test_aucune_source(self) -> None:
        self.assertEqual(self.fusion([]), [])
        self.assertFalse(self.session.cree)

    def test_sources_vides_ignorees(self) -> None:
        vide = self.suite([])
        self.assertEqual(self.fusion([vide], [[]]), [])

    def test_une_seule_suite(self) -> None:
        evenements = [ev(i, i) for i in range(5)]
        self.assertEqual(self.fusion([self.suite(evenements)]), evenements)

    def test_une_seule_liste(self) -> None:
        evenements = [ev(i, i) for i in range(5)]
        self.assertEqual(self.fusion([], [evenements]), evenements)

    def test_disjointes_sans_tas(self) -> None:
        a = [ev(i, i) for i in range(0, 3)]
        b = [ev(i, i) for i in range(10, 13)]
        c = [ev(i, i) for i in range(20, 23)]
        d = [ev(i, i) for i in range(30, 33)]
        with mock.patch.object(suites.heapq, "merge", wraps=heapq.merge) as espion:
            sortie = self.fusion([self.suite(c), self.suite(a)], [d, b])
        espion.assert_not_called()
        self.assertEqual(sortie, a + b + c + d)

    def test_chevauchement_utilise_le_tas(self) -> None:
        a = [ev(1, 1), ev(5, 2), ev(9, 3)]
        b = [ev(2, 4), ev(6, 5), ev(10, 6)]
        m = [ev(3, 7), ev(7, 8)]
        with mock.patch.object(suites.heapq, "merge", wraps=heapq.merge) as espion:
            sortie = self.fusion([self.suite(a), self.suite(b)], [m])
        self.assertTrue(espion.called)
        self.assertEqual(sortie, sorted(a + b + m, key=cle_tri))

    def test_fusion_par_passes(self) -> None:
        tous = []  # type: List[Ev]
        lots = []  # type: List[Suite]
        for k in range(5):
            evenements = [ev(i * 5 + k, k * 100 + i, fichier=k) for i in range(6)]
            tous.extend(evenements)
            lots.append(self.suite(evenements))
        chemins = [s.chemin for s in lots]
        with mock.patch.object(suites, "BLOC", 4):
            sortie = self.fusion(lots, fusion_max=2)
        self.assertEqual(sortie, sorted(tous, key=cle_tri))
        for c in chemins:
            self.assertFalse(os.path.exists(c), c)
        dossier = os.path.dirname(chemins[0])
        self.assertTrue(any(nom.startswith("fusion") for nom in os.listdir(dossier)))

    def test_meme_resultat_avec_ou_sans_passes(self) -> None:
        def construire() -> List[Suite]:
            return [self.suite([ev(i * 3 + k, k * 100 + i, fichier=k) for i in range(5)])
                    for k in range(4)]

        direct = self.fusion(construire(), fusion_max=64)
        par_passes = self.fusion(construire(), fusion_max=2)
        self.assertEqual(direct, par_passes)
        self.assertEqual(len(direct), 20)

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_abandon_ferme_les_lecteurs_avec_tas(self) -> None:
        a = self.suite([ev(i * 2, i) for i in range(6)])
        b = self.suite([ev(i * 2 + 1, 100 + i) for i in range(6)])
        avant = nb_fd()
        flux = fusionner([a, b], [], self.session)
        next(flux)
        self.assertEqual(nb_fd(), avant + 2)
        flux.close()
        self.assertEqual(nb_fd(), avant)

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_abandon_ferme_le_lecteur_en_concatenation(self) -> None:
        a = self.suite([ev(i, i) for i in range(6)])
        b = self.suite([ev(10 + i, 100 + i) for i in range(6)])
        avant = nb_fd()
        flux = fusionner([a, b], [], self.session)
        next(flux)
        self.assertEqual(nb_fd(), avant + 1)
        flux.close()
        self.assertEqual(nb_fd(), avant)

    @unittest.skipUnless(os.path.isdir(FD), "nécessite /proc/self/fd")
    def test_abandon_pendant_les_passes(self) -> None:
        lots = [self.suite([ev(i * 4 + k, k * 100 + i, fichier=k) for i in range(5)])
                for k in range(4)]
        avant = nb_fd()
        flux = fusionner(lots, [], self.session, fusion_max=2)
        next(flux)
        flux.close()
        self.assertEqual(nb_fd(), avant)

    def test_cles_de_types_meles_a_t_egal(self) -> None:
        a = [ev(5, 1, cle=("x",)), ev(5, 3, cle=(1.5,))]
        b = [ev(5, 2, cle=(7,)), ev(5, 4, cle=(None,), role=("r",))]
        c = [ev(5, 5, cle=(), role=2.0), ev(5, 6, cle=(2,), role="s")]
        sortie = self.fusion([self.suite(a), self.suite(b)], [c])
        self.assertEqual([e[2] for e in sortie], [1, 2, 3, 4, 5, 6])

    def test_trois_fichiers_qui_se_chevauchent(self) -> None:
        tous = []  # type: List[Ev]
        sur_disque = []  # type: List[Suite]
        memoires = []  # type: List[List[Ev]]
        plans = [(0, 100, 3, 30), (1, 105, 7, 3), (2, 50, 11, 30)]  # (fichier, départ, pas, n)
        for fichier, depart, pas, nb in plans:
            evenements = [ev(depart + (i * pas) % 40, i, fichier=fichier) for i in range(nb)]
            tous.extend(evenements)
            t = TrieurFichier(4, self.session, fichier)
            for e in evenements:
                t.ajouter(e)
            s, m = t.terminer(0 if fichier != 1 else 10)
            sur_disque.extend(s)
            if m:
                memoires.append(m)
        self.assertTrue(memoires)
        self.assertTrue(sur_disque)
        self.assertEqual(self.fusion(sur_disque, memoires), sorted(tous, key=cle_tri))

    def test_session_fermee_apres_exception(self) -> None:
        a = self.suite([ev(i * 2, i) for i in range(6)])
        b = self.suite([ev(i * 2 + 1, 100 + i) for i in range(6)])
        dossier = os.path.dirname(a.chemin)
        with open(b.chemin, "r+b") as f:
            f.write(b"XXXXXXXX")
        with self.assertRaises(ErreurTri):
            try:
                self.fusion([a, b])
            finally:
                self.session.fermer()
        self.assertFalse(os.path.exists(dossier))


if __name__ == "__main__":
    unittest.main()


class TestPurgeOrphelins(Base):
    """`purger_orphelins` ne supprime que ce qui est sûrement abandonné."""

    def dossier(self, nom: str = "analyseur-logs-abc", pid: Optional[str] = "999999\n123\n", hote: Optional[str] = None,
                age: float = 0.0) -> str:
        chemin = os.path.join(self.tmp.name, nom)
        os.mkdir(chemin)
        if pid is not None:
            with open(os.path.join(chemin, "pid"), "w", encoding="utf-8") as f:
                f.write(pid + (suites._hote() if hote is None else hote) + "\n")
        with open(os.path.join(chemin, "x-00001.suite"), "wb") as f:
            f.write(b"x")
        passe = os.stat(chemin).st_mtime - age
        os.utime(chemin, (passe, passe))
        return chemin

    def purger(self, vivant: bool = False, **kw: Any) -> Tuple[List[str], List[str]]:
        return purger_orphelins(self.tmp.name, vivant=lambda pid, debut: vivant, **kw)

    def test_processus_mort_supprime(self) -> None:
        chemin = self.dossier()
        self.assertEqual(self.purger(), ([chemin], []))
        self.assertFalse(os.path.exists(chemin))

    def test_processus_vivant_garde(self) -> None:
        chemin = self.dossier()
        self.assertEqual(self.purger(vivant=True), ([], []))
        self.assertTrue(os.path.isdir(chemin))

    def test_autre_hote_jamais_touche(self) -> None:
        chemin = self.dossier(hote="une-autre-machine")
        self.assertEqual(self.purger(), ([], []))
        self.assertTrue(os.path.isdir(chemin))

    def test_sans_pid_recent_garde_ancien_supprime(self) -> None:
        recent = self.dossier("analyseur-logs-r", pid=None)
        ancien = self.dossier("analyseur-logs-a", pid=None, age=2 * 86400)
        self.assertEqual(self.purger(), ([ancien], []))
        self.assertTrue(os.path.isdir(recent))

    def test_pid_illisible_traite_comme_absent(self) -> None:
        recent = self.dossier("analyseur-logs-r", pid="pas un nombre\n")
        ancien = self.dossier("analyseur-logs-a", pid="\n", age=2 * 86400)
        self.assertEqual(self.purger(), ([ancien], []))
        self.assertTrue(os.path.isdir(recent))

    def test_pid_nul_ou_negatif_traite_comme_abime(self) -> None:
        # os.kill(0, 0) réussit toujours : un tel pid ne doit pas rendre le dossier « vivant » pour toujours
        recent = self.dossier("analyseur-logs-r", pid="0\n\n")
        ancien = self.dossier("analyseur-logs-a", pid="-1\n\n", age=2 * 86400)
        self.assertEqual(self.purger(), ([ancien], []))
        self.assertTrue(os.path.isdir(recent))

    def test_age_reglable(self) -> None:
        chemin = self.dossier(pid=None, age=100)
        self.assertEqual(self.purger(age_sans_pid=50.0), ([chemin], []))

    def test_noms_liens_et_fichiers_ignores(self) -> None:
        autre = self.dossier("autre-dossier")
        cible = self.dossier("cible")
        lien = os.path.join(self.tmp.name, "analyseur-logs-lien")
        os.symlink(cible, lien)
        fichier = os.path.join(self.tmp.name, "analyseur-logs-fichier")
        with open(fichier, "w", encoding="utf-8"):
            pass
        self.assertEqual(self.purger(), ([], []))
        for chemin in (autre, cible, lien, fichier):
            self.assertTrue(os.path.lexists(chemin), chemin)

    def test_dossier_non_supprimable_liste(self) -> None:
        chemin = self.dossier()
        with mock.patch("analyseur_logs.suites.shutil.rmtree"):
            self.assertEqual(self.purger(), ([], [chemin]))

    def test_dossier_parent_absent(self) -> None:
        self.assertEqual(purger_orphelins(os.path.join(self.tmp.name, "absent")), ([], []))

    def test_session_courante_jamais_purgee(self) -> None:
        chemin = os.path.dirname(self.session.nouveau("x"))
        self.assertEqual(purger_orphelins(self.tmp.name), ([], []))   # vrai test de vivacité
        self.assertTrue(os.path.isdir(chemin))

    def test_preparer_ecrit_pid_existante_non(self) -> None:
        chemin = os.path.dirname(self.session.nouveau("x"))
        with open(os.path.join(chemin, "pid"), encoding="utf-8") as f:
            lignes = f.read().split("\n")
        self.assertEqual(lignes[0], str(os.getpid()))
        self.assertEqual(lignes[2], suites._hote())
        self.assertEqual(os.listdir(chemin).count("pid.tmp"), 0)
        autre = DossierSession.existante(os.path.join(self.tmp.name, "dossier-parent"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "dossier-parent", "pid")))
        self.assertTrue(autre.cree)

    def test_processus_vivant(self) -> None:
        self.assertTrue(processus_vivant(os.getpid(), None))
        self.assertTrue(processus_vivant(os.getpid(), suites._debut_processus(os.getpid())))
        self.assertFalse(processus_vivant(2 ** 22 + 12345, None))
        if suites._debut_processus(os.getpid()) is not None:
            self.assertFalse(processus_vivant(os.getpid(), -1))   # pid réutilisé : autre date de début


MONTAGES = """sysfs /sys sysfs rw,nosuid 0 0
/dev/sda1 / ext4 rw,relatime 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev 0 0
tmpfs /run tmpfs rw 0 0
//srv/partage /mnt/partage cifs rw,vers=3.0 0 0
C:\\134 /mnt/c drvfs rw 0 0
/dev/sdb1 /mnt/disque\\040externe ext4 rw 0 0
/dev/sdc1 /tmp/vrai-disque xfs rw 0 0
"""


class TestDiagnosticDossier(unittest.TestCase):
    def test_type_de_montage_le_plus_long_l_emporte(self) -> None:
        self.assertEqual(type_de_montage("/tmp/analyseur-logs-x", MONTAGES), "tmpfs")
        self.assertEqual(type_de_montage("/tmp/vrai-disque/a", MONTAGES), "xfs")      # montage imbriqué
        self.assertEqual(type_de_montage("/home/moi/tmp", MONTAGES), "ext4")
        self.assertEqual(type_de_montage("/mnt/partage/logs", MONTAGES), "cifs")
        self.assertEqual(type_de_montage("/mnt/c/Users", MONTAGES), "drvfs")
        self.assertEqual(type_de_montage("/mnt/disque externe/x", MONTAGES), "ext4")   # \040 = espace

    def test_prefixe_de_nom_n_est_pas_un_montage(self) -> None:
        self.assertEqual(type_de_montage("/tmpfoo/x", MONTAGES), "ext4")   # pas /tmp
        self.assertEqual(type_de_montage("/tmp", MONTAGES), "tmpfs")
        self.assertIsNone(type_de_montage("/x", "tmpfs /tmp tmpfs rw 0 0\n"))
        self.assertIsNone(type_de_montage("/tmp", ""))
        self.assertIsNone(type_de_montage("/tmp", "ligne trop courte\n\n"))

    def test_avertissements_selon_le_systeme(self) -> None:
        with mock.patch("analyseur_logs.suites.os.path.realpath", side_effect=lambda p: p):
            a = diagnostiquer_dossier("/tmp/s", MONTAGES, libre=10 << 30)
            self.assertEqual(len(a), 1)
            self.assertIn("en mémoire (tmpfs)", a[0])
            self.assertIn("--tmp-dir", a[0])
            a = diagnostiquer_dossier("/mnt/partage/s", MONTAGES, libre=10 << 30)
            self.assertEqual(len(a), 1)
            self.assertIn("partage réseau", a[0])
            self.assertIn("cifs", a[0])
            self.assertEqual(diagnostiquer_dossier("/home/x", MONTAGES, libre=10 << 30), [])

    def test_espace_libre_faible(self) -> None:
        with mock.patch("analyseur_logs.suites.os.path.realpath", side_effect=lambda p: p):
            a = diagnostiquer_dossier("/home/x", MONTAGES, libre=800 << 20)
            self.assertEqual(a, ["espace libre faible dans le dossier temporaire : 800 Mo"])
            self.assertEqual(diagnostiquer_dossier("/home/x", MONTAGES, libre=suites.ESPACE_LIBRE_MIN), [])

    def test_fuse_est_un_systeme_virtuel(self) -> None:
        with mock.patch("analyseur_logs.suites.os.path.realpath", side_effect=lambda p: p):
            a = diagnostiquer_dossier("/m/x", "sshfs /m fuse.sshfs rw 0 0\n", libre=10 << 30)
        self.assertEqual(len(a), 1)

    def test_lecture_impossible_est_silencieuse(self) -> None:
        with mock.patch("builtins.open", side_effect=OSError("pas de /proc")), \
                mock.patch("analyseur_logs.suites.shutil.disk_usage", side_effect=OSError("x")):
            self.assertEqual(diagnostiquer_dossier("/home/x"), [])

    def test_session_diagnostique_une_seule_fois_a_la_premiere_ecriture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session = DossierSession(tmp)
            appels = []  # type: List[str]
            with mock.patch("analyseur_logs.suites.diagnostiquer_dossier",
                            side_effect=lambda chemin: appels.append(chemin) or ["alerte"]):
                self.assertEqual(session.avertissements, [])
                session.preparer()
                self.assertEqual(appels, [])           # créer le dossier ne suffit pas
                session.nouveau("a")
                session.nouveau("b")
            self.assertEqual(len(appels), 1)
            self.assertEqual(session.avertissements, ["alerte"])
            session.fermer()


class TestProprieteTri(Base):
    """Propriété : quels que soient l'ordre, les égalités de date, la capacité et le découpage en fichiers,
    la fusion des suites donne exactement le tri de l'ensemble (graine fixe : déterministe)."""

    def evenements(self, hasard: random.Random, fichier: int, n: int, etendue: int) -> List[Ev]:
        # lineno unique par fichier : le préfixe (t, fichier, lineno, regle) est unique, comme dans l'outil
        return [ev(hasard.randrange(etendue), i + 1, fichier=fichier, cle=("k%d" % hasard.randrange(5),))
                for i in range(n)]

    def test_fusion_de_plusieurs_fichiers_egale_le_tri_global(self) -> None:
        for graine in range(25):
            hasard = random.Random(graine)
            nb_fichiers = hasard.randint(1, 4)
            capacite = hasard.choice([2, 3, 5, 17, 64])
            etendue = hasard.choice([1, 3, 50, 10_000])   # beaucoup d'égalités de date, ou presque aucune
            with self.subTest(graine=graine, fichiers=nb_fichiers, capacite=capacite, etendue=etendue):
                session = DossierSession(self.tmp.name)
                tous = []  # type: List[Ev]
                suites_disque = []  # type: List[Suite]
                memoires = []  # type: List[List[Ev]]
                for f in range(nb_fichiers):
                    evenements = self.evenements(hasard, f, hasard.randint(0, 120), etendue)
                    tous.extend(evenements)
                    trieur = TrieurFichier(capacite, session, f)
                    for e in evenements:
                        trieur.ajouter(e)
                    sur_disque, memoire = trieur.terminer(hasard.choice([0, 10, 10 ** 6]))
                    suites_disque.extend(sur_disque)
                    if memoire:
                        memoires.append(memoire)
                with mock.patch.object(suites, "BLOC", 4):
                    sortie = list(fusionner(suites_disque, memoires, session, hasard.choice([2, 3, 64])))
                self.assertEqual(sortie, sorted(tous, key=cle_tri))
                session.fermer()

    def test_aucun_fichier_temporaire_ne_survit_a_la_fusion_par_passes(self) -> None:
        hasard = random.Random(7)
        session = DossierSession(self.tmp.name)
        suites_disque = []  # type: List[Suite]
        tous = []  # type: List[Ev]
        for f in range(6):
            evenements = self.evenements(hasard, f, 40, 100)
            tous.extend(evenements)
            trieur = TrieurFichier(4, session, f)
            for e in evenements:
                trieur.ajouter(e)
            sur_disque, memoire = trieur.terminer(0)
            suites_disque.extend(sur_disque)
        self.assertEqual(list(fusionner(suites_disque, [], session, 2)), sorted(tous, key=cle_tri))
        self.assertIsNone(session.fermer())

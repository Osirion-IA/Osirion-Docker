"""Verrou des tâches périodiques (lot 7 du plan de sécurité).

Tests d'intégration : ils exigent un vrai PostgreSQL (DATABASE_URL) et ne
tournent que si OSIRION_TEST_PG=1 (CI, banc). Chaque instance d'ExclusiveTask
ouvre sa propre connexion : deux instances se comportent comme deux processus.
"""
import os
import unittest

from sqlalchemy import text

RUN = os.getenv("OSIRION_TEST_PG") == "1"


@unittest.skipUnless(RUN, "PostgreSQL de test requis (OSIRION_TEST_PG=1)")
class ExclusiveTaskTests(unittest.TestCase):
    def setUp(self):
        from app.services import task_lock
        self.tl = task_lock
        self.taches = []

    def tache(self, nom, **kw):
        t = self.tl.ExclusiveTask(nom, **kw)
        self.taches.append(t)
        return t

    def tearDown(self):
        for t in self.taches:
            t.release()

    def test_un_seul_processus_detient_la_tache(self):
        a, b = self.tache("test-unique"), self.tache("test-unique")
        self.assertTrue(a.held())
        self.assertFalse(b.held())
        # Le détenteur la garde d'un cycle à l'autre ; l'autre reste à l'écart.
        for _ in range(3):
            self.assertTrue(a.held())
            self.assertFalse(b.held())

    def test_la_mort_du_detenteur_libere_la_tache(self):
        a, b = self.tache("test-releve"), self.tache("test-releve")
        self.assertTrue(a.held())
        a.release()                     # = connexion fermée par la mort du processus
        self.assertTrue(b.held())
        self.assertFalse(a.held())

    def test_des_taches_differentes_ne_se_genent_pas(self):
        self.assertTrue(self.tache("test-x").held())
        self.assertTrue(self.tache("test-y").held())

    def test_connexion_coupee_le_verrou_est_repris(self):
        a = self.tache("test-coupure")
        self.assertTrue(a.held())
        pid = a._conn.execute(text("SELECT pg_backend_pid()")).scalar()
        with self.tl._lock_engine().connect() as admin:
            admin.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})
        # La connexion est morte : le prochain cycle le détecte et reprend le verrou.
        self.assertTrue(a.held())
        b = self.tache("test-coupure")
        self.assertFalse(b.held())

    def test_rechargement_a_la_prise_de_main(self):
        appels = []
        a = self.tache("test-recharge")
        b = self.tache("test-recharge", on_acquire=lambda: appels.append(1))
        self.assertTrue(a.held())
        self.assertFalse(b.held())
        self.assertEqual(appels, [])
        a.release()
        self.assertTrue(b.held())
        self.assertTrue(b.held())
        self.assertEqual(appels, [1], "rechargé une fois, à la prise de main seulement")

    def test_cle_stable(self):
        self.assertEqual(self.tl.lock_key("hik-sync"), self.tl.lock_key("hik-sync"))
        self.assertNotEqual(self.tl.lock_key("hik-sync"), self.tl.lock_key("retention"))


if __name__ == "__main__":
    unittest.main()

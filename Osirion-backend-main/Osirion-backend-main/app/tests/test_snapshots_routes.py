import os
import tempfile
import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from app.middleware.auth_middleware import get_current_active_user
from app.routes.snapshots_routes import capture

NOM = "0123456789abcdef0123456789abcdef.jpg"


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)
        os.makedirs("snapshots")
        with open(os.path.join("snapshots", NOM), "wb") as f:
            f.write(b"\xff\xd8\xff")
        self.user = SimpleNamespace(id=1, role="alerts")

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def test_capture_servie_en_cache_prive(self):
        rep = capture(NOM, _user=self.user)
        self.assertEqual(rep.media_type, "image/jpeg")
        self.assertEqual(rep.headers["cache-control"], "private, max-age=86400")

    def test_capture_absente(self):
        with self.assertRaises(HTTPException) as ctx:
            capture("ffffffffffffffffffffffffffffffff.jpg", _user=self.user)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_noms_refuses(self):
        for nom in ("../main.py", "x.jpg", NOM.upper(), NOM + ".py", "0123456789abcdef0123456789abcdef.gif"):
            with self.subTest(nom=nom), self.assertRaises(HTTPException) as ctx:
                capture(nom, _user=self.user)
            self.assertEqual(ctx.exception.status_code, 404)


class ApplicationTests(unittest.TestCase):
    def test_plus_aucun_dossier_statique_et_route_authentifiee(self):
        from app.main import app

        chemins = {getattr(r, "path", None): r for r in app.routes}
        for ancien in ("/uploads", "/cropped", "/snapshots"):
            self.assertNotIn(ancien, chemins)  # anciens montages StaticFiles
        route = chemins["/snapshots/{nom}"]
        dependances = [d.call for d in route.dependant.dependencies]
        self.assertIn(get_current_active_user, dependances)


if __name__ == "__main__":
    unittest.main()

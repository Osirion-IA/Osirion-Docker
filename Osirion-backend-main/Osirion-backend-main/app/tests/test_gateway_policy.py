import unittest
from datetime import timedelta

from jose import jwt

from app.config import settings
from app.services.gateway_policy import canonical_path, decide
from app.utils.auth_utils import create_access_token, create_refresh_token


def jeton(role: str) -> str:
    return create_access_token({"sub": "7", "email": "x@osirion.test", "role": role})


ADMIN, USER, VIEWER, ALERTS = (jeton(r) for r in ("admin", "user", "viewer", "alerts"))


class AuthentificationTests(unittest.TestCase):
    def test_sans_jeton(self):
        self.assertEqual(decide("core", "GET", "/api/cameras", None)[0], 401)

    def test_jeton_illisible(self):
        self.assertEqual(decide("core", "GET", "/api/cameras", "pas-un-jwt")[0], 401)

    def test_jeton_de_rafraichissement_refuse(self):
        refresh = create_refresh_token({"sub": "7"})
        self.assertEqual(decide("core", "GET", "/api/cameras", refresh)[0], 401)

    def test_jeton_expire(self):
        expire = create_access_token({"sub": "7", "role": "admin"}, expires_delta=timedelta(seconds=-5))
        self.assertEqual(decide("core", "GET", "/api/cameras", expire)[0], 401)

    def test_jeton_signe_par_une_autre_cle(self):
        faux = jwt.encode({"sub": "7", "role": "admin", "type": "access"},
                          settings.SECRET_KEY + "-autre", algorithm=settings.ALGORITHM)
        self.assertEqual(decide("core", "GET", "/api/cameras", faux)[0], 401)

    def test_renvoie_le_contenu_du_jeton(self):
        code, payload = decide("core", "GET", "/api/cameras", VIEWER)
        self.assertEqual(code, 204)
        self.assertEqual(payload["role"], "viewer")


class CoreTests(unittest.TestCase):
    CAS = [
        # (rôle, méthode, uri, code attendu)
        (VIEWER, "GET", "/socket.io/?EIO=4&transport=polling&t=abc", 204),
        (VIEWER, "POST", "/socket.io/?EIO=4&transport=polling&sid=xyz", 204),
        (VIEWER, "GET", "/socket.io/?EIO=4&transport=websocket&sid=xyz", 204),
        (VIEWER, "GET", "/api/cameras", 204),
        (VIEWER, "GET", "/api/cameras/health", 204),
        (VIEWER, "GET", "/api/staffing", 204),
        (VIEWER, "GET", "/api/stats", 204),
        (VIEWER, "GET", "/api/gpu", 204),
        (VIEWER, "get", "/api/cameras", 204),           # méthode normalisée
        (VIEWER, "POST", "/api/cameras/3/preview", 403),
        (VIEWER, "DELETE", "/api/cameras/3/preview", 403),
        (VIEWER, "GET", "/api/measure/status", 403),
        (VIEWER, "POST", "/api/cameras", 403),          # méthode non prévue
        (USER, "POST", "/api/cameras/3/preview", 204),
        (USER, "DELETE", "/api/cameras/3/preview", 204),
        (USER, "POST", "/api/measure/mark", 403),
        (ADMIN, "POST", "/api/cameras/3/preview", 204),
        (ADMIN, "GET", "/api/measure/status", 204),
        (ADMIN, "POST", "/api/measure/mark", 204),
        (ADMIN, "POST", "/api/measure/expect", 204),
        (ADMIN, "GET", "/", 403),                       # index de l'API : inutile au front
        (ADMIN, "GET", "/api/route-inconnue", 403),     # liste blanche, même pour l'admin
        (ALERTS, "GET", "/api/cameras", 403),           # écran de veille : ni Core ni vidéo
        (ALERTS, "GET", "/socket.io/?EIO=4&transport=polling", 403),
    ]

    def test_politique(self):
        for token, methode, uri, attendu in self.CAS:
            with self.subTest(methode=methode, uri=uri, role=decide("core", "GET", "/api/cameras", token)[1]["role"]):
                self.assertEqual(decide("core", methode, uri, token)[0], attendu)


class WebrtcTests(unittest.TestCase):
    CAS = [
        (VIEWER, "POST", "/cam12/whep", 204),
        (VIEWER, "PATCH", "/cam12/whep/0f1e2d3c-aaaa-4bbb-8ccc-123456789abc", 204),
        (VIEWER, "DELETE", "/cam12/whep/0f1e2d3c-aaaa-4bbb-8ccc-123456789abc", 204),
        (VIEWER, "GET", "/cam12/whep", 403),
        (VIEWER, "GET", "/cam12/", 403),                # page de lecture HTML de MediaMTX
        (VIEWER, "POST", "/preview12/whep", 403),
        (USER, "POST", "/preview12/whep", 204),
        (USER, "DELETE", "/preview12/whep/abc-123", 204),
        (ADMIN, "POST", "/preview12/whep", 204),
        # Publication WHIP : refusée à tous, administrateur compris.
        (VIEWER, "POST", "/cam12/whip", 403),
        (ADMIN, "POST", "/cam12/whip", 403),
        (ADMIN, "POST", "/nimporte-quoi/whip", 403),
        (ADMIN, "POST", "/nimporte-quoi/whep", 403),
        (ALERTS, "POST", "/cam12/whep", 403),
    ]

    def test_politique(self):
        for token, methode, uri, attendu in self.CAS:
            with self.subTest(methode=methode, uri=uri):
                self.assertEqual(decide("webrtc", methode, uri, token)[0], attendu)

    def test_service_inconnu(self):
        self.assertEqual(decide("hikcentral", "GET", "/api/cameras", ADMIN)[0], 403)


class CheminTests(unittest.TestCase):
    def test_decodage_unique_comme_le_service(self):
        # %70 = « p » : le service lira /preview, la politique aussi.
        self.assertEqual(decide("core", "POST", "/api/cameras/3/%70review", VIEWER)[0], 403)
        self.assertEqual(decide("core", "POST", "/api/cameras/3/%70review", USER)[0], 204)
        self.assertEqual(decide("webrtc", "POST", "/cam1/w%68ip", ADMIN)[0], 403)

    def test_chemins_non_canoniques_refuses(self):
        for uri in (
            "/api/cameras/../staffing",
            "/api/./cameras",
            "//api/cameras",
            "/api/cameras/%2e%2e/staffing",
            "/api/cameras/3/%2570review",       # double encodage
            "/api\\cameras",
            "/api/cameras%00",
            "api/cameras",
            "",
        ):
            with self.subTest(uri=uri):
                self.assertIsNone(canonical_path(uri))
                self.assertEqual(decide("core", "GET", uri, ADMIN)[0], 403)

    def test_requete_ignoree(self):
        self.assertEqual(canonical_path("/socket.io/?EIO=4&a=../../x"), "/socket.io/")

    def test_casse_respectee(self):
        self.assertEqual(decide("core", "GET", "/API/CAMERAS", VIEWER)[0], 403)


if __name__ == "__main__":
    unittest.main()

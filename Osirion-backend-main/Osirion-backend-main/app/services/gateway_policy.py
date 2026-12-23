"""Politique d'accès de la passerelle Caddy vers le Core et MediaMTX.

Caddy (`forward_auth`) appelle `GET /auth/gateway/{service}` avant de relayer une
requête `/core/*` (service « core ») ou `/webrtc/*` (service « webrtc »). Il
transmet les en-têtes d'origine, donc le cookie de session, et ajoute :

- `X-Forwarded-Method` : la méthode de la requête d'origine ;
- `X-Forwarded-Uri` : la requête telle qu'elle partira vers le service, préfixe
  `/core` ou `/webrtc` déjà retiré.

Principe : liste blanche. Tout ce qui n'est pas autorisé ci-dessous est refusé,
administrateur compris. Côté MediaMTX, seule la lecture WHEP passe : la
publication WHIP est refusée à tous, car MediaMTX voit Caddy comme 127.0.0.1 et
autorise la publication depuis cette adresse.

Le chemin est décodé une fois, comme le font Flask et MediaMTX avant de router.
Un chemin non canonique (`//`, `.`, `..`, `\\`, encodage résiduel, caractère de
contrôle) est refusé d'office : on ne raisonne jamais sur un chemin que le
service pourrait interpréter autrement.

Volontairement sans accès à la base : l'endpoint est appelé à chaque requête
Socket.IO en polling et à chaque négociation WHEP. Conséquence acceptée : un
compte désactivé garde l'accès jusqu'à l'expiration de son jeton d'accès.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import unquote

from jose import JWTError, jwt

from app.config import settings

ADMIN, USER, VIEWER = "admin", "user", "viewer"

# Le rôle « alerts » (écran de veille) n'apparaît nulle part : il n'utilise ni le
# Core ni la vidéo, et son jeton de rafraîchissement dure dix ans.
LECTURE = frozenset({ADMIN, USER, VIEWER})
# Mêmes rôles que `can_manage_cameras` : la prévisualisation sert à l'édition des zones.
GESTION = frozenset({ADMIN, USER})
ADMINISTRATION = frozenset({ADMIN})

_RULES = {
    "core": (
        # (méthodes, motif du chemin, rôles autorisés)
        (frozenset({"GET", "POST"}), re.compile(r"/socket\.io/"), LECTURE),
        (frozenset({"GET"}), re.compile(r"/api/cameras(/health)?"), LECTURE),
        (frozenset({"GET"}), re.compile(r"/api/(staffing|stats|gpu)"), LECTURE),
        (frozenset({"POST", "DELETE"}), re.compile(r"/api/cameras/\d+/preview"), GESTION),
        (frozenset({"GET"}), re.compile(r"/api/measure/status"), ADMINISTRATION),
        (frozenset({"POST"}), re.compile(r"/api/measure/(mark|expect)"), ADMINISTRATION),
    ),
    "webrtc": (
        # Négociation WHEP, puis mise à jour (PATCH) et fermeture (DELETE) de la session.
        (frozenset({"POST"}), re.compile(r"/cam\d+/whep"), LECTURE),
        (frozenset({"PATCH", "DELETE"}), re.compile(r"/cam\d+/whep/[A-Za-z0-9-]+"), LECTURE),
        (frozenset({"POST"}), re.compile(r"/preview\d+/whep"), GESTION),
        (frozenset({"PATCH", "DELETE"}), re.compile(r"/preview\d+/whep/[A-Za-z0-9-]+"), GESTION),
    ),
}

_NON_CANONIQUE = re.compile(r"//|/\.{1,2}(/|$)|\\|%|[\x00-\x1f\x7f]")


def canonical_path(uri: str) -> Optional[str]:
    """Chemin décodé de `uri` (sans la requête), ou None s'il n'est pas canonique."""
    if not uri:
        return None
    path = unquote(uri.split("?", 1)[0])
    if not path.startswith("/") or _NON_CANONIQUE.search(path):
        return None
    return path


def allowed_roles(service: str, method: str, path: str) -> frozenset:
    """Rôles autorisés pour cette requête ; vide = refusée à tous."""
    for methods, pattern, roles in _RULES.get(service, ()):
        if method in methods and pattern.fullmatch(path):
            return roles
    return frozenset()


def access_payload(token: Optional[str]) -> Optional[dict]:
    """Contenu d'un jeton d'ACCÈS valide (signature, expiration, type), sinon None."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    return payload if payload.get("type") == "access" else None


def decide(service: str, method: str, uri: str, token: Optional[str]) -> tuple[int, Optional[dict]]:
    """Décision pour une requête relayée : (204 | 401 | 403, contenu du jeton)."""
    payload = access_payload(token)
    if payload is None:
        return 401, None
    path = canonical_path(uri)
    if path is None:
        return 403, payload
    if payload.get("role") not in allowed_roles(service, (method or "").upper(), path):
        return 403, payload
    return 204, payload

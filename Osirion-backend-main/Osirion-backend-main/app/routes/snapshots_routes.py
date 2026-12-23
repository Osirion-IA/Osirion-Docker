"""Captures d'événements (snapshots/<uuid hex>.jpg), servies à une session valide.

Remplace l'ancien montage statique /snapshots, qui les servait sans contrôle.
Tous les rôles y ont droit, poste de veille compris : l'écran des alertes les
affiche. Le navigateur n'appelle jamais cette route directement : il passe par
la route Next /api/images, qui transmet son jeton en Bearer.
"""
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.middleware.auth_middleware import get_current_active_user
from app.models.users import User

router = APIRouter()

SNAPSHOT_DIR = Path("snapshots")
# Nom produit par saveImage_service : uuid4().hex + extension issue du type MIME.
NOM_CAPTURE = re.compile(r"[0-9a-f]{32}\.(jpg|jpeg|png|webp)")
TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


@router.get("/{nom}", include_in_schema=False)
def capture(nom: str, _user: User = Depends(get_current_active_user)):
    if not NOM_CAPTURE.fullmatch(nom):
        raise HTTPException(status_code=404, detail="Capture introuvable")
    chemin = SNAPSHOT_DIR / nom
    if not chemin.is_file():
        raise HTTPException(status_code=404, detail="Capture introuvable")
    return FileResponse(
        chemin,
        media_type=TYPES[nom.rsplit(".", 1)[1]],
        headers={"Cache-Control": "private, max-age=86400"},
    )

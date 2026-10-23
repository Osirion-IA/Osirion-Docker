import hmac
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlmodel import Session, select
from typing import Optional
from app.database import engine
from app.config import settings
from app.models.users import User, UserRole
from app.utils.auth_utils import decode_token, verify_token_type, is_account_locked
from datetime import datetime

# Schéma Bearer OPTIONNEL (auto_error=False) : une requête sans en-tête Bearer ne
# doit PAS être rejetée avant qu'on ait pu vérifier une éventuelle clé de service
# (X-API-Key). L'absence d'authentification est traitée explicitement plus bas.
security = HTTPBearer(auto_error=False)


def get_session():
    """Dépendance pour obtenir une session de base de données"""
    with Session(engine) as session:
        yield session


def _service_user() -> User:
    """Utilisateur SYNTHÉTIQUE (non persisté) représentant le Core, authentifié par
    CORE_API_KEY. Rôle ADMIN : service interne de confiance (lit caméras/zones,
    POST events). id=0 = sentinelle (aucun user réel n'a l'id 0 ; AuditLog.user_id
    est nullable et sans FK → aucune contrainte violée)."""
    return User(
        id=0, fullName="Service Core", email="core@service.local",
        role=UserRole.ADMIN.value, is_active=True, is_verified=True,
    )


# ─────────────────────────────────────────────
# DÉPENDANCE : RÉCUPÉRATION DE L'UTILISATEUR COURANT
# ─────────────────────────────────────────────

async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    session: Session = Depends(get_session)
) -> User:
    """
    Récupère l'utilisateur courant à partir de la clé de service (X-API-Key) OU
    du token JWT Bearer.

    Args:
        request: Requête entrante (lecture de l'en-tête X-API-Key)
        credentials: Credentials Bearer contenant le token (None si absent)
        session: Session de base de données

    Returns:
        Instance de l'utilisateur authentifié (ou de service)

    Raises:
        HTTPException: Si aucune auth valide n'est fournie
    """
    # ── Auth machine-à-machine : clé de service (Core) ──────────────────────────
    # Comparaison à temps constant. Si la clé matche → utilisateur de service, PAS
    # de JWT, donc jamais d'expiration ni de refresh côté Core.
    if settings.CORE_API_KEY:
        provided_key = request.headers.get("X-API-Key")
        if provided_key and hmac.compare_digest(provided_key, settings.CORE_API_KEY):
            return _service_user()

    # ── Auth utilisateur : JWT Bearer ───────────────────────────────────────────
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentification requise",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials

    # Décoder le token
    payload = decode_token(token)
    
    # Vérifier que c'est un access token
    verify_token_type(payload, "access")
    
    # Récupérer l'ID utilisateur
    user_id: int = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token invalide : utilisateur non trouvé",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Récupérer l'utilisateur en base
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Utilisateur non trouvé",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Vérifier que le compte est actif
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Compte désactivé"
        )
    
    # Vérifier que le compte n'est pas verrouillé
    if is_account_locked(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Compte verrouillé jusqu'à {user.locked_until.isoformat()}"
        )
    
    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """
    Récupère l'utilisateur courant et vérifie qu'il est actif.
    
    Args:
        current_user: Utilisateur authentifié
        
    Returns:
        Instance de l'utilisateur actif
        
    Raises:
        HTTPException: Si le compte n'est pas actif
    """
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Compte inactif"
        )
    return current_user


# ─────────────────────────────────────────────
# DÉPENDANCES : CONTRÔLE D'ACCÈS PAR RÔLE
# ─────────────────────────────────────────────

class RoleChecker:
    """Classe pour vérifier les rôles utilisateur"""
    
    def __init__(self, allowed_roles: list[UserRole]):
        self.allowed_roles = allowed_roles
    
    def __call__(self, user: User = Depends(get_current_active_user)) -> User:
        if user.role not in [role.value for role in self.allowed_roles]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Accès refusé. Rôles autorisés : {', '.join([r.value for r in self.allowed_roles])}"
            )
        return user


# Dépendances pré-configurées pour chaque rôle
require_admin = RoleChecker([UserRole.ADMIN])
require_user = RoleChecker([UserRole.ADMIN, UserRole.USER])
require_viewer = RoleChecker([UserRole.ADMIN, UserRole.USER, UserRole.VIEWER])
# Lecture du flux d'alertes, ouverte en plus au poste de veille. N'est posé QUE
# sur les endpoints de consultation des alertes : partout ailleurs, require_viewer
# continue de refuser le rôle ALERTS.
# Tri d'une alerte (acquitter / rejeter). Le poste de veille EST là pour ça :
# c'est son seul travail. Volontairement limité à ces deux gestes — il n'a ni
# `notify` (déclencher des envois d'email) ni `resolve-all` (action de masse).
# L'observateur, lui, reste en lecture seule : son rôle est de consulter.
require_alerts_triage = RoleChecker(
    [UserRole.ADMIN, UserRole.USER, UserRole.ALERTS]
)

require_alerts_feed = RoleChecker(
    [UserRole.ADMIN, UserRole.USER, UserRole.VIEWER, UserRole.ALERTS]
)


# ─────────────────────────────────────────────
# DÉPENDANCES : PERMISSIONS SPÉCIFIQUES
# ─────────────────────────────────────────────

async def can_modify_users(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """Vérifie si l'utilisateur peut modifier d'autres utilisateurs"""
    if current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seuls les administrateurs peuvent modifier les utilisateurs"
        )
    return current_user


async def can_delete_users(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """Vérifie si l'utilisateur peut supprimer d'autres utilisateurs"""
    if current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seuls les administrateurs peuvent supprimer les utilisateurs"
        )
    return current_user


async def can_manage_cameras(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """Vérifie si l'utilisateur peut gérer les caméras"""
    if current_user.role not in [UserRole.ADMIN.value, UserRole.USER.value]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission insuffisante pour gérer les caméras"
        )
    return current_user


async def can_add_people(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """Vérifie si l'utilisateur peut ajouter des personnes"""
    if current_user.role not in [UserRole.ADMIN.value, UserRole.USER.value]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission insuffisante pour ajouter des personnes"
        )
    return current_user
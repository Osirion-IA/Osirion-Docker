from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # DATABASE
    DATABASE_URL: str = "postgresql+psycopg2://postgres:password@db:5432/Osirion-AI"
    
    # JWT AUTHENTICATION
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # Poste de veille : écran mural, projeté en salle, que personne ne reconnecte.
    # Une session qui expire y fait disparaître la surveillance. Le rôle étant
    # confiné au seul flux d'alertes (le backend lui refuse tout le reste), la
    # contrepartie est acceptable — mais elle est réelle : quiconque accède
    # physiquement à cet écran accède au flux d'alertes, indéfiniment.
    ALERTS_REFRESH_TOKEN_EXPIRE_DAYS: int = 3650
    FERNET_KEY: str  # Doit être une clé Fernet valide

    # AUTH MACHINE-À-MACHINE (Core) — clé de service statique, SANS expiration.
    # Le Core (service interne) s'authentifie via l'en-tête X-API-Key au lieu d'un
    # JWT : plus de login/refresh/expiration → il ne se déconnecte jamais. Vide =
    # désactivé (le Core retombe alors sur l'auth JWT email/password classique).
    # À définir dans .env (secret long, généré aléatoirement). Réseau interne Docker.
    CORE_API_KEY: str = ""
    
    # SECURITY
    BCRYPT_ROUNDS: int = 12
    # Mode de déploiement, partagé avec le Core et le frontend (.env) :
    # « production » masque la documentation de l'API (/docs, /redoc, /openapi.json).
    OSIRION_ENV: str = "development"
    
    # CORS
    # Aucune origine par défaut : avec allow_credentials, « * » revient à
    # accepter n'importe quel site. Le navigateur ne joint de toute façon jamais
    # le backend directement (il passe par les routes /api du frontend).
    BACKEND_CORS_ORIGINS: list[str] = []

    # DECISION ENGINE — décalage horaire (heures) appliqué à l'évaluation des
    # plages horaires des règles (les timestamps sont en UTC). Ex. +1 pour l'heure
    # d'Europe centrale. 0 = plages interprétées en UTC.
    RULE_TZ_OFFSET_HOURS: int = 0

    # RATE LIMITING
    RATE_LIMIT_PER_MINUTE: str = "5/minute"  # pour les routes sensibles (login)
    RATE_LIMIT_GENERAL: str = "100/minute"   # pour les routes générales

    # NOTIFICATIONS D'ALERTE — déclenchées MANUELLEMENT par un utilisateur
    # (POST /alerts/{id}/notify), jamais en automatique. Tous optionnels : si non
    # renseignés, l'endpoint /notify renvoie une erreur claire (pas de crash).
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "osirion@localhost"
    SMTP_USE_TLS: bool = True
    ALERT_EMAIL_TO: str = ""        # destinataire(s) par défaut, séparés par des virgules
    ALERT_WEBHOOK_URL: str = ""     # webhook POST JSON (Slack/Teams/endpoint custom)

    # SOURCE DE FLUX HIKCENTRAL (OpenAPI Gateway Artemis, AK/SK) — optionnel.
    # Si renseigné, on peut synchroniser le catalogue de caméras (par groupe/area)
    # et résoudre des URLs RTSP standard (rtsp_s). Vide = connecteur désactivé.
    HIK_HOST: str = ""              # ex. https://137.74.118.35:443 (OpenAPI Gateway)
    HIK_APP_KEY: str = ""           # Integration Partner Key
    HIK_APP_SECRET: str = ""        # Integration Partner Secret
    HIK_USER_ID: str = ""           # Linked User du partner
    HIK_VERIFY_SSL: bool = False    # certif auto-signé → False en dev
    HIK_STREAM_TYPE: int = 1        # 0=main (HEVC 1440p), 1=sub (HEVC 360p, léger) → ingestion
    # Synchronisation périodique du catalogue (thread de fond). 0 = désactivée
    # (synchro manuelle seulement, via POST /hikcentral/sync).
    HIK_SYNC_INTERVAL_MINUTES: int = 15

    # ── Historique de connectivité caméra (poller backend → camera_status_event) ──
    # Le backend interroge la santé du Core et persiste les transitions d'état.
    CORE_URL: str = "http://core:5000"           # URL interne Docker du Core
    CAMERA_STATUS_POLL_SECONDS: int = 15
    CAMERA_STATUS_RECORDER_ENABLED: bool = True

    # ── Rétention automatique des événements et captures ─────────────────────
    # ~800 Mo de captures par jour observés en campagne : sans rotation, la
    # partition sature en quelques semaines et l'enregistrement des preuves
    # s'arrête sans prévenir. 0 = désactivée (purge manuelle seulement).
    # Désactivée par défaut : une politique destructive doit être activée après
    # archivage et validation explicite de la durée de conservation.
    RETENTION_DAYS: int = 0
    RETENTION_CHECK_HOURS: float = 24
    RETENTION_MIN_FREE_GB: float = 10   # sous ce seuil : log ERROR à chaque cycle

    # ── Reprise des notifications échouées ───────────────────────────────────
    # 55 alertes sur 574 perdues en campagne sur des coupures DNS de quelques
    # secondes, faute de nouvelle tentative. 0 = désactivée.
    NOTIFY_RETRY_SECONDS: int = 60

    # ── Péremption des alertes non triées ────────────────────────────────────
    # Une alerte `new` que personne ne traite y reste indéfiniment : au
    # 2026-10-23, 392 des 438 alertes « nouvelles » avaient plus de 24 h. Au-delà
    # de ce délai elles passent en résolues avec le verdict « expired » (rien
    # n'est supprimé). 0 → désactivé.
    ALERT_EXPIRE_HOURS: int = 24
    ALERT_EXPIRE_CHECK_MINUTES: float = 30

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

# Instance globale
settings = Settings()

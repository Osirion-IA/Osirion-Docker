"""
Exécution exclusive des tâches périodiques entre processus (verrou Postgres).

Les tâches de fond (synchro HikCentral, statut caméra, rétention, reprise des
notifications, péremption des alertes) tournent dans un fil du processus
FastAPI. Avec plusieurs workers uvicorn ou plusieurs répliques, chaque processus
les lancerait : double purge, doubles e-mails, transitions de statut en double.

Chaque tâche prend donc un verrou consultatif Postgres (`pg_try_advisory_lock`)
sur une connexion DÉDIÉE, et le GARDE tant que son processus vit : un seul
processus exécute la tâche, à son propre rythme. Les autres réessaient à chaque
cycle sans rien faire. Si le détenteur meurt, Postgres ferme sa connexion et
libère le verrou ; un autre processus le prend à son cycle suivant.

Pourquoi ne pas prendre le verrou à chaque cycle puis le rendre : deux processus
aux minuteries décalées l'obtiendraient tour à tour, et la tâche tournerait deux
fois par cycle.

Les connexions des verrous sont hors du pool des requêtes (NullPool) : une
connexion retenue en permanence ne prive jamais une requête HTTP d'une connexion.
"""
import hashlib
import logging
import threading
from typing import Callable, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from app.database import DATABASE_URL

logger = logging.getLogger(__name__)

_engine: Optional[Engine] = None
_engine_guard = threading.Lock()


def _lock_engine() -> Engine:
    global _engine
    with _engine_guard:
        if _engine is None:
            _engine = create_engine(
                DATABASE_URL, poolclass=NullPool, isolation_level="AUTOCOMMIT"
            )
        return _engine


def lock_key(name: str) -> int:
    """Clé bigint stable dérivée du nom de la tâche (identique dans tous les processus)."""
    digest = hashlib.blake2b(f"osirion:{name}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


class ExclusiveTask:
    """Verrou d'une tâche périodique. Un objet par tâche et par processus, utilisé
    par le seul fil de la tâche.

    À chaque cycle : `if verrou.held(): travailler()`.
    `on_acquire` est appelé quand ce processus prend la main (par exemple pour
    recharger un état gardé en mémoire, devenu obsolète pendant qu'un autre
    processus exécutait la tâche).
    """

    def __init__(self, name: str, on_acquire: Optional[Callable[[], None]] = None):
        self.name = name
        self.key = lock_key(name)
        self._on_acquire = on_acquire
        self._conn: Optional[Connection] = None

    def held(self) -> bool:
        """Vrai si ce processus détient le verrou (il le prend s'il est libre)."""
        if self._conn is not None:
            try:
                self._conn.execute(text("SELECT 1"))
                return True
            except Exception:  # noqa: BLE001 — base redémarrée, connexion coupée…
                logger.warning(
                    "[%s] connexion du verrou perdue : nouvelle tentative de prise.",
                    self.name,
                )
                self._close()
        try:
            conn = _lock_engine().connect()
        except Exception:  # noqa: BLE001 — base injoignable : on réessaiera
            logger.debug("[%s] base injoignable pour le verrou.", self.name, exc_info=True)
            return False
        try:
            obtained = bool(conn.execute(
                text("SELECT pg_try_advisory_lock(:k)"), {"k": self.key}
            ).scalar())
        except Exception:  # noqa: BLE001
            conn.close()
            logger.debug("[%s] prise du verrou en échec.", self.name, exc_info=True)
            return False
        if not obtained:
            conn.close()
            return False
        self._conn = conn
        logger.info("[%s] verrou obtenu : ce processus exécute la tâche.", self.name)
        if self._on_acquire is not None:
            try:
                self._on_acquire()
            except Exception:  # noqa: BLE001 — l'état sera reconstruit au fil de l'eau
                logger.warning("[%s] rechargement à la prise de main en échec.",
                               self.name, exc_info=True)
        return True

    def release(self) -> None:
        """Rend le verrou (arrêt propre ; utilisé par les tests)."""
        self._close()

    def _close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()   # fermer la session Postgres libère ses verrous
            except Exception:  # noqa: BLE001
                pass

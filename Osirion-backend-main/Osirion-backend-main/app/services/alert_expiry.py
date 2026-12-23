"""Péremption des alertes jamais triées (thread de fond).

Pourquoi. Le centre d'alertes n'a pas de fin de vie : une alerte créée reste
`new` indéfiniment si personne ne la traite. Relevé du 2026-10-23 sur le parc :
438 alertes `new`, âge MOYEN 90,9 h, la plus vieille 6,7 jours — 392 d'entre
elles avaient plus de 24 h. Autrement dit la file « nouvelles » n'était plus une
file d'attente mais un arriéré, et le poste de veille voyait un mur d'alertes
périmées dans lequel les quatorze alertes réellement récentes se noyaient.

Ce que ça fait. Toutes les ALERT_EXPIRE_CHECK_MINUTES, les alertes encore `new`
et antérieures à ALERT_EXPIRE_HOURS passent en `resolved` avec le verdict
`expired`. ALERT_EXPIRE_HOURS = 0 → désactivé.

Ce que ça ne fait PAS : supprimer. Ni la ligne, ni la capture. Une alerte périmée
reste consultable et reste comptée comme résolue ; `verdict='expired'` dit qu'elle
l'a été par forfait et non par un opérateur, ce qui évite de lire ce tri comme du
travail accompli. Une alerte ACQUITTÉE n'est jamais touchée : quelqu'un s'en
occupe, ce n'est pas à ce thread d'en décider.
"""
import logging
import threading
import time
from datetime import timedelta
from app.utils.time_utils import utcnow

from sqlmodel import Session, select

from app.config import settings
from app.database import engine
from app.models.alerts import Alert, ALERT_NEW, ALERT_RESOLVED, VERDICT_EXPIRED
from app.services.task_lock import ExclusiveTask

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()
_thread: threading.Thread | None = None


def is_running() -> bool:
    """Le thread de péremption est-il actif ?"""
    return _thread is not None and _thread.is_alive()


def expire_stale(session: Session, hours: int) -> int:
    """Périme les alertes `new` de plus de `hours` heures. Renvoie le compte.

    Extrait du thread pour être testable et réutilisable sans attendre un cycle.
    """
    if hours <= 0:
        return 0
    # `created_at` est stocké en UTC naïf (utcnow) : on compare donc à
    # utcnow, jamais à now() — un décalage de fuseau périmerait ici des alertes
    # fraîches, ou n'en périmerait aucune.
    cutoff = utcnow() - timedelta(hours=hours)
    perimees = session.exec(
        select(Alert).where(Alert.status == ALERT_NEW, Alert.created_at < cutoff)
    ).all()
    for a in perimees:
        a.status = ALERT_RESOLVED
        a.verdict = VERDICT_EXPIRED
        session.add(a)
    if perimees:
        session.commit()
    return len(perimees)


# Un seul processus fait expirer les alertes (cf. task_lock).
_verrou = ExclusiveTask("alert-expiry")


def _loop(interval_s: int, hours: int) -> None:
    time.sleep(min(interval_s, 90))  # laisse le backend finir de démarrer
    while True:
        try:
            if not _verrou.held():
                time.sleep(interval_s)
                continue
            with Session(engine) as session:
                n = expire_stale(session, hours)
            if n:
                logger.info(
                    "[alert-expiry] %d alerte(s) périmée(s) : jamais triées après "
                    "%d h, passées en résolues (verdict « expired »).", n, hours,
                )
        except Exception:  # noqa: BLE001 — jamais fatal pour le thread
            logger.warning(
                "[alert-expiry] cycle en échec (réessai au prochain).", exc_info=True
            )
        time.sleep(interval_s)


def start_alert_expiry() -> None:
    """Démarre (une seule fois par processus) le thread de péremption."""
    global _started, _thread
    hours = int(getattr(settings, "ALERT_EXPIRE_HOURS", 0) or 0)
    if hours <= 0:
        logger.info("[alert-expiry] désactivée (ALERT_EXPIRE_HOURS=0).")
        return
    minutes = float(getattr(settings, "ALERT_EXPIRE_CHECK_MINUTES", 30) or 30)
    with _start_lock:
        if _started:
            return
        _started = True
        _thread = threading.Thread(
            target=_loop, args=(int(minutes * 60), hours),
            daemon=True, name="alert-expiry",
        )
        _thread.start()
    logger.info(
        "[alert-expiry] active : péremption des alertes non triées après %d h, "
        "contrôle toutes les %.0f min.", hours, minutes,
    )

# services/hik_stream_resolver.py
"""
Résolution des URLs de flux HikCentral pour les caméras du catalogue.

Les caméras `source_type="hikcentral"` n'ont PAS de rtsp_url stockée : leur URL
RTSP standard (rtsp_s) est résolue À LA DEMANDE par le backend (qui seul détient
les credentials AK/SK HikCentral). Le Core la récupère via
`GET /hikcentral/stream-url?cam=<id>` avant de (re)créer le relais MediaMTX.

Le cache TTL vit CÔTÉ BACKEND (voir hikcentral_connector.resolve_stream_url) :
HikCentral n'est donc pas sollicité à chaque cycle de supervision, même si le Core
appelle cet endpoint à chaque réconciliation. Best-effort : toute erreur renvoie
None (la caméra est simplement ignorée ce cycle-ci, réessayée au suivant).

DISJONCTEUR PARTAGÉ (campagne d'observation d'août 2026)
--------------------------------------------------------
La passerelle HikCentral a renvoyé 44 902 fois `HTTP 502` en sept jours. Or le
Core, voyant ses caméras en difficulté, redemandait une URL avec `refresh=True`
— ce qui CONTOURNE le cache de 240 s du backend. Quinze caméras en difficulté
simultanée, une supervision toutes les 15 s : la passerelle déjà saturée recevait
un flot de demandes forcées. Le mécanisme d'auto-guérison ALIMENTAIT la panne.

D'où ce disjoncteur, volontairement PARTAGÉ par toutes les caméras (et non par
caméra) : la panne observée est celle d'une dépendance commune, pas d'un appareil.
Au-delà de `HIK_RESOLVE_FAIL_THRESHOLD` échecs consécutifs, les résolutions sont
suspendues pendant un délai qui double à chaque échec supplémentaire, plafonné.
Le disjoncteur se réarme dès la première résolution réussie.

DEUX PANNES À NE PAS CONFONDRE (incident du 2026-10-26)
-------------------------------------------------------
Le disjoncteur partagé ci-dessus traitait TOUT échec comme une panne de la
passerelle. Or HikCentral répond aussi, en pleine santé, « code 129 : The
resource is offline » pour une caméra débranchée. Trois caméras hors ligne
(24, 89, 104) ont ainsi suffi à ouvrir le disjoncteur en permanence — seuil de
3 échecs, backoff plafonné à 300 s, rouvert à chaque tentative — et à priver de
résolution les DOUZE caméras saines. Sans URL, `sync_paths` a supprimé les 128
chemins MediaMTX, les captures sont mortes, et la détection s'est arrêtée
26 heures durant. Trois caméras en panne en ont aveuglé douze.

On classe donc désormais l'échec :

  • la passerelle ne répond pas (réseau, délai dépassé, 5xx sans corps
    HikCentral) → panne de DÉPENDANCE COMMUNE → disjoncteur partagé, inchangé ;
  • la passerelle répond `→ code N : msg` avec N dans `HIK_DEVICE_ERROR_CODES`
    → panne d'un APPAREIL → suspension de CETTE caméra seule.

La liste est volontairement restrictive (129 par défaut) : un code inconnu, ou
une erreur d'authentification qui toucherait tout le parc, continue d'alimenter
le disjoncteur partagé. Élargir cette liste à tort ramènerait le martèlement de
passerelle que ce module a été écrit pour éviter.
"""
import os
import re
import threading
import time
from typing import Dict, Optional

from utils.api_client import request_with_auth
from utils.logger import get_logger

logger = get_logger(__name__)

# Échecs consécutifs (toutes caméras confondues) avant d'ouvrir le disjoncteur.
_FAIL_THRESHOLD = int(os.getenv("HIK_RESOLVE_FAIL_THRESHOLD", "3"))
# Délai de suspension initial, puis doublé à chaque échec, plafonné.
_BACKOFF_BASE = float(os.getenv("HIK_RESOLVE_BACKOFF_BASE", "30"))
_BACKOFF_MAX = float(os.getenv("HIK_RESOLVE_BACKOFF_MAX", "300"))

# Codes d'erreur HikCentral imputables à UN appareil, pas à la passerelle.
# 129 = « The resource is offline » (caméra débranchée, NVR éteint…).
_DEVICE_ERROR_CODES = {
    c.strip() for c in os.getenv("HIK_DEVICE_ERROR_CODES", "129").split(",") if c.strip()
}
# Le backend formate les erreurs métier HikCentral en « … → code N : msg »
# (cf. hikcentral_connector.HikCentralError). La présence de ce motif PROUVE que
# la passerelle a répondu : ce n'est donc pas une panne de dépendance.
_CODE_RE = re.compile(r"→\s*code\s+(\d+)")

_lock = threading.Lock()
_consecutive_failures = 0
_open_until = 0.0          # monotonic ; 0 = disjoncteur fermé
_total_ok = 0
_total_fail = 0
_suppressed = 0            # appels court-circuités (jamais partis vers le backend)
# Suspensions PAR CAMÉRA (panne d'appareil) — indépendantes du disjoncteur partagé.
_cam_open_until: Dict[int, float] = {}
_cam_failures: Dict[int, int] = {}


def resolver_health() -> dict:
    """Instantané du disjoncteur — publié dans les métriques système.

    Permet de distinguer, depuis `metrics.jsonl` seul, une panne de la PASSERELLE
    (breaker_open=True, échecs qui grimpent) d'une panne d'une caméra isolée.
    """
    with _lock:
        remaining = max(0.0, _open_until - time.monotonic())
        return {
            "hik_resolve_ok": _total_ok,
            "hik_resolve_fail": _total_fail,
            "hik_resolve_suppressed": _suppressed,
            "hik_backoff_open": remaining > 0,
            "hik_backoff_remaining_s": round(remaining, 1),
            "hik_consecutive_failures": _consecutive_failures,
            # Caméras écartées individuellement (appareil hors ligne). Les voir
            # ici évite de relire une panne d'appareil comme une panne de
            # passerelle — la confusion qui a causé l'incident du 2026-10-26.
            "hik_cameras_suspended": sum(
                1 for until in _cam_open_until.values() if until > time.monotonic()
            ),
        }


def _note_success(cam_id: Optional[int] = None) -> None:
    """Réarme le disjoncteur : une seule réussite suffit.

    Lève aussi la suspension propre à cette caméra : une caméra qui répond de
    nouveau n'a aucune raison de rester écartée jusqu'à la fin de son backoff.
    """
    global _consecutive_failures, _open_until, _total_ok
    with _lock:
        was_open = _open_until > time.monotonic()
        _consecutive_failures = 0
        _open_until = 0.0
        _total_ok += 1
        if cam_id is not None:
            _cam_open_until.pop(cam_id, None)
            _cam_failures.pop(cam_id, None)
    if was_open:
        logger.info(
            "Passerelle HikCentral de nouveau joignable — disjoncteur refermé, "
            "résolutions d'URL reprises."
        )


def _note_failure() -> None:
    """Compte l'échec et, au-delà du seuil, ouvre le disjoncteur avec backoff."""
    global _consecutive_failures, _open_until, _total_fail
    with _lock:
        _consecutive_failures += 1
        _total_fail += 1
        if _consecutive_failures < _FAIL_THRESHOLD:
            return
        # Exposant borné : évite tout débordement après de très nombreux échecs.
        exp = min(_consecutive_failures - _FAIL_THRESHOLD, 16)
        delay = min(_BACKOFF_BASE * (2 ** exp), _BACKOFF_MAX)
        _open_until = time.monotonic() + delay
        failures = _consecutive_failures
    logger.error(
        f"Passerelle HikCentral injoignable ({failures} échecs consécutifs) — "
        f"résolutions d'URL suspendues {delay:.0f}s pour ne pas aggraver la panne.",
        extra={"consecutive_failures": failures, "backoff_s": delay},
    )


def _is_device_error(body: str) -> Optional[str]:
    """Code HikCentral imputable à l'appareil, ou None.

    Un corps contenant « → code N : … » prouve que la passerelle a RÉPONDU ;
    seul l'appareil est en cause si N figure dans la liste. Tout le reste (y
    compris un code inconnu) reste traité comme une panne de dépendance.
    """
    m = _CODE_RE.search(body or "")
    if not m:
        return None
    return m.group(1) if m.group(1) in _DEVICE_ERROR_CODES else None


def _note_device_failure(cam_id: int, code: str) -> None:
    """Écarte CETTE caméra, sans toucher au disjoncteur partagé."""
    global _total_fail
    with _lock:
        _total_fail += 1
        n = _cam_failures.get(cam_id, 0) + 1
        _cam_failures[cam_id] = n
        exp = min(max(n - 1, 0), 16)
        delay = min(_BACKOFF_BASE * (2 ** exp), _BACKOFF_MAX)
        _cam_open_until[cam_id] = time.monotonic() + delay
        premier = n == 1
    # Seul le premier échec est journalisé en WARNING : une caméra débranchée
    # pendant des jours ne doit pas produire un journal illisible (43 493 lignes
    # d'erreur en 24 h lors de l'incident du 2026-10-26).
    msg = (
        f"Caméra {cam_id} déclarée hors ligne par HikCentral (code {code}) — "
        f"écartée {delay:.0f}s. Les autres caméras ne sont PAS affectées."
    )
    if premier:
        logger.warning(msg)
    else:
        logger.debug(msg)


def _camera_blocked(cam_id: int) -> bool:
    """Cette caméra est-elle dans sa fenêtre de suspension individuelle ?"""
    global _suppressed
    with _lock:
        until = _cam_open_until.get(cam_id, 0.0)
        if until <= time.monotonic():
            return False
        _suppressed += 1
        return True


def _breaker_blocks() -> bool:
    """Le disjoncteur est-il ouvert ? Incrémente le compteur de suppressions."""
    global _suppressed
    with _lock:
        if _open_until <= time.monotonic():
            return False
        _suppressed += 1
        return True


def _degraded() -> bool:
    """Des échecs récents ? Alors on NE FORCE PLUS le rafraîchissement.

    Contourner le cache backend pendant que la passerelle est en difficulté, c'est
    exactement ce qui transformait un incident en panne totale. Mieux vaut servir
    une URL de cache peut-être périmée que marteler une passerelle en 502.
    """
    with _lock:
        return _consecutive_failures > 0


def resolve_stream_url(cam_id: int, refresh: bool = False) -> Optional[str]:
    """URL RTSP standard fraîche pour une caméra HikCentral, ou None si indisponible."""
    # Suspension PROPRE à cette caméra d'abord : une caméra débranchée ne doit
    # ni être retentée en boucle, ni compter pour le disjoncteur partagé.
    if _camera_blocked(cam_id):
        logger.debug(f"Caméra {cam_id} écartée (hors ligne côté HikCentral).")
        return None

    if _breaker_blocks():
        logger.debug(
            f"Résolution URL HikCentral caméra {cam_id} court-circuitée "
            "(disjoncteur ouvert)."
        )
        return None

    # Le rafraîchissement forcé est neutralisé dès le premier échec : il ne
    # reprend qu'une fois la passerelle démontrée joignable.
    if refresh and _degraded():
        refresh = False

    try:
        # request_with_auth gère la ré-authentification/retry sur 401 (cf. api_client).
        resp = request_with_auth(
            "GET", "/hikcentral/stream-url",
            params={"cam": cam_id, "refresh": str(bool(refresh)).lower()},
            timeout=30,  # 1re résolution HikCentral parfois lente (démarrage SMS)
        )
        if resp.status_code != 200:
            # Panne d'APPAREIL ou panne de DÉPENDANCE ? La réponse le dit.
            code = _is_device_error(resp.text)
            if code:
                _note_device_failure(cam_id, code)
                return None
            logger.warning(
                f"Résolution URL HikCentral caméra {cam_id} : HTTP {resp.status_code} "
                f"({resp.text[:200]})"
            )
            _note_failure()
            return None
        url = resp.json().get("url")
        if not url:
            logger.warning(f"Résolution URL HikCentral caméra {cam_id} : réponse sans url.")
            _note_failure()
            return None
        _note_success(cam_id)
        return url
    except Exception as e:  # noqa: BLE001 — best-effort, jamais bloquant
        logger.warning(f"Résolution URL HikCentral caméra {cam_id} échouée : {e}")
        _note_failure()
        return None

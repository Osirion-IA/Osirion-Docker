"""
utils/monitoring.py — Logs structurés du pipeline vidéo (filtre anti-flou).

Usage :
    from utils.monitoring import emit_blur_metric

Chaque fonction émet un log INFO structuré JSON que les outils d'agrégation
(ELK, Loki, Datadog, Grafana) peuvent parser et indexer directement, et le
recopie dans le journal de mesure quand celui-ci est activé.
(Les métriques de reconnaissance faciale ArcFace ont été retirées avec le module.)
"""

import json
import time
import logging

from utils.measurement import get_measurement

_monitor_logger = logging.getLogger("osirion.monitoring")


def _emit(event: str, payload: dict) -> None:
    """Émet un log structuré JSON (console) ET dans le journal de mesure.

    Le journal de mesure (metrics.jsonl) est la source dépouillée hors-ligne pour
    les tableaux du chapitre 4 ; la sortie console reste compatible ELK/Loki.
    """
    record = {
        "ts": time.time(),
        "event": event,
        **payload
    }
    _monitor_logger.info(json.dumps(record, ensure_ascii=False))
    try:
        get_measurement().emit(event, **payload)
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────
# Métriques du filtre qualité frame (blur)
# ─────────────────────────────────────────────────────────────

def emit_blur_metric(
    camera_id: int,
    camera_name: str,
    sharpness: float,
    threshold: float,
    total_skipped: int,
) -> None:
    """
    Émettre à chaque frame rejetée pour flou (cadence réduite par l'appelant).

    Alertes à configurer :
      total_skipped > 100 en 60s → caméra vibrante ou bougée → vérifier montage
    """
    _emit("blur_rejection", {
        "camera_id": camera_id,
        "camera_name": camera_name,
        "laplacian_variance": round(sharpness, 2),
        "blur_threshold": threshold,
        "total_frames_skipped": total_skipped,
    })

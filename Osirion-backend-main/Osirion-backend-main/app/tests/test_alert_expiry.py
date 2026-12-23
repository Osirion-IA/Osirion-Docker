import unittest
from datetime import timedelta
from app.utils.time_utils import utcnow

from sqlmodel import Session, SQLModel, create_engine

from app.models.alerts import (
    Alert, ALERT_NEW, ALERT_ACKNOWLEDGED, ALERT_RESOLVED, VERDICT_EXPIRED,
)
# Les modèles s'enchaînent par clés étrangères (alert → event → camera → régime
# horaire), et SQLModel.metadata.create_all échoue dès qu'un maillon n'est pas
# enregistré. On charge donc TOUTE la famille de modèles : énumérer les quelques
# modules nécessaires marcherait aujourd'hui et casserait au prochain modèle
# ajouté. Sans cela, ce fichier passe en suite complète (un autre module importe
# ce qu'il faut) mais échoue lancé seul — un test doit tenir debout isolément.
import importlib
import pkgutil

import app.models

for _module in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_module.name}")
from app.services.alert_expiry import expire_stale


def _session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    return Session(engine)


def _alerte(session, *, age_h, status=ALERT_NEW):
    a = Alert(
        kind="queue", label="Saturation de file", status=status,
        created_at=utcnow() - timedelta(hours=age_h),
    )
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


class AlertExpiryTests(unittest.TestCase):
    def test_une_alerte_non_triee_trop_vieille_est_perimee(self):
        with _session() as s:
            a = _alerte(s, age_h=30)
            self.assertEqual(expire_stale(s, 24), 1)
            s.refresh(a)
            self.assertEqual(a.status, ALERT_RESOLVED)
            self.assertEqual(a.verdict, VERDICT_EXPIRED)

    def test_une_alerte_recente_est_intacte(self):
        with _session() as s:
            a = _alerte(s, age_h=2)
            self.assertEqual(expire_stale(s, 24), 0)
            s.refresh(a)
            self.assertEqual(a.status, ALERT_NEW)
            self.assertIsNone(a.verdict)

    def test_une_alerte_acquittee_nest_jamais_perimee(self):
        """Quelqu'un s'en occupe : la péremption ne vise que le NON traité."""
        with _session() as s:
            a = _alerte(s, age_h=200, status=ALERT_ACKNOWLEDGED)
            self.assertEqual(expire_stale(s, 24), 0)
            s.refresh(a)
            self.assertEqual(a.status, ALERT_ACKNOWLEDGED)

    def test_zero_heure_desactive_la_peremption(self):
        """ALERT_EXPIRE_HOURS=0 doit être un no-op, pas « tout périmer »."""
        with _session() as s:
            a = _alerte(s, age_h=5000)
            self.assertEqual(expire_stale(s, 0), 0)
            s.refresh(a)
            self.assertEqual(a.status, ALERT_NEW)


if __name__ == "__main__":
    unittest.main()

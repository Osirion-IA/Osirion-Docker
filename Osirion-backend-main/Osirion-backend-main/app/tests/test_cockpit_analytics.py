"""Non-régression du lot 8 : les blocs du Cockpit (summary, occupancy,
queue_performance) et l'affluence des files (queue_affluence) lisent des champs
extraits par la base au lieu d'objets `Event` complets. Les chiffres doivent
rester exactement ceux d'avant : les valeurs attendues ci-dessous sont
calculées à la main sur un jeu fixe."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from sqlmodel import Session, SQLModel, create_engine

from app.models.camera_groups import CameraGroup
from app.models.cameras import Camera, CameraGroupLink
from app.models.events import (
    Event,
    EVENT_CROWD_DETECTED,
    EVENT_LINE_CROSSED,
    EVENT_ZONE_DWELL,
    EVENT_ZONE_OCCUPANCY_CHANGED,
)
from app.models.work_schedule import WorkSchedule  # noqa: F401 (clé étrangère de Zone)
from app.models.zones import Zone, ZONE_QUEUE
from app.routes import analytics_routes as a

NOW = datetime(2026, 12, 23, 15, 0, 0)
CARRE = [[0, 0], [1, 0], [1, 1], [0, 1]]


def _ev(camera_id, event_type, at, **meta):
    return Event(camera_id=camera_id, event_type=event_type, timestamp=at, meta=meta or None)


class CockpitAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(self.engine)
        with Session(self.engine) as s:
            nord = CameraGroup(name="Agence Nord")
            s.add(nord)
            s.add(Camera(id=1, cam_name="Guichets"))
            s.add(Camera(id=2, cam_name="Hall"))
            s.commit()
            s.add(CameraGroupLink(camera_id=1, group_id=nord.id))
            s.add(Zone(id=1, camera_id=1, name="File A", kind=ZONE_QUEUE, polygon=CARRE))
            s.add(Zone(id=2, camera_id=2, name="File B", kind=ZONE_QUEUE, polygon=CARRE))
            s.add(Zone(id=3, camera_id=1, name="Salle", polygon=CARRE))
            h = lambda n: NOW - timedelta(hours=n)  # noqa: E731
            s.add_all([
                # Passages : 2 entrées et 1 sortie aujourd'hui, 1 entrée hier (hors jour).
                _ev(1, EVENT_LINE_CROSSED, h(7), direction="in"),
                _ev(1, EVENT_LINE_CROSSED, h(6), direction="in"),
                _ev(1, EVENT_LINE_CROSSED, h(5), direction="out"),
                _ev(1, EVENT_LINE_CROSSED, h(20), direction="in"),
                # Attroupements : 2 aujourd'hui (caméra 1), 1 hier (caméra 2).
                _ev(1, EVENT_CROWD_DETECTED, h(4), zone_id=3, count=6),
                _ev(1, EVENT_CROWD_DETECTED, h(3.5), zone_id=3, count=7),
                _ev(2, EVENT_CROWD_DETECTED, h(20), zone_id=2, count=8),
                # Occupation : la valeur à 30 h sort de la fenêtre de 24 h.
                _ev(1, EVENT_ZONE_OCCUPANCY_CHANGED, h(30), zone_id=1, zone_name="File A", count=9),
                _ev(1, EVENT_ZONE_OCCUPANCY_CHANGED, h(3), zone_id=1, zone_name="File A", count=2),
                _ev(1, EVENT_ZONE_OCCUPANCY_CHANGED, h(2), zone_id=3, zone_name="Salle", count=1),
                _ev(1, EVENT_ZONE_OCCUPANCY_CHANGED, h(1), zone_id=1, zone_name="File A", count=4),
                _ev(2, EVENT_ZONE_OCCUPANCY_CHANGED, h(0.5), zone_id=2, zone_name="File B", count=5),
                # Attentes : 30 s hier soir (dans les 24 h, pas « aujourd'hui »),
                # puis 120, 400 et 60,5 s aujourd'hui ; 1000 s hors file (zone 3).
                _ev(1, EVENT_ZONE_DWELL, h(20), zone_id=1, zone_name="File A", dwell_s=30),
                _ev(1, EVENT_ZONE_DWELL, h(6.5), zone_id=1, zone_name="File A", dwell_s=120.0),
                _ev(1, EVENT_ZONE_DWELL, h(5), zone_id=3, zone_name="Salle", dwell_s=1000),
                _ev(1, EVENT_ZONE_DWELL, h(3), zone_id=1, zone_name="File A", dwell_s=400.0),
                _ev(2, EVENT_ZONE_DWELL, h(2), zone_id=2, zone_name="File B", dwell_s=60.5),
            ])
            s.commit()
            self.nord_id = nord.id
        patcher = mock.patch.object(a, "utcnow", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _appel(self, endpoint, **kwargs):
        # `__wrapped__` : la fonction d'origine, sans le cache de réponse.
        with Session(self.engine) as s:
            return endpoint.__wrapped__(_user=None, session=s, **kwargs)

    def test_resume_du_jour(self):
        self.assertEqual(self._appel(a.summary, camera_id=None, group_id=None), {
            "entries_today": 2,
            "exits_today": 1,
            "present_now_estimate": 10,
            "present_source": "occupancy",
            "present_flow_estimate": 1,
            "current_occupancy": 10,
            "crowd_alerts_today": 2,
            "avg_wait_s": 193.5,
        })

    def test_resume_limite_a_une_agence(self):
        r = self._appel(a.summary, camera_id=None, group_id=self.nord_id)
        self.assertEqual((r["current_occupancy"], r["crowd_alerts_today"], r["avg_wait_s"]),
                         (5, 2, 260.0))

    def test_occupation_derniere_valeur_par_zone(self):
        self.assertEqual(self._appel(a.occupancy, hours=24, zone_id=None, camera_id=None,
                                     group_id=None), {"zones": [
            {"zone_id": 1, "zone_name": "File A", "count": 4, "t": "2026-12-23T14:00:00"},
            {"zone_id": 3, "zone_name": "Salle", "count": 1, "t": "2026-12-23T13:00:00"},
            {"zone_id": 2, "zone_name": "File B", "count": 5, "t": "2026-12-23T14:30:00"},
        ]})

    def test_occupation_d_une_zone_ponderee_par_la_duree(self):
        r = self._appel(a.occupancy, hours=24, zone_id=1, camera_id=None, group_id=None)
        self.assertEqual(r["series"], [{"t": "2026-12-23T12:00:00", "count": 2},
                                       {"t": "2026-12-23T14:00:00", "count": 4}])
        # 2 personnes pendant 2 h puis 4 pendant 1 h → 8/3.
        self.assertEqual((r["avg"], r["max"], r["current"]), (2.67, 4, 4))

    def test_performance_des_files(self):
        r = self._appel(a.queue_performance, days=1, group_id=None, camera_id=None,
                        wait_threshold_s=300)
        self.assertEqual(r["queues"], [
            {"zone_id": 1, "name": "File A", "site": "Agence Nord", "camera_id": 1,
             "length": 4, "wait_avg_s": 183.3, "wait_p90_s": 400.0, "wait_max_s": 400.0,
             "samples": 3, "over_threshold_pct": 33},
            {"zone_id": 2, "name": "File B", "site": None, "camera_id": 2,
             "length": 5, "wait_avg_s": 60.5, "wait_p90_s": 60.5, "wait_max_s": 60.5,
             "samples": 1, "over_threshold_pct": 0},
        ])
        self.assertEqual([(g["site"], g["wait_avg_s"], g["samples"]) for g in r["agencies"]],
                         [("Agence Nord", 183.3, 3), ("Sans site", 60.5, 1)])

    def test_longueur_de_file_a_horodatage_egal(self):
        # Deux comptages au même instant : le dernier enregistré fait foi.
        t = NOW - timedelta(minutes=10)
        with Session(self.engine) as s:
            s.add(_ev(2, EVENT_ZONE_OCCUPANCY_CHANGED, t, zone_id=2, zone_name="File B", count=7))
            s.commit()
            s.add(_ev(2, EVENT_ZONE_OCCUPANCY_CHANGED, t, zone_id=2, zone_name="File B", count=3))
            s.commit()
        r = self._appel(a.queue_performance, days=1, group_id=None, camera_id=None,
                        wait_threshold_s=300)
        self.assertEqual({q["zone_id"]: q["length"] for q in r["queues"]}, {1: 4, 2: 3})

    def test_affluence_des_files_ponderee_par_la_duree(self):
        r = self._appel(a.queue_affluence, days=1, group_id=None, camera_id=None,
                        zone_id=None, top=8)
        # File A : 2 personnes de 12 h à 14 h, puis 4 jusqu'à 15 h ; File B : 5 de
        # 14 h 30 à 15 h. Heure 14 : (4 × 60 + 5 × 30) / (60 + 30) min = 4,33.
        attendu = [0.0] * 24
        attendu[12], attendu[13], attendu[14] = 2.0, 2.0, 4.33
        self.assertEqual([h["avg_occupancy"] for h in r["hourly"]], attendu)
        self.assertEqual(r["heatmap"][2], attendu)  # le 2026-12-23 est un mercredi
        self.assertEqual(sum(map(sum, r["heatmap"])), sum(attendu))
        self.assertEqual((r["queues"], r["peak_hour"], r["peak_avg_occupancy"],
                          r["quietest_hour"], r["heatmap_max"]), (2, 14, 4.33, 6, 4.33))
        self.assertEqual(r["busiest_periods"], [
            {"date": "2026-12-23", "hour": 14, "avg_occupancy": 4.33},
            {"date": "2026-12-23", "hour": 12, "avg_occupancy": 2.0},
            {"date": "2026-12-23", "hour": 13, "avg_occupancy": 2.0},
        ])

    def test_affluence_limitee_a_une_agence(self):
        r = self._appel(a.queue_affluence, days=1, group_id=self.nord_id, camera_id=None,
                        zone_id=None, top=8)
        self.assertEqual([h["avg_occupancy"] for h in r["hourly"]][12:15], [2.0, 2.0, 4.0])
        self.assertEqual(r["queues"], 1)


class JsonNumberTests(unittest.TestCase):
    def test_conversions(self):
        cas = [("12", 12), ("12.5", 12.5), ("1e2", 100.0), (7, 7), (2.5, 2.5),
               (None, None), ("abc", None), (True, None), ("nan", None)]
        for valeur, attendu in cas:
            with self.subTest(valeur=valeur):
                self.assertEqual(a._json_number(valeur), attendu)
                self.assertIs(type(a._json_number(valeur)), type(attendu))

    def test_occupation_absente_vaut_zero(self):
        self.assertEqual(a._json_count(None), 0)


if __name__ == "__main__":
    unittest.main()

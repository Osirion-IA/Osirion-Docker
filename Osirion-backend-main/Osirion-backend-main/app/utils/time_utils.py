"""Heure courante en UTC, au format stocké par la base."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Heure UTC courante, NAÏVE (sans fuseau attaché).

    Remplace `datetime.utcnow()`, déprécié depuis Python 3.12, en renvoyant
    exactement la même valeur. Les colonnes sont des `timestamp without time
    zone` remplies en UTC : un objet « aware » ne se comparerait plus aux dates
    lues en base (TypeError) et décalerait les requêtes. Le passage à
    `timestamptz` est un chantier à part (migration des données).
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)

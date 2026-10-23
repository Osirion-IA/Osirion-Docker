"""Pays d'une agence, déduit de son nom de groupe.

Il n'existe AUCUN champ pays dans le schéma : `cameragroup` ne porte qu'un nom
(qui est en pratique une ville — BAMAKO, ZINDER, COTONOU…) et `camera.location`
est NULL sur l'intégralité du parc. Le centre d'alertes a pourtant besoin de
situer une alerte d'un coup d'œil, un parc réparti sur cinq pays.

Cette table est donc une CORRESPONDANCE EXPLICITE, volontairement placée à un
seul endroit, et non une heuristique répartie dans l'interface. Une agence
absente de la table ne renvoie rien : la carte affiche alors l'agence seule.
C'est le comportement voulu — mieux vaut pas de pays qu'un pays inventé.

Le jour où `cameragroup` portera une vraie colonne `country` saisissable, ce
module disparaît : il n'est qu'un palliatif à un champ manquant.
"""
import unicodedata
from typing import Optional

# Relevé du parc au 2026-10-23 (13 groupes, 128 caméras).
_PAYS_PAR_AGENCE = {
    # Niger
    "SIEGE": "Niger",      # siège social — à corriger s'il n'est pas à Niamey
    "ZINDER": "Niger",
    "TAHOUA": "Niger",
    "DIFFA": "Niger",
    "MARADI": "Niger",
    "KONNI": "Niger",
    "DOSSO": "Niger",
    "GAYA": "Niger",
    # Mali
    "BAMAKO": "Mali",
    # Bénin
    "COTONOU": "Bénin",
    # Togo
    "LOME": "Togo",
    # Ghana
    "ACCRA": "Ghana",
}


def _cle(nom: str) -> str:
    """Normalise pour la comparaison : sans accent, sans casse, sans espaces."""
    sans_accent = "".join(
        c for c in unicodedata.normalize("NFD", nom) if unicodedata.category(c) != "Mn"
    )
    return sans_accent.upper().strip()


def country_of(agency: Optional[str]) -> Optional[str]:
    """Pays de cette agence, ou None si elle n'est pas répertoriée."""
    if not agency:
        return None
    return _PAYS_PAR_AGENCE.get(_cle(str(agency)))

"""verdict de tri d'une alerte (confirmee / rejetee / peremption)

Revision ID: a1f2e3d4c5b6
Revises: e7c4a91d2b60
Create Date: 2026-10-23
"""
import sqlalchemy as sa
from alembic import op


revision = "a1f2e3d4c5b6"
down_revision = "e7c4a91d2b60"
branch_labels = None
depends_on = None


def upgrade():
    # `status` décrit une PROGRESSION (new → acknowledged → resolved), pas un
    # jugement. Sans ce champ, « rejetée comme faux positif » et « traitée puis
    # clôturée » s'écrasent toutes deux sur `resolved` — donc le travail de tri
    # du poste de veille ne mesure rien et ne peut pas servir à réduire les faux
    # positifs. Les deux informations sont orthogonales : on les sépare.
    op.add_column("alert", sa.Column("verdict", sa.String(length=20), nullable=True))
    # Les alertes déjà résolues le sont par un geste dont on ne connaît PAS le
    # motif. On laisse NULL plutôt que d'inventer « confirmée » : une statistique
    # de faux positifs bâtie sur une valeur devinée serait pire que son absence.


def downgrade():
    op.drop_column("alert", "verdict")

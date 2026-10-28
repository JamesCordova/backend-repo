"""agregar advertencias y metadatos del resultado a processing_tasks

Revision ID: 8c1f4e2a9b70
Revises: 35335a9b150d
Create Date: 2026-11-28 10:00:00.000000

Plan de implementacion E.6: advertencias consultables (ej. cortes remuestreados
por separacion no uniforme, NIfTI 4D reducido) y metadatos del volumen resultante
(value_kind, dims, spacing, dtype, rango) por intento de procesamiento.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '8c1f4e2a9b70'
down_revision: Union[str, Sequence[str], None] = '35335a9b150d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # server_default: las filas existentes quedan con lista vacia (NOT NULL).
    op.add_column(
        'processing_tasks',
        sa.Column('warnings', postgresql.JSONB(), nullable=False, server_default='[]'),
    )
    op.add_column(
        'processing_tasks',
        sa.Column('result_metadata', postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('processing_tasks', 'result_metadata')
    op.drop_column('processing_tasks', 'warnings')

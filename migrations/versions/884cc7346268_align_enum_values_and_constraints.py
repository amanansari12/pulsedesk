"""align enum values and constraints

Revision ID: 884cc7346268
Revises: 3842ab9ffc56
Create Date: 2026-12-28 23:03:01.319348

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '884cc7346268'
down_revision: Union[str, Sequence[str], None] = '3842ab9ffc56'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass

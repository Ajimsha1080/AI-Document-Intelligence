"""neutral names for the demo workspace and its admin

Earlier versions seeded a demo workspace and admin email resembling a real UAE bank.

Revision ID: b01025555e43
Revises: a01025555e42
Create Date: 2026-12-02 12:30:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'b01025555e43'
down_revision: Union[str, Sequence[str], None] = 'a01025555e42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_TENANT, NEW_TENANT = "Al Hilal Banking & Capital", "Demo Bank (Sample)"
OLD_EMAIL, NEW_EMAIL = "admin@alhilal-demo.ae", "admin@demo-bank.example"


def upgrade() -> None:
    op.execute(sa.text("UPDATE tenants SET name = :new WHERE name = :old").bindparams(new=NEW_TENANT, old=OLD_TENANT))
    # Only when the new address is free, so a customised setup is never broken
    op.execute(
        sa.text(
            "UPDATE users SET email = :new WHERE email = :old "
            "AND NOT EXISTS (SELECT 1 FROM users WHERE email = :new)"
        ).bindparams(new=NEW_EMAIL, old=OLD_EMAIL)
    )


def downgrade() -> None:
    # Renames are not reverted: the old names are the reason for this migration
    pass

"""content fingerprint on documents, to refuse duplicate uploads

Revision ID: c01025555e44
Revises: b01025555e43
Create Date: 2026-12-02 15:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c01025555e44'
down_revision: Union[str, Sequence[str], None] = 'b01025555e43'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Older rows stay empty: the upload check fingerprints them on demand
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("content_sha256", sa.String(length=64), nullable=True))
        batch.create_index("ix_documents_content_sha256", ["content_sha256"])


def downgrade() -> None:
    with op.batch_alter_table("documents") as batch:
        batch.drop_index("ix_documents_content_sha256")
        batch.drop_column("content_sha256")

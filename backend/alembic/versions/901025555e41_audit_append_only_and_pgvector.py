"""append-only audit log, pgvector column

Revision ID: 901025555e41
Revises: 801025555e40
Create Date: 2026-12-01 18:00:00.000000

"""
from typing import Sequence, Union
from alembic import op


revision: str = '901025555e41'
down_revision: Union[str, Sequence[str], None] = '801025555e40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("""
            CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'audit_logs is append-only';
            END;
            $$ LANGUAGE plpgsql
        """)
        op.execute("""
            CREATE TRIGGER audit_logs_no_change BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only()
        """)
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("ALTER TABLE document_chunks ADD COLUMN embedding_vec vector(384)")
        op.execute("""
            UPDATE document_chunks SET embedding_vec = CAST(embedding::text AS vector)
            WHERE embedding IS NOT NULL AND json_typeof(embedding) = 'array' AND json_array_length(embedding) = 384
        """)
        op.execute(
            "CREATE INDEX ix_document_chunks_embedding_vec ON document_chunks USING hnsw (embedding_vec vector_cosine_ops)"
        )
    elif dialect == "sqlite":
        for verb in ("UPDATE", "DELETE"):
            op.execute(f"""
                CREATE TRIGGER audit_logs_no_{verb.lower()} BEFORE {verb} ON audit_logs
                BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END
            """)


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_vec")
        op.execute("ALTER TABLE document_chunks DROP COLUMN IF EXISTS embedding_vec")
        op.execute("DROP TRIGGER IF EXISTS audit_logs_no_change ON audit_logs")
        op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only()")
    elif dialect == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS audit_logs_no_update")
        op.execute("DROP TRIGGER IF EXISTS audit_logs_no_delete")

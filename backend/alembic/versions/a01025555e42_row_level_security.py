"""row-level security between tenants (PostgreSQL)

Revision ID: a01025555e42
Revises: 901025555e41
Create Date: 2026-12-02 02:00:00.000000

"""
from typing import Sequence, Union
from alembic import op


revision: str = 'a01025555e42'
down_revision: Union[str, Sequence[str], None] = '901025555e41'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("documents", "document_pages", "extracted_fields", "validation_results", "document_chunks", "document_types")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # Requests switch to this role (see app.core.database.bind_tenant); it cannot log in by itself
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docintel_app') THEN
                CREATE ROLE docintel_app NOLOGIN;
            END IF;
        END $$
    """)
    op.execute("GRANT docintel_app TO CURRENT_USER")
    op.execute("GRANT USAGE ON SCHEMA public TO docintel_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO docintel_app")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO docintel_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO docintel_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} TO docintel_app "
            "USING (tenant_id = current_setting('app.tenant_id', true)) "
            "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM docintel_app")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM docintel_app")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM docintel_app")
    op.execute("REVOKE ALL ON SCHEMA public FROM docintel_app")

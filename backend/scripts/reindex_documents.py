"""
Rebuilds the search index (chunks and embeddings) of every stored document, for example after the
chunk size or the embedding model changed. Status, approvals, fields and corrections are not changed.

    python scripts/reindex_documents.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.document import Document
from app.worker.tasks import reindex_document


async def main() -> int:
    async with AsyncSessionLocal() as db:
        docs = (await db.execute(
            select(Document.id, Document.tenant_id, Document.file_name, Document.status)
            .where(Document.status.in_(["approved", "needs_review", "rejected"]))
        )).all()
    failed = 0
    for doc_id, tenant_id, name, status in docs:
        try:
            async with AsyncSessionLocal() as db:
                count = await reindex_document(doc_id, tenant_id, db)
            print(f"{doc_id[:8]}  {status:12} {count:4} chunks  {name}", flush=True)
        except Exception as ex:
            failed += 1
            print(f"{doc_id[:8]}  FAILED ({type(ex).__name__})  {name}", flush=True)
    print(f"{len(docs)} documents, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

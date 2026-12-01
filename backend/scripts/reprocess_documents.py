"""
Reads stored documents again with the current extraction and search model.

    python scripts/reprocess_documents.py                      documents awaiting review
    python scripts/reprocess_documents.py --include-approved   also approved ones; they must be approved again
                                                               unless every check passes

Documents with manual corrections and rejected documents are never touched.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.document import Document, ExtractedField
from app.worker.tasks import process_document_pipeline


async def main(include_approved: bool) -> int:
    statuses = ["needs_review", "failed"] + (["approved"] if include_approved else [])
    async with AsyncSessionLocal() as db:
        corrected = select(ExtractedField.document_id).where(ExtractedField.is_corrected == True)
        docs = (
            await db.execute(
                select(Document.id, Document.tenant_id, Document.file_name, Document.status)
                .where(Document.status.in_(statuses), Document.id.not_in(corrected))
                .order_by(Document.created_at)
            )
        ).all()
    failures = 0
    for doc_id, tenant_id, name, before in docs:
        async with AsyncSessionLocal() as db:
            try:
                doc = await process_document_pipeline(doc_id, tenant_id, db)
                print(f"{doc_id[:8]}  {before} -> {doc.status}  {name}", flush=True)
            except Exception as e:
                failures += 1
                print(f"{doc_id[:8]}  {before} -> failed ({type(e).__name__})  {name}", flush=True)
    print(f"{len(docs)} documents, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--include-approved", action="store_true")
    sys.exit(asyncio.run(main(parser.parse_args().include_approved)))

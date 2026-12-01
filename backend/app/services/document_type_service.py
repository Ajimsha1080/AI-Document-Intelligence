from typing import List
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document_type import DocumentType
from app.schemas.document_type import DEFAULT_DOCUMENT_TYPES


async def ensure_default_document_types(db: AsyncSession, tenant_id: str) -> List[DocumentType]:
    """
    Makes sure the tenant owns the three standard types with a usable schema.
    Repairs rows left with an empty schema by earlier versions. Returns created or repaired rows.
    """
    rows = (
        await db.execute(select(DocumentType).where(DocumentType.tenant_id == tenant_id))
    ).scalars().all()
    by_code = {row.code: row for row in rows}
    changed: List[DocumentType] = []

    for spec in DEFAULT_DOCUMENT_TYPES:
        row = by_code.get(spec["code"])
        if row is None:
            row = DocumentType(
                tenant_id=tenant_id,
                code=spec["code"],
                name_en=spec["name_en"],
                name_ar=spec["name_ar"],
                description=spec["description"],
                schema_definition=spec["schema"].model_dump(),
                is_active=True,
            )
            db.add(row)
            changed.append(row)
        elif not (row.schema_definition or {}).get("fields"):
            row.schema_definition = spec["schema"].model_dump()
            changed.append(row)

    if changed:
        await db.flush()
    return changed

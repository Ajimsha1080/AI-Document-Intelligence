from typing import List
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.rbac import Permission
from app.models.document_type import DocumentType
from app.schemas.document_type import (
    DocumentTypeCreate,
    DocumentTypeUpdate,
    DocumentTypeResponse,
    STANDARD_TYPE_CODES
)
from app.services.document_type_service import ensure_default_document_types
from app.services.audit_service import log_audit_event
from app.api.deps import require_permission, AuthenticatedActor

router = APIRouter(prefix="/document-types", tags=["Document Types"])

@router.get("", response_model=List[DocumentTypeResponse], include_in_schema=False)
@router.get("/", response_model=List[DocumentTypeResponse])
async def list_document_types(
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Retrieve all document types configured for the current tenant."""
    if await ensure_default_document_types(db, actor.tenant_id):
        await db.commit()
    stmt = select(DocumentType).where(
        DocumentType.tenant_id == actor.tenant_id,
        DocumentType.is_active == True
    ).order_by(DocumentType.created_at)
    result = await db.execute(stmt)
    return result.scalars().all()

@router.post("", response_model=DocumentTypeResponse, include_in_schema=False)
@router.post("/", response_model=DocumentTypeResponse)
async def create_document_type(
    payload: DocumentTypeCreate,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.SCHEMA_MANAGE)),
    db: AsyncSession = Depends(get_db)
):
    """Admin creates or registers a new configurable document type schema."""
    # Check duplicate code within tenant
    stmt = select(DocumentType).where(
        DocumentType.tenant_id == actor.tenant_id,
        DocumentType.code == payload.code
    )
    res = await db.execute(stmt)
    doc_type = res.scalar_one_or_none()
    if doc_type and doc_type.is_active:
        raise HTTPException(status_code=400, detail=f"Document type '{payload.code}' already exists for this tenant")
    if not doc_type:
        doc_type = DocumentType(tenant_id=actor.tenant_id, code=payload.code)
        db.add(doc_type)
    # A deactivated type with the same code is brought back with the new definition
    doc_type.name_en = payload.name_en
    doc_type.name_ar = payload.name_ar
    doc_type.description = payload.description
    doc_type.schema_definition = payload.schema_definition.model_dump()
    doc_type.is_active = True
    await db.flush()

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    await log_audit_event(
        db=db,
        tenant_id=actor.tenant_id,
        actor_id=actor.id,
        actor_email=actor.email,
        actor_role=actor.role,
        action="DOCUMENT_TYPE_CREATED",
        entity_type="document_type",
        entity_id=doc_type.id,
        ip_address=client_ip,
        user_agent=user_agent,
        details={"code": doc_type.code, "name_en": doc_type.name_en}
    )
    await db.commit()
    await db.refresh(doc_type)
    return doc_type

@router.post("/seed-defaults", response_model=List[DocumentTypeResponse])
async def seed_standard_uae_document_types(
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.SCHEMA_MANAGE)),
    db: AsyncSession = Depends(get_db)
):
    """Adds (or repairs) the standard Emirates ID, trade license and invoice types."""
    created = await ensure_default_document_types(db, actor.tenant_id)

    if created:
        await db.flush()
        client_ip = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "unknown")

        await log_audit_event(
            db=db,
            tenant_id=actor.tenant_id,
            actor_id=actor.id,
            actor_email=actor.email,
            actor_role=actor.role,
            action="SCHEMAS_DEFAULT_SEEDED",
            entity_type="document_type",
            entity_id=actor.tenant_id,
            ip_address=client_ip,
            user_agent=user_agent,
            details={"seeded_codes": [d.code for d in created]}
        )
        await db.commit()
        for d in created:
            await db.refresh(d)

    # Return all tenant document types
    stmt = select(DocumentType).where(
        DocumentType.tenant_id == actor.tenant_id,
        DocumentType.is_active == True
    )
    all_res = await db.execute(stmt)
    return all_res.scalars().all()

@router.put("/{id}", response_model=DocumentTypeResponse)
async def update_document_type(
    id: str,
    payload: DocumentTypeUpdate,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.SCHEMA_MANAGE)),
    db: AsyncSession = Depends(get_db)
):
    """Updates a tenant document type schema."""
    stmt = select(DocumentType).where(
        DocumentType.id == id,
        DocumentType.tenant_id == actor.tenant_id
    )
    res = await db.execute(stmt)
    dt = res.scalar_one_or_none()
    if not dt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document type not found")

    if payload.name_en is not None:
        dt.name_en = payload.name_en
    if payload.name_ar is not None:
        dt.name_ar = payload.name_ar
    if payload.description is not None:
        dt.description = payload.description
    if payload.schema_definition is not None:
        dt.schema_definition = payload.schema_definition.model_dump()
    if payload.is_active is not None and not (dt.code in STANDARD_TYPE_CODES and not payload.is_active):
        dt.is_active = payload.is_active

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    await log_audit_event(
        db=db,
        tenant_id=actor.tenant_id,
        actor_id=actor.id,
        actor_email=actor.email,
        actor_role=actor.role,
        action="DOCUMENT_TYPE_UPDATED",
        entity_type="document_type",
        entity_id=dt.id,
        ip_address=client_ip,
        user_agent=user_agent,
        details={"code": dt.code, "name_en": dt.name_en}
    )
    await db.commit()
    await db.refresh(dt)
    return dt

@router.delete("/{id}")
async def delete_document_type(
    id: str,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.SCHEMA_MANAGE)),
    db: AsyncSession = Depends(get_db)
):
    """Deactivates a custom document type. Standard types cannot be removed."""
    stmt = select(DocumentType).where(
        DocumentType.id == id,
        DocumentType.tenant_id == actor.tenant_id
    )
    res = await db.execute(stmt)
    dt = res.scalar_one_or_none()
    if not dt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document type not found")
    if dt.code in STANDARD_TYPE_CODES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Standard document types cannot be deleted")

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    await log_audit_event(
        db=db,
        tenant_id=actor.tenant_id,
        actor_id=actor.id,
        actor_email=actor.email,
        actor_role=actor.role,
        action="DOCUMENT_TYPE_DELETED",
        entity_type="document_type",
        entity_id=dt.id,
        ip_address=client_ip,
        user_agent=user_agent,
        details={"code": dt.code, "name_en": dt.name_en, "soft_delete": True}
    )
    dt.is_active = False
    await db.commit()
    return {"detail": "Document type deactivated successfully", "id": id, "is_active": False}

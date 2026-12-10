"""Publishing policy documents. Every endpoint asks Horilla, with the caller's own token and on
every request, whether the caller may do this; hiding a button in Horilla is not a check."""

import asyncio
import hashlib
import logging
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.identity import CurrentUser, CurrentUserDep
from app.db.models import PolicyDocument
from app.db.session import SessionDep
from app.policies import parse, store, worker
from app.policies.reader import ADD, CHANGE, DELETE, Reader, has_permission, read_profile

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/policies", tags=["policies"])

ROUTE_MAX_BODY = 11 * 1024 * 1024  # the exact limit (settings) is checked below
CONTRACT_TYPES = ("Full-time", "Part-time", "Fixed-term")

Line = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]*$")]


class Details(BaseModel):
    """What the publisher confirms. `company_id` must be their own company in Horilla."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    doc_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$")]
    title: Line
    version: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")]
    effective_from: date
    effective_to: date | None = None
    company_id: int
    offices: list[Literal[parse.OFFICES]] = []
    contract_types: list[Literal[CONTRACT_TYPES]] = []
    audience: Literal["all", "hr"]

    @model_validator(mode="after")
    def _dates(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("The end date is before the start date.")
        return self


def refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def needs(permission: str):
    async def check(user: CurrentUserDep, request: Request) -> CurrentUser:
        if not await has_permission(request.app.state.horilla, user, permission):
            logger.info("policy refused employee=%s needs=%s", user.employee_id, permission)
            raise refuse(403, "forbidden", "You don't have permission to do this.")
        return user

    return Depends(check)


async def own_company(user: CurrentUserDep, request: Request) -> Reader:
    profile = await read_profile(request.app.state.horilla, user)
    if profile.company_id is None:
        raise refuse(403, "forbidden", "Horilla shows no company for you.")
    return profile


Publisher = Annotated[CurrentUser, needs(ADD)]
Withdrawer = Annotated[CurrentUser, needs(CHANGE)]
Deleter = Annotated[CurrentUser, needs(DELETE)]
Company = Annotated[Reader, Depends(own_company)]


async def document_for(session, company: Reader, id_: uuid.UUID, lock=False) -> PolicyDocument:
    document = await store.get_document(session, company.company_id, id_, lock)
    if document is None:
        raise refuse(404, "not_found", "That document does not exist.")
    return document


def shown(d: PolicyDocument) -> dict:
    fields = {
        "id", "company_id", "company_name", "failure", "file_name", "warnings", "suggested",
        "doc_key", "title", "version", "effective_from", "effective_to", "offices",
        "contract_types", "audience", "superseded_from", "reindex", "created_at",
    }  # fmt: skip
    return d.model_dump(include=fields, mode="json") | {"status": store.status_of(d)}


@router.get("/access")
async def access(user: CurrentUserDep, request: Request) -> dict:
    """Only for showing or hiding the link. Every other endpoint checks for itself."""
    return {"can_publish": await has_permission(request.app.state.horilla, user, ADD)}


@router.get("")
async def list_policies(
    user: Publisher, company: Company, session: SessionDep, request: Request
) -> dict:
    http = request.app.state.horilla
    change, remove = await asyncio.gather(
        has_permission(http, user, CHANGE), has_permission(http, user, DELETE)
    )
    documents = await store.list_documents(session, company.company_id)
    return {
        "company": {"id": company.company_id, "name": company.company_name},
        "offices": list(parse.OFFICES),
        "contract_types": list(CONTRACT_TYPES),
        "can_withdraw": change,
        "can_delete": remove,
        "documents": [shown(d) for d in documents],
    }


@router.post("", max_body_size=ROUTE_MAX_BODY)
async def upload(
    user: Publisher,
    company: Company,
    session: SessionDep,
    request: Request,
    filename: Annotated[str, Query(min_length=1, max_length=200)],
) -> dict:
    """The raw bytes of one file. Answers at once; processing goes on in the background."""
    settings = request.app.state.settings
    data = await request.body()
    if len(data) > settings.policy_max_bytes:
        raise refuse(413, "too_large", "Please choose a file of at most 10 MB.")
    try:
        kind = await asyncio.to_thread(parse.check_file, filename, data)
    except parse.BadFile as exc:
        status = 415 if exc.code == "unsupported_type" else 400
        raise refuse(status, exc.code, exc.message) from None
    digest = hashlib.sha256(data).hexdigest()
    same = await store.find_same_file(session, company.company_id, digest)
    if same is not None:
        return shown(same) | {"already_uploaded": True}

    document = PolicyDocument(
        company_id=company.company_id,
        company_name=company.company_name,
        file_name=filename,
        file_kind=kind,
        sha256=digest,
        uploaded_by=user.employee_id,
    )
    path = worker.file_path(settings.policy_files_dir, document)
    path.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(path.write_bytes, data)
    try:
        session.add(document)
        store.audit(session, user.employee_id, "uploaded", document)
        await session.commit()
    except SQLAlchemyError as exc:
        path.unlink(missing_ok=True)
        await session.rollback()
        same = None
        if isinstance(exc, IntegrityError):  # the same file, uploaded twice at once
            same = await store.find_same_file(session, company.company_id, digest)
        if same is None:
            raise
        return shown(same) | {"already_uploaded": True}
    request.app.state.worker.wake.set()
    return shown(document) | {"already_uploaded": False}


@router.get("/{id_}")
async def details(user: Publisher, company: Company, session: SessionDep, id_: uuid.UUID) -> dict:
    document = await document_for(session, company, id_)
    return shown(document) | {
        "sections": [dict(c) for c in await store.chunks_of(session, id_)],
        "audit": [
            {"at": a.at.isoformat(), "employee": a.horilla_employee_id, "action": a.action}
            for a in await store.audit_of(session, id_)
        ],
    }


@router.post("/{id_}/publish")
async def publish(
    user: Publisher, company: Company, session: SessionDep, request: Request, id_: uuid.UUID
) -> dict:
    # Read by hand, so that permission is checked before the body is.
    try:
        values = Details.model_validate_json(await request.body())
    except ValidationError as exc:
        wrong = sorted({str(e["loc"][0]) if e["loc"] else "dates" for e in exc.errors()})
        raise refuse(422, "invalid_details", f"Please check: {', '.join(wrong)}.") from None
    if values.company_id != company.company_id:
        raise refuse(403, "forbidden", "You can publish only for your own company.")
    document = await document_for(session, company, id_, lock=True)
    try:
        confirmed = values.model_dump(exclude={"company_id"})
        await store.publish(session, user.employee_id, document, confirmed)
    except store.Conflict as exc:
        raise refuse(409, "conflict", str(exc)) from None
    logger.info("policy published id=%s employee=%s", id_, user.employee_id)
    return shown(document)


@router.post("/{id_}/reindex")
async def reindex(
    user: Publisher, company: Company, session: SessionDep, request: Request, id_: uuid.UUID
) -> dict:
    document = await document_for(session, company, id_, lock=True)
    if document.status == "processing":
        raise refuse(409, "conflict", "This document is still being processed.")
    if document.status == "failed":
        document.status = "processing"
    document.reindex, document.attempts, document.failure = True, 0, None
    store.audit(session, user.employee_id, "reindexed", document)
    await session.commit()
    request.app.state.worker.wake.set()
    return shown(document)


@router.post("/{id_}/withdraw")
async def withdraw(user: Withdrawer, company: Company, session: SessionDep, id_: uuid.UUID) -> dict:
    document = await document_for(session, company, id_, lock=True)
    try:
        await store.withdraw(session, user.employee_id, document)
    except store.Conflict as exc:
        raise refuse(409, "conflict", str(exc)) from None
    logger.info("policy withdrawn id=%s employee=%s", id_, user.employee_id)
    return shown(document)


@router.delete("/{id_}")
async def remove(
    user: Deleter, company: Company, session: SessionDep, request: Request, id_: uuid.UUID
) -> dict:
    document = await document_for(session, company, id_, lock=True)
    path = worker.file_path(request.app.state.settings.policy_files_dir, document)
    await store.remove(session, user.employee_id, document)
    await asyncio.to_thread(path.unlink, missing_ok=True)
    logger.info("policy deleted id=%s employee=%s", id_, user.employee_id)
    return {"deleted": True}

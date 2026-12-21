"""Two-step CSV import: preview then commit (Milestone 6).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND.

``POST /imports/csv/preview`` takes the raw file as the request body
(``Content-Type: text/csv``, at most 2 MiB) with ``account_id`` and
``filename`` as query parameters. The body is read only after authentication
and the lockout check, and reading stops as soon as it passes the limit.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.imports import (
    CommitRequest,
    ImportBatchDetailResponse,
    ImportBatchResponse,
)
from app.core.errors import AppError
from app.domain.csv_import import CSV_FILE_TOO_LARGE, MAX_FILE_BYTES
from app.services.audit import AuditService
from app.services.csv_imports import CsvImportService

router = APIRouter(prefix="/imports/csv", tags=["imports"])

CSV_MEDIA_TYPE = "text/csv"

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


def file_too_large() -> AppError:
    return AppError(
        status_code=413, code=CSV_FILE_TOO_LARGE, message="The file is larger than 2 MB."
    )


async def read_csv_body(request: Request) -> bytes:
    """The raw ``text/csv`` body, refused (413) as soon as it passes MAX_FILE_BYTES."""
    media_type = request.headers.get("content-type", "").split(";")[0].strip().casefold()
    if media_type != CSV_MEDIA_TYPE:
        raise AppError(
            status_code=415,
            code="UNSUPPORTED_MEDIA_TYPE",
            message="Send the file as the request body with Content-Type: text/csv.",
        )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_FILE_BYTES:
        raise file_too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_FILE_BYTES:
            raise file_too_large()
    return bytes(body)


CsvBody = Annotated[bytes, Depends(read_csv_body)]


@router.post(
    "/preview",
    status_code=status.HTTP_201_CREATED,
    response_model=ImportBatchDetailResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: account (standard error envelope)"},
        409: {"description": "ACCOUNT_ARCHIVED (standard error envelope)"},
        413: {"description": "CSV_FILE_TOO_LARGE (standard error envelope)"},
        415: {"description": "UNSUPPORTED_MEDIA_TYPE (standard error envelope)"},
        422: {
            "description": "VALIDATION_ERROR, CSV_INVALID_ENCODING, CSV_MALFORMED, "
            "CSV_HEADER_NOT_RECOGNIZED, CSV_NO_DATA_ROWS or CSV_TOO_MANY_ROWS "
            "(standard error envelope)"
        },
    },
)
def preview_csv(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    account_id: Annotated[UUID, Query()],
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    payload: CsvBody,
) -> ImportBatchDetailResponse:
    name = filename.strip()
    if not name:
        raise AppError(status_code=422, code="VALIDATION_ERROR", message="filename is blank.")
    view = CsvImportService(session).preview(
        user.user_id, account_id=account_id, filename=name, payload=payload
    )
    return ImportBatchDetailResponse.from_view(view)


@router.get("", response_model=list[ImportBatchResponse], responses=_AUTH_ERRORS)
def list_imports(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ImportBatchResponse]:
    batches = CsvImportService(session).list_batches(user.user_id, limit=limit, offset=offset)
    return [ImportBatchResponse.model_validate(b) for b in batches]


@router.get(
    "/{batch_id}",
    response_model=ImportBatchDetailResponse,
    responses={**_AUTH_ERRORS, 404: {"description": "NOT_FOUND (standard error envelope)"}},
)
def read_import(
    batch_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> ImportBatchDetailResponse:
    view = CsvImportService(session).get(user.user_id, parse_resource_id(batch_id, "Import"))
    return ImportBatchDetailResponse.from_view(view)


@router.post(
    "/{batch_id}/commit",
    response_model=ImportBatchDetailResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND (standard error envelope)"},
        409: {
            "description": "IMPORT_BATCH_ALREADY_COMMITTED or ACCOUNT_ARCHIVED "
            "(standard error envelope)"
        },
        422: {
            "description": "VALIDATION_ERROR, IMPORT_ROW_NOT_IN_BATCH or NO_IMPORTABLE_ROWS "
            "(standard error envelope)"
        },
    },
)
def commit_import(
    batch_id: str,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
    body: CommitRequest | None = None,
) -> ImportBatchDetailResponse | JSONResponse:
    skip = body.skip_row_ids if body is not None else []

    def action() -> ImportBatchDetailResponse:
        view = CsvImportService(session).commit(
            user.user_id, parse_resource_id(batch_id, "Import"), skip_row_ids=skip
        )
        committed = ImportBatchDetailResponse.from_view(view)
        # Counts and ids only: never the rows, file name or any parsed CSV text.
        AuditService(session).record(
            user.user_id,
            "csv_import.committed",
            committed.id,
            {
                "account_id": committed.account_id,
                "total_rows": committed.total_rows,
                "imported_rows": committed.imported_rows,
                "duplicate_rows": committed.duplicate_rows,
                "error_rows": committed.error_rows,
                "skipped_rows": len(set(skip)),
                "status_to": committed.status,
            },
            idempotency_key=idem.key,
        )
        return committed

    return idem.respond(body, status.HTTP_200_OK, action)


import asyncio
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import UUID4
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.requests import ClientDisconnect

from app.core.rbac import require_role
from app.schemas.information_request import (
    InformationRequestCreate,
    InformationRequestView,
)
from app.schemas.ticket_response import (
    TicketResponseApprove,
    TicketResponseDraftUpdate,
    TicketResponseView,
)
from app.services.attachment_storage_service import MAX_ATTACHMENT_BYTES
from app.services.information_exchange_service import (
    get_information_exchange,
)
from app.services.information_reply_service import (
    check_information_reply_access,
    download_information_reply_attachment,
    submit_information_reply,
)
from app.services.ticket_response_service import (
    approve_ticket_response,
    create_information_request,
    get_ticket_response,
    save_ticket_response,
)


router = APIRouter()

TicketNumber = Annotated[
    str,
    Path(min_length=1, max_length=50),
]

MAX_REPLY_ATTACHMENTS = 5
MAX_REPLY_MESSAGE_LENGTH = 5000
MAX_MULTIPART_BYTES = (
    MAX_ATTACHMENT_BYTES * MAX_REPLY_ATTACHMENTS
) + 65536


async def read_bounded_body(request: Request) -> bytes:
    """Read a bounded multipart request without trusting Content-Length."""

    content_encoding = request.headers.get(
        "content-encoding",
        "identity",
    ).strip().lower()

    if content_encoding != "identity":
        raise HTTPException(
            415,
            "Encoded upload requests are not supported.",
        )

    content_type = request.headers.get(
        "content-type",
        "",
    ).split(";", 1)[0].strip().lower()

    if content_type != "multipart/form-data":
        raise HTTPException(
            415,
            "Submit the reply as multipart form data.",
        )

    declared_length = request.headers.get("content-length")

    if declared_length is not None:
        if (
            len(declared_length) > 20
            or not declared_length.isascii()
            or not declared_length.isdigit()
        ):
            raise HTTPException(
                400,
                "Invalid upload request length.",
            )

        if int(declared_length) > MAX_MULTIPART_BYTES:
            raise HTTPException(
                413,
                "The total attachment upload must not exceed 25 MB.",
            )

    payload = bytearray()

    try:
        async with asyncio.timeout(90):
            async for chunk in request.stream():
                if len(payload) + len(chunk) > MAX_MULTIPART_BYTES:
                    raise HTTPException(
                        413,
                        "The total attachment upload must not exceed 25 MB.",
                    )

                payload.extend(chunk)

    except TimeoutError as exc:
        raise HTTPException(
            408,
            "The upload took too long. Please try again.",
        ) from exc

    except ClientDisconnect as exc:
        raise HTTPException(
            400,
            "The upload connection was interrupted.",
        ) from exc

    return bytes(payload)


@router.get(
    "/{ticket_number}/information-exchange",
    summary=(
        "Get delivered information requests and "
        "student follow-up replies"
    ),
)
def information_exchange(
    ticket_number: TicketNumber,
    response: Response,
    current_user: dict[str, Any] = Depends(
        require_role(
            "STUDENT",
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
        )
    ),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"

    return get_information_exchange(
        current_user,
        ticket_number,
    )


@router.post(
    "/{ticket_number}/information-reply",
    summary="Submit a student's additional information reply",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["message"],
                        "properties": {
                            "message": {
                                "type": "string",
                                "maxLength": MAX_REPLY_MESSAGE_LENGTH,
                            },
                            "attachments": {
                                "type": "array",
                                "items": {
                                    "type": "string",
                                    "format": "binary",
                                },
                            },
                        },
                    },
                },
            },
        },
    },
)
async def submit_information_reply_endpoint(
    request: Request,
    response: Response,
    ticket_number: TicketNumber,
    current_user: dict[str, Any] = Depends(
        require_role("STUDENT")
    ),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"

    # Check ticket ownership and reply eligibility before accepting file data.
    await run_in_threadpool(
        check_information_reply_access,
        current_user,
        ticket_number,
    )

    body = await read_bounded_body(request)

    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered

        if delivered:
            return {
                "type": "http.request",
                "body": b"",
                "more_body": False,
            }

        delivered = True

        return {
            "type": "http.request",
            "body": body,
            "more_body": False,
        }

    bounded_request = Request(
        request.scope,
        receive,
    )

    attachments: list[dict[str, Any]] = []

    async with bounded_request.form(
        max_files=MAX_REPLY_ATTACHMENTS,
        max_fields=1,
        max_part_size=24000,
    ) as form:
        message_values: list[str] = []
        uploaded_files: list[UploadFile] = []

        for field_name, field_value in form.multi_items():
            if field_name == "message" and isinstance(
                field_value,
                str,
            ):
                message_values.append(field_value)

            elif field_name == "attachments" and isinstance(
                field_value,
                UploadFile,
            ):
                uploaded_files.append(field_value)

            else:
                raise HTTPException(
                    422,
                    "Use only the 'message' and 'attachments' form fields.",
                )

        if len(message_values) != 1:
            raise HTTPException(
                422,
                "Submit exactly one message field.",
            )

        message = message_values[0].strip()

        if not message:
            raise HTTPException(
                422,
                "Your reply message cannot be empty.",
            )

        if len(message) > MAX_REPLY_MESSAGE_LENGTH:
            raise HTTPException(
                422,
                "Your reply cannot exceed 5000 characters.",
            )

        if len(uploaded_files) > MAX_REPLY_ATTACHMENTS:
            raise HTTPException(
                422,
                "You can attach a maximum of five files.",
            )

        for uploaded_file in uploaded_files:
            file_name = uploaded_file.filename or ""

            if not file_name.strip():
                raise HTTPException(
                    422,
                    "Every attachment must have a file name.",
                )

            content = await uploaded_file.read(
                MAX_ATTACHMENT_BYTES + 1
            )

            if len(content) > MAX_ATTACHMENT_BYTES:
                raise HTTPException(
                    413,
                    f"{file_name} exceeds the 5 MB file limit.",
                )

            attachments.append(
                (
                   file_name,
                   uploaded_file.content_type or "",
                   content,
                )
            )

    return await run_in_threadpool(
        submit_information_reply,
        current_user,
        ticket_number,
        message,
        attachments,
    )


@router.get(
    "/{ticket_number}/information-reply/attachments/{attachment_id}/download",
    summary="Download an attachment submitted with a student reply",
    response_class=Response,
)
def download_information_reply_attachment_endpoint(
    ticket_number: TicketNumber,
    attachment_id: UUID4,
    current_user: dict[str, Any] = Depends(
        require_role(
            "STUDENT",
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
        )
    ),
) -> Response:
    attachment, content = download_information_reply_attachment(
        current_user,
        ticket_number,
        attachment_id,
    )

    extension = {
        "application/pdf": ".pdf",
        "image/png": ".png",
        "image/jpeg": ".jpg",
    }.get(
        attachment["mime_type"],
        ".bin",
    )

    encoded_name = quote(
        attachment["file_name"],
        safe="",
    )

    return Response(
        content=content,
        media_type=attachment["mime_type"],
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": (
                f'attachment; filename="attachment{extension}"; '
                f"filename*=UTF-8''{encoded_name}"
            ),
        },
    )


@router.get(
    "/{ticket_number}/response",
    response_model=TicketResponseView,
    summary=(
        "Get the assigned ticket's "
        "final response workspace"
    ),
)
def get_response_workspace(
    ticket_number: TicketNumber,
    current_user: dict[str, Any] = Depends(
        require_role(
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
            "HOD",
        )
    ),
) -> TicketResponseView:
    return TicketResponseView.model_validate(
        get_ticket_response(
            ticket_number,
            current_user,
        )
    )


@router.put(
    "/{ticket_number}/response",
    response_model=TicketResponseView,
    summary=(
        "Save or update the final "
        "response draft"
    ),
)
def save_response_workspace(
    ticket_number: TicketNumber,
    data: TicketResponseDraftUpdate,
    current_user: dict[str, Any] = Depends(
        require_role(
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
            "HOD",
        )
    ),
) -> TicketResponseView:
    return TicketResponseView.model_validate(
        save_ticket_response(
            ticket_number,
            current_user,
            data,
        )
    )


@router.post(
    "/{ticket_number}/response/approve",
    response_model=TicketResponseView,
    summary=(
        "Approve a reviewed final response"
    ),
)
def approve_response_workspace(
    ticket_number: TicketNumber,
    data: TicketResponseApprove,
    current_user: dict[str, Any] = Depends(
        require_role(
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
            "HOD",
        )
    ),
) -> TicketResponseView:
    return TicketResponseView.model_validate(
        approve_ticket_response(
            ticket_number,
            current_user,
            data,
        )
    )


@router.post(
    "/{ticket_number}/information-request",
    response_model=InformationRequestView,
    summary=(
        "Request additional information "
        "from the student"
    ),
)
def request_more_information(
    ticket_number: TicketNumber,
    data: InformationRequestCreate,
    current_user: dict[str, Any] = Depends(
        require_role(
            "DEPARTMENT_STAFF",
            "INSTRUCTOR",
        )
    ),
) -> InformationRequestView:
    return InformationRequestView.model_validate(
        create_information_request(
            ticket_number,
            current_user,
            data.message,
        )
    )

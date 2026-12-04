
import hashlib
import json
import logging
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.services.attachment_storage_service import (
    ATTACHMENT_BUCKET,
    AttachmentStorage,
)
from app.services.ticket_access_service import (
    load_ticket_actor,
    record_ticket_change,
)
from app.services.ticket_attachment_service import (
    attachment_transaction,
    confirm_stored_content,
    readable_ticket,
    validate_attachment_file,
)


logger = logging.getLogger(__name__)

MAX_REPLY_ATTACHMENTS = 5
MAX_REPLY_MESSAGE_LENGTH = 5000

REPLY_ATTACHMENT_PUBLIC_FIELDS = (
    "attachment_id",
    "file_name",
    "mime_type",
    "file_size",
    "uploaded_at",
)

STORAGE_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
}


def public_reply_attachment(
    attachment: dict[str, Any],
) -> dict[str, Any]:
    return {
        field: attachment[field]
        for field in REPLY_ATTACHMENT_PUBLIC_FIELDS
    }


def _cleanup_uploaded_objects(paths: list[str]) -> None:
    if not paths:
        return

    try:
        with AttachmentStorage() as storage:
            for path in paths:
                try:
                    storage.remove(path)
                except Exception:
                    logger.exception(
                        "Could not clean up an uncommitted information-reply attachment."
                    )
    except Exception:
        logger.exception(
            "Could not initialize storage to clean up uncommitted information-reply attachments."
        )


def check_information_reply_access(
    current_user: dict[str, Any],
    ticket_number: str,
) -> None:
    with attachment_transaction() as db:
        actor = load_ticket_actor(
            db,
            current_user,
            "STUDENT",
        )

        row = db.execute(
            text(
                """
                SELECT t.ticket_id
                FROM public.tickets t
                WHERE t.ticket_number = :ticket_number
                  AND t.student_id = CAST(:student_id AS UUID)
                LIMIT 1
                """
            ),
            {
                "ticket_number": ticket_number,
                "student_id": actor["user_id"],
            },
        ).first()

        if row is None:
            raise HTTPException(
                404,
                "Ticket not found or not accessible.",
            )


def _prepare_reply(
    message: str,
    files: list[tuple[str, str | None, bytes]],
) -> tuple[str, list[dict[str, Any]]]:
    cleaned_message = (message or "").strip()

    if not cleaned_message:
        raise HTTPException(
            422,
            "Please enter the information requested by the university.",
        )

    if len(cleaned_message) > MAX_REPLY_MESSAGE_LENGTH:
        raise HTTPException(
            422,
            "The reply message must be 5000 characters or fewer.",
        )

    if len(files) > MAX_REPLY_ATTACHMENTS:
        raise HTTPException(
            422,
            f"You can attach at most {MAX_REPLY_ATTACHMENTS} files to one reply.",
        )

    prepared_files: list[dict[str, Any]] = []

    for file_name, declared_type, content in files:
        name, mime_type, digest = validate_attachment_file(
            file_name,
            declared_type,
            content,
        )

        prepared_files.append(
            {
                "file_name": name,
                "mime_type": mime_type,
                "content": content,
                "content_sha256": digest,
            }
        )

    return cleaned_message, prepared_files


def submit_information_reply(
    current_user: dict[str, Any],
    ticket_number: str,
    message: str,
    files: list[tuple[str, str | None, bytes]],
) -> dict[str, Any]:
    cleaned_message, prepared_files = _prepare_reply(
        message,
        files,
    )

    uploaded_paths: list[str] = []

    try:
        with attachment_transaction() as db:
            actor = load_ticket_actor(
                db,
                current_user,
                "STUDENT",
            )

            ticket_row = db.execute(
                text(
                    """
                    SELECT
                        t.ticket_id::text AS ticket_id,
                        t.ticket_number,
                        t.student_id::text AS student_id,
                        t.status,
                        t.assigned_officer_id::text AS assigned_officer_id,
                        t.routed_desk_id::text AS routed_desk_id,
                        t.resolved_at
                    FROM public.tickets t
                    WHERE t.ticket_number = :ticket_number
                      AND t.student_id = CAST(:student_id AS UUID)
                    LIMIT 1
                    FOR UPDATE OF t
                    """
                ),
                {
                    "ticket_number": ticket_number,
                    "student_id": actor["user_id"],
                },
            ).mappings().first()

            if ticket_row is None:
                raise HTTPException(
                    404,
                    "Ticket not found or not accessible.",
                )

            ticket = dict(ticket_row)

            if ticket["status"] != "NEEDS_INFORMATION":
                raise HTTPException(
                    409,
                    "This ticket is not waiting for additional information.",
                )

            request_row = db.execute(
                text(
                    """
                    SELECT
                        r.response_id::text AS response_id,
                        r.approval_status,
                        r.delivery_status
                    FROM public.responses r
                    WHERE r.ticket_id = CAST(:ticket_id AS UUID)
                      AND r.response_type = 'INFORMATION_REQUEST'
                    ORDER BY r.created_at DESC, r.response_id DESC
                    LIMIT 1
                    """
                ),
                {
                    "ticket_id": ticket["ticket_id"],
                },
            ).mappings().first()

            if (
                request_row is None
                or request_row["approval_status"] != "APPROVED"
                or request_row["delivery_status"] != "SENT"
            ):
                raise HTTPException(
                    409,
                    "The latest information request has not been delivered yet.",
                )

            information_request_id = request_row["response_id"]

            already_replied = db.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM public.audit_logs a
                        WHERE a.entity_type = 'TICKET'
                          AND a.entity_id = CAST(:ticket_id AS UUID)
                          AND a.action = 'STUDENT_INFORMATION_REPLY_RECEIVED'
                          AND a.outcome = 'SUCCESS'
                          AND a.details ->> 'information_request_id'
                              = :information_request_id
                    )
                    """
                ),
                {
                    "ticket_id": ticket["ticket_id"],
                    "information_request_id": information_request_id,
                },
            ).scalar_one()

            if already_replied:
                raise HTTPException(
                    409,
                    "A reply has already been submitted for this information request.",
                )

            event_at = db.execute(
                text("SELECT clock_timestamp()")
            ).scalar_one()

            reply_audit_id = str(uuid4())

            details = {
                "message": cleaned_message,
                "information_request_id": information_request_id,
                "channel": "WEB",
                "attachment_count": len(prepared_files),
            }

            db.execute(
                text(
                    """
                    INSERT INTO public.audit_logs (
                        audit_id,
                        actor_user_id,
                        action,
                        entity_type,
                        entity_id,
                        outcome,
                        details,
                        created_at
                    )
                    VALUES (
                        CAST(:audit_id AS UUID),
                        CAST(:actor_id AS UUID),
                        'STUDENT_INFORMATION_REPLY_RECEIVED',
                        'TICKET',
                        CAST(:ticket_id AS UUID),
                        'SUCCESS',
                        CAST(:details AS JSONB),
                        :event_at
                    )
                    """
                ),
                {
                    "audit_id": reply_audit_id,
                    "actor_id": actor["user_id"],
                    "ticket_id": ticket["ticket_id"],
                    "details": json.dumps(details),
                    "event_at": event_at,
                },
            )

            saved_attachments: list[dict[str, Any]] = []

            if prepared_files:
                with AttachmentStorage() as storage:
                    for prepared in prepared_files:
                        attachment_id = str(uuid4())

                        file_path = (
                            f"information-replies/{ticket['ticket_id']}/"
                            f"{information_request_id}/{reply_audit_id}/"
                            f"{attachment_id}"
                            f"{STORAGE_EXTENSIONS[prepared['mime_type']]}"
                        )

                        storage_record = {
                            "storage_bucket": ATTACHMENT_BUCKET,
                            "file_path": file_path,
                            "file_size": len(prepared["content"]),
                            "content_sha256": prepared["content_sha256"],
                            "mime_type": prepared["mime_type"],
                        }

                        # Track the path before upload so a partial storage
                        # failure can be cleaned up after the DB transaction rolls back.
                        uploaded_paths.append(file_path)

                        confirm_stored_content(
                            storage,
                            storage_record,
                            prepared["content"],
                        )

                        row = db.execute(
                            text(
                                """
                                INSERT INTO public.information_reply_attachments (
                                    attachment_id,
                                    ticket_id,
                                    information_request_id,
                                    reply_audit_id,
                                    uploaded_by_user_id,
                                    storage_bucket,
                                    file_name,
                                    file_path,
                                    mime_type,
                                    file_size,
                                    content_sha256,
                                    uploaded_at
                                )
                                VALUES (
                                    CAST(:attachment_id AS UUID),
                                    CAST(:ticket_id AS UUID),
                                    CAST(:information_request_id AS UUID),
                                    CAST(:reply_audit_id AS UUID),
                                    CAST(:actor_id AS UUID),
                                    :storage_bucket,
                                    :file_name,
                                    :file_path,
                                    :mime_type,
                                    :file_size,
                                    :content_sha256,
                                    :uploaded_at
                                )
                                RETURNING
                                    attachment_id::text AS attachment_id,
                                    file_name,
                                    mime_type,
                                    file_size,
                                    uploaded_at
                                """
                            ),
                            {
                                "attachment_id": attachment_id,
                                "ticket_id": ticket["ticket_id"],
                                "information_request_id": information_request_id,
                                "reply_audit_id": reply_audit_id,
                                "actor_id": actor["user_id"],
                                "storage_bucket": ATTACHMENT_BUCKET,
                                "file_name": prepared["file_name"],
                                "file_path": file_path,
                                "mime_type": prepared["mime_type"],
                                "file_size": len(prepared["content"]),
                                "content_sha256": prepared["content_sha256"],
                                "uploaded_at": event_at,
                            },
                        ).mappings().one()

                        saved_attachments.append(
                            public_reply_attachment(dict(row))
                        )

            updated_row = db.execute(
                text(
                    """
                    UPDATE public.tickets
                    SET
                        status = 'IN_PROGRESS',
                        updated_at = :event_at
                    WHERE ticket_id = CAST(:ticket_id AS UUID)
                      AND status = 'NEEDS_INFORMATION'
                    RETURNING
                        ticket_id::text AS ticket_id,
                        ticket_number,
                        status,
                        assigned_officer_id::text AS assigned_officer_id,
                        routed_desk_id::text AS routed_desk_id,
                        resolved_at
                    """
                ),
                {
                    "ticket_id": ticket["ticket_id"],
                    "event_at": event_at,
                },
            ).mappings().first()

            if updated_row is None:
                raise HTTPException(
                    409,
                    "The ticket is no longer waiting for additional information.",
                )

            updated_ticket = dict(updated_row)

            record_ticket_change(
                db,
                actor["user_id"],
                ticket,
                updated_ticket,
                "STUDENT_INFORMATION_RECEIVED",
                "Student supplied the requested information through the web portal.",
                event_at,
            )

            return {
                "ticket_number": ticket["ticket_number"],
                "ticket_status": updated_ticket["status"],
                "event_id": f"reply:{reply_audit_id}",
                "message": cleaned_message,
                "channel": "WEB",
                "created_at": event_at,
                "attachments": saved_attachments,
            }

    except HTTPException:
        _cleanup_uploaded_objects(uploaded_paths)
        raise

    except Exception as exc:
        _cleanup_uploaded_objects(uploaded_paths)

        logger.exception(
            "Student information reply could not be submitted."
        )

        raise HTTPException(
            503,
            "Your reply could not be submitted. Please refresh the ticket and try again.",
        ) from exc


def download_information_reply_attachment(
    current_user: dict[str, Any],
    ticket_number: str,
    attachment_id: UUID,
) -> tuple[dict[str, Any], bytes]:
    with attachment_transaction() as db:
        _, ticket = readable_ticket(
            db,
            current_user,
            ticket_number,
        )

        row = db.execute(
            text(
                """
                SELECT
                    a.attachment_id::text AS attachment_id,
                    a.ticket_id::text AS ticket_id,
                    a.information_request_id::text AS information_request_id,
                    a.reply_audit_id::text AS reply_audit_id,
                    a.storage_bucket,
                    a.file_name,
                    a.file_path,
                    a.mime_type,
                    a.file_size,
                    a.content_sha256,
                    a.uploaded_at
                FROM public.information_reply_attachments a
                JOIN public.audit_logs log
                  ON log.audit_id = a.reply_audit_id
                 AND log.entity_type = 'TICKET'
                 AND log.entity_id = a.ticket_id
                 AND log.action = 'STUDENT_INFORMATION_REPLY_RECEIVED'
                 AND log.outcome = 'SUCCESS'
                 AND log.details ->> 'information_request_id'
                     = a.information_request_id::text
                JOIN public.responses request
                  ON request.response_id = a.information_request_id
                 AND request.ticket_id = a.ticket_id
                 AND request.response_type = 'INFORMATION_REQUEST'
                WHERE a.ticket_id = CAST(:ticket_id AS UUID)
                  AND a.attachment_id = CAST(:attachment_id AS UUID)
                LIMIT 1
                """
            ),
            {
                "ticket_id": str(ticket["ticket_id"]),
                "attachment_id": str(attachment_id),
            },
        ).mappings().first()

        if row is None:
            raise HTTPException(
                404,
                "Information reply attachment not found or not accessible.",
            )

        attachment = dict(row)

        if attachment["storage_bucket"] != ATTACHMENT_BUCKET:
            raise HTTPException(
                503,
                "Information reply attachment storage is unavailable.",
            )

        with AttachmentStorage() as storage:
            content = storage.download(attachment["file_path"])

        if (
            len(content) != attachment["file_size"]
            or hashlib.sha256(content).hexdigest()
            != attachment["content_sha256"]
        ):
            raise HTTPException(
                503,
                "The attachment could not be verified. Please try again later.",
            )

        return public_reply_attachment(attachment), content

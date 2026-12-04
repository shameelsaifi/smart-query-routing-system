import hashlib
import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.services.attachment_storage_service import (
    ATTACHMENT_BUCKET,
    AttachmentStorage,
    StorageError,
    StorageObjectNotFound,
)
from app.services.ticket_access_service import (
    load_ticket_actor,
    lock_accessible_ticket,
)


logger = logging.getLogger(__name__)


def get_hod_ticket_details(
    current_user: dict[str, Any],
    ticket_number: str,
) -> dict[str, Any]:
    """
    Return read-only ticket details for the HOD of the
    ticket's department.
    """

    try:
        with SessionLocal() as db:
            actor = load_ticket_actor(
                db,
                current_user,
                "HOD",
            )

            # Enforces HOD department-level ticket access.
            ticket_row = lock_accessible_ticket(
                db,
                ticket_number,
                actor,
            )

            ticket = dict(ticket_row)
            ticket_id = str(ticket["ticket_id"])
            student_id = str(ticket["student_id"])

            student_row = db.execute(
                text("""
                    SELECT
                        full_name,
                        email
                    FROM public.users
                    WHERE user_id = CAST(:student_id AS UUID)
                    LIMIT 1
                """),
                {
                    "student_id": student_id,
                },
            ).mappings().first()

            query_attachment_rows = db.execute(
                text("""
                    SELECT
                        attachment_id::text AS attachment_id,
                        file_name,
                        mime_type,
                        file_size,
                        uploaded_at
                    FROM public.query_attachments
                    WHERE ticket_id = CAST(:ticket_id AS UUID)
                      AND upload_state = 'READY'
                      AND removed_at IS NULL
                    ORDER BY uploaded_at, attachment_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            information_request_rows = db.execute(
                text("""
                    SELECT
                        r.response_id::text AS request_id,
                        r.final_response_text AS message,
                        r.approval_status,
                        r.delivery_status,
                        r.recipient_email,
                        r.created_at,
                        r.approved_at,
                        r.sent_at,
                        r.responder_id::text AS responder_user_id,
                        responder.full_name AS responder_name
                    FROM public.responses r
                    LEFT JOIN public.users responder
                      ON responder.user_id = r.responder_id
                    WHERE r.ticket_id = CAST(:ticket_id AS UUID)
                      AND r.response_type = 'INFORMATION_REQUEST'
                      AND r.approval_status = 'APPROVED'
                      AND r.delivery_status = 'SENT'
                    ORDER BY r.created_at, r.response_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            student_reply_rows = db.execute(
                text("""
                    SELECT
                        log.audit_id::text AS reply_audit_id,
                        log.details ->> 'message' AS message,
                        log.details ->> 'information_request_id'
                            AS information_request_id,
                        COALESCE(
                            log.details ->> 'channel',
                            'WEB'
                        ) AS channel,
                        log.details ->> 'attachment_count'
                            AS attachment_count,
                        log.created_at,
                        log.actor_user_id::text AS student_user_id,
                        student.full_name AS student_name
                    FROM public.audit_logs log
                    LEFT JOIN public.users student
                      ON student.user_id = log.actor_user_id
                    WHERE log.entity_type = 'TICKET'
                      AND log.entity_id = CAST(:ticket_id AS UUID)
                      AND log.action = 'STUDENT_INFORMATION_REPLY_RECEIVED'
                      AND log.outcome = 'SUCCESS'
                    ORDER BY log.created_at, log.audit_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            reply_attachment_rows = db.execute(
                text("""
                    SELECT
                        a.attachment_id::text AS attachment_id,
                        a.information_request_id::text
                            AS information_request_id,
                        a.reply_audit_id::text AS reply_audit_id,
                        a.file_name,
                        a.mime_type,
                        a.file_size,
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
                    ORDER BY a.uploaded_at, a.attachment_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            status_history_rows = db.execute(
                text("""
                    SELECT
                        h.history_id::text AS history_id,
                        h.event_sequence,
                        h.previous_status,
                        h.new_status,
                        h.change_note,
                        h.changed_at,
                        h.changed_by_service,
                        h.changed_by_user_id::text
                            AS changed_by_user_id,
                        actor.full_name AS changed_by_name
                    FROM public.query_status_history h
                    LEFT JOIN public.users actor
                      ON actor.user_id = h.changed_by_user_id
                    WHERE h.ticket_id = CAST(:ticket_id AS UUID)
                    ORDER BY
                        h.event_sequence,
                        h.changed_at,
                        h.history_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            escalation_history_rows = db.execute(
                text("""
                    SELECT
                        e.escalation_id::text AS escalation_id,
                        e.department_id::text AS department_id,
                        e.escalated_from_user_id::text
                            AS escalated_from_user_id,
                        source_user.full_name AS escalated_from_name,
                        e.escalated_to_user_id::text
                            AS escalated_to_user_id,
                        target_user.full_name AS escalated_to_name,
                        e.escalated_by_user_id::text
                            AS escalated_by_user_id,
                        actor_user.full_name AS escalated_by_name,
                        e.escalated_by_service,
                        e.target_role,
                        e.escalation_type,
                        e.event_key,
                        e.reason,
                        e.escalation_status,
                        e.escalated_at,
                        e.acknowledged_at,
                        e.resolved_at
                    FROM public.escalations e
                    LEFT JOIN public.users source_user
                      ON source_user.user_id = e.escalated_from_user_id
                    LEFT JOIN public.users target_user
                      ON target_user.user_id = e.escalated_to_user_id
                    LEFT JOIN public.users actor_user
                      ON actor_user.user_id = e.escalated_by_user_id
                    WHERE e.ticket_id = CAST(:ticket_id AS UUID)
                    ORDER BY e.escalated_at, e.escalation_id
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().all()

            final_response_row = db.execute(
                text("""
                    SELECT
                        response_id::text AS response_id,
                        final_response_text,
                        approval_status,
                        delivery_status,
                        recipient_email,
                        revision,
                        created_at,
                        approved_at,
                        sent_at
                    FROM public.responses
                    WHERE ticket_id = CAST(:ticket_id AS UUID)
                      AND response_type = 'FINAL'
                    ORDER BY
                        revision DESC,
                        updated_at DESC,
                        response_id DESC
                    LIMIT 1
                """),
                {
                    "ticket_id": ticket_id,
                },
            ).mappings().first()

            # Attach each student-reply file to its corresponding reply.
            attachments_by_reply: dict[str, list[dict[str, Any]]] = {}

            for row in reply_attachment_rows:
                attachment = dict(row)
                reply_id = attachment["reply_audit_id"]

                attachments_by_reply.setdefault(
                    reply_id,
                    [],
                ).append(attachment)

            student_replies = []

            for row in student_reply_rows:
                reply = dict(row)

                reply["attachments"] = attachments_by_reply.get(
                    reply["reply_audit_id"],
                    [],
                )

                student_replies.append(reply)

            return {
                "ticket": ticket,
                "student": (
                    dict(student_row)
                    if student_row is not None
                    else None
                ),
                "query_attachments": [
                    dict(row)
                    for row in query_attachment_rows
                ],
                "information_exchange": {
                    "requests": [
                        dict(row)
                        for row in information_request_rows
                    ],
                    "replies": student_replies,
                    "can_reply": False,
                },
                "status_history": [
                    dict(row)
                    for row in status_history_rows
                ],
                "escalation_history": [
                    dict(row)
                    for row in escalation_history_rows
                ],
                "final_response": (
                    dict(final_response_row)
                    if final_response_row is not None
                    else None
                ),
                "permissions": {
                    "can_reply": False,
                    "can_edit": False,
                },
            }

    except HTTPException:
        raise

    except SQLAlchemyError as exc:
        logger.exception(
            "HOD ticket details could not be loaded."
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "Ticket details are temporarily unavailable. "
                "Please try again."
            ),
        ) from exc


def download_hod_ticket_attachment(
    current_user: dict[str, Any],
    ticket_number: str,
    attachment_id: UUID,
    attachment_type: str,
) -> tuple[dict[str, Any], bytes]:
    """
    Download a query attachment or student-reply attachment.
    HOD access is restricted to the HOD's own department.
    """

    attachment_type = attachment_type.strip().upper()

    if attachment_type not in {
        "QUERY",
        "INFORMATION_REPLY",
    }:
        raise HTTPException(
            status_code=422,
            detail="Invalid attachment type.",
        )

    try:
        with SessionLocal() as db:
            actor = load_ticket_actor(
                db,
                current_user,
                "HOD",
            )

            ticket = lock_accessible_ticket(
                db,
                ticket_number,
                actor,
            )

            ticket_id = str(ticket["ticket_id"])

            if attachment_type == "QUERY":
                row = db.execute(
                    text("""
                        SELECT
                            attachment_id::text AS attachment_id,
                            storage_bucket,
                            file_name,
                            file_path,
                            mime_type,
                            file_size,
                            content_sha256
                        FROM public.query_attachments
                        WHERE ticket_id = CAST(:ticket_id AS UUID)
                          AND attachment_id = CAST(:attachment_id AS UUID)
                          AND upload_state = 'READY'
                          AND removed_at IS NULL
                        LIMIT 1
                    """),
                    {
                        "ticket_id": ticket_id,
                        "attachment_id": str(attachment_id),
                    },
                ).mappings().first()

            else:
                row = db.execute(
                    text("""
                        SELECT
                            a.attachment_id::text AS attachment_id,
                            a.storage_bucket,
                            a.file_name,
                            a.file_path,
                            a.mime_type,
                            a.file_size,
                            a.content_sha256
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
                    """),
                    {
                        "ticket_id": ticket_id,
                        "attachment_id": str(attachment_id),
                    },
                ).mappings().first()

            if row is None:
                raise HTTPException(
                    status_code=404,
                    detail=(
                        "Attachment not found or not accessible."
                    ),
                )

            attachment = dict(row)

        if attachment["storage_bucket"] != ATTACHMENT_BUCKET:
            raise HTTPException(
                status_code=503,
                detail="Attachment storage is unavailable.",
            )

        try:
            with AttachmentStorage() as storage:
                content = storage.download(
                    attachment["file_path"]
                )

        except StorageObjectNotFound as exc:
            logger.info(
                "HOD attachment was not found in storage."
            )

            raise HTTPException(
                status_code=404,
                detail=(
                    "Attachment not found or no longer available."
                ),
            ) from exc

        except StorageError as exc:
            logger.exception(
                "HOD attachment storage failure."
            )

            raise HTTPException(
                status_code=503,
                detail="Attachment could not be downloaded.",
            ) from exc

        if (
            len(content) != attachment["file_size"]
            or hashlib.sha256(content).hexdigest()
            != attachment["content_sha256"]
        ):
            raise HTTPException(
                status_code=503,
                detail=(
                    "Attachment content could not be verified."
                ),
            )

        public_attachment = {
            "attachment_id": attachment["attachment_id"],
            "file_name": attachment["file_name"],
            "mime_type": attachment["mime_type"],
            "file_size": attachment["file_size"],
        }

        return public_attachment, content

    except HTTPException:
        raise

    except SQLAlchemyError as exc:
        logger.exception(
            "HOD attachment access could not be verified."
        )

        raise HTTPException(
            status_code=503,
            detail="Attachment access is temporarily unavailable.",
        ) from exc
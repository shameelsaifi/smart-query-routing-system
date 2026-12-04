
BEGIN;

SET LOCAL lock_timeout = '10s';


-- ============================================================
-- 1. STUDENT INFORMATION REPLY ATTACHMENTS
-- ============================================================

CREATE TABLE IF NOT EXISTS public.information_reply_attachments (
    attachment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    ticket_id UUID NOT NULL
        REFERENCES public.tickets(ticket_id)
        ON DELETE RESTRICT,

    information_request_id UUID NOT NULL
        REFERENCES public.responses(response_id)
        ON DELETE RESTRICT,

    reply_audit_id UUID NOT NULL
        REFERENCES public.audit_logs(audit_id)
        ON DELETE RESTRICT,

    uploaded_by_user_id UUID NOT NULL
        REFERENCES public.users(user_id)
        ON DELETE RESTRICT,

    storage_bucket VARCHAR(100) NOT NULL
        DEFAULT 'query-attachments',

    file_name VARCHAR(255) NOT NULL,

    file_path TEXT NOT NULL,

    mime_type VARCHAR(100) NOT NULL,

    file_size BIGINT NOT NULL,

    content_sha256 VARCHAR(64) NOT NULL,

    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),


    -- Storage and file validation constraints

    CONSTRAINT information_reply_attachments_bucket_check
        CHECK (
            storage_bucket = 'query-attachments'
        ),

    CONSTRAINT information_reply_attachments_name_check
        CHECK (
            btrim(file_name) <> ''
        ),

    CONSTRAINT information_reply_attachments_path_check
        CHECK (
            file_path ~ '^information-replies/[A-Za-z0-9._/-]+$'
            AND file_path !~ '(^|/)\.\.?(/|$)'
        ),

    CONSTRAINT information_reply_attachments_mime_check
        CHECK (
            mime_type IN (
                'application/pdf',
                'image/png',
                'image/jpeg'
            )
        ),

    CONSTRAINT information_reply_attachments_size_check
        CHECK (
            file_size BETWEEN 1 AND 5242880
        ),

    CONSTRAINT information_reply_attachments_hash_check
        CHECK (
            content_sha256 ~ '^[0-9a-f]{64}$'
        ),

    CONSTRAINT information_reply_attachments_storage_path_unique
        UNIQUE (
            storage_bucket,
            file_path
        )
);


-- ============================================================
-- 2. INDEXES
-- ============================================================

CREATE INDEX IF NOT EXISTS idx_information_reply_attachments_reply
    ON public.information_reply_attachments (
        reply_audit_id,
        uploaded_at,
        attachment_id
    );

CREATE INDEX IF NOT EXISTS idx_information_reply_attachments_ticket
    ON public.information_reply_attachments (
        ticket_id,
        information_request_id
    );


-- ============================================================
-- 3. VALIDATE ATTACHMENT LINKS
-- ============================================================

CREATE OR REPLACE FUNCTION public.sq_guard_information_reply_attachment_links()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    request_ticket_id UUID;
    reply_ticket_id UUID;
BEGIN

    -- Confirm that the referenced information request:
    -- 1. Belongs to the same ticket.
    -- 2. Is approved.
    -- 3. Has actually been sent.

    SELECT r.ticket_id
    INTO request_ticket_id
    FROM public.responses r
    WHERE r.response_id = NEW.information_request_id
      AND r.response_type = 'INFORMATION_REQUEST'
      AND r.approval_status = 'APPROVED'
      AND r.delivery_status = 'SENT';

    IF request_ticket_id IS NULL
       OR request_ticket_id <> NEW.ticket_id
    THEN
        RAISE EXCEPTION
            'Information reply attachments must reference an information request for the same ticket.'
            USING ERRCODE = '23514';
    END IF;


    -- Confirm that the attachment belongs to a valid
    -- student information-reply audit event.

    SELECT a.entity_id
    INTO reply_ticket_id
    FROM public.audit_logs a
    WHERE a.audit_id = NEW.reply_audit_id
      AND a.entity_type = 'TICKET'
      AND a.action = 'STUDENT_INFORMATION_REPLY_RECEIVED'
      AND a.outcome = 'SUCCESS'
      AND a.actor_user_id = NEW.uploaded_by_user_id
      AND a.details ->> 'channel' = 'WEB'
      AND a.details ->> 'information_request_id'
          = NEW.information_request_id::text;

    IF reply_ticket_id IS NULL
       OR reply_ticket_id <> NEW.ticket_id
    THEN
        RAISE EXCEPTION
            'Information reply attachments must reference a matching student reply audit event.'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;

END;
$$;


-- ============================================================
-- 4. ATTACHMENT VALIDATION TRIGGER
-- ============================================================

DROP TRIGGER IF EXISTS trg_information_reply_attachment_links
    ON public.information_reply_attachments;

CREATE TRIGGER trg_information_reply_attachment_links
BEFORE INSERT OR UPDATE
ON public.information_reply_attachments
FOR EACH ROW
EXECUTE FUNCTION public.sq_guard_information_reply_attachment_links();


-- ============================================================
-- 5. DATABASE SECURITY
-- ============================================================

ALTER TABLE public.information_reply_attachments
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.information_reply_attachments
FROM PUBLIC, anon, authenticated;

REVOKE ALL
ON FUNCTION public.sq_guard_information_reply_attachment_links()
FROM PUBLIC, anon, authenticated;


-- ============================================================
-- 6. DOCUMENTATION
-- ============================================================

COMMENT ON TABLE public.information_reply_attachments IS
    'Private files submitted by students with a portal reply to a delivered information request.';

COMMENT ON COLUMN public.information_reply_attachments.file_path IS
    'Private object key in the query-attachments bucket; never a public URL.';


COMMIT;

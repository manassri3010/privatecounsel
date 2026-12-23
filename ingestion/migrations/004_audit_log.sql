-- 004: the audit log (#82, decision 019): who asked what in which matter, which documents they opened,
-- logins and membership changes. Read by admins through GET /admin/audit.

CREATE TABLE audit_log (
    id           bigserial PRIMARY KEY,
    at           timestamptz NOT NULL DEFAULT now(),
    request_id   uuid NOT NULL,            -- the entries of one request share it (one per cited source)
    user_email   text,                     -- as it was then; for login_failed, the email tried;
                                           -- null for the admin command line
    matter_id    text,                     -- no foreign key: entries outlive the matter
    action       text NOT NULL CHECK (action IN
                     ('ask', 'open_document', 'upload', 'login', 'login_failed', 'membership_change')),
    question     text,                     -- client data: backed up with everything else
    document_id  bigint,
    title        text,
    page_start   integer,
    page_end     integer,
    target_email text,                     -- membership_change: who was added or removed
    change       text CHECK (change IN ('added', 'removed'))
);
CREATE INDEX audit_log_at ON audit_log (at DESC, id DESC);
CREATE INDEX audit_log_user ON audit_log (user_email, at DESC);
CREATE INDEX audit_log_matter ON audit_log (matter_id, at DESC);

-- Insert-only. Updates and truncation are always refused. Deleting is refused unless the transaction has
-- set privatecounsel.audit_purge, which only the purge-audit admin command does, for old entries.
CREATE FUNCTION audit_log_insert_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('privatecounsel.audit_purge', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit_log is insert-only (%)', TG_OP;
END $$;

CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_insert_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_insert_only();

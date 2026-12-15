-- Optional private migration after ordinary_natural_archive_v2.sql.
-- No grants. The review role needs read/insert/delete for unspent enrollment
-- challenges, read/insert for candidates and read-only access to withdrawals.
BEGIN;
-- The host may request consumption, but cannot backdate the trusted
-- WebAuthn receipt or insert an already-consumed intent.
CREATE FUNCTION nico_review_natural_receipt_time() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.consumed_at IS NOT NULL THEN
            RAISE EXCEPTION 'unissued natural challenge';
        END IF;
    ELSIF NEW.consumed_at IS NOT NULL THEN
        NEW.consumed_at := clock_timestamp();
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER nico_review_natural_receipt_time
BEFORE INSERT OR UPDATE ON nico_review_natural_intent
FOR EACH ROW EXECUTE FUNCTION nico_review_natural_receipt_time();
CREATE TABLE nico_review_natural_enrollment (
    root TEXT PRIMARY KEY REFERENCES nico_review_heads(root),
    grant_id TEXT NOT NULL,
    session_sha256 TEXT NOT NULL,
    challenge_sha256 TEXT NOT NULL UNIQUE,
    issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CHECK (issued_at < expires_at AND expires_at <= issued_at + interval '2 minutes')
);
CREATE TABLE nico_review_natural_candidate (
    root TEXT PRIMARY KEY REFERENCES nico_review_natural_enrollment(root),
    candidate_sha256 TEXT NOT NULL UNIQUE,
    credential_id BYTEA NOT NULL UNIQUE CHECK (octet_length(credential_id) BETWEEN 1 AND 1023),
    public_key BYTEA NOT NULL CHECK (octet_length(public_key) BETWEEN 1 AND 1024),
    counter BIGINT NOT NULL CHECK (counter BETWEEN 0 AND 4294967295),
    response_sha256 TEXT NOT NULL UNIQUE,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
-- Only the private withdrawal authority can append a deny record. Share the
-- review transaction lock with every check and reject withdrawal edits.
CREATE TABLE nico_review_natural_withdrawals (
    subject_sha256 TEXT PRIMARY KEY CHECK (subject_sha256 ~ '^[0-9a-f]{64}$'),
    withdrawn_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION nico_review_guard_natural_withdrawal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'immutable natural withdrawal';
    END IF;
    PERFORM pg_advisory_xact_lock(1648338191, 1936876918);
    RETURN NEW;
END;
$$;
CREATE TRIGGER nico_review_guard_natural_withdrawal
BEFORE INSERT OR UPDATE OR DELETE ON nico_review_natural_withdrawals
FOR EACH ROW EXECUTE FUNCTION nico_review_guard_natural_withdrawal();
REVOKE ALL ON nico_review_natural_enrollment, nico_review_natural_candidate,
              nico_review_natural_withdrawals FROM PUBLIC;
COMMIT;

-- Private review store only. Explicit owner migration, never application startup.
-- The runtime role may replace only unconsumed challenges. Originals and reads
-- are append-only. Keep these tables out of public, requester and export roles.
BEGIN;
CREATE TABLE nico_review_natural_intent (
    root TEXT PRIMARY KEY REFERENCES nico_review_heads(root),
    previous TEXT NOT NULL REFERENCES nico_review_decisions(receipt),
    session_sha256 TEXT NOT NULL,
    challenge_sha256 TEXT NOT NULL UNIQUE,
    issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    operation TEXT NOT NULL UNIQUE,
    consumed_at TIMESTAMPTZ,
    CHECK (issued_at < expires_at AND expires_at <= issued_at + interval '2 minutes'),
    CHECK (consumed_at IS NULL OR (issued_at <= consumed_at AND consumed_at < expires_at))
);
-- Even a lost response must leave the original claim intact. Never let
-- a retry replace the archived event or reset consumption.
CREATE FUNCTION nico_review_keep_natural_claim() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.consumed_at IS NOT NULL THEN
        RAISE EXCEPTION 'natural operation already claimed';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF NEW.consumed_at IS NULL OR
       (to_jsonb(NEW) - 'consumed_at') IS DISTINCT FROM (to_jsonb(OLD) - 'consumed_at') THEN
        RAISE EXCEPTION 'invalid natural operation transition';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER nico_review_keep_natural_claim
BEFORE UPDATE OR DELETE ON nico_review_natural_intent
FOR EACH ROW EXECUTE FUNCTION nico_review_keep_natural_claim();
CREATE TABLE nico_review_natural_original (
    operation TEXT PRIMARY KEY REFERENCES nico_review_natural_intent(operation),
    original_sha256 TEXT NOT NULL UNIQUE,
    original BYTEA NOT NULL CHECK (octet_length(original) BETWEEN 1 AND 262144),
    scope_sha256 TEXT NOT NULL UNIQUE,
    signed_at TIMESTAMPTZ NOT NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (signed_at <= archived_at)
);
CREATE TABLE nico_review_natural_reads (
    receipt TEXT NOT NULL REFERENCES nico_review_decisions(receipt),
    grant_id TEXT NOT NULL REFERENCES nico_review_grants(grant_id),
    read_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON nico_review_natural_intent, nico_review_natural_original,
              nico_review_natural_reads FROM PUBLIC;
COMMIT;

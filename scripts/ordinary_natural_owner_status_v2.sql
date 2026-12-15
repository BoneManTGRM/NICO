-- Unapplied. Use the existing protected non-login archive owner only.
-- Fresh objects, no replacement, no policy data and no reader grants.
-- Install privately with owner-only default ACLs. A missing pin denies.
-- The independently approved singleton must be sealed against owner DML
-- before reader access. See docs/ordinary-natural-custody-v2.md.
BEGIN;
SET LOCAL search_path = pg_catalog;

CREATE SCHEMA nico_owner_status_private_v2;
REVOKE ALL ON SCHEMA nico_owner_status_private_v2 FROM PUBLIC;

-- One immutable installation per approved release/profile. No defaults
-- containing comparison material (definitions are catalog-visible).
CREATE TABLE nico_owner_status_private_v2.pin (
    singleton boolean PRIMARY KEY CHECK (singleton),
    reader_oid oid NOT NULL,
    principal text COLLATE "C" NOT NULL CHECK (principal = 'github:235159333'),
    purpose text COLLATE "C" NOT NULL CHECK (purpose = 'natural_source_only'),
    capture text NOT NULL,
    root text NOT NULL,
    scope text NOT NULL,
    owner_binding text NOT NULL,
    reviewer_binding text NOT NULL CHECK (owner_binding <> reviewer_binding),
    candidate text NOT NULL,
    signing_grant text NOT NULL,
    signer text NOT NULL,
    valid_from timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    pin_sha256 text NOT NULL,
    CHECK (isfinite(valid_from) AND isfinite(expires_at) AND valid_from < expires_at)
);
REVOKE ALL ON nico_owner_status_private_v2.pin FROM PUBLIC;

-- Do not inline private relations into the reader's query plan. No arguments,
-- dynamic SQL, session-selected comparison values, or row locks. Even a
-- direct invocation yields only the same two bounded fields.
CREATE FUNCTION nico_owner_status_private_v2.read_status()
RETURNS TABLE (verdict text, reason text)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET row_security = off
ROWS 1
AS $body$
DECLARE
    p nico_owner_status_private_v2.pin%ROWTYPE;
    k public.nico_review_natural_candidate%ROWTYPE;
    enrollment text;
    slot_count bigint;
    active_count bigint;
BEGIN
    verdict := 'UNVERIFIED';
    reason := 'Verify the protected release pin and reader.';
    SELECT * INTO STRICT p FROM ONLY nico_owner_status_private_v2.pin;
    IF pg_is_in_recovery() OR current_setting('transaction_read_only') <> 'on'
       OR current_setting('transaction_isolation') <> 'repeatable read'
       OR has_table_privilege('nico_owner_status_private_v2.pin', 'INSERT,UPDATE,DELETE,TRUNCATE')
       OR has_any_column_privilege('nico_owner_status_private_v2.pin', 'INSERT,UPDATE')
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname = session_user AND oid = p.reader_oid
                      AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication))
       OR EXISTS (SELECT FROM pg_auth_members WHERE member = p.reader_oid)
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname = current_user
                      AND NOT (rolsuper OR rolcanlogin OR rolbypassrls))
       OR (SELECT count(*) FROM pg_class t
           WHERE t.oid IN ('public.nico_review_roles'::regclass,
                           'public.nico_review_natural_candidate'::regclass,
                           'public.nico_review_natural_enrollment'::regclass,
                           'public.nico_review_natural_withdrawals'::regclass,
                           'nico_owner_status_private_v2.pin'::regclass)
             AND t.relkind = 'r' AND t.relpersistence = 'p' AND NOT t.relrowsecurity
             AND NOT EXISTS (SELECT FROM pg_inherits WHERE inhparent = t.oid)) <> 5
       OR EXISTS (SELECT FROM unnest(ARRAY[p.root, p.capture, p.scope, p.owner_binding,
                                           p.reviewer_binding, p.candidate, p.signing_grant, p.signer]) x
                  WHERE x IS NULL OR x !~ '^[0-9a-f]{64}$' OR x = repeat('0', 64))
       -- The independent release readback binds this exact pin and table OID.
       -- Compare only inside the private schema, never against reader input.
       OR p.pin_sha256 COLLATE "C" IS DISTINCT FROM encode(sha256(convert_to(
           replace(json_build_array(p.reader_oid::bigint, p.principal, p.purpose, p.capture,
               p.root, p.scope, p.owner_binding, p.reviewer_binding, p.candidate,
               p.signing_grant, p.signer,
               to_char(p.valid_from AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
               to_char(p.expires_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
           )::text, ' ', ''), 'UTF8')), 'hex')
    THEN
        RETURN NEXT;
        RETURN;
    END IF;

    SELECT count(*), count(*) FILTER (WHERE binding COLLATE "C" = p.owner_binding AND withdrawn IS FALSE)
    INTO slot_count, active_count FROM ONLY public.nico_review_roles WHERE slot = 'owner';
    IF slot_count = 0 THEN
        RETURN QUERY SELECT 'ABSENT'::text, 'Refer the vacant owner slot to the release owner.'::text;
        RETURN;
    ELSIF slot_count <> 1 OR active_count <> 1 THEN
        RETURN QUERY SELECT 'CONFLICT'::text, 'Reconcile the private owner binding.'::text;
        RETURN;
    END IF;

    SELECT count(*), count(*) FILTER (WHERE binding COLLATE "C" = p.reviewer_binding AND withdrawn IS FALSE)
    INTO slot_count, active_count FROM ONLY public.nico_review_roles WHERE slot = 'reviewer';
    IF slot_count <> 1 OR active_count <> 1 THEN
        RETURN QUERY SELECT 'CONFLICT'::text, 'Reconcile the private countersigner.'::text;
        RETURN;
    END IF;

    IF EXISTS (SELECT FROM ONLY public.nico_review_natural_withdrawals
               WHERE subject_sha256 IN (p.signing_grant, p.signer, p.candidate))
       OR clock_timestamp() < p.valid_from OR clock_timestamp() >= p.expires_at THEN
        RETURN QUERY SELECT 'CONFLICT'::text, 'Check signing authority and validity.'::text;
        RETURN;
    END IF;

    BEGIN
        SELECT * INTO STRICT k FROM ONLY public.nico_review_natural_candidate WHERE root = p.root;
    EXCEPTION WHEN no_data_found THEN
        RETURN QUERY SELECT 'ABSENT'::text, 'Confirm separate passkey enrollment.'::text;
        RETURN;
    END;
    SELECT grant_id INTO STRICT enrollment FROM ONLY public.nico_review_natural_enrollment WHERE root = p.root;
    -- Match _fingerprint's compact ASCII and unpadded base64url encoding.
    IF enrollment IS NULL OR enrollment !~ '^[0-9a-f]{64}$' OR enrollment = repeat('0', 64)
       OR k.response_sha256 !~ '^[0-9a-f]{64}$' OR k.response_sha256 = repeat('0', 64)
       OR k.candidate_sha256 COLLATE "C" IS DISTINCT FROM p.candidate
       OR p.candidate COLLATE "C" IS DISTINCT FROM encode(sha256(convert_to(
           replace(json_build_array('nico.natural-source.webauthn-es256.v1', p.principal,
               enrollment, translate(encode(k.credential_id,'base64'), E'+/=\n\r', '-_'),
               translate(encode(k.public_key,'base64'), E'+/=\n\r', '-_'),
               k.counter, k.response_sha256)::text, ' ', ''), 'UTF8')), 'hex')
       OR EXISTS (SELECT FROM ONLY public.nico_review_natural_withdrawals WHERE subject_sha256 = enrollment)
    THEN
        RETURN QUERY SELECT 'CONFLICT'::text, 'Reconcile the enrolled signing candidate.'::text;
        RETURN;
    END IF;

    IF clock_timestamp() >= p.valid_from AND clock_timestamp() < p.expires_at THEN
        RETURN QUERY SELECT 'MATCH'::text, 'Require the locked signing precheck.'::text;
    ELSE
        RETURN QUERY SELECT 'CONFLICT'::text, 'Check signing authority and validity.'::text;
    END IF;
EXCEPTION WHEN OTHERS THEN
    RETURN QUERY SELECT 'UNVERIFIED'::text, 'Verify the protected release pin and reader.'::text;
END;
$body$;
REVOKE ALL ON FUNCTION nico_owner_status_private_v2.read_status() FROM PUBLIC;

CREATE VIEW public.nico_review_owner_status_v2 WITH (security_barrier=true) AS
SELECT verdict, reason FROM nico_owner_status_private_v2.read_status();
REVOKE ALL ON public.nico_review_owner_status_v2 FROM PUBLIC;
COMMIT;

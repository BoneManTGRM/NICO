"""Immutable installer input. No connection or executable entry point."""

TEMPLATE = r"""REVOKE ALL ON DATABASE @DB@ FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE ROLE nico_runtime_1953 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE nico_migrate_1953 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE nico_lock_1953 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE nico_signin_owner_1953 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE nico_signin_client_1953 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE SCHEMA @G@ AUTHORIZATION postgres;
CREATE SCHEMA nico_signin_1953 AUTHORIZATION nico_signin_owner_1953;
REVOKE ALL ON SCHEMA @G@, nico_signin_1953 FROM PUBLIC;
GRANT USAGE ON SCHEMA @G@ TO nico_runtime_1953, nico_lock_1953, nico_migrate_1953;
GRANT USAGE ON SCHEMA nico_signin_1953 TO nico_signin_client_1953;
CREATE TABLE @G@.customers (
  customer_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.projects (
  project_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.authorized_repositories (
  repository_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  repository TEXT NOT NULL,
  authorization_scope JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.assessment_runs (
  run_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  workflow TEXT NOT NULL,
  status TEXT NOT NULL,
  payload JSONB NOT NULL,
  risk_trend TEXT,
  dependency_trend TEXT,
  ci_reliability_trend TEXT,
  qa_readiness_trend TEXT,
  backlog_health_trend TEXT,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.scanner_runs (
  scan_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.evidence_items (
  evidence_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  run_id TEXT,
  filename TEXT NOT NULL,
  content_type TEXT,
  size_bytes INTEGER NOT NULL,
  metadata JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.reports (
  report_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  format TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.client_jobs (
  job_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.client_job_exports (
  export_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  customer_id TEXT,
  project_id TEXT,
  format TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.approval_queue_items (
  approval_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.draft_pr_records (
  draft_pr_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  approval_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE @G@.audit_log (
  audit_id TEXT PRIMARY KEY,
  customer_id TEXT,
  project_id TEXT,
  action TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX scanner_runs_recovery_status_updated_idx
  ON @G@.scanner_runs (status, updated_at DESC);

CREATE INDEX assessment_runs_recovery_status_created_idx
  ON @G@.assessment_runs (workflow, status, created_at DESC);

CREATE INDEX audit_log_action_scope_created_idx
  ON @G@.audit_log (action, customer_id, project_id, created_at DESC);

CREATE INDEX audit_log_action_created_idx
  ON @G@.audit_log (action, created_at DESC);
CREATE TABLE @G@.scanner_raw_artifacts (
  artifact_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  scan_id TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  repository TEXT NOT NULL,
  commit_sha TEXT NOT NULL,
  scanner_name TEXT NOT NULL,
  raw_sha256 TEXT NOT NULL,
  gzip_sha256 TEXT NOT NULL,
  gzip_blob BYTEA NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE (scan_id, scanner_name)
);
CREATE TABLE @G@.approved_delivery_access (
  access_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  report_id TEXT NOT NULL,
  approval_id TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  max_downloads INTEGER NOT NULL,
  download_count INTEGER NOT NULL DEFAULT 0,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX idx_approved_delivery_access_scope
  ON @G@.approved_delivery_access (customer_id, project_id, run_id);
CREATE TABLE @G@.approved_delivery_receipts (
  receipt_id TEXT PRIMARY KEY,
  access_id TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  report_id TEXT NOT NULL,
  approval_id TEXT NOT NULL,
  recipient_label TEXT,
  delivered_at TIMESTAMPTZ NOT NULL,
  receipt_sha256 TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX idx_approved_delivery_receipts_scope
  ON @G@.approved_delivery_receipts (customer_id, project_id, run_id, delivered_at DESC);
CREATE INDEX idx_approved_delivery_receipts_access
  ON @G@.approved_delivery_receipts (access_id, delivered_at DESC);
CREATE TABLE @G@.approved_delivery_acknowledgments (
  acknowledgment_id TEXT PRIMARY KEY,
  receipt_id TEXT UNIQUE NOT NULL,
  access_id TEXT NOT NULL,
  customer_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  report_id TEXT NOT NULL,
  approval_id TEXT NOT NULL,
  acknowledged_by TEXT NOT NULL,
  acknowledged_at TIMESTAMPTZ NOT NULL,
  acknowledgment_sha256 TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX idx_approved_delivery_ack_scope
  ON @G@.approved_delivery_acknowledgments (customer_id, project_id, run_id, acknowledged_at DESC);
CREATE INDEX idx_approved_delivery_ack_access
  ON @G@.approved_delivery_acknowledgments (access_id, acknowledged_at DESC);
CREATE TABLE @G@.nico_schema_migrations (
  version TEXT PRIMARY KEY,
  contract_sha256 TEXT NOT NULL,
  applied_at TIMESTAMPTZ NOT NULL,
  verified_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE @G@.nico_comprehensive_runs (
            run_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            repository TEXT NOT NULL,
            commit_sha TEXT NOT NULL,
            evidence_ledger_id TEXT NOT NULL,
            status TEXT NOT NULL,
            revision INTEGER NOT NULL,
            terminal BOOLEAN NOT NULL,
            integrity_sha256 TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            payload JSONB NOT NULL
        );
CREATE TABLE @G@.nico_comprehensive_final_report_jobs (
            lease_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            status TEXT NOT NULL,
            started_epoch DOUBLE PRECISION NOT NULL,
            heartbeat_epoch DOUBLE PRECISION NOT NULL,
            updated_at TEXT NOT NULL
        );
CREATE TABLE @G@.nico_comprehensive_review_history_commitments (
            run_id TEXT PRIMARY KEY,
            event_count INTEGER NOT NULL,
            chain_sha256 TEXT NOT NULL
        );
CREATE TABLE @G@.nico_comprehensive_browser_projections (
            run_id TEXT PRIMARY KEY,
            revision INTEGER NOT NULL,
            run_integrity_sha256 TEXT NOT NULL,
            projection_sha256 TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            projection JSONB NOT NULL
        );
CREATE TABLE @G@.nico_comprehensive_intake_reservations (
            run_id TEXT PRIMARY KEY,
            request_sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            lease_id TEXT NOT NULL,
            lease_until_epoch DOUBLE PRECISION NOT NULL,
            attempt_count INTEGER NOT NULL,
            failure_code TEXT NOT NULL,
            failure_retryable BOOLEAN NOT NULL,
            accepted_commit_sha TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            payload JSONB NOT NULL
        );
CREATE TABLE @G@.nico_self_serve_report_grants (
    run_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN ('prepared','active','revoked')),
    authority_json TEXT NOT NULL, seals_json TEXT NOT NULL,
    PRIMARY KEY (run_id, revision)
);
CREATE TABLE @G@.nico_self_serve_retained_editions (
    run_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK (revision > 0),
    locale TEXT NOT NULL CHECK (locale IN ('en', 'es-MX')),
    digest TEXT NOT NULL, size INTEGER NOT NULL, content BYTEA NOT NULL,
    PRIMARY KEY (run_id, revision, locale)
);
CREATE TABLE @G@.nico_requester_activity (attempt pg_catalog.uuid PRIMARY KEY);
CREATE TABLE @G@.approved_delivery_rate_limits (
  bucket_key TEXT PRIMARY KEY,
  route TEXT NOT NULL,
  window_started_at BIGINT NOT NULL,
  expires_at BIGINT NOT NULL,
  request_count INTEGER NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_approved_delivery_rate_limits_expiry ON @G@.approved_delivery_rate_limits (expires_at);
CREATE TABLE nico_signin_1953.nico_self_serve_oauth_pending (
    state_hash BYTEA NOT NULL PRIMARY KEY,
    browser_hash BYTEA NOT NULL,
    redirect_uri TEXT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    verifier TEXT NOT NULL,
    intake_json TEXT
);
ALTER TABLE nico_signin_1953.nico_self_serve_oauth_pending OWNER TO nico_signin_owner_1953;
CREATE TABLE nico_signin_1953.nico_self_serve_requester_prefill (
    session_hash BYTEA NOT NULL PRIMARY KEY,
    actor_id BIGINT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    intake_json TEXT NOT NULL
);
ALTER TABLE nico_signin_1953.nico_self_serve_requester_prefill OWNER TO nico_signin_owner_1953;

ALTER TABLE @G@.nico_requester_activity OWNER TO nico_migrate_1953;
ALTER TABLE @G@.approved_delivery_rate_limits OWNER TO nico_migrate_1953;
INSERT INTO @G@.nico_schema_migrations(version,contract_sha256,applied_at,verified_at)
VALUES ('2026.09.08.1','8ab54b42689aa75fdb3bd40ca4582491eaf585ac6a7c73117cb7d9d200d5e534',transaction_timestamp(),transaction_timestamp());
GRANT INSERT ("approval_id","created_at","customer_id","payload","project_id","status","updated_at") ON TABLE @G@."approval_queue_items" TO nico_runtime_1953;
GRANT SELECT ("approval_id","created_at","customer_id","payload","project_id","status","updated_at") ON TABLE @G@."approval_queue_items" TO nico_runtime_1953;
GRANT UPDATE ("payload","status","updated_at") ON TABLE @G@."approval_queue_items" TO nico_runtime_1953;
GRANT INSERT ("access_id","approval_id","created_at","customer_id","download_count","expires_at","max_downloads","payload","project_id","report_id","run_id","status","token_hash","updated_at") ON TABLE @G@."approved_delivery_access" TO nico_runtime_1953;
GRANT SELECT ("access_id","approval_id","created_at","customer_id","download_count","expires_at","max_downloads","payload","project_id","report_id","run_id","status","token_hash","updated_at") ON TABLE @G@."approved_delivery_access" TO nico_runtime_1953;
GRANT UPDATE ("download_count","expires_at","max_downloads","payload","status","updated_at") ON TABLE @G@."approved_delivery_access" TO nico_runtime_1953;
GRANT INSERT ("access_id","acknowledged_at","acknowledged_by","acknowledgment_id","acknowledgment_sha256","approval_id","created_at","customer_id","payload","project_id","receipt_id","report_id","run_id") ON TABLE @G@."approved_delivery_acknowledgments" TO nico_runtime_1953;
GRANT SELECT ("access_id","acknowledged_at","acknowledged_by","acknowledgment_id","acknowledgment_sha256","approval_id","created_at","customer_id","payload","project_id","receipt_id","report_id","run_id") ON TABLE @G@."approved_delivery_acknowledgments" TO nico_runtime_1953;
GRANT DELETE ON TABLE @G@."approved_delivery_rate_limits" TO nico_runtime_1953;
GRANT INSERT ("bucket_key","expires_at","request_count","route","updated_at","window_started_at") ON TABLE @G@."approved_delivery_rate_limits" TO nico_runtime_1953;
GRANT SELECT ("bucket_key","expires_at","request_count") ON TABLE @G@."approved_delivery_rate_limits" TO nico_runtime_1953;
GRANT UPDATE ("request_count","updated_at") ON TABLE @G@."approved_delivery_rate_limits" TO nico_runtime_1953;
GRANT INSERT ("access_id","approval_id","created_at","customer_id","delivered_at","payload","project_id","receipt_id","receipt_sha256","recipient_label","report_id","run_id") ON TABLE @G@."approved_delivery_receipts" TO nico_runtime_1953;
GRANT SELECT ("access_id","approval_id","created_at","customer_id","delivered_at","payload","project_id","receipt_id","receipt_sha256","recipient_label","report_id","run_id") ON TABLE @G@."approved_delivery_receipts" TO nico_runtime_1953;
GRANT INSERT ("backlog_health_trend","ci_reliability_trend","created_at","customer_id","dependency_trend","payload","project_id","qa_readiness_trend","risk_trend","run_id","status","workflow") ON TABLE @G@."assessment_runs" TO nico_runtime_1953;
GRANT SELECT ("backlog_health_trend","ci_reliability_trend","created_at","customer_id","dependency_trend","payload","project_id","qa_readiness_trend","risk_trend","run_id","status","workflow") ON TABLE @G@."assessment_runs" TO nico_runtime_1953;
GRANT UPDATE ("customer_id","payload","project_id","status","workflow") ON TABLE @G@."assessment_runs" TO nico_runtime_1953;
GRANT INSERT ("action","audit_id","created_at","customer_id","payload","project_id") ON TABLE @G@."audit_log" TO nico_runtime_1953;
GRANT SELECT ("action","audit_id","created_at","customer_id","payload","project_id") ON TABLE @G@."audit_log" TO nico_runtime_1953;
GRANT UPDATE ("payload") ON TABLE @G@."audit_log" TO nico_runtime_1953;
GRANT INSERT ("authorization_scope","created_at","customer_id","project_id","repository","repository_id") ON TABLE @G@."authorized_repositories" TO nico_runtime_1953;
GRANT SELECT ("authorization_scope","created_at","customer_id","project_id","repository","repository_id") ON TABLE @G@."authorized_repositories" TO nico_runtime_1953;
GRANT UPDATE ("authorization_scope","customer_id","project_id","repository") ON TABLE @G@."authorized_repositories" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","export_id","format","job_id","payload","project_id") ON TABLE @G@."client_job_exports" TO nico_runtime_1953;
GRANT SELECT ("created_at","customer_id","export_id","format","job_id","payload","project_id") ON TABLE @G@."client_job_exports" TO nico_runtime_1953;
GRANT UPDATE ("format","payload") ON TABLE @G@."client_job_exports" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","job_id","payload","project_id","status","updated_at") ON TABLE @G@."client_jobs" TO nico_runtime_1953;
GRANT SELECT ON TABLE @G@."client_jobs" TO nico_runtime_1953;
GRANT UPDATE ("payload","status","updated_at") ON TABLE @G@."client_jobs" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","name") ON TABLE @G@."customers" TO nico_runtime_1953;
GRANT SELECT ("created_at","customer_id","name") ON TABLE @G@."customers" TO nico_runtime_1953;
GRANT UPDATE ("name") ON TABLE @G@."customers" TO nico_runtime_1953;
GRANT INSERT ("approval_id","created_at","customer_id","draft_pr_id","payload","project_id","status") ON TABLE @G@."draft_pr_records" TO nico_runtime_1953;
GRANT SELECT ("approval_id","created_at","customer_id","draft_pr_id","payload","project_id","status") ON TABLE @G@."draft_pr_records" TO nico_runtime_1953;
GRANT UPDATE ("payload","status") ON TABLE @G@."draft_pr_records" TO nico_runtime_1953;
GRANT INSERT ("content_type","created_at","customer_id","evidence_id","filename","metadata","project_id","run_id","size_bytes") ON TABLE @G@."evidence_items" TO nico_runtime_1953;
GRANT SELECT ("content_type","created_at","customer_id","evidence_id","filename","metadata","project_id","run_id","size_bytes") ON TABLE @G@."evidence_items" TO nico_runtime_1953;
GRANT UPDATE ("content_type","customer_id","filename","metadata","project_id","run_id","size_bytes") ON TABLE @G@."evidence_items" TO nico_runtime_1953;
GRANT INSERT ("projection","projection_sha256","revision","run_id","run_integrity_sha256","updated_at") ON TABLE @G@."nico_comprehensive_browser_projections" TO nico_runtime_1953;
GRANT SELECT ("projection","projection_sha256","revision","run_id","run_integrity_sha256","updated_at") ON TABLE @G@."nico_comprehensive_browser_projections" TO nico_runtime_1953;
GRANT UPDATE ("projection","projection_sha256","revision","run_integrity_sha256","updated_at") ON TABLE @G@."nico_comprehensive_browser_projections" TO nico_runtime_1953;
GRANT INSERT ("heartbeat_epoch","lease_id","run_id","started_epoch","status","updated_at") ON TABLE @G@."nico_comprehensive_final_report_jobs" TO nico_runtime_1953;
GRANT SELECT ("heartbeat_epoch","lease_id","run_id","started_epoch","status","updated_at") ON TABLE @G@."nico_comprehensive_final_report_jobs" TO nico_runtime_1953;
GRANT UPDATE ("heartbeat_epoch","started_epoch","status","updated_at") ON TABLE @G@."nico_comprehensive_final_report_jobs" TO nico_runtime_1953;
GRANT INSERT ("accepted_commit_sha","attempt_count","failure_code","failure_retryable","lease_id","lease_until_epoch","payload","request_sha256","run_id","status","updated_at") ON TABLE @G@."nico_comprehensive_intake_reservations" TO nico_runtime_1953;
GRANT SELECT ("accepted_commit_sha","attempt_count","failure_code","failure_retryable","lease_id","lease_until_epoch","payload","request_sha256","run_id","status","updated_at") ON TABLE @G@."nico_comprehensive_intake_reservations" TO nico_runtime_1953;
GRANT UPDATE ("accepted_commit_sha","attempt_count","failure_code","failure_retryable","lease_id","lease_until_epoch","payload","status","updated_at") ON TABLE @G@."nico_comprehensive_intake_reservations" TO nico_runtime_1953;
GRANT INSERT ("chain_sha256","event_count","run_id") ON TABLE @G@."nico_comprehensive_review_history_commitments" TO nico_runtime_1953;
GRANT SELECT ON TABLE @G@."nico_comprehensive_review_history_commitments" TO nico_runtime_1953;
GRANT UPDATE ("chain_sha256","event_count") ON TABLE @G@."nico_comprehensive_review_history_commitments" TO nico_runtime_1953;
GRANT INSERT ("commit_sha","customer_id","evidence_ledger_id","integrity_sha256","payload","project_id","repository","revision","run_id","status","terminal","updated_at") ON TABLE @G@."nico_comprehensive_runs" TO nico_runtime_1953;
GRANT SELECT ON TABLE @G@."nico_comprehensive_runs" TO nico_runtime_1953;
GRANT UPDATE ("commit_sha","customer_id","evidence_ledger_id","integrity_sha256","payload","project_id","repository","revision","status","terminal","updated_at") ON TABLE @G@."nico_comprehensive_runs" TO nico_runtime_1953;
GRANT DELETE ON TABLE @G@."nico_requester_activity" TO nico_runtime_1953;
GRANT INSERT ("attempt") ON TABLE @G@."nico_requester_activity" TO nico_runtime_1953;
GRANT SELECT ON TABLE @G@."nico_requester_activity" TO nico_runtime_1953;
GRANT SELECT ("applied_at","contract_sha256","verified_at","version") ON TABLE @G@."nico_schema_migrations" TO nico_runtime_1953;
GRANT INSERT ("authority_json","revision","run_id","seals_json","state") ON TABLE @G@."nico_self_serve_report_grants" TO nico_runtime_1953;
GRANT SELECT ("authority_json","revision","run_id","seals_json","state") ON TABLE @G@."nico_self_serve_report_grants" TO nico_runtime_1953;
GRANT UPDATE ("seals_json","state") ON TABLE @G@."nico_self_serve_report_grants" TO nico_runtime_1953;
GRANT INSERT ("content","digest","locale","revision","run_id","size") ON TABLE @G@."nico_self_serve_retained_editions" TO nico_runtime_1953;
GRANT SELECT ("content","digest","locale","revision","run_id","size") ON TABLE @G@."nico_self_serve_retained_editions" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","name","project_id") ON TABLE @G@."projects" TO nico_runtime_1953;
GRANT SELECT ("created_at","customer_id","name","project_id") ON TABLE @G@."projects" TO nico_runtime_1953;
GRANT UPDATE ("customer_id","name") ON TABLE @G@."projects" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","format","payload","project_id","report_id","run_id") ON TABLE @G@."reports" TO nico_runtime_1953;
GRANT SELECT ("created_at","customer_id","format","payload","project_id","report_id","run_id") ON TABLE @G@."reports" TO nico_runtime_1953;
GRANT UPDATE ("customer_id","format","payload","project_id","run_id") ON TABLE @G@."reports" TO nico_runtime_1953;
GRANT INSERT ("artifact_id","commit_sha","created_at","customer_id","gzip_blob","gzip_sha256","project_id","raw_sha256","repository","run_id","scan_id","scanner_name") ON TABLE @G@."scanner_raw_artifacts" TO nico_runtime_1953;
GRANT SELECT ("artifact_id","commit_sha","created_at","customer_id","gzip_blob","gzip_sha256","project_id","raw_sha256","repository","run_id","scan_id","scanner_name") ON TABLE @G@."scanner_raw_artifacts" TO nico_runtime_1953;
GRANT INSERT ("created_at","customer_id","payload","project_id","scan_id","status","updated_at") ON TABLE @G@."scanner_runs" TO nico_runtime_1953;
GRANT SELECT ("created_at","customer_id","payload","project_id","scan_id","status","updated_at") ON TABLE @G@."scanner_runs" TO nico_runtime_1953;
GRANT UPDATE ("payload","status","updated_at") ON TABLE @G@."scanner_runs" TO nico_runtime_1953;
GRANT DELETE ON TABLE nico_signin_1953."nico_self_serve_oauth_pending" TO nico_signin_client_1953;
GRANT INSERT ("browser_hash","expires_at","intake_json","redirect_uri","state_hash","verifier") ON TABLE nico_signin_1953."nico_self_serve_oauth_pending" TO nico_signin_client_1953;
GRANT SELECT ("browser_hash","expires_at","intake_json","redirect_uri","state_hash","verifier") ON TABLE nico_signin_1953."nico_self_serve_oauth_pending" TO nico_signin_client_1953;
GRANT DELETE ON TABLE nico_signin_1953."nico_self_serve_requester_prefill" TO nico_signin_client_1953;
GRANT INSERT ("actor_id","expires_at","intake_json","session_hash") ON TABLE nico_signin_1953."nico_self_serve_requester_prefill" TO nico_signin_client_1953;
GRANT SELECT ("actor_id","expires_at","intake_json","session_hash") ON TABLE nico_signin_1953."nico_self_serve_requester_prefill" TO nico_signin_client_1953;
GRANT UPDATE ("intake_json","session_hash") ON TABLE nico_signin_1953."nico_self_serve_requester_prefill" TO nico_signin_client_1953;
CREATE FUNCTION @G@.nico_lock_requester_activity(p_attempt pg_catalog.uuid)
RETURNS boolean
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $fn$
DECLARE matched boolean;
BEGIN
  SELECT true INTO matched FROM @G@.nico_requester_activity AS activity
  WHERE activity.attempt=p_attempt AND EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attnum=1
      JOIN pg_catalog.pg_index i ON i.indrelid=c.oid AND i.indisprimary
      WHERE n.nspname='@G@' AND c.relname='nico_requester_activity'
        AND c.relkind='r' AND c.relpersistence='p'
        AND NOT (c.relrowsecurity OR c.relispartition OR c.relhassubclass)
        AND NOT c.relhastriggers AND NOT c.relhasrules
        AND c.relnatts=1 AND NOT a.attisdropped AND a.attname='attempt'
        AND a.atttypid='pg_catalog.uuid'::regtype AND a.attnotnull AND NOT a.atthasdef
        AND i.indisvalid AND i.indimmediate AND i.indnatts=1 AND i.indkey[0]=a.attnum
        AND NOT pg_catalog.pg_is_in_recovery()
  ) FOR KEY SHARE;
  RETURN FOUND;
END;
$fn$;
REVOKE ALL ON FUNCTION @G@.nico_lock_requester_activity(pg_catalog.uuid) FROM PUBLIC;
ALTER ROLE nico_migrate_1953 NOLOGIN;
REVOKE CREATE ON SCHEMA @G@ FROM nico_migrate_1953;
GRANT SELECT ("attempt") ON TABLE @G@."nico_requester_activity" TO nico_lock_1953;
GRANT UPDATE ("attempt") ON TABLE @G@."nico_requester_activity" TO nico_lock_1953;
ALTER FUNCTION @G@.nico_lock_requester_activity(pg_catalog.uuid) OWNER TO nico_lock_1953;
GRANT EXECUTE ON FUNCTION @G@.nico_lock_requester_activity(pg_catalog.uuid) TO nico_runtime_1953;
CREATE ROLE nico_receiver_owner_1953 NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
CREATE ROLE nico_receiver_attestor_1953 NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
CREATE ROLE nico_receiver_witness_1953 NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
CREATE ROLE nico_receiver_observer_1953 NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOREPLICATION;
CREATE SCHEMA nico_rx AUTHORIZATION nico_receiver_owner_1953;
REVOKE ALL ON SCHEMA nico_rx FROM PUBLIC;
SET LOCAL ROLE nico_receiver_owner_1953;
CREATE TABLE nico_rx.epoch (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 generation text UNIQUE NOT NULL, edition text NOT NULL, catalog text NOT NULL,
 db oid NOT NULL, ns oid NOT NULL, boot bigint NOT NULL, runtime oid NOT NULL,
 UNIQUE(generation,edition,catalog)
);
INSERT INTO nico_rx.epoch(generation,edition,catalog,db,ns,boot,runtime)
 VALUES('@generation@','@edition@','@catalog@','@db_oid@','@G@'::regnamespace,'@boot_us@',
        'nico_runtime_1953'::regrole);
-- This records the external witness commitment. The external monotonic store
-- remains authoritative across physical rollback. No customer contents here.
CREATE TABLE nico_rx.burns (
 serial_no bigint UNIQUE NOT NULL CHECK(serial_no>0),
 deny_index text NOT NULL CHECK(deny_index ~ '^[0-9a-f]{64}$'),
 proof text PRIMARY KEY CHECK(proof ~ '^[a-f0-9]{64}$'),
 kind text NOT NULL CHECK(kind IN ('roots','tickets','actions')),
 packet text UNIQUE NOT NULL CHECK(packet ~ '^[a-f0-9]{64}$'),
 expires bigint NOT NULL
);
GRANT USAGE ON SCHEMA nico_rx TO nico_receiver_witness_1953;
GRANT INSERT ON nico_rx.burns TO nico_receiver_witness_1953;
-- Only the independently authenticated attestor records an externally spent root.
-- No runtime has even USAGE. An INSERT conflict is an error, never adoption.
CREATE TABLE nico_rx.roots (
 root text PRIMARY KEY CHECK(root ~ '^[0-9a-f]{64}$'),
 generation text NOT NULL, edition text NOT NULL, catalog text NOT NULL,
 FOREIGN KEY(generation,edition,catalog) REFERENCES nico_rx.epoch(generation,edition,catalog),
 admission text UNIQUE NOT NULL CHECK(admission ~ '^[0-9a-f]{64}$'),
 challenge text UNIQUE NOT NULL CHECK(challenge ~ '^[0-9a-f]{64}$'),
 witness text UNIQUE NOT NULL CHECK(witness ~ '^[0-9a-f]{64}$'),
 session_digest text NOT NULL CHECK(session_digest ~ '^[0-9a-f]{64}$'),
 episode text UNIQUE NOT NULL CHECK(episode ~ '^[a-f0-9]{64}$' AND episode<>admission),
 predecessor text NOT NULL CHECK(predecessor='first' OR predecessor ~ '^[a-f0-9]{64}$'),
 run_id text UNIQUE NOT NULL CHECK(run_id='comprun_5251'||left(encode(sha256(
  convert_to('nico.ordinary.run.v2','UTF8')||decode('00'||generation||admission||episode,'hex')),'hex'),28)),
 actor bigint NOT NULL CHECK(actor>0), app bigint NOT NULL CHECK(app>0),
 installation bigint NOT NULL CHECK(installation>0), repository bigint NOT NULL CHECK(repository>0),
 repo_hash text NOT NULL CHECK(repo_hash ~ '^[0-9a-f]{64}$'),
 revision text NOT NULL CHECK(revision ~ '^[0-9a-f]{40}$'),
 intent text NOT NULL CHECK(intent ~ '^sha256:[0-9a-f]{64}$'),
 request_hash text NOT NULL CHECK(request_hash ~ '^sha256:[0-9a-f]{64}$'),
 locale text NOT NULL CHECK(locale IN ('en','es-MX')), automatic boolean NOT NULL,
 issued bigint NOT NULL, expires bigint NOT NULL CHECK(expires>issued AND expires-issued<=300),
 UNIQUE(intent,predecessor), UNIQUE(root,run_id)
);
-- One transaction-bound batch. Burn separately before registration. An aborted
-- xid cannot be assigned again on this boot. Full xid8, never the 32-bit xid.
CREATE TABLE nico_rx.tickets (
 xid xid8 PRIMARY KEY, backend integer NOT NULL CHECK(backend>0),
 root text NOT NULL REFERENCES nico_rx.roots(root),
 nonce text UNIQUE NOT NULL CHECK(nonce ~ '^[a-f0-9]{64}$'),
 witness text UNIQUE NOT NULL CHECK(witness ~ '^[a-f0-9]{64}$'),
 previous text NOT NULL CHECK(previous ~ '^[a-f0-9]{64}$'),
 replaces text NOT NULL CHECK(replaces='first' OR replaces ~ '^[a-f0-9]{64}$'),
 UNIQUE(previous,replaces),
 steps text[] NOT NULL CHECK(array_ndims(steps)=1 AND array_lower(steps,1)=1
    AND cardinality(steps) BETWEEN 1 AND 32 AND array_position(steps,NULL) IS NULL),
 issued bigint NOT NULL, expires bigint NOT NULL CHECK(expires>issued AND expires-issued<=30),
 UNIQUE(xid,root)
);
CREATE TABLE nico_rx.chain (
 root text PRIMARY KEY REFERENCES nico_rx.roots(root),
 head text UNIQUE NOT NULL, ordinal bigint NOT NULL CHECK(ordinal>0),
 intake text NOT NULL, run_revision integer, run_terminal boolean, run_status text, integrity text,
 renderer text, renders integer NOT NULL DEFAULT 0 CHECK(renders BETWEEN 0 AND 2)
);
CREATE TABLE nico_rx.editions (
 root text NOT NULL REFERENCES nico_rx.roots(root), revision int NOT NULL,
 lang text NOT NULL CHECK(lang IN ('en','es-MX')), digest text NOT NULL, bytes int NOT NULL,
 batch xid8 NOT NULL, PRIMARY KEY(root,revision,lang), UNIQUE(root,revision,digest)
);
CREATE TABLE nico_rx.pairs (
 root text NOT NULL REFERENCES nico_rx.roots(root), revision int NOT NULL, batch xid8 NOT NULL,
 subject text UNIQUE NOT NULL, integrity text NOT NULL, scores text NOT NULL,
 state text NOT NULL, deadline numeric NOT NULL, active_at numeric,
 PRIMARY KEY(root,revision)
);
CREATE TABLE nico_rx.used (
 xid xid8 NOT NULL, root text NOT NULL, slot integer NOT NULL CHECK(slot BETWEEN 1 AND 32),
 target oid NOT NULL, action text NOT NULL, fingerprint text NOT NULL,
 PRIMARY KEY(xid,slot), FOREIGN KEY(xid,root) REFERENCES nico_rx.tickets(xid,root)
);
CREATE TABLE nico_rx.links (
 kind text NOT NULL, key_hash text NOT NULL, root text NOT NULL REFERENCES nico_rx.roots(root),
 parent_hash text NOT NULL, PRIMARY KEY(kind,key_hash)
);
CREATE TABLE nico_rx.objects (
 rel oid PRIMARY KEY, name text UNIQUE NOT NULL
);
RESET ROLE;
-- Resolve the exact physical targets under maintenance exclusion. Never resolve
-- a runtime-supplied schema or relation in a definer.
INSERT INTO nico_rx.objects SELECT oid,relname FROM pg_class
 WHERE relnamespace='@G@'::regnamespace::oid AND relkind='r'
 AND NOT (relhastriggers OR relhasrules OR relrowsecurity OR relispartition OR relhassubclass)
 AND relpersistence='p';
SET LOCAL ROLE nico_receiver_owner_1953;
GRANT USAGE ON SCHEMA nico_rx TO nico_receiver_attestor_1953;
GRANT INSERT ON nico_rx.roots,nico_rx.tickets TO nico_receiver_attestor_1953;
CREATE FUNCTION nico_rx.digest_text(v text) RETURNS text
 LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog,pg_temp
 AS $$ SELECT encode(sha256(convert_to(v,'UTF8')),'hex') $$;
CREATE FUNCTION nico_rx.require(ok boolean) RETURNS void
 LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF ok IS DISTINCT FROM true THEN
    RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='receiver_denied';
 END IF;
END; $$;
CREATE FUNCTION nico_rx.link(k text,v text,r text,p text,create_once boolean) RETURNS void
 LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM nico_rx.require(length(v) BETWEEN 1 AND 512 AND length(p) BETWEEN 1 AND 512);
 IF create_once THEN
   INSERT INTO nico_rx.links VALUES(k,nico_rx.digest_text(v),r,nico_rx.digest_text(p));
 ELSE
   PERFORM nico_rx.require(EXISTS(SELECT FROM nico_rx.links WHERE kind=k
     AND key_hash=nico_rx.digest_text(v) AND root=r AND parent_hash=nico_rx.digest_text(p)));
 END IF;
END; $$;
-- One independent high-water mark per sealed epoch. The external counter
-- must remain authoritative even if this database is restored to an older LSN.
CREATE TABLE nico_rx.watermark (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 last_serial bigint NOT NULL CHECK(last_serial>=0)
);
INSERT INTO nico_rx.watermark(last_serial) VALUES(0);
-- Only externally witnessed actions may release a stuck head or relinquish a pair.
CREATE TABLE nico_rx.actions (
 root text NOT NULL REFERENCES nico_rx.roots(root), issued bigint NOT NULL,
 expires bigint NOT NULL CHECK(expires>issued AND expires-issued<=30),
 head text NOT NULL, operation text NOT NULL CHECK(operation IN
   ('approve','en','es-MX','confirm','expire','close','abort')),
 subject text NOT NULL CHECK(subject ~ '^[a-f0-9]{64}$'),
 evidence text UNIQUE NOT NULL CHECK(evidence ~ '^[a-f0-9]{64}$'),
 nonce text UNIQUE NOT NULL CHECK(nonce ~ '^[a-f0-9]{64}$'),
 observed_us bigint NOT NULL CHECK((operation='confirm' AND observed_us>0)
                                OR (operation='expire' AND observed_us>0)
                                OR (operation<>'confirm' AND observed_us=0)),
 witness text UNIQUE NOT NULL REFERENCES nico_rx.burns(proof),
 batch xid8 NOT NULL DEFAULT pg_current_xact_id(),
 PRIMARY KEY(root,operation,subject)
);
CREATE TABLE nico_rx.live_pair (
 run_id text NOT NULL, revision integer NOT NULL, root text NOT NULL,
 PRIMARY KEY(run_id,revision), FOREIGN KEY(root,run_id) REFERENCES nico_rx.roots(root,run_id)
);
CREATE TABLE nico_rx.disposed (
 root text NOT NULL, revision integer NOT NULL, lang text NOT NULL, batch xid8 NOT NULL,
 PRIMARY KEY(root,revision,lang),
 FOREIGN KEY(root,revision,lang) REFERENCES nico_rx.editions(root,revision,lang)
);
GRANT INSERT ON nico_rx.actions TO nico_receiver_attestor_1953;
CREATE FUNCTION nico_rx.burn() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
DECLARE ts numeric:=extract(epoch FROM clock_timestamp());
BEGIN
 PERFORM nico_rx.require(session_user='nico_receiver_witness_1953'
   AND current_setting('synchronous_commit')='on' AND NEW.expires>ts
   AND NEW.expires<=ts+300 AND EXISTS(SELECT FROM nico_rx.epoch
       WHERE boot=(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint
       AND db=(SELECT oid FROM pg_database WHERE datname=current_database())));
 UPDATE nico_rx.watermark SET last_serial=NEW.serial_no WHERE last_serial<NEW.serial_no
   AND NOT EXISTS(SELECT FROM nico_rx.actions WHERE operation='expire' AND observed_us>0);
 PERFORM nico_rx.require(FOUND);
 RETURN NEW;
END; $$;
CREATE TRIGGER burn_once BEFORE INSERT ON nico_rx.burns
 FOR EACH ROW EXECUTE FUNCTION nico_rx.burn();
CREATE FUNCTION nico_rx.register() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
DECLARE ts numeric:=extract(epoch FROM clock_timestamp()); m text; ep nico_rx.epoch;
BEGIN
 PERFORM nico_rx.require(current_setting('synchronous_commit')='on'
   AND session_user='nico_receiver_attestor_1953' AND NEW.issued<=ts
   AND ts<NEW.expires AND EXISTS(SELECT FROM nico_rx.epoch WHERE
       boot=(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint
       AND db=(SELECT oid FROM pg_database WHERE datname=current_database())));
 SELECT * INTO STRICT ep FROM nico_rx.epoch;
 PERFORM 1 FROM nico_rx.watermark FOR UPDATE;
 -- Every variable component is restricted to hex, ASCII digits, an enumerated
 -- locale/boolean or sha256:<hex>. No value may contain the separator.
 m:=concat_ws('|','nico.rx.bind.v1',TG_TABLE_NAME,ep.generation,ep.edition,ep.catalog,
              ep.boot,ep.db,ep.ns,ep.runtime,NEW.root,NEW.issued,NEW.expires);
 IF TG_TABLE_NAME='roots' THEN
   m:=concat_ws('|',m,NEW.admission,NEW.challenge,NEW.session_digest,NEW.run_id,NEW.actor,
    NEW.app,NEW.installation,NEW.repository,NEW.repo_hash,NEW.revision,NEW.intent,
    NEW.request_hash,NEW.locale,NEW.automatic::text,NEW.episode,NEW.predecessor);
 ELSE
   m:=concat_ws('|',m,NEW.xid,NEW.backend,NEW.nonce,NEW.previous,NEW.replaces,array_to_string(NEW.steps,','));
 END IF;
 PERFORM nico_rx.require(EXISTS(SELECT FROM nico_rx.burns
      WHERE proof=NEW.witness AND kind=TG_TABLE_NAME
        AND serial_no=(SELECT last_serial FROM nico_rx.watermark) AND packet=nico_rx.digest_text(m)
        AND expires=NEW.expires));
 IF TG_TABLE_NAME='roots' THEN
   PERFORM nico_rx.require(NEW.predecessor='first' OR EXISTS(
      SELECT FROM nico_rx.roots old_root JOIN nico_rx.actions z ON z.root=old_root.root
      WHERE old_root.intent=NEW.intent AND old_root.root=NEW.predecessor AND z.operation='close'
        AND z.subject=old_root.root AND NEW.issued>=z.issued));
 ELSE
   PERFORM nico_rx.require(NOT EXISTS(SELECT FROM nico_rx.actions WHERE root=NEW.root AND operation='close')
     AND (NEW.replaces='first' OR EXISTS(SELECT FROM nico_rx.tickets t JOIN nico_rx.actions z
       ON z.root=t.root AND z.subject=t.nonce AND z.operation='abort'
       WHERE t.root=NEW.root AND t.previous=NEW.previous AND t.nonce=NEW.replaces
         AND pg_xact_status(t.xid)='aborted' AND t.xid<>NEW.xid AND z.issued<=NEW.issued)));
   PERFORM nico_rx.require(EXISTS(SELECT FROM pg_stat_activity a JOIN nico_rx.epoch e
     ON a.usesysid=e.runtime AND a.datid=e.db WHERE a.pid=NEW.backend)
     AND NOT EXISTS(SELECT FROM unnest(NEW.steps) h WHERE h !~ '^[0-9a-f]{64}$')
     AND EXISTS(SELECT FROM nico_rx.roots r LEFT JOIN nico_rx.chain c USING(root)
                WHERE r.root=NEW.root AND NEW.previous=coalesce(c.head,r.root)
                AND (SELECT deny_index FROM nico_rx.burns WHERE proof=r.witness)=
                    (SELECT deny_index FROM nico_rx.burns WHERE proof=NEW.witness)));
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER register_root BEFORE INSERT ON nico_rx.roots
 FOR EACH ROW EXECUTE FUNCTION nico_rx.register();
CREATE TRIGGER register_ticket BEFORE INSERT ON nico_rx.tickets
 FOR EACH ROW EXECUTE FUNCTION nico_rx.register();

-- Only non-customer commitments and operational keys in receiver state.
CREATE TABLE nico_rx.work (
 job text PRIMARY KEY, root text NOT NULL REFERENCES nico_rx.roots(root), scan text UNIQUE NOT NULL,
 worker text UNIQUE, lease text UNIQUE, claim text UNIQUE, dispatch text UNIQUE,
 identity_hash text NOT NULL, parent text UNIQUE, child_seen boolean NOT NULL DEFAULT false,
 parent_seen boolean NOT NULL DEFAULT false, created xid8 NOT NULL,
 final_artifact text UNIQUE, final_raw text, final_gzip text, final_batch xid8, projected boolean NOT NULL DEFAULT false,
 state text NOT NULL, until_epoch numeric
);
CREATE TABLE nico_rx.artifact_edges (
 job text NOT NULL REFERENCES nico_rx.work(job), key_hash text NOT NULL,
 artifact_hash text UNIQUE NOT NULL, raw_hash text NOT NULL, gzip_hash text NOT NULL,
 bytes integer NOT NULL CHECK(bytes>0), batch xid8 NOT NULL, linked boolean NOT NULL DEFAULT false,
 PRIMARY KEY(job,key_hash)
);
CREATE FUNCTION nico_rx.worker(r nico_rx.roots, j jsonb, prior jsonb, ts numeric) RETURNS void
 LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE p jsonb:=j->'payload'; i jsonb:=p->'identity'; d jsonb:=p->'dispatch';
 oldp jsonb:=prior->'payload'; w nico_rx.work; k text:=j->>'job_id';
 ident text; deadline numeric; exp numeric;
BEGIN
 -- JobIdentity._digest uses compact sorted ASCII JSON. Restrict every value
 -- to a safe ASCII alphabet before concatenation, never compact quoted strings.
 PERFORM nico_rx.require(jsonb_typeof(i)='object' AND p->>'workflow'='assessment_worker_job.v1'
   AND p->>'job_id'=k AND i->>'run_id'=r.run_id AND i->>'revision'=r.revision
   AND i->>'release_revision'=r.edition AND i->>'contract_sha256' ~ '^[0-9a-f]{64}$'
   AND i->>'customer_id'=j->>'customer_id' AND i->>'project_id'=j->>'project_id'
   AND p->>'customer_id'=j->>'customer_id' AND p->>'project_id'=j->>'project_id'
   AND p->>'status'=j->>'status' AND i->>'scan_id' ~ '^scan_worker_[0-9a-f]{40}$'
   AND nico_rx.digest_text(i->>'repository_id')=r.repo_hash
   AND jsonb_typeof(p->'requester_attempt')='string' AND length(p->>'requester_attempt')>0);
 SELECT string_agg(to_jsonb(key)::text||':'||value::text,',' ORDER BY key COLLATE "C")
 INTO ident FROM jsonb_each(i)
 HAVING count(*)=8 AND bool_and(jsonb_typeof(value)='string'
   AND (value #>> '{}') COLLATE "C" ~ '^[a-zA-Z0-9_./-]{1,512}$');
 PERFORM nico_rx.require(k='workerjob_'||nico_rx.digest_text('{'||ident||'}'));
 deadline:=(p->>'deadline_epoch')::numeric;
 IF prior IS NULL THEN
   PERFORM nico_rx.require(p->>'status'='queued' AND p->>'attempts'='0'
     AND p->>'worker_id'='' AND p->>'lease_id'='' AND NOT p ? 'dispatch'
     AND deadline>ts AND deadline<=ts+21600);
   PERFORM nico_rx.require(NOT p ? 'native_artifacts');
   INSERT INTO nico_rx.work(job,root,scan,state,created,identity_hash)
     VALUES(k,r.root,i->>'scan_id','queued',pg_current_xact_id(),nico_rx.digest_text(i::text));
   RETURN;
 END IF;
 SELECT * INTO STRICT w FROM nico_rx.work WHERE job=k AND root=r.root FOR UPDATE;
 PERFORM nico_rx.require(oldp->'identity'=i AND prior->>'job_id'=k
   AND w.state=prior->>'status' AND w.state IN ('queued','running')
   AND (oldp->'deadline_epoch')=(p->'deadline_epoch') AND oldp->'limits'=p->'limits'
   AND (oldp->'contract') IS NOT DISTINCT FROM (p->'contract')
   AND (oldp->'requester_attempt') IS NOT DISTINCT FROM (p->'requester_attempt'));
 IF w.dispatch IS NULL AND d IS NOT NULL THEN
   PERFORM nico_rx.require(w.state='queued' AND d->>'state'='pending'
    AND d->>'repository'='BoneManTGRM/NICO' AND d->>'repository_id'='1282576027'
    AND w.worker IS NULL AND d->'run_id'='null'::jsonb AND p->>'status'='queued'
    AND d->>'nonce' ~ '^[a-f0-9]{32}$' AND deadline>ts);
   w.dispatch:=nico_rx.digest_text(d->>'nonce');
 ELSIF w.dispatch IS NOT NULL THEN
   PERFORM nico_rx.require(nico_rx.digest_text(d->>'nonce')=w.dispatch AND d->>'repository'='BoneManTGRM/NICO'
    AND d->>'repository_id'='1282576027'
    AND ((oldp#>>'{dispatch,state}'='pending' AND d->>'state' IN ('pending','unknown','accepted','rejected'))
     OR (oldp#>>'{dispatch,state}'=d->>'state' AND oldp#>'{dispatch,run_id}'=d->'run_id')));
 END IF;
 IF p->>'status'='running' THEN
   exp:=(p->>'lease_until_epoch')::numeric;
   PERFORM nico_rx.require(d->>'state'='accepted' AND d->>'run_id' ~ '^[1-9][0-9]{0,19}$'
     AND p->>'worker_id'='github:1282576027:'||(d->>'run_id')||':1'
     AND oldp#>>'{dispatch,state}'='accepted'
     AND p->>'worker_id'=d->>'oidc_worker' AND p->>'attempts'='1'
     AND p->>'lease_id' ~ '^[0-9a-f]{32}$' AND p->>'claim_nonce' ~ '^[0-9a-f]{64}$'
     AND exp>ts AND exp<=deadline AND exp<=ts+300);
   IF w.state='queued' THEN
     PERFORM nico_rx.require(p->'used_claim_nonces'=jsonb_build_array(p->>'claim_nonce'));
     w.worker:=p->>'worker_id'; w.lease:=nico_rx.digest_text(p->>'lease_id'); w.claim:=nico_rx.digest_text(p->>'claim_nonce');
   ELSE
     PERFORM nico_rx.require(w.until_epoch>ts);
   END IF;
   w.until_epoch:=exp;
 ELSIF p->>'status'='completed' THEN
   PERFORM nico_rx.require(w.state='running' AND w.until_epoch>ts
     AND p->>'receipt_sha256' ~ '^[0-9a-f]{64}$'
     AND w.projected AND w.final_batch=pg_current_xact_id() AND w.final_raw=p->>'receipt_sha256');
 ELSE
   PERFORM nico_rx.require((p->>'status'='queued' AND w.state='queued')
      OR p->>'status' IN ('failed','cancelled','budget_exhausted'));
 END IF;
 IF w.worker IS NULL THEN
   PERFORM nico_rx.require(p->>'worker_id'='' AND p->>'lease_id'='' AND p->>'attempts'='0');
 END IF;
 IF w.worker IS NOT NULL THEN
   PERFORM nico_rx.require(p->>'worker_id'=w.worker AND nico_rx.digest_text(p->>'lease_id')=w.lease
      AND nico_rx.digest_text(p->>'claim_nonce')=w.claim AND p->>'attempts'='1'
      AND p->'used_claim_nonces'=jsonb_build_array(p->>'claim_nonce'));
 END IF;
 PERFORM nico_rx.require(coalesce(p->'native_artifacts','{}'::jsonb) @>
                         coalesce(oldp->'native_artifacts','{}'::jsonb));
 IF p->'native_artifacts' IS DISTINCT FROM oldp->'native_artifacts' THEN
   PERFORM nico_rx.require(w.state='running' AND p->>'status'='running' AND w.until_epoch>ts);
   UPDATE nico_rx.artifact_edges a SET linked=true
     FROM jsonb_each(p->'native_artifacts') item
     WHERE a.job=k AND NOT a.linked AND a.batch=pg_current_xact_id()
       AND a.key_hash=nico_rx.digest_text(item.key)
       AND a.artifact_hash=nico_rx.digest_text(item.value->>'artifact_id')
       AND a.raw_hash=item.value->>'sha256' AND a.gzip_hash=item.value->>'gzip_sha256'
       AND item.value->>'storage_backend'='postgres' AND item.value->>'key'=item.key
       AND (item.value->>'gzip_bytes')::int=a.bytes;
   PERFORM nico_rx.require(FOUND AND (SELECT count(*) FROM nico_rx.artifact_edges a
     WHERE a.job=k AND a.linked)=(SELECT count(*) FROM jsonb_each(p->'native_artifacts')));
 END IF;
 UPDATE nico_rx.work SET worker=w.worker,lease=w.lease,claim=w.claim,dispatch=w.dispatch,
   state=p->>'status',until_epoch=w.until_epoch WHERE job=k;
END; $$;

-- AFTER ROW avoids spending admission for INSERT ... ON CONFLICT DO NOTHING.
-- A matching retry reads existing state without generating another root.
CREATE FUNCTION nico_rx.receive() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp SET timezone='UTC' SET datestyle='ISO, YMD'
 SET extra_float_digits=3 SET bytea_output='hex' AS $$
DECLARE
 e nico_rx.epoch; r nico_rx.roots; t nico_rx.tickets; c nico_rx.chain;
 x xid8:=pg_current_xact_id(); pos integer; fp text; ts numeric;
 j jsonb; prev jsonb; p jsonb; b jsonb; k text; ins boolean:=TG_OP='INSERT';
 tab text:=TG_TABLE_NAME; w nico_rx.work;
BEGIN
 SELECT * INTO STRICT e FROM nico_rx.epoch;
 PERFORM nico_rx.require(session_user='nico_runtime_1953' AND session_user::regrole::oid=e.runtime
   AND NOT pg_is_in_recovery() AND TG_OP IN ('INSERT','UPDATE')
   AND current_setting('synchronous_commit')='on'
   AND e.boot=(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint
   AND e.db=(SELECT oid FROM pg_database WHERE datname=current_database())
   AND EXISTS(SELECT FROM nico_rx.objects o JOIN pg_class a ON a.oid=o.rel
     WHERE o.rel=TG_RELID AND o.name=tab AND a.relnamespace=e.ns));
 j:=to_jsonb(NEW);
 IF NOT ins THEN prev:=to_jsonb(OLD); END IF;
 -- Only server-clock audit timestamps for these two tables are omitted.
 IF tab IN ('client_jobs','scanner_runs') THEN
   j:=j-'created_at'-'updated_at'; prev:=prev-'created_at'-'updated_at';
 END IF;
 IF tab='nico_self_serve_retained_editions' THEN
   j:=(j-'content')||jsonb_build_object('content_sha256',encode(sha256(NEW.content),'hex'));
 ELSIF tab='scanner_raw_artifacts' THEN
   j:=(j-'gzip_blob')||jsonb_build_object('gzip_bytes_sha256',encode(sha256(NEW.gzip_blob),'hex'));
 END IF;
 -- Immediate AFTER ROW is only a transport for the proposed digest.
 -- Only the independently committed ticket can authorize the deferred event.
 fp:=nico_rx.digest_text(jsonb_build_array('nico.rx.row.v2',TG_RELID,tab,TG_OP,prev,j)::text);
 IF TG_NAME='receiver_preview' THEN
   RAISE NOTICE USING ERRCODE='NR001',MESSAGE=fp;
   RETURN NULL;
 END IF;
 PERFORM nico_rx.require(TG_NAME='receiver_write'
    AND current_setting('transaction_isolation')='read committed');
 SELECT * INTO STRICT t FROM nico_rx.tickets WHERE xid=x AND backend=pg_backend_pid();
 SELECT * INTO STRICT r FROM nico_rx.roots WHERE root=t.root AND generation=e.generation FOR UPDATE;
 PERFORM nico_rx.require(NOT EXISTS(SELECT FROM nico_rx.actions WHERE root=r.root AND operation='close'));
 SELECT count(*)+1 INTO pos FROM nico_rx.used WHERE xid=x;
 PERFORM nico_rx.require(pos<=cardinality(t.steps));
 PERFORM nico_rx.require(fp=t.steps[pos]);
 IF ins AND tab='nico_comprehensive_intake_reservations' THEN
   PERFORM nico_rx.require(pos=1 AND t.previous=r.root);
   INSERT INTO nico_rx.chain(root,head,ordinal,intake) VALUES(r.root,r.root,1,'acquiring');
 END IF;
 SELECT * INTO STRICT c FROM nico_rx.chain WHERE root=r.root FOR UPDATE;
 ts:=extract(epoch FROM clock_timestamp());
 PERFORM nico_rx.require(session_user::regrole::oid=e.runtime AND t.issued<=ts AND t.expires>ts AND
    c.head=CASE WHEN pos=1 THEN t.previous ELSE t.nonce END);
 IF NOT ins THEN
   PERFORM nico_rx.require((prev->'customer_id') IS NOT DISTINCT FROM (j->'customer_id')
    AND (prev->'project_id') IS NOT DISTINCT FROM (j->'project_id')
    AND (prev->'run_id') IS NOT DISTINCT FROM (j->'run_id'));
 END IF;
 IF j ? 'run_id' THEN PERFORM nico_rx.require(j->>'run_id'=r.run_id); END IF;
 IF j ? 'customer_id' THEN
   PERFORM nico_rx.require(j->>'customer_id'='github-user-'||r.actor::text
     AND (tab='customers' OR j->>'project_id'='github-repository-'||r.repository::text));
 END IF;
 p:=j->'payload';
 IF tab='nico_comprehensive_intake_reservations' THEN
   b:=jsonb_build_object('actor_id',r.actor,'app_id',r.app,'installation_id',r.installation,
       'repository_id',r.repository,'source_commit',r.revision,'request_sha256',r.intent);
   IF r.automatic THEN b:=b||'{"automatic_report":true}'::jsonb; END IF;
   PERFORM nico_rx.require(c.intake='acquiring' AND NEW.request_sha256=r.request_hash
    AND p->'requester_binding'=b AND p->>'run_id'=r.run_id AND p->>'provider'='github'
    AND nico_rx.digest_text(p->>'repository')=r.repo_hash AND p->>'report_language'=r.locale
    AND p->>'customer_id'='github-user-'||r.actor::text
    AND p->>'project_id'='github-repository-'||r.repository::text);
   IF ins THEN
     PERFORM nico_rx.require(r.issued<=ts AND r.expires>ts AND NEW.attempt_count=1
       AND NEW.status='acquiring' AND p->>'expected_commit_sha'=r.revision);
   ELSIF NEW.lease_id<>OLD.lease_id AND NEW.status='acquiring' THEN
     PERFORM nico_rx.require(OLD.lease_until_epoch<=ts AND NEW.attempt_count=OLD.attempt_count+1);
   ELSE
     PERFORM nico_rx.require(NEW.attempt_count=OLD.attempt_count);
   END IF;
   IF NEW.status='acquiring' THEN
     PERFORM nico_rx.require(ins OR NEW.lease_id<>OLD.lease_id OR OLD.lease_until_epoch>ts);
     PERFORM nico_rx.require(NEW.lease_id ~ '^[a-f0-9]{32}$' AND NEW.lease_until_epoch>ts
       AND NEW.lease_until_epoch<=ts+300 AND NEW.accepted_commit_sha='');
     PERFORM nico_rx.link('intake',NEW.lease_id,r.root,r.run_id,ins OR NEW.lease_id<>OLD.lease_id);
   ELSE
     PERFORM nico_rx.require(NEW.lease_id='' AND NEW.lease_until_epoch=0 AND
       ((NEW.status='accepted' AND NEW.accepted_commit_sha=r.revision AND c.run_revision IS NOT NULL)
        OR (NEW.status='failed' AND c.run_revision IS NULL)));
     c.intake:=NEW.status;
   END IF;
 ELSIF tab IN ('customers','projects','authorized_repositories') THEN
   -- Shared provider dimensions. An upsert may refresh only this exact scope.
   PERFORM nico_rx.require(c.intake IN ('acquiring','accepted') AND c.run_terminal IS NOT TRUE);
   IF tab='authorized_repositories' THEN
     PERFORM nico_rx.require(nico_rx.digest_text(NEW.repository)=r.repo_hash
        AND (ins OR (OLD.repository_id=NEW.repository_id AND OLD.repository=NEW.repository))
        AND jsonb_typeof(NEW.authorization_scope)='object');
   END IF;
 ELSIF tab IN ('assessment_runs','evidence_items','audit_log') THEN
   PERFORM nico_rx.require(c.intake IN ('acquiring','accepted'));
   IF tab='audit_log' THEN
     PERFORM nico_rx.require(ins AND length(NEW.action)>0 AND
       (NOT p ? 'run_id' OR p->>'run_id'=r.run_id));
     PERFORM nico_rx.link('audit',NEW.audit_id,r.root,r.run_id,true);
   ELSIF tab='assessment_runs' THEN
     PERFORM nico_rx.require(c.run_terminal IS NOT TRUE AND p->>'run_id'=r.run_id
        AND NEW.status=p->>'status' AND (ins OR OLD.workflow=NEW.workflow));
     PERFORM nico_rx.link('assessment',NEW.run_id,r.root,r.run_id,ins);
   ELSE
     PERFORM nico_rx.require(c.run_terminal IS NOT TRUE AND NEW.size_bytes>=0
       AND NEW.metadata->>'run_id'=r.run_id AND NEW.metadata->>'evidence_id'=NEW.evidence_id
       AND (NOT NEW.metadata ? 'repository' OR nico_rx.digest_text(NEW.metadata->>'repository')=r.repo_hash));
     PERFORM nico_rx.link('evidence',NEW.evidence_id,r.root,r.run_id,ins);
   END IF;
 ELSIF tab='nico_comprehensive_runs' THEN
   PERFORM nico_rx.require(NEW.commit_sha=r.revision AND nico_rx.digest_text(NEW.repository)=r.repo_hash
     AND NEW.evidence_ledger_id='ledger_comprehensive_'||substr(r.run_id,9)
     AND ((ins AND c.run_revision IS NULL AND c.intake='acquiring')
       OR (NOT ins AND c.intake='accepted' AND c.run_revision=OLD.revision
        AND NEW.revision=OLD.revision+1 AND OLD.run_id=r.run_id)));
   c.integrity:=NEW.integrity_sha256; c.run_status:=NEW.status; c.run_revision:=NEW.revision; c.run_terminal:=NEW.terminal;
 ELSIF tab IN ('nico_comprehensive_review_history_commitments','nico_comprehensive_browser_projections') THEN
   PERFORM nico_rx.require(c.run_revision IS NOT NULL AND c.intake<>'failed');
   IF tab='nico_comprehensive_browser_projections' THEN
      PERFORM nico_rx.require(NEW.revision=c.run_revision AND NEW.run_integrity_sha256=c.integrity);
   END IF;
 ELSE
   PERFORM nico_rx.require(c.intake='accepted' AND c.run_revision IS NOT NULL);
   IF tab='nico_comprehensive_final_report_jobs' THEN
     k:=NEW.lease_id;
     PERFORM nico_rx.require(NEW.started_epoch>0 AND NEW.started_epoch<=ts
         AND NEW.heartbeat_epoch BETWEEN NEW.started_epoch AND ts);
     IF ins THEN
       PERFORM nico_rx.require(k ~ '^frpub_[0-9a-f]{32}$' AND NEW.status='queued'
         AND NEW.heartbeat_epoch>ts-30 AND c.renderer IS NULL AND c.run_terminal IS FALSE AND c.renders<2);
       PERFORM nico_rx.link('renderer',k,r.root,r.run_id,true);
       c.renderer:=k; c.renders:=c.renders+1;
     ELSE
       PERFORM nico_rx.link('renderer',k,r.root,r.run_id,false);
       PERFORM nico_rx.require(OLD.run_id=r.run_id AND OLD.lease_id=k
         AND NEW.heartbeat_epoch>=OLD.heartbeat_epoch);
       IF OLD.status IN ('queued','rendering','running') THEN
         IF NEW.status IN ('running','rendering','complete','blocked','queued') THEN
           PERFORM nico_rx.require(ts < OLD.heartbeat_epoch+30
             AND (OLD.status='queued' OR NEW.status<>'queued')
             AND ts<OLD.started_epoch+CASE WHEN OLD.status='queued' THEN 7200 ELSE 900 END
             AND (NEW.started_epoch=OLD.started_epoch OR
                 (OLD.status='queued' AND NEW.status IN ('rendering','running'))));
         END IF;
         PERFORM nico_rx.require(c.renderer=k AND NEW.status IN
           ('queued','rendering','running','complete','blocked','expired','cancelled','failed','superseded'));
         IF NEW.status IN ('complete','blocked') THEN
           PERFORM nico_rx.require(EXISTS(SELECT FROM nico_rx.used u
              JOIN nico_rx.objects ob ON ob.rel=u.target
              WHERE u.xid=x AND u.root=r.root AND u.action='UPDATE'
                AND ob.name='nico_comprehensive_runs'));
         END IF;
         IF NEW.status NOT IN ('queued','rendering','running') THEN c.renderer:=NULL; END IF;
       ELSE
         PERFORM nico_rx.require(NEW.status=OLD.status);
       END IF;
     END IF;
   ELSIF tab='client_jobs' THEN
     IF p->>'workflow'='comprehensive_background_stage' THEN
       PERFORM nico_rx.require(p->>'run_id'=r.run_id AND p->>'job_id'=NEW.job_id
         AND NEW.job_id ~ '^comprehensive_stage_[a-f0-9]{28}$'
         AND NEW.status=p->>'status' AND p->'client_delivery_allowed'='false'::jsonb
         AND p->>'customer_id'=NEW.customer_id AND p->>'project_id'=NEW.project_id
         AND length(p->>'stage_id')>0);
       IF ins THEN
         PERFORM nico_rx.require(NEW.status='running' AND c.run_terminal IS FALSE
           AND p->>'commit_sha'=r.revision AND nico_rx.digest_text(p->>'repository')=r.repo_hash
           AND p->>'evidence_ledger_id'='ledger_comprehensive_'||substr(r.run_id,9));
       ELSE
         PERFORM nico_rx.require(OLD.job_id=NEW.job_id AND OLD.status='running'
           AND OLD.payload->>'stage_id'=p->>'stage_id' AND OLD.payload->>'run_id'=r.run_id
           AND NEW.status IN ('running','complete','failed','timed_out')
           AND (NEW.status='timed_out' OR (p->>'commit_sha'=r.revision
             AND nico_rx.digest_text(p->>'repository')=r.repo_hash)));
       END IF;
       PERFORM nico_rx.link('background',NEW.job_id,r.root,r.run_id,ins);
     ELSE
       PERFORM nico_rx.worker(r,j,prev,ts);
     END IF;
   ELSIF tab='scanner_runs' THEN
     PERFORM nico_rx.require(p->>'run_id'=r.run_id AND p->>'scan_id'=NEW.scan_id
       AND p->>'snapshot_commit_sha'=r.revision AND nico_rx.digest_text(p->>'repository')=r.repo_hash
       AND p->>'customer_id'=NEW.customer_id AND p->>'project_id'=NEW.project_id
       AND p->>'status'=NEW.status);
     IF p ? 'worker_job_id' THEN
       SELECT * INTO STRICT w FROM nico_rx.work WHERE root=r.root AND scan=NEW.scan_id;
       PERFORM nico_rx.require(p->>'worker_job_id'=w.job);
       IF ins THEN
         PERFORM nico_rx.require(w.created=x AND w.state='queued' AND NEW.status='queued'
           AND NOT w.child_seen AND (NOT p ? 'parent_scan_id' OR
             p->>'parent_scan_id' ~ '^scan_snapshot_cpp_[a-f0-9]{40}$'));
         UPDATE nico_rx.work SET parent=p->>'parent_scan_id',child_seen=true WHERE job=w.job;
       ELSE
         PERFORM nico_rx.require(w.child_seen AND (w.parent IS NOT DISTINCT FROM (p->>'parent_scan_id'))
           AND OLD.payload->>'worker_job_id'=w.job AND OLD.status IN ('queued','running')
           AND ((NEW.status='queued' AND OLD.status='queued' AND w.state='queued'
             AND (p-'current_stage'-'worker_failure_code')=(OLD.payload-'current_stage'-'worker_failure_code'))
            OR (NEW.status IN ('failed','cancelled') AND w.state IN ('failed','cancelled','budget_exhausted'))
            OR (NEW.status IN ('running','complete','failed') AND w.state='running' AND w.until_epoch>ts)));
       END IF;
       IF NEW.status='complete' THEN
         PERFORM nico_rx.require(w.final_batch=x AND NOT w.projected
           AND p->>'actual_commit_sha'=r.revision AND p->>'receipt_sha256'=w.final_raw
           AND p#>>'{scanner_results,0,raw_artifact,storage_backend}'='postgres'
           AND nico_rx.digest_text(p#>>'{scanner_results,0,raw_artifact,artifact_id}')=w.final_artifact
           AND p#>>'{scanner_results,0,raw_artifact,sha256}'=w.final_raw
           AND p#>>'{scanner_results,0,raw_artifact,gzip_sha256}'=w.final_gzip);
         UPDATE nico_rx.work SET projected=true WHERE job=w.job;
       END IF;
     ELSIF p ? 'cpp_worker_child' THEN
       SELECT * INTO STRICT w FROM nico_rx.work WHERE root=r.root AND parent=NEW.scan_id;
       PERFORM nico_rx.require(p#>>'{cpp_worker_child,worker_job_id}'=w.job
         AND p#>>'{cpp_worker_child,parent_scan_id}'=NEW.scan_id
         AND p#>>'{cpp_worker_child,schema}'='nico.cpp-scan-child.v1'
         AND nico_rx.digest_text((p#>'{cpp_worker_child,identity}')::text)=w.identity_hash
         AND ((ins AND NOT w.parent_seen AND w.created=x AND NEW.status='queued')
           OR (NOT ins AND w.parent_seen AND OLD.payload->'cpp_worker_child'=p->'cpp_worker_child')));
       UPDATE nico_rx.work SET parent_seen=true WHERE job=w.job;
     ELSE
       PERFORM nico_rx.require(NOT p ? 'parent_scan_id' AND
          NOT EXISTS(SELECT FROM nico_rx.work WHERE scan=NEW.scan_id OR parent=NEW.scan_id));
     END IF;
     PERFORM nico_rx.link('scan',NEW.scan_id,r.root,coalesce(p->>'worker_job_id',r.run_id),ins);
   ELSIF tab='scanner_raw_artifacts' THEN
     PERFORM nico_rx.require(ins AND NEW.commit_sha=r.revision
       AND nico_rx.digest_text(NEW.repository)=r.repo_hash
       AND encode(sha256(NEW.gzip_blob),'hex')=NEW.gzip_sha256);
     SELECT * INTO w FROM nico_rx.work WHERE root=r.root AND scan=NEW.scan_id;
     IF FOUND THEN
       PERFORM nico_rx.require(w.state='running' AND w.until_epoch>ts AND w.child_seen);
       IF NEW.scanner_name='cppcheck' THEN
         PERFORM nico_rx.require(w.final_batch IS NULL);
         UPDATE nico_rx.work SET final_artifact=nico_rx.digest_text(NEW.artifact_id),
           final_raw=NEW.raw_sha256,final_gzip=NEW.gzip_sha256,final_batch=x WHERE job=w.job;
       ELSIF NEW.scanner_name LIKE 'cppcheck:%' THEN
         INSERT INTO nico_rx.artifact_edges(job,key_hash,artifact_hash,raw_hash,gzip_hash,bytes,batch)
           VALUES(w.job,nico_rx.digest_text(substr(NEW.scanner_name,10)),nico_rx.digest_text(NEW.artifact_id),
             NEW.raw_sha256,NEW.gzip_sha256,octet_length(NEW.gzip_blob),x);
       ELSE
         PERFORM nico_rx.require(false);
       END IF;
     END IF;
     PERFORM nico_rx.link('scan',NEW.scan_id,r.root,coalesce(w.job,r.run_id),false);
     PERFORM nico_rx.link('artifact',NEW.artifact_id,r.root,NEW.scan_id,true);
   ELSIF tab='nico_self_serve_retained_editions' THEN
     PERFORM nico_rx.require(ins AND c.run_terminal AND c.run_status='review_required'
       AND NEW.revision=c.run_revision AND NEW.size BETWEEN 1 AND 16777216
       AND octet_length(NEW.content)=NEW.size AND encode(sha256(NEW.content),'hex')=NEW.digest);
     INSERT INTO nico_rx.editions VALUES(r.root,NEW.revision,NEW.locale,NEW.digest,NEW.size,x);
   ELSIF tab='nico_self_serve_report_grants' THEN
     b:=NEW.authority_json::jsonb; p:=NEW.seals_json::jsonb;
     PERFORM nico_rx.require(b->>'run_id'=r.run_id AND b->>'commit'=r.revision
       AND b->>'request_digest'=r.intent AND b->>'actor_id'=r.actor::text
       AND b->>'issuer'='nico' AND nico_rx.digest_text(b->>'repository')=r.repo_hash
       AND b->'scope'=jsonb_build_object('repository_id',r.repository,'app_id',r.app,
                                         'installation_id',r.installation)
       AND b->>'revision'=NEW.revision::text AND b->>'status'='review_required'
       AND b->'terminal'='true'::jsonb);
     IF ins OR NEW.state='active' THEN
       PERFORM nico_rx.require(c.run_terminal AND c.run_status='review_required'
         AND NEW.revision=c.run_revision AND b->>'integrity'=c.integrity
         AND (SELECT count(*)=2 AND bool_and((
             (p->lang->>'sha256')=digest AND (p->lang->>'size')=bytes::text
             AND (NOT ins OR batch=x)) IS TRUE) FROM nico_rx.editions
             WHERE root=r.root AND revision=NEW.revision));
     END IF;
     IF ins THEN
       PERFORM nico_rx.require(NEW.state='prepared'
          AND p#>>'{en,prepared_seven_v1}' ~ '^[0-9a-f]{64}$'
          AND p#>>'{en,prepared_seven_v1}'=p#>>'{es-MX,prepared_seven_v1}');
       PERFORM nico_rx.require((SELECT count(*)=2 FROM jsonb_object_keys(p))
          AND p#>>'{en,source_pdf_sha256}' ~ '^[a-f0-9]{64}$'
          AND p#>>'{es-MX,source_pdf_sha256}' ~ '^[a-f0-9]{64}$'
          AND p#>>'{en,source_pdf_sha256}'<>p#>>'{es-MX,source_pdf_sha256}');
       INSERT INTO nico_rx.pairs(root,revision,batch,subject,integrity,scores,state,deadline)
         VALUES(r.root,NEW.revision,x,nico_rx.digest_text(concat_ws('|','nico.pair.v1',r.root,
           NEW.revision,c.integrity,p#>>'{en,prepared_seven_v1}',p#>>'{en,sha256}',p#>>'{en,size}',
           p#>>'{es-MX,sha256}',p#>>'{es-MX,size}')),c.integrity,p#>>'{en,prepared_seven_v1}','prepared',ts+86400);
       INSERT INTO nico_rx.live_pair VALUES(r.run_id,NEW.revision,r.root);
     ELSE
       PERFORM nico_rx.require(OLD.authority_json=NEW.authority_json AND
         ((OLD.state='prepared' AND NEW.state='active')
           OR (OLD.state IN ('prepared','active') AND NEW.state='revoked')));
       UPDATE nico_rx.pairs pair SET state=NEW.state,
         active_at=CASE WHEN NEW.state='active' THEN ts ELSE pair.active_at END
         WHERE pair.root=r.root AND pair.revision=NEW.revision AND pair.state=OLD.state
           AND (NEW.state='revoked' OR (ts<pair.deadline AND EXISTS(
             SELECT FROM nico_rx.actions z WHERE z.operation='approve' AND z.root=r.root
             AND z.subject=pair.subject AND z.head=t.previous AND z.expires>ts)));
       PERFORM nico_rx.require(FOUND);
     END IF;
   ELSE
     PERFORM nico_rx.require(false);
   END IF;
 END IF;
 INSERT INTO nico_rx.used VALUES(x,r.root,pos,TG_RELID,TG_OP,fp);
 UPDATE nico_rx.chain SET head=t.nonce,ordinal=ordinal+1,intake=c.intake,
   run_status=c.run_status,integrity=c.integrity,run_revision=c.run_revision,run_terminal=c.run_terminal,renderer=c.renderer,renders=c.renders
   WHERE root=r.root;
 RETURN NULL;
EXCEPTION WHEN OTHERS THEN
 RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='receiver_denied';
END; $$;

-- No partial transaction or single-language staging. Expiry rechecked before
-- completion. This cannot replace an independent post-commit readback.
CREATE FUNCTION nico_rx.finish() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
DECLARE t nico_rx.tickets;
BEGIN
 SELECT * INTO STRICT t FROM nico_rx.tickets WHERE xid=NEW.xid;
 PERFORM nico_rx.require(t.root=NEW.root AND t.xid=pg_current_xact_id()
   AND t.backend=pg_backend_pid() AND session_user='nico_runtime_1953'
   AND t.expires>extract(epoch FROM clock_timestamp())
   AND current_setting('synchronous_commit')='on'
   AND NOT EXISTS(SELECT FROM nico_rx.used u JOIN nico_rx.objects o ON o.rel=u.target
       WHERE u.xid=t.xid AND o.name='nico_comprehensive_intake_reservations' AND u.action='INSERT'
       AND NOT EXISTS(SELECT FROM nico_rx.roots r WHERE r.root=t.root AND
                        r.expires>extract(epoch FROM clock_timestamp())))
   AND NOT EXISTS(SELECT FROM nico_rx.work WHERE created=t.xid AND
       (NOT child_seen OR (parent IS NOT NULL AND NOT parent_seen)))
   AND NOT EXISTS(SELECT FROM nico_rx.work WHERE final_batch=t.xid AND
       (state<>'completed' OR NOT projected))
   AND NOT EXISTS(SELECT FROM nico_rx.artifact_edges WHERE batch=t.xid AND NOT linked)
   AND cardinality(t.steps)=(SELECT count(*) FROM nico_rx.used WHERE xid=t.xid)
   AND NOT EXISTS(SELECT FROM nico_rx.editions a WHERE a.batch=t.xid AND NOT EXISTS(
      SELECT FROM nico_rx.pairs b WHERE b.root=a.root AND b.revision=a.revision AND b.batch=a.batch)));
 RETURN NULL;
END; $$;
CREATE CONSTRAINT TRIGGER require_whole_batch AFTER INSERT ON nico_rx.used
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.finish();

CREATE FUNCTION nico_rx.act() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
DECLARE e nico_rx.epoch; r nico_rx.roots; c nico_rx.chain; p nico_rx.pairs;
 ts numeric; m text; old_ticket nico_rx.tickets;
BEGIN
 SELECT * INTO STRICT e FROM nico_rx.epoch;
 PERFORM 1 FROM nico_rx.watermark FOR UPDATE;
 SELECT * INTO STRICT r FROM nico_rx.roots WHERE root=NEW.root FOR UPDATE;
 SELECT * INTO c FROM nico_rx.chain WHERE root=r.root FOR UPDATE;
 ts:=extract(epoch FROM clock_timestamp());
 m:=concat_ws('|','nico.rx.bind.v1','actions',e.generation,e.edition,e.catalog,e.boot,e.db,e.ns,e.runtime,
    NEW.root,NEW.issued,NEW.expires,NEW.head,NEW.operation,NEW.subject,NEW.evidence,NEW.nonce,NEW.observed_us);
 PERFORM nico_rx.require(session_user='nico_receiver_attestor_1953'
   AND current_setting('synchronous_commit')='on' AND NEW.batch=pg_current_xact_id()
   AND e.boot=(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint
   AND e.db=(SELECT oid FROM pg_database WHERE datname=current_database())
   AND NEW.head=coalesce(c.head,r.root) AND NEW.issued<=ts AND NEW.expires>ts
   AND NOT EXISTS(SELECT FROM nico_rx.actions WHERE root=r.root AND operation='close' AND nonce<>NEW.nonce)
   AND EXISTS(SELECT FROM nico_rx.burns b WHERE b.kind='actions' AND b.proof=NEW.witness
    AND b.deny_index=(SELECT deny_index FROM nico_rx.burns WHERE proof=r.witness)
    AND b.serial_no=(SELECT last_serial FROM nico_rx.watermark)
    AND b.expires=NEW.expires AND b.packet=nico_rx.digest_text(m)));
 IF NEW.operation='abort' THEN
   SELECT * INTO STRICT old_ticket FROM nico_rx.tickets
     WHERE root=r.root AND previous=NEW.head AND nonce=NEW.subject;
   -- Unknown/pruned XID status, timeout alone, or lost acknowledgement cannot qualify.
   PERFORM nico_rx.require(old_ticket.expires<=ts AND pg_xact_status(old_ticket.xid)='aborted'
     AND NOT EXISTS(SELECT FROM nico_rx.used WHERE xid=old_ticket.xid));
   RETURN NULL;
 END IF;
 PERFORM nico_rx.require(NOT EXISTS(SELECT FROM nico_rx.tickets t WHERE t.root=r.root
    AND t.previous=NEW.head AND NOT EXISTS(SELECT FROM nico_rx.actions z
      WHERE z.root=r.root AND z.operation='abort' AND z.subject=t.nonce)));
 IF NEW.operation='close' THEN
   PERFORM nico_rx.require(NEW.subject=r.root AND c.renderer IS NULL
    AND ((c.root IS NULL AND r.expires<=ts) OR c.intake='failed'
      OR (c.intake='accepted' AND c.run_terminal))
    AND NOT EXISTS(SELECT FROM nico_rx.work WHERE root=r.root AND state IN ('queued','running'))
    AND NOT EXISTS(SELECT FROM nico_rx.live_pair WHERE root=r.root));
   RETURN NULL;
 END IF;
 SELECT * INTO STRICT p FROM nico_rx.pairs WHERE root=r.root AND subject=NEW.subject FOR UPDATE;
 IF NEW.operation='expire' THEN
   PERFORM nico_rx.require(ts>=p.deadline);
   -- Terminal-only format. Zero retains the original live Ceremony path.
   IF NEW.observed_us>0 THEN
     PERFORM nico_rx.require(NEW.observed_us=p.deadline*1000000
       AND NEW.issued::numeric*1000000>=NEW.observed_us
       AND p.state IN ('prepared','active','revoked')
       AND (SELECT last_serial FROM nico_rx.watermark) BETWEEN 2 AND 4096
       AND (SELECT count(*) FROM nico_rx.roots)=1
       AND c.intake='accepted' AND c.run_terminal AND c.renderer IS NULL
       AND c.run_revision=p.revision AND c.integrity=p.integrity
       AND NOT EXISTS(SELECT FROM nico_rx.work WHERE root=r.root AND state IN ('queued','running'))
       AND NOT EXISTS(SELECT FROM nico_rx.live_pair WHERE root=r.root AND revision<>p.revision)
       AND NOT EXISTS(SELECT FROM nico_rx.tickets t WHERE t.root=r.root
          AND NOT EXISTS(SELECT FROM nico_rx.used u WHERE u.xid=t.xid)
          AND NOT EXISTS(SELECT FROM nico_rx.actions z WHERE z.root=r.root
                         AND z.operation='abort' AND z.subject=t.nonce))
       AND p.subject=nico_rx.digest_text(concat_ws('|','nico.pair.v1',r.root,
         p.revision,p.integrity,p.scores,
         (SELECT concat_ws('|',digest,bytes) FROM nico_rx.editions
          WHERE root=r.root AND revision=p.revision AND lang='en'),
         (SELECT concat_ws('|',digest,bytes) FROM nico_rx.editions
          WHERE root=r.root AND revision=p.revision AND lang='es-MX')))
       AND NEW.evidence=nico_rx.digest_text(concat_ws('|','nico.due.v1',NEW.nonce,
         p.subject,p.revision,p.state,NEW.observed_us,
         coalesce((SELECT witness FROM nico_rx.actions WHERE root=r.root
                  AND subject=p.subject AND operation='confirm'),'none'),
         (SELECT last_serial FROM nico_rx.watermark))));
   END IF;
   DELETE FROM nico_rx.live_pair WHERE root=r.root AND revision=p.revision;
   PERFORM nico_rx.require(FOUND AND (SELECT count(*)=2 FROM nico_rx.disposed
      WHERE root=r.root AND revision=p.revision AND batch=NEW.batch));
   UPDATE nico_rx.pairs SET state='expired' WHERE root=r.root AND revision=p.revision;
 ELSE
   PERFORM nico_rx.require(c.intake='accepted' AND c.run_terminal AND c.run_status='review_required'
     AND c.run_revision=p.revision AND c.integrity=p.integrity AND ts<p.deadline
     AND EXISTS(SELECT FROM nico_rx.live_pair WHERE root=r.root AND revision=p.revision));
   IF NEW.operation='approve' THEN
     PERFORM nico_rx.require(p.state='prepared');
   ELSIF NEW.operation='confirm' THEN
     PERFORM nico_rx.require(p.state='active' AND NEW.observed_us BETWEEN p.active_at*1000000 AND ts*1000000
        AND (SELECT count(*)=2 FROM nico_rx.actions WHERE root=r.root AND subject=p.subject
             AND operation IN ('en','es-MX') AND issued<=NEW.observed_us/1000000));
     UPDATE nico_rx.pairs SET deadline=NEW.observed_us::numeric/1000000+86400 WHERE subject=p.subject;
   ELSE
     PERFORM nico_rx.require(p.state='active' AND NEW.operation IN ('en','es-MX'));
   END IF;
 END IF;
 PERFORM nico_rx.require(NEW.expires>extract(epoch FROM clock_timestamp()));
 RETURN NULL;
END; $$;
CREATE TRIGGER act_once AFTER INSERT ON nico_rx.actions FOR EACH ROW EXECUTE FUNCTION nico_rx.act();

CREATE FUNCTION nico_rx.dispose() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
DECLARE k text;
BEGIN
 PERFORM nico_rx.require(session_user='nico_receiver_attestor_1953' AND TG_OP='DELETE'
   AND EXISTS(SELECT FROM nico_rx.objects WHERE rel=TG_RELID AND name='nico_self_serve_retained_editions'));
 IF TG_LEVEL='ROW' THEN
   SELECT p.root INTO STRICT k FROM nico_rx.pairs p JOIN nico_rx.roots r USING(root)
     JOIN nico_rx.actions a USING(root,subject) JOIN nico_rx.editions d ON d.root=p.root AND d.revision=p.revision
     WHERE r.run_id=OLD.run_id AND p.revision=OLD.revision AND d.lang=OLD.locale
       AND d.digest=OLD.digest AND d.bytes=OLD.size AND OLD.size=octet_length(OLD.content)
       AND OLD.digest=encode(sha256(OLD.content),'hex')
       AND a.batch=pg_current_xact_id() AND a.operation='expire'
       AND p.deadline<=extract(epoch FROM clock_timestamp());
   INSERT INTO nico_rx.disposed VALUES(k,OLD.revision,OLD.locale,pg_current_xact_id());
   RETURN OLD;
 END IF;
 RETURN NULL;
END; $$;
CREATE FUNCTION nico_rx.closed() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='receiver_uncommissioned';
END; $$;
-- Fresh G only. No runtime LOGIN or CONNECT here. The only returned fields
-- are commitments, database time and the binding to the observer nonce.
CREATE FUNCTION nico_rx.observe_g(stage text, proof_id text, challenge text) RETURNS text
 LANGUAGE plpgsql STABLE STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ep nico_rx.epoch; b nico_rx.burns; t nico_rx.tickets; a nico_rx.actions;
 rid text; predecessor text; tip text; status text; evidence text; epoch_hash text;
 peer_hash text; state_hash text; challenge_hash text; effect text; slots integer;
 stamp bigint; watermark bigint;
BEGIN
 PERFORM nico_rx.require(session_user='nico_receiver_observer_1953'
   AND current_user='nico_receiver_owner_1953' AND inet_client_addr() IS NOT NULL
   AND system_user IS NOT NULL AND current_setting('role')='none'
   AND current_setting('transaction_read_only')='on'
   AND current_setting('transaction_isolation')='read committed'
   AND current_setting('server_version_num')::int/10000=18
   AND pg_my_temp_schema()=0 AND NOT pg_is_in_recovery()
   AND stage IN ('epoch','root','ticket','committed','aborted','action')
   AND proof_id ~ '^[0-9a-f]{64}$' AND challenge ~ '^[0-9a-f]{64}$');
 -- Recheck the effective session on pooled backends. Never rely on
 -- a previous connection checkout or the privileged definer's own rights.
 PERFORM nico_rx.require(EXISTS(SELECT FROM pg_roles v WHERE v.rolname=session_user
   AND v.rolcanlogin AND NOT (v.rolsuper OR v.rolinherit OR v.rolbypassrls
       OR v.rolreplication OR v.rolcreatedb OR v.rolcreaterole)
   AND (v.rolvaliduntil IS NULL OR v.rolvaliduntil>statement_timestamp())
   AND has_database_privilege(v.oid,current_database(),'CONNECT')
   AND NOT has_database_privilege(v.oid,current_database(),'CREATE,TEMP')
   AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE v.oid IN (m.roleid,m.member))
   AND NOT EXISTS(SELECT FROM pg_namespace n WHERE has_schema_privilege(v.oid,n.oid,'CREATE')
       OR (n.nspname IN ('@G@','nico_signin_1953') AND has_schema_privilege(v.oid,n.oid,'USAGE')))
   AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname IN ('@G@','nico_signin_1953','nico_rx') AND c.relkind='r'
       AND (has_table_privilege(v.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
         OR has_any_column_privilege(v.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))));
 SELECT * INTO STRICT ep FROM nico_rx.epoch;
 PERFORM nico_rx.require(ep.generation='@generation@' AND ep.catalog='@catalog@'
   AND ep.edition='@edition@' AND ep.db=@db_oid@ AND ep.boot=@boot_us@
   AND ep.db=(SELECT oid FROM pg_database WHERE datname=current_database())
   AND current_database()='@DB@' AND ep.ns=(SELECT oid FROM pg_namespace WHERE nspname='@G@')
   AND ep.runtime='nico_runtime_1953'::regrole::oid
   AND ep.boot=(extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint);
 peer_hash:=nico_rx.digest_text(concat_ws('|','g.peer.1',session_user,system_user,
       session_user::regrole::oid));
 epoch_hash:=nico_rx.digest_text(concat_ws('|','g.epoch.1',ep.generation,ep.edition,
       ep.catalog,ep.db,ep.ns,ep.boot,ep.runtime));
 SELECT last_serial INTO STRICT watermark FROM nico_rx.watermark;
 stamp:=floor(extract(epoch FROM statement_timestamp())*1000000)::bigint;
 IF stage='epoch' THEN
   PERFORM nico_rx.require(proof_id=epoch_hash);
   evidence:=epoch_hash;
 ELSE
   SELECT * INTO STRICT b FROM nico_rx.burns WHERE proof=proof_id;
   PERFORM nico_rx.require(b.serial_no<=watermark);
   IF stage='root' THEN
     PERFORM nico_rx.require(b.kind='roots');
     SELECT root INTO STRICT rid FROM nico_rx.roots WHERE witness=b.proof;
     evidence:=rid;
   ELSIF stage='action' THEN
     PERFORM nico_rx.require(b.kind='actions');
     SELECT * INTO STRICT a FROM nico_rx.actions WHERE witness=b.proof;
     PERFORM nico_rx.require(pg_xact_status(a.batch)='committed');
     rid:=a.root;
     evidence:=concat_ws('|',a.head,a.operation,a.subject,a.evidence,a.nonce,a.observed_us,a.batch);
   ELSE
     PERFORM nico_rx.require(b.kind='tickets');
     SELECT * INTO STRICT t FROM nico_rx.tickets WHERE witness=b.proof;
     rid:=t.root;
     status:=pg_xact_status(t.xid);
     SELECT count(*),string_agg(concat_ws(':',u.slot,u.target,u.action,u.fingerprint),
            ',' ORDER BY u.slot) INTO slots,effect FROM nico_rx.used u WHERE u.xid=t.xid;
     IF stage='committed' THEN
       PERFORM nico_rx.require(status='committed' AND slots=cardinality(t.steps)
         AND NOT EXISTS(SELECT FROM nico_rx.used u WHERE u.xid=t.xid AND
          (u.root<>rid OR u.slot>slots OR u.fingerprint IS DISTINCT FROM t.steps[u.slot]
           OR u.action NOT IN ('INSERT','UPDATE')
           OR NOT EXISTS(SELECT FROM nico_rx.objects o WHERE o.rel=u.target))));
     ELSIF stage='ticket' THEN
       PERFORM nico_rx.require(status='in progress' AND slots=0 AND t.issued*1000000<=stamp
         AND t.expires*1000000>stamp AND EXISTS(SELECT FROM pg_stat_activity s
          WHERE s.pid=t.backend AND s.usesysid=ep.runtime AND s.datid=ep.db));
     ELSE
       PERFORM nico_rx.require(status='aborted' AND slots=0 AND t.expires*1000000<=stamp);
     END IF;
     evidence:=concat_ws('|',t.xid,t.backend,t.nonce,t.previous,t.replaces,t.issued,t.expires,
       array_to_string(t.steps,','),status,slots,coalesce(effect,'-'));
   END IF;
   SELECT r.predecessor,coalesce(c.head,r.root) INTO STRICT predecessor,tip
     FROM nico_rx.roots r LEFT JOIN nico_rx.chain c USING(root)
     JOIN nico_rx.burns rb ON rb.proof=r.witness AND rb.kind='roots'
     WHERE r.root=rid AND r.generation=ep.generation AND r.catalog=ep.catalog
       AND r.edition=ep.edition AND rb.deny_index=b.deny_index;
   IF stage IN ('ticket','aborted') THEN
     PERFORM nico_rx.require(tip=t.previous);
   ELSIF stage='committed' THEN
     PERFORM nico_rx.require(tip=t.nonce);
   END IF;
   evidence:=concat_ws('|',b.serial_no,b.kind,b.packet,b.deny_index,b.expires,rid,predecessor,tip,evidence);
 END IF;
 state_hash:=nico_rx.digest_text(concat_ws('|','g.projection.1',epoch_hash,watermark,stage,proof_id,evidence));
 challenge_hash:=nico_rx.digest_text(concat_ws('|','g.read.1',challenge,epoch_hash,peer_hash,state_hash,stamp));
 RETURN concat_ws('|',epoch_hash,peer_hash,state_hash,stamp,challenge_hash);
EXCEPTION WHEN OTHERS THEN
 RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='observation_denied';
END; $$;
GRANT USAGE ON SCHEMA nico_rx TO nico_receiver_observer_1953;
GRANT EXECUTE ON FUNCTION nico_rx.observe_g(text,text,text) TO nico_receiver_observer_1953;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nico_rx FROM PUBLIC;
RESET ROLE;
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.approval_queue_items DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.approval_queue_items FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.approved_delivery_access DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.approved_delivery_access FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.approved_delivery_acknowledgments DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.approved_delivery_acknowledgments FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.approved_delivery_rate_limits DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.approved_delivery_rate_limits FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.approved_delivery_receipts DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.approved_delivery_receipts FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.assessment_runs FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.assessment_runs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.assessment_runs FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.audit_log FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.audit_log DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.audit_log FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.authorized_repositories FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.authorized_repositories DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.authorized_repositories FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.client_job_exports DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.client_job_exports FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.client_jobs FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.client_jobs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.client_jobs FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.customers FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.customers DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.customers FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.draft_pr_records DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.draft_pr_records FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.evidence_items FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.evidence_items DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.evidence_items FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_browser_projections FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_browser_projections DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_comprehensive_browser_projections FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_final_report_jobs FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_final_report_jobs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_comprehensive_final_report_jobs FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_intake_reservations FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_intake_reservations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_comprehensive_intake_reservations FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_review_history_commitments FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_review_history_commitments DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_comprehensive_review_history_commitments FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_runs FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_comprehensive_runs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_comprehensive_runs FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_self_serve_report_grants FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_self_serve_report_grants DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_self_serve_report_grants FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.nico_self_serve_retained_editions FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.nico_self_serve_retained_editions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.nico_self_serve_retained_editions FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.dispose();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.projects FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.projects DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.projects FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.reports DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.reports FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.scanner_raw_artifacts FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.scanner_raw_artifacts DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.scanner_raw_artifacts FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
CREATE TRIGGER receiver_preview AFTER INSERT OR UPDATE ON @G@.scanner_runs FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE CONSTRAINT TRIGGER receiver_write AFTER INSERT OR UPDATE ON @G@.scanner_runs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nico_rx.receive();
CREATE TRIGGER receiver_delete BEFORE DELETE OR TRUNCATE ON @G@.scanner_runs FOR EACH STATEMENT EXECUTE FUNCTION nico_rx.closed();
ALTER TABLE @G@.nico_self_serve_retained_editions ADD CONSTRAINT rx_live_pair
 FOREIGN KEY(run_id,revision) REFERENCES nico_rx.live_pair(run_id,revision)
 ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED;
CREATE TRIGGER receiver_dispose BEFORE DELETE ON @G@.nico_self_serve_retained_editions
 FOR EACH ROW EXECUTE FUNCTION nico_rx.dispose();
"""

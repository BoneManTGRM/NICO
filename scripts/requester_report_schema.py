"""Emit the optional PostgreSQL report-table migration for operator review.

Run `python -m scripts.requester_report_schema` from the repository root.
Apply the resulting SQL through the authorized migration connection before
starting a commissioned requester worker. Generation never connects to a DB.
"""
from nico.self_serve_candidate.bilingual_seal import POSTGRES_SCHEMA
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, REPORT_SCHEMA_CHECKS


def migration_sql():
    tables = [
        schema.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)
        for schema in (POSTGRES_SCHEMA, GRANT_SCHEMA)
    ]
    return ";\n".join(["BEGIN", *tables, *REPORT_SCHEMA_CHECKS, "COMMIT"]) + ";"


if __name__ == "__main__":
    print(migration_sql())

FROM node:24-bookworm-slim AS node-runtime
RUN npm install --global npm@10.8.2 --ignore-scripts --no-audit --no-fund
# Private tool packaging only. No Git fetch or publish step.
FROM node:24.22.3-bookworm-slim AS owned-typecheck-build
WORKDIR /owned-build
COPY apps/web/ /owned-build/current/apps/web/
COPY tools/owned-typecheck-install/ /owned-build/tool/
COPY nico/nico_ci_typescript_typegen_inputs_v1.py nico/nico_current_typescript_inputs_v1.py /owned-build/support/py/nico/
COPY scripts/nico_typecheck_confined_driver_v1.cjs scripts/nico_typecheck_virtual_host_v1.cjs scripts/nico_ci_typescript_check.cjs /owned-build/support/scripts/
ARG RAILWAY_GIT_COMMIT_SHA
ARG NICO_REQUIRE_OWNED_TYPESCRIPT_PROFILE=0
RUN if [ -n "${RAILWAY_GIT_COMMIT_SHA:-}" ]; then apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libatomic1 python3 \
    && rm -rf /var/lib/apt/lists/*; fi
ENV NICO_REQUIRE_OWNED_TYPESCRIPT_PROFILE=${NICO_REQUIRE_OWNED_TYPESCRIPT_PROFILE}
RUN sh /owned-build/tool/build_inputs.sh /owned-build/current /owned-build/tool \
    /owned-build/support /owned-install "${RAILWAY_GIT_COMMIT_SHA:-}"

FROM python:3.11-slim

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1
ENV NICO_ENABLE_HOSTED_SCANNER_AUTORUN=true
# Repository-controlled project commands stay disabled unless an operator
# supplies an explicitly reviewed sandbox boundary at deployment time.
ENV NICO_ALLOW_PROJECT_COMMANDS=false
ENV NICO_ENABLE_FULL_HISTORY_SECRET_SCAN=true
ENV NICO_NODE_OPTIONS=--max-old-space-size=2048
ENV NICO_MAX_SCANNER_PARSE_BYTES=268435456
ENV NICO_SCANNER_RAW_ARTIFACT_ROOT=/data/scanner-artifacts
ARG NICO_SCANNER_INSTALL_STRICT=true
ARG NICO_OSV_SCANNER_VERSION=v2.3.8
ARG NICO_GITLEAKS_VERSION=v8.30.1
ARG NICO_TRUFFLEHOG_VERSION=v3.95.0
ARG NICO_SEMGREP_VERSION=1.170.0
ARG NICO_ESLINT_VERSION=9.39.3
ARG NICO_ESLINT_JS_VERSION=9.39.3
ARG NICO_TYPESCRIPT_ESLINT_VERSION=8.65.0
ARG NICO_TYPESCRIPT_VERSION=6.0.3
ENV NICO_SCANNER_INSTALL_STRICT=${NICO_SCANNER_INSTALL_STRICT}
ENV NICO_OSV_SCANNER_VERSION=${NICO_OSV_SCANNER_VERSION}
ENV NICO_GITLEAKS_VERSION=${NICO_GITLEAKS_VERSION}
ENV NICO_TRUFFLEHOG_VERSION=${NICO_TRUFFLEHOG_VERSION}
ENV NICO_SEMGREP_VERSION=${NICO_SEMGREP_VERSION}
ENV NICO_ESLINT_VERSION=${NICO_ESLINT_VERSION}
ENV NICO_ESLINT_JS_VERSION=${NICO_ESLINT_JS_VERSION}
ENV NICO_TYPESCRIPT_ESLINT_VERSION=${NICO_TYPESCRIPT_ESLINT_VERSION}
ENV NICO_TYPESCRIPT_VERSION=${NICO_TYPESCRIPT_VERSION}
ENV NICO_REQUIRE_DURABLE_DELIVERY_STORAGE=true
ENV NICO_REQUIRE_DURABLE_ASSESSMENT_STORAGE=true
ENV NICO_ENABLE_SQLITE_DURABLE_STORAGE=true
ENV NICO_SQLITE_PATH=/data/nico-runtime.sqlite3
ENV NICO_TRUST_PROXY_HEADERS=true
ENV NICO_TOOL_TIMEOUT_SECONDS=120
ENV NICO_TOTAL_SCAN_TIMEOUT_SECONDS=1500
ENV NICO_OSV_TIMEOUT_SECONDS=240
ENV NICO_HISTORY_TOOL_TIMEOUT_SECONDS=600
ENV NICO_WEB_WORKERS=1
ENV NICO_SEMGREP_HOME=/opt/nico-tools/semgrep
ENV NODE_PATH=/usr/local/lib/node_modules
ENV NICO_ESLINT_MODULE_ROOT=/usr/local/lib/node_modules
ENV NICO_ESLINT_PARSER_ENTRY=/usr/local/lib/node_modules/@typescript-eslint/parser/dist/index.js

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        git \
        libatomic1 \
        libstdc++6 \
        tar \
        unzip \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin nico \
    && mkdir -p /data/reports /data/scanner-artifacts /opt/nico-tools \
    && chown -R nico:nico /data

RUN npm install -g \
        "eslint@${NICO_ESLINT_VERSION}" \
        "typescript@${NICO_TYPESCRIPT_VERSION}" \
        "@eslint/js@${NICO_ESLINT_JS_VERSION}" \
        "@typescript-eslint/parser@${NICO_TYPESCRIPT_ESLINT_VERSION}" \
        "@typescript-eslint/eslint-plugin@${NICO_TYPESCRIPT_ESLINT_VERSION}" \
        --no-audit --no-fund \
    && test "$(eslint --version)" = "v${NICO_ESLINT_VERSION}" \
    && test "$(tsc --version)" = "Version ${NICO_TYPESCRIPT_VERSION}" \
    && node -e "const js=require('@eslint/js/package.json').version; const parser=require('@typescript-eslint/parser/package.json').version; const plugin=require('@typescript-eslint/eslint-plugin/package.json').version; if (js !== process.env.NICO_ESLINT_JS_VERSION || parser !== process.env.NICO_TYPESCRIPT_ESLINT_VERSION || plugin !== process.env.NICO_TYPESCRIPT_ESLINT_VERSION) process.exit(1)" \
    && node -e "const parser=require.resolve('@typescript-eslint/parser'); if (!parser.endsWith('.js')) process.exit(1); require('@eslint/js')"

COPY requirements.txt ./
COPY scripts/install_hosted_scanner_binaries.py ./scripts/install_hosted_scanner_binaries.py
RUN set -eu; \
    python -m pip install --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && python -c "import psycopg; assert psycopg.pq.__impl__ == 'binary', psycopg.pq.__impl__" \
    && pip install --no-cache-dir coverage \
    && python -m venv "$NICO_SEMGREP_HOME" \
    && "$NICO_SEMGREP_HOME/bin/python" -m pip install --upgrade pip \
    && "$NICO_SEMGREP_HOME/bin/pip" install --no-cache-dir "semgrep==${NICO_SEMGREP_VERSION}" \
    && ln -s "$NICO_SEMGREP_HOME/bin/semgrep" /usr/local/bin/semgrep \
    && test "$(semgrep --version)" = "${NICO_SEMGREP_VERSION}" \
    && python scripts/install_hosted_scanner_binaries.py \
    && command -v osv-scanner \
    && command -v gitleaks \
    && command -v trufflehog

# Release boundary: report renderer, terminal truth, and production-acceptance
# changes must rebuild Railway so the web client and API use the same exact SHA.
COPY . .
RUN python -m pip install --no-cache-dir --no-deps . \
    && if [ -f apps/web/package-lock.json ]; then cd apps/web && npm ci --ignore-scripts --no-audit --no-fund; fi \
    && chown -R nico:nico /app /data /opt/nico-tools

# The payload contains tool bytes only, never a target checkout. Copy after the
# legacy path ownership mutations; UID 10001 cannot write this hierarchy.
COPY --from=owned-typecheck-build --chown=0:0 /owned-install/ /opt/nico-owned-typecheck/
COPY --chown=0:0 .github/workflows/node.js.yml /opt/nico-typescript-producer/.github/workflows/
COPY --chown=0:0 tools/owned-typecheck-install/package_current_typecheck.py /opt/nico-typescript-producer/tools/owned-typecheck-install/
COPY --chown=0:0 scripts/run_phase9_node_scanners.py scripts/nico_ci_typescript_check.cjs /opt/nico-typescript-producer/scripts/
COPY --chown=0:0 nico/nico_ci_typescript_evidence_v1.py nico/nico_current_typescript_inputs_v1.py nico/nico_ci_typescript_typegen_inputs_v1.py /opt/nico-typescript-producer/nico/


USER nico

EXPOSE 8000

# The final wrappers import the established production chain unchanged.
# Keep the canonical entrypoint contract markers explicit for release/integration checks:
# uvicorn nico.api.production_bootstrap:app
# uvicorn nico.api.comprehensive_production_bootstrap:app
# uvicorn nico.api.terminal_authority_bootstrap:app
# uvicorn nico.api.spanish_final_report_bootstrap:app
# uvicorn nico.api.same_run_locale_report_bootstrap:app
# Runtime starts one layer later so authenticated specialist access and exact release
# provenance wrap the complete established Comprehensive production chain.
CMD ["sh", "-c", "workers=${NICO_WEB_WORKERS:-1}; case \"$workers\" in ''|*[!0-9]*) echo 'NICO_WEB_WORKERS must be a positive integer' >&2; exit 1;; esac; if [ \"$workers\" -lt 1 ]; then echo 'NICO_WEB_WORKERS must be at least 1' >&2; exit 1; fi; exec python /app/scripts/requester_scoped_startup.py uvicorn nico.api.specialist_ship_ready_bootstrap:app --host 0.0.0.0 --port ${PORT:-8000} --workers $workers"]

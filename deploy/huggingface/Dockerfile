# syntax=docker/dockerfile:1
#
# EVENTWEFT on Hugging Face Spaces (Docker SDK). See DEPLOY.md.
#
# The image is built from the public repository at one commit. Set the Space variable EVENTWEFT_REF to a full commit
# SHA to pin it; Spaces passes Space variables to the build as build args. The default, main, follows the branch.
#
# Stages:
#   source    clone the repository at EVENTWEFT_REF
#   frontend  npm ci && npm run build, then drop the dev dependencies
#   data      install the backend and rebuild data/frozen/runs/ and data/validation/ with
#             `python -m eventweft.runs.regenerate`, which fails the build unless every run's result SHA-256 equals
#             data/frozen/baseline_2023.json and every validation results file equals results/validation_2023/manifest.json
#   final     Python, the Node runtime, the app; runs as user 1000 as Spaces requires

ARG EVENTWEFT_REF=main

FROM alpine:3.20 AS source
ARG EVENTWEFT_REF
RUN apk add --no-cache git ca-certificates
RUN git clone --filter=blob:none --no-checkout https://github.com/sainithya-2001/eventweft.git /src \
 && git -C /src checkout --detach "${EVENTWEFT_REF}" \
 && git -C /src rev-parse HEAD > /src/EVENTWEFT_COMMIT \
 && echo "EVENTWEFT ${EVENTWEFT_REF} -> $(cat /src/EVENTWEFT_COMMIT)" \
 && rm -rf /src/.git

FROM node:22-bookworm-slim AS frontend
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /home/user/app/frontend
COPY --from=source /src/frontend/package.json /src/frontend/package-lock.json ./
RUN npm ci
COPY --from=source /src/frontend/ ./
RUN npm run build && npm prune --omit=dev

FROM python:3.12-slim-bookworm AS data
ENV EVENTWEFT_ROOT=/home/user/app \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=source /src /home/user/app
RUN python -m venv /opt/venv && /opt/venv/bin/pip install /home/user/app/backend
# Rebuild the regenerable run and validation artifacts from the frozen record; any SHA-256 mismatch fails the build.
RUN /opt/venv/bin/python -m eventweft.runs.regenerate

FROM python:3.12-slim-bookworm
RUN useradd -m -u 1000 user
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
COPY --from=data /opt/venv /opt/venv
USER user
ENV HOME=/home/user \
    PATH=/opt/venv/bin:$PATH \
    EVENTWEFT_ROOT=/home/user/app \
    EVENTWEFT_RUNTIME_DIR=/tmp/eventweft-runtime \
    EVENTWEFT_API_URL=http://127.0.0.1:8000 \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app
COPY --chown=user --from=data /home/user/app ./
COPY --chown=user --from=frontend /home/user/app/frontend ./frontend
COPY --chown=user start.sh /home/user/start.sh
EXPOSE 7860
CMD ["bash", "/home/user/start.sh"]

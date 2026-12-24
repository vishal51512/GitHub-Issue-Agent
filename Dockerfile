FROM node:24-slim AS ui
WORKDIR /ui
COPY web/package*.json ./
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/ca; fi; npm ci
COPY web .
RUN npm run build

FROM scratch AS payload
COPY issuepilot issuepilot
COPY migrations migrations
COPY alembic.ini /alembic.ini
COPY --from=ui /ui/dist web/dist

FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git util-linux libgomp1
COPY requirements.txt .
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; pip install --no-cache-dir -r requirements.txt && useradd -m pilot
COPY --from=payload --chown=pilot:pilot / /app/
USER pilot
CMD ["uvicorn","issuepilot.main:app","--host","0.0.0.0","--no-access-log"]

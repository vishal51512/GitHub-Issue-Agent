FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m pilot
COPY issuepilot issuepilot
COPY migrations migrations
COPY alembic.ini .
USER pilot
CMD ["uvicorn","issuepilot.main:app","--host","0.0.0.0","--no-access-log"]

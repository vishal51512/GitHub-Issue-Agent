"""Keep all database tests off the application database."""

import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric import rsa

if not os.getenv("TEST_DATABASE_URL"):
    raise RuntimeError(
        "Set TEST_DATABASE_URL to a migrated, disposable PostgreSQL database"
    )
tmp = tempfile.TemporaryDirectory()
pem = Path(tmp.name) / "test.pem"
pem.write_bytes(
    rsa.generate_private_key(65537, 2048).private_bytes(
        s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()
    )
)
os.environ.update(
    DATABASE_URL=os.environ["TEST_DATABASE_URL"],
    CLIENT_ID="test",
    CLIENT_SECRET="test",
    APP_ID="1",
    APP_SLUG="test",
    PRIVATE_KEY_FILE=str(pem),
    ORIGIN="https://localhost:8443",
    ENCRYPTION_KEY=Fernet.generate_key().decode(),
    PROVIDER="local",
    REDIS_URL="",
)

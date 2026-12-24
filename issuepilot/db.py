from pathlib import Path
from datetime import datetime
from cryptography.fernet import Fernet
from pydantic import SecretStr, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import BigInteger, ForeignKey, DateTime
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.dialects.postgresql import insert

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore",hide_input_in_errors=True)
    database_url: SecretStr
    client_id: str
    client_secret: SecretStr
    app_id: PositiveInt
    app_slug: str
    private_key_file: Path
    encryption_key: SecretStr
    origin: str

cfg=Settings()
if not cfg.origin.startswith("https://") or cfg.origin.endswith("/"):
    raise ValueError("Use an HTTPS origin without trailing slash")
cipher=Fernet(cfg.encryption_key.get_secret_value())
engine=create_async_engine(cfg.database_url.get_secret_value(), hide_parameters=True,pool_pre_ping=True)
Session=async_sessionmaker(engine,expire_on_commit=False)

class Base(DeclarativeBase):
    type_annotation_map={int:BigInteger, datetime:DateTime(timezone=True)}

class User(Base):
    __tablename__="users"
    id:Mapped[int]=mapped_column(primary_key=True,autoincrement=False)
    login:Mapped[str]

def tenant():
    return mapped_column(ForeignKey("users.id",ondelete="CASCADE"),primary_key=True)

class GitHubAccount(Base):
    __tablename__="accounts"
    uid:Mapped[int]=tenant()
    token:Mapped[bytes]

class OAuthSession(Base):
    __tablename__="sessions"
    digest:Mapped[str]=mapped_column(primary_key=True)
    uid:Mapped[int|None]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"))
    state:Mapped[str|None]
    expires:Mapped[datetime]

class GitHubInstallation(Base):
    __tablename__="installations"
    uid:Mapped[int]=tenant()
    id:Mapped[int]=mapped_column(primary_key=True)
    owner:Mapped[str]

class Repository(Base):
    __tablename__="repositories"
    uid:Mapped[int]=tenant()
    id:Mapped[int]=mapped_column(primary_key=True)
    installation:Mapped[int]
    name:Mapped[str]

async def save(db, model, **values):
    stmt=insert(model).values(**values)
    await db.execute(stmt.on_conflict_do_update(index_elements=list(model.__table__.primary_key), set_=values))

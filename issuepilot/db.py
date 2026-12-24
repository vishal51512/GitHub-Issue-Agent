from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import BigInteger, DateTime, ForeignKey, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    database_url: SecretStr
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    app_id: PositiveInt | None = None
    app_slug: str = ""
    private_key_file: Path = Path("/etc/secrets/app.pem")
    private_schema: bool = False

    @property
    def github_ready(self) -> bool:
        return bool(
            self.client_id
            and self.client_secret.get_secret_value()
            and self.app_id
            and self.app_slug
        )

    encryption_key: SecretStr
    origin: str


cfg = Settings()
if not cfg.origin.startswith("https://") or cfg.origin.endswith("/"):
    raise ValueError("Use an HTTPS origin without trailing slash")
cipher = Fernet(cfg.encryption_key.get_secret_value())
engine = create_async_engine(
    cfg.database_url.get_secret_value()
    .replace("postgresql://", "postgresql+asyncpg://", 1)
    .replace("postgres://", "postgresql+asyncpg://", 1),
    hide_parameters=True,
    pool_pre_ping=True,
    pool_size=3,
    max_overflow=2,
    connect_args={"server_settings": {"search_path": "issuepilot"}}
    if cfg.private_schema
    else {},
)
Session = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    type_annotation_map = {int: BigInteger, datetime: DateTime(timezone=True)}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    login: Mapped[str]


def tenant():
    return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class AISetting(Base):
    __tablename__ = "ai_settings"
    uid: Mapped[int] = tenant()
    purpose: Mapped[str] = mapped_column(primary_key=True)
    provider: Mapped[str]
    model: Mapped[str]
    credential: Mapped[bytes]


class GitHubAccount(Base):
    __tablename__ = "accounts"
    uid: Mapped[int] = tenant()
    token: Mapped[bytes]


class OAuthSession(Base):
    __tablename__ = "sessions"
    digest: Mapped[str] = mapped_column(primary_key=True)
    uid: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    state: Mapped[str | None]
    expires: Mapped[datetime]


class GitHubInstallation(Base):
    __tablename__ = "installations"
    uid: Mapped[int] = tenant()
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str]


class Repository(Base):
    __tablename__ = "repositories"
    uid: Mapped[int] = tenant()
    id: Mapped[int] = mapped_column(primary_key=True)
    installation: Mapped[int]
    name: Mapped[str]


async def save(db, model, /, **values):
    stmt = insert(model).values(**values)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=list(model.__table__.primary_key), set_=values
        )
    )


class Artifact(Base):
    __abstract__ = True
    uid: Mapped[int] = tenant()
    repo: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)


class IssueAnalysis(Artifact):
    __tablename__ = "issue_analysis"


class IssueEmbedding(Artifact):
    __tablename__ = "issue_embeddings"


class DuplicateCandidate(Artifact):
    __tablename__ = "duplicates"


class AnalysisRun(Artifact):
    __tablename__ = "analysis_runs"


class Store:
    def __init__(self, ctx, repo):
        self.db, self.uid, self.token = ctx
        self.repo = repo

    def query(self, model):
        return select(model).where(model.uid == self.uid, model.repo == self.repo.id)

    async def all(self, model):
        rows = await self.db.scalars(self.query(model))
        return {r.key: r.data for r in rows}

    async def get(self, model, key):
        row = await self.db.get(
            model, (self.uid, self.repo.id, str(key)), populate_existing=True
        )
        return row.data if row else None

    async def put(self, model, key, data):
        await save(
            self.db, model, uid=self.uid, repo=self.repo.id, key=str(key), data=data
        )


class RepositoryIndex(Artifact):
    __tablename__ = "repo_index"


class CodeFile(Artifact):
    __tablename__ = "code_files"


class CodeChunk(Artifact):
    __tablename__ = "code_chunks"


class CodeSymbol(Artifact):
    __tablename__ = "symbols"


class DependencyEdge(Artifact):
    __tablename__ = "edges"


class IndexingJob(Artifact):
    __tablename__ = "index_jobs"


class PlanRun(Artifact):
    __tablename__ = "plan_runs"


class Checkpoint(Artifact):
    __tablename__ = "checkpoints"


class CodingRun(Artifact):
    __tablename__ = "coding_runs"


class AuditEvent(Artifact):
    __tablename__ = "audit_events"

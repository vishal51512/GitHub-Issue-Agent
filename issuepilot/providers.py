"""User-scoped AI settings. Only encrypted credentials are persisted."""

import os
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select

from .db import AISetting, cipher, save

Purpose = Literal["general", "coding"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["gemini", "groq"]
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,119}$")
    key: SecretStr | None = None


class Active(BaseModel):
    provider: str
    model: str
    key: SecretStr


_current: ContextVar[Active | None] = ContextVar("active_model", default=None)


def current():
    active = _current.get()
    if active is not None:
        return active
    name = os.getenv("PROVIDER", "local")
    if name not in ("gemini", "groq"):
        name = "local"
    return Active(
        provider=name,
        model=os.getenv(name.upper() + "_MODEL", ""),
        key=SecretStr(os.getenv(name.upper() + "_KEY", "")),
    )


def label():
    item = current()
    if (
        item.provider in ("groq", "gemini")
        and item.model
        and item.key.get_secret_value()
    ):
        return f"{item.provider} · {item.model}"
    return None


@asynccontextmanager
async def use_model(db, uid, purpose: Purpose):
    row = await db.get(AISetting, (uid, purpose))
    if row is None and purpose == "coding":
        row = await db.get(AISetting, (uid, "general"))
    active = None
    if row:
        active = Active(
            provider=row.provider,
            model=row.model,
            key=SecretStr(cipher.decrypt(row.credential).decode()),
        )
    token = _current.set(active)
    try:
        yield
    finally:
        _current.reset(token)


async def settings(db, uid):
    rows = await db.execute(
        select(AISetting.purpose, AISetting.provider, AISetting.model).where(
            AISetting.uid == uid
        )
    )
    return {purpose: dict(provider=p, model=m) for purpose, p, m in rows}


async def update(db, uid, purpose: Purpose, data: Input):
    key = data.key.get_secret_value().strip() if data.key else ""
    if data.model.startswith(("gsk_", "AIza")) or (key and data.model == key):
        raise HTTPException(422, "Enter a model ID in the model field.")
    if key:
        if not re.fullmatch(r"[!-~]{12,512}", key):
            raise HTTPException(422, "Enter a valid API key without spaces.")
        credential = cipher.encrypt(key.encode())
    else:
        old = await db.get(AISetting, (uid, purpose))
        if not old or old.provider != data.provider:
            raise HTTPException(422, "Enter a new API key for this provider.")
        credential = old.credential
    await save(
        db,
        AISetting,
        uid=uid,
        purpose=purpose,
        provider=data.provider,
        model=data.model,
        credential=credential,
    )

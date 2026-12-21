"""로컬 서버와 분석 실행 설정."""

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field

from chronos.paths import ROOT


class BackendSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    host: Literal["127.0.0.1", "localhost"]
    port: int = Field(ge=1, le=65535)
    database_url: str = Field(pattern=r"^sqlite:///")
    log_dir: str = Field(min_length=1)


def settings(path: Path = ROOT / "configs/backend.yaml") -> BackendSettings:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    defaults = BackendSettings.model_validate(data)
    local = dotenv_values(ROOT / ".env")
    overrides = {}
    for key in ("database_url", "log_dir"):
        value = os.getenv(key.upper()) or local.get(key.upper())
        if value:
            overrides[key] = value
    return BackendSettings.model_validate({**defaults.model_dump(), **overrides})

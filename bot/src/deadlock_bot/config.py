"""Server config loading.

Each server is a YAML file under config/servers/. Pydantic validates
at startup so bad files fail with a useful field path.
"""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class HandlerType(str, Enum):
    RCON = "rcon"
    DOCKER_STDIN = "docker_stdin"
    SCRIPT = "script"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RconStatus(_Base):
    type: Literal[HandlerType.RCON]
    host: str
    port: int = Field(..., gt=0, lt=65536)
    password_ref: str
    command: str = "list"
    parser: str
    timeout_seconds: float = Field(default=3.0, gt=0)


class DockerStdinStatus(_Base):
    type: Literal[HandlerType.DOCKER_STDIN]
    container: str
    command: str
    parser: str
    settle_seconds: float = Field(default=1.5, gt=0)


class ScriptStatus(_Base):
    type: Literal[HandlerType.SCRIPT]
    path: str
    timeout_seconds: float = Field(default=10.0, gt=0)


StatusConfig = Annotated[
    RconStatus | DockerStdinStatus | ScriptStatus,
    Field(discriminator="type"),
]


class RconStop(_Base):
    type: Literal[HandlerType.RCON]
    command: str = "stop"
    wait_seconds: float = Field(default=30.0, gt=0)


class DockerStdinStop(_Base):
    type: Literal[HandlerType.DOCKER_STDIN]
    command: str
    wait_seconds: float = Field(default=30.0, gt=0)


class ScriptStop(_Base):
    type: Literal[HandlerType.SCRIPT]
    path: str
    timeout_seconds: float = Field(default=60.0, gt=0)


StopConfig = Annotated[
    RconStop | DockerStdinStop | ScriptStop,
    Field(discriminator="type"),
]


class DockerStart(_Base):
    type: Literal["docker"] = "docker"


class ScriptStart(_Base):
    type: Literal[HandlerType.SCRIPT]
    path: str
    timeout_seconds: float = Field(default=120.0, gt=0)


StartConfig = Annotated[
    DockerStart | ScriptStart,
    Field(discriminator="type"),
]


class FeaturesConfig(_Base):
    whitelist: bool = False
    auto_shutdown_idle: bool = False


class ServerConfig(_Base):
    name: str = Field(..., pattern=r"^[a-z0-9_-]+$")
    display_name: str
    container: str | None = None
    status: StatusConfig
    stop: StopConfig
    start: StartConfig = Field(default_factory=DockerStart)
    group: str | None = None
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)

    @model_validator(mode="after")
    def _check_container_for_docker_start(self) -> ServerConfig:
        if isinstance(self.start, DockerStart) and not self.container:
            raise ValueError(
                f"server '{self.name}': container required for docker start"
            )
        return self


class BotConfig(_Base):
    discord_token: str
    guild_id: int
    role_name: str = "botstart"
    log_level: str = "INFO"
    docker_host: str = "tcp://socket-proxy:2375"

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, v: str) -> str:
        v = v.upper()
        if v not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log level: {v}")
        return v


class AppConfig(_Base):
    bot: BotConfig
    servers: dict[str, ServerConfig]
    secrets: dict[str, str]

    def secret(self, ref: str) -> str:
        if ref not in self.secrets:
            raise KeyError(
                f"secret '{ref}' not in secrets.yml. "
                f"Known: {sorted(self.secrets.keys())}"
            )
        return self.secrets[ref]


DEFAULT_CONFIG_DIR = Path("/config")


def load_bot_config() -> BotConfig:
    try:
        return BotConfig(
            discord_token=os.environ["DISCORD_TOKEN"],
            guild_id=int(os.environ["GUILD_ID"]),
            role_name=os.environ.get("ROLE_NAME", "botstart"),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
            docker_host=os.environ.get("DOCKER_HOST", "tcp://socket-proxy:2375"),
        )
    except KeyError as e:
        raise SystemExit(f"missing env var: {e.args[0]}") from e
    except ValueError as e:
        raise SystemExit(f"invalid env var: {e}") from e


def load_secrets(config_dir: Path = DEFAULT_CONFIG_DIR) -> dict[str, str]:
    secrets_path = config_dir / "secrets.yml"
    if not secrets_path.exists():
        raise SystemExit(
            f"{secrets_path} not found. Copy secrets.example.yml first."
        )
    with secrets_path.open() as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"{secrets_path} must be a flat mapping")
    return {str(k): str(v) for k, v in data.items()}


def load_servers(config_dir: Path = DEFAULT_CONFIG_DIR) -> dict[str, ServerConfig]:
    servers_dir = config_dir / "servers"
    if not servers_dir.is_dir():
        raise SystemExit(f"{servers_dir} not found")

    servers: dict[str, ServerConfig] = {}
    yaml_files = sorted(servers_dir.glob("*.yml")) + sorted(servers_dir.glob("*.yaml"))

    for path in yaml_files:
        key = path.stem
        with path.open() as f:
            raw = yaml.safe_load(f)
        if not isinstance(raw, dict):
            raise SystemExit(f"{path}: top-level must be a mapping")
        try:
            cfg = ServerConfig.model_validate(raw)
        except Exception as e:
            raise SystemExit(f"bad config in {path}:\n{e}") from e
        if cfg.name != key:
            raise SystemExit(
                f"{path}: filename '{key}' doesn't match name '{cfg.name}'"
            )
        servers[cfg.name] = cfg

    return servers


def load_app_config(config_dir: Path = DEFAULT_CONFIG_DIR) -> AppConfig:
    return AppConfig(
        bot=load_bot_config(),
        servers=load_servers(config_dir),
        secrets=load_secrets(config_dir),
    )

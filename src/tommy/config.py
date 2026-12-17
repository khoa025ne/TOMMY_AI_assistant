import os
import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine

from .contracts.model import BudgetLimits

def _resolve_workspace_root() -> Path:
    """Resolve immutable runtime asset root (migrations/, contracts/, intelligence/) safely for both editable dev and installed Linux wheel."""
    env_ws = os.environ.get("TOMMY_WORKSPACE_DIR", "").strip()
    if env_ws:
        return Path(env_ws).resolve()
    src_candidate = Path(__file__).resolve().parents[2]
    if (src_candidate / "migrations").is_dir() and (src_candidate / "intelligence").is_dir():
        return src_candidate
    for candidate in (Path.cwd(), Path("/app")):
        if (candidate / "migrations").is_dir() and (candidate / "intelligence").is_dir():
            return candidate.resolve()
    return src_candidate


WORKSPACE = _resolve_workspace_root()
APPROVED_BE_BASE_URL = "https://roadguardsystem.tail79aea8.ts.net/api/v1"


class DeployProfile(StrEnum):
    """Deployment topology profile: local workstation vs hardened Linux Docker server."""

    LOCAL = "local"
    SERVER = "server"


class IntegrationProfile(StrEnum):
    """Fail-closed integration profiles. Mixing live BE and external model is forbidden unless FINAL_LIVE egress gate is explicit."""

    OFFLINE_DEMO = "OFFLINE_DEMO"
    BE_QA = "BE_QA"
    MODEL_QA = "MODEL_QA"
    FINAL_LIVE = "FINAL_LIVE"


class ExecutionMode(StrEnum):
    """Execution mode for Tommy V1 Final Beta: LOCAL_ONLY, AI_FIRST, HYBRID_AUTO."""

    LOCAL_ONLY = "LOCAL_ONLY"
    AI_FIRST = "AI_FIRST"
    HYBRID_AUTO = "HYBRID_AUTO"


@dataclass(frozen=True)
class Settings:
    deploy_profile: DeployProfile = DeployProfile.LOCAL
    demo_enabled: bool = False
    allowed_origins: tuple[str, ...] = ("http://127.0.0.1:5178", "http://127.0.0.1:8010")
    trusted_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "tommy-api")
    trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1")
    storage_dir: Path = WORKSPACE / "storage"
    developer_enabled: bool = False
    budget_limits: BudgetLimits = field(default_factory=BudgetLimits)
    profile: IntegrationProfile = IntegrationProfile.OFFLINE_DEMO
    execution_mode: ExecutionMode = ExecutionMode.AI_FIRST
    be_live_approved: bool = False
    be_base_url: str = APPROVED_BE_BASE_URL
    model_live_approved: bool = False
    live_egress_approved: bool = False
    xah_max_call_vnd: Decimal | None = None
    xah_api_key_file: Path | None = None
    allow_standalone_login: bool = True
    knowledge_ingestion_enabled: bool = False
    external_embedding_enabled: bool = False
    rate_limit_per_session: int = 120
    rate_limit_global: int = 600
    rate_limit_window_s: float = 60.0
    max_concurrent_turns: int = 16

    def __post_init__(self) -> None:
        if self.external_embedding_enabled:
            raise ValueError("External embedding is disabled in V1 fail-closed profiles")
        if self.deploy_profile == DeployProfile.SERVER:
            if self.demo_enabled:
                raise ValueError("SERVER deploy profile forbids demo_enabled")
            if self.allow_standalone_login:
                raise ValueError("SERVER deploy profile forbids standalone password login")
            if not self.storage_dir.is_absolute():
                raise ValueError("SERVER deploy profile requires absolute storage_dir")
            if any(h.strip() == "*" for h in self.trusted_hosts) or not self.trusted_hosts:
                raise ValueError("SERVER deploy profile requires explicit trusted_hosts (no wildcard)")
            if any(o.strip() == "*" for o in self.allowed_origins):
                raise ValueError("SERVER deploy profile forbids wildcard allowed_origins")
            allow_insecure_be = os.environ.get("TOMMY_ALLOW_INSECURE_INTERNAL_BE") == "1"
            if not self.be_base_url.startswith("https://") and not allow_insecure_be:
                raise ValueError("SERVER deploy profile requires HTTPS be_base_url")
        if self.profile == IntegrationProfile.OFFLINE_DEMO:
            if self.be_live_approved or self.model_live_approved or self.live_egress_approved:
                raise ValueError("OFFLINE_DEMO forbids live BE or live model approvals")
        elif self.profile == IntegrationProfile.BE_QA:
            if self.model_live_approved or self.live_egress_approved:
                raise ValueError("BE_QA forbids external model calls")
            if self.deploy_profile == DeployProfile.LOCAL and self.be_base_url != APPROVED_BE_BASE_URL:
                raise ValueError("BE_QA requires the exact allowlisted BE base URL")
        elif self.profile == IntegrationProfile.MODEL_QA:
            if self.be_live_approved:
                raise ValueError("MODEL_QA forbids live BE calls; synthetic data only")
        elif self.profile == IntegrationProfile.FINAL_LIVE:
            if self.deploy_profile == DeployProfile.LOCAL and self.be_base_url != APPROVED_BE_BASE_URL:
                raise ValueError("FINAL_LIVE requires the exact allowlisted BE base URL")
            if self.be_live_approved and self.model_live_approved and not self.live_egress_approved:
                raise ValueError("FINAL_LIVE requires explicit live_egress_approved (13-field gate) to combine live BE and model")
        if self.profile != IntegrationProfile.FINAL_LIVE and self.be_live_approved and self.model_live_approved:
            raise ValueError("Cannot mix live BE access with external model calls in one profile")

        if self.xah_max_call_vnd is not None:
            if not self.xah_max_call_vnd.is_finite() or not (Decimal("0") < self.xah_max_call_vnd <= Decimal("200")):
                raise ValueError("xah_max_call_vnd must be > 0 and <= 200 VND")

    @classmethod
    def from_environment(cls) -> "Settings":
        raw_deploy = os.environ.get("TOMMY_DEPLOY_PROFILE", DeployProfile.LOCAL.value).strip().lower()
        deploy_profile = DeployProfile(raw_deploy)
        storage = Path(os.environ.get("TOMMY_STORAGE_DIR", str(WORKSPACE / "storage")))
        if not storage.is_absolute():
            raise ValueError("TOMMY_STORAGE_DIR must be absolute")
        raw_profile = os.environ.get(
            "TOMMY_INTEGRATION_PROFILE",
            IntegrationProfile.FINAL_LIVE.value if deploy_profile == DeployProfile.SERVER else IntegrationProfile.OFFLINE_DEMO.value,
        )
        profile = IntegrationProfile(raw_profile)
        raw_exec = os.environ.get("TOMMY_EXECUTION_MODE", ExecutionMode.AI_FIRST.value)
        exec_mode = ExecutionMode(raw_exec)
        caps = {
            name: value
            for name in ("max_vnd", "user_daily_vnd", "user_monthly_vnd", "total_monthly_vnd")
            if (value := os.environ.get(f"TOMMY_BUDGET_{name.upper()}")) is not None
        }
        raw_price = os.environ.get("TOMMY_XAH_MAX_CALL_VND", "").strip()
        xah_price: Decimal | None = None
        if raw_price:
            try:
                xah_price = Decimal(raw_price)
            except InvalidOperation as exc:
                raise ValueError("TOMMY_XAH_MAX_CALL_VND must be a valid decimal") from exc
        raw_key_file = os.environ.get("TOMMY_XAH_API_KEY_FILE", "").strip()
        xah_key_file = Path(raw_key_file) if raw_key_file else None
        raw_origins = os.environ.get("TOMMY_ALLOWED_ORIGINS", "").strip()
        allowed_origins = (
            tuple(o.strip() for o in raw_origins.split(",") if o.strip())
            if raw_origins
            else (() if deploy_profile == DeployProfile.SERVER else ("http://127.0.0.1:5178", "http://127.0.0.1:8010"))
        )
        raw_hosts = os.environ.get("TOMMY_TRUSTED_HOSTS", "").strip()
        trusted_hosts = (
            tuple(h.strip().lower() for h in raw_hosts.split(",") if h.strip())
            if raw_hosts
            else ("127.0.0.1", "localhost", "tommy-api")
        )
        raw_proxies = os.environ.get("TOMMY_TRUSTED_PROXIES", "").strip()
        trusted_proxies = (
            tuple(p.strip() for p in raw_proxies.split(",") if p.strip())
            if raw_proxies
            else ("127.0.0.1", "::1")
        )
        be_base_url = os.environ.get("TOMMY_BE_BASE_URL", APPROVED_BE_BASE_URL).strip() or APPROVED_BE_BASE_URL
        be_approved = os.environ.get("TOMMY_BE_LIVE_APPROVED") == "1"
        model_approved = os.environ.get("TOMMY_MODEL_LIVE_APPROVED") == "1"
        egress_approved = os.environ.get("TOMMY_LIVE_EGRESS_APPROVED") == "1"
        allow_standalone = (
            False
            if deploy_profile == DeployProfile.SERVER
            else os.environ.get("TOMMY_ALLOW_STANDALONE_LOGIN", "1") == "1"
        )
        return cls(
            deploy_profile=deploy_profile,
            demo_enabled=False if deploy_profile == DeployProfile.SERVER else os.environ.get("TOMMY_LOCAL_DEMO") == "1",
            allowed_origins=allowed_origins,
            trusted_hosts=trusted_hosts,
            trusted_proxies=trusted_proxies,
            storage_dir=storage,
            developer_enabled=os.environ.get("TOMMY_LOCAL_DEVELOPER") == "1",
            budget_limits=BudgetLimits.model_validate(caps),
            profile=profile,
            execution_mode=exec_mode,
            be_live_approved=be_approved,
            be_base_url=be_base_url,
            model_live_approved=model_approved,
            live_egress_approved=egress_approved,
            xah_max_call_vnd=xah_price,
            xah_api_key_file=xah_key_file,
            allow_standalone_login=allow_standalone,
            external_embedding_enabled=False,
        )


def sqlite_engine(path: Path) -> Engine:
    """Create an engine for a caller-owned worktree-local or temporary database."""
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(path.resolve())))

    @event.listens_for(engine, "connect")
    def set_pragmas(conn: sqlite3.Connection, record: object) -> None:
        with conn:
            cursor = conn.cursor()
            try:
                cursor.execute("PRAGMA busy_timeout = 5000")
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA foreign_keys = ON")
            finally:
                cursor.close()

    return engine

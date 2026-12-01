"""Application configuration management using Pydantic BaseSettings."""

import logging
import os
import secrets
from typing import Any, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.app.core.secrets import REDACTED_PLACEHOLDER
from backend.app.simulation.config import SimulationConfiguration

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """System configuration settings loaded from environment or defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._apply_environment_specific_secret_defaults()
        self._validate_password_config()

    def _apply_environment_specific_secret_defaults(self) -> None:
        """Generate local-only random secrets after all settings sources resolve."""
        for field_name in ("JWT_SECRET_KEY", "POSTGRES_PASSWORD"):
            value = getattr(self, field_name)
            if value.strip():
                continue
            if self.ENVIRONMENT == "production":
                setattr(self, field_name, "")
            else:
                setattr(self, field_name, secrets.token_hex(32))

    def _validate_password_config(self) -> None:
        """Warn (never block) when a database password is weaker than the guidance."""
        password = self.POSTGRES_PASSWORD
        if password and len(password) < 20:
            logger.warning(
                "POSTGRES_PASSWORD should be at least 20 characters; this strongly "
                "reduces the cost of offline brute-force attacks."
            )

    # General Project Information
    PROJECT_NAME: str = "PowerTwin BESS Simulator"
    ENVIRONMENT: Literal["development", "production", "testing"] = "development"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"

    # Authentication & Security
    #
    # No default secret is embedded: in development/testing a new cryptographically
    # secure key is generated on startup, while production deployments require an
    # explicit and strong key (checked at startup in `validate_safety_invariants`).
    JWT_SECRET_KEY: str = Field(
        default="",
        description="Secret key for JWT signing. Must be set to a strong secret in production.",
    )
    JWT_SECRET_MIN_BYTES: int = 32
    JWT_ALGORITHM: str = "HS256"
    JWT_AUDIENCE: str = "powertwin"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    LOGIN_RATE_LIMIT: int = Field(
        default=5,
        description="Maximum authentication attempts over the lockout window.",
    )
    LOGIN_LOCKOUT_SECONDS: int = Field(
        default=60, description="Duration of a single authentication lockout window."
    )
    LOGIN_ACCOUNT_LOCKOUT_THRESHOLD: int = Field(
        default=5,
        description=(
            "Consecutive failed logins that lock an account. Must be at least 2: "
            "a threshold of 1 would lock an account on its first wrong password."
        ),
    )
    LOGIN_ACCOUNT_LOCKOUT_SECONDS: int = Field(
        default=900,
        description="Duration of an account lockout, in seconds.",
    )
    # Development-only accounts
    #
    # The local-only accounts (`observer`, `engineer`, `admin`) share one
    # password, and the operator supplies it through the ignored `.env` file.
    # There is deliberately no default value: an unset variable makes the
    # platform generate a random per-process password that it never logs and
    # that the operator therefore cannot use, which is preferable to a
    # hardcoded credential that would be published with the source.
    #
    # The value is only ever consulted outside production. A production
    # deployment resolves its identities from the database alone
    # (`scripts/seed_users.py`), and `AuthenticationService.dev_accounts`
    # returns an empty mapping there, so the value has no effect at all in
    # production even when it is set.
    POWERTWIN_DEV_PASSWORD: str = Field(
        default="",
        description=(
            "Shared password of the local development accounts. Read from the "
            "ignored .env file; never set in production, and never logged."
        ),
    )

    # Authentication client identity
    #
    # The rate limiter measures one identity per login attempt: the client
    # identity of the request combined with the username it attempts. The
    # client identity is the request peer address by default, and is only
    # ever rewritten by `X-Forwarded-For` or `X-Real-IP` when the peer is
    # declared in `TRUSTED_PROXIES`.
    #
    # A declaration is a plain address or a CIDR block. A plain address
    # declares that one address alone: an IPv4 address is a `/32` and an IPv6
    # address is a `/128`. A declaration that names no network at all trusts
    # nothing.
    #
    # A declared proxy must append the address it observed to the end of the
    # `X-Forwarded-For` chain, and must not forward a chain the client wrote
    # unchanged: the platform walks the chain from the peer towards the
    # client, and traverses a hop only while that hop is declared here.
    TRUSTED_PROXIES: list[str] = Field(
        default=[],
        description=(
            "Peer addresses declared as trusted to rewrite X-Forwarded-For or "
            "X-Real-IP headers, as plain addresses (one IPv4 address is a /32, "
            "one IPv6 address is a /128) or CIDR blocks. Empty by default: the "
            "request peer address is the identity then, and the headers of the "
            "request carry no authority."
        ),
    )

    # Server Configuration
    # The default is the loopback interface so that a deployment that does not
    # explicitly opt into a trusted external network never binds a writable
    # control interface to all available interfaces.
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

    # Protocol Gateway & CIL Settings (Safety Invariants)
    #
    # The CIL gateway is a **standalone** component. The application never
    # constructs it and never starts it, so this setting does not start a
    # gateway: it decides whether a gateway that an operator or a test starts
    # on purpose opens its listener. The two settings below are independent
    # enablements — opening the listener and allowing writes are two separate,
    # deliberate operator actions — and both are off by default.
    PROTOCOL_GATEWAY_ENABLED: bool = Field(
        default=False,
        description=(
            "Enables the listener of a standalone Modbus TCP CIL gateway that an "
            "operator or a test starts explicitly. The application never starts "
            "the gateway and never opens the socket on its own. Disabled by "
            "default: no socket is opened until an operator explicitly enables it "
            "and starts the gateway."
        ),
    )
    ALLOW_EXTERNAL_MODBUS_WRITES: bool = Field(
        default=False, description="Disabled by default; requires explicit CIL configuration"
    )
    PROTOCOL_GATEWAY_HOST: str = Field(
        default="127.0.0.1",
        description=(
            "Bound strictly to loopback by default. A non-loopback bind is refused "
            "by the gateway itself and by the safety invariants."
        ),
    )
    PROTOCOL_GATEWAY_PORT: int = Field(default=5020, description="Modbus TCP Server port")

    # Database Settings
    # POSTGRES_PASSWORD is resolved with the other settings, then a local-only
    # random value is generated if it is blank. Production keeps it blank so
    # validate_safety_invariants rejects the configuration at startup.
    POSTGRES_SERVER: str = Field(default_factory=lambda: os.getenv("POSTGRES_SERVER", "localhost"))
    POSTGRES_PORT: int = Field(default_factory=lambda: int(os.getenv("POSTGRES_PORT", "5432")))
    POSTGRES_USER: str = Field(default_factory=lambda: os.getenv("POSTGRES_USER", "powertwin"))
    POSTGRES_PASSWORD: str = Field(
        default="",
        description="Override: MUST be set to a strong secret in production.",
    )
    POSTGRES_DB: str = Field(default_factory=lambda: os.getenv("POSTGRES_DB", "powertwin_db"))

    @property
    def DATABASE_URL(self) -> str:
        """Construct PostgreSQL async connection URL."""
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def REDACTED_DATABASE_URL(self) -> str:
        """Return the connection URL with its password replaced by a placeholder.

        Use this property for any log line, error message or API response that
        mentions the database URL; the real URL must never leave the process.
        """
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{REDACTED_PLACEHOLDER}"
            f"@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    # Simulation Defaults
    SIMULATION_TICK_RATE_HZ: int = Field(
        default=100, description="Simulation tick rate in Hz (default: 100 Hz)"
    )
    SIMULATION_SPEED_FACTOR: float = Field(
        default=1.0,
        description="Wall-clock pacing multiplier. 1.0 = real-time, 0.0 = max speed",
    )
    SIMULATION_RANDOM_SEED: int = Field(
        default=42, description="Seed for deterministic pseudo-random number generator"
    )
    TOPOLOGY_CONFIG_PATH: str | None = Field(
        default=None,
        description="Path to the plant topology YAML loaded at application start-up",
    )

    # Historian Recording
    #
    # The historian is the platform's time-series store. AGENTS.md §1 asks for
    # a historian, so the recorder is on by default; it is a switch because a
    # deployment that must not write anything to a database can turn it off.
    # Turning it off does not weaken any guardrail: the recorder only ever
    # reads the plant and writes history, and it never influences the
    # simulation.
    HISTORIAN_ENABLED: bool = Field(
        default=True,
        description="Record the running plant's telemetry, alarms and commands into the historian",
    )
    HISTORIAN_SAMPLE_INTERVAL_TICKS: int = Field(
        default=10,
        ge=1,
        description=(
            "Record one telemetry sample every N simulation ticks. At the default tick rate "
            "of 100 Hz this samples at 10 Hz"
        ),
    )
    HISTORIAN_FLUSH_INTERVAL_S: float = Field(
        default=5.0,
        gt=0.0,
        description="Seconds between flushes of the historian's in-memory buffer to the database",
    )

    # Warranty Analysis
    #
    # The warranty analysis reads the running plant and writes its findings
    # into the historian's buffer. It never influences the simulation: the
    # degradation is reported, not applied back. It is a switch because a
    # deployment that must not analyse anything can turn it off, and because
    # the degradation model behind it is illustrative — its constants have
    # not been validated against any manufacturer document (`AGENTS.md`
    # §2.13, §2.14).
    WARRANTY_ENABLED: bool = Field(
        default=True,
        description=(
            "Analyse the running plant's battery warranty state and record the "
            "findings in the historian"
        ),
    )
    WARRANTY_SAMPLE_INTERVAL_TICKS: int = Field(
        default=10,
        ge=1,
        description=(
            "Publish one warranty snapshot every N simulation ticks. The operating "
            "history behind the snapshot is accumulated on every tick regardless, "
            "so the time above 45 degC is not undercounted"
        ),
    )
    WARRANTY_THRESHOLD_SOH_PCT: float = Field(
        default=70.0,
        gt=0.0,
        le=100.0,
        description=(
            "The state of health at or below which a container is reported as having "
            "reached the end of its warranty band. ILLUSTRATIVE: the default is a "
            "representative value, not a manufacturer's published figure"
        ),
    )
    WARRANTY_PROJECTION_HORIZON_YEARS: float = Field(
        default=10.0,
        gt=0.0,
        description=(
            "The horizon the projected state of health is made over. ILLUSTRATIVE: "
            "the default is a representative value, not a manufacturer's published "
            "figure"
        ),
    )

    # Logging
    LOG_LEVEL: str = "INFO"
    JSON_LOGS: bool = False

    # Operator-Action Journal
    #
    # The journal is the platform's dedicated, append-only and tamper-evident
    # audit trail. It is always on: AGENTS.md §2.10 requires every command,
    # setpoint change, configuration change, fault and operator action to be
    # recorded, so there is deliberately no switch that turns it off.
    OPERATOR_JOURNAL_PATH: str = Field(
        default="var/operator_actions.jsonl",
        description="Path of the append-only operator-action journal (JSON Lines)",
    )
    OPERATOR_JOURNAL_FSYNC: bool = Field(
        default=True,
        description=(
            "Force every journal entry to the storage device before the write returns. "
            "Turning it off keeps the entry in the operating system's page cache, "
            "which survives a process crash but not a machine crash"
        ),
    )

    def create_simulation_configuration(self) -> "SimulationConfiguration":
        """Build the simulation engine configuration from these settings."""
        from backend.app.simulation.config import SimulationConfiguration

        tick_step_ns = int(1_000_000_000 / max(1, self.SIMULATION_TICK_RATE_HZ))
        return SimulationConfiguration(
            tick_step_ns=tick_step_ns,
            speed_factor=self.SIMULATION_SPEED_FACTOR,
            random_seed=self.SIMULATION_RANDOM_SEED,
        )


settings = Settings()

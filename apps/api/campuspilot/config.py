"""Application settings, read from environment variables and the repo-root `.env`.

Every module gets settings through `get_settings()` so tests can override them
with `get_settings.cache_clear()` plus `monkeypatch.setenv(...)`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# apps/api/campuspilot/config.py -> parents[3] is the repository root.
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Deployment mode (docs/CONTRACT.md §10) ---
    # local  = Mac + Passpoli Ollama tunnel, Keychain for Moodle (the original app).
    # hosted = public API on Render: bring-your-own LLM key per request, Moodle credentials per
    #          request, no Ollama, no Keychain, no server-side model key.
    deploy_mode: Literal["local", "hosted"] = "local"

    # --- LLM (Ollama on Passpoli, reached through the SSH tunnel) ---
    ollama_base_url: str = "http://127.0.0.1:11500"
    ollama_model: str = "gemma4:26b-a4b-it-q4_K_M"
    # Generous read timeout: a cold model load takes ~7-10 s, long answers more.
    ollama_timeout_s: float = 120.0
    ollama_connect_timeout_s: float = 5.0
    campuspilot_mock_llm: bool = False

    # --- Optional OpenAI-compatible fallback (off by default) ---
    llm_fallback_enabled: bool = False
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: SecretStr = SecretStr("")
    llm_fallback_model: str = ""
    # Personal data (Moodle results) never goes to a cloud LLM unless this is true.
    allow_personal_data_to_cloud: bool = False

    # --- Moodle (read-only) ---
    moodle_base_url: str = "https://moodle.iitb.ac.in"
    moodle_token: SecretStr = SecretStr("")
    moodle_ical_url: SecretStr = SecretStr("")
    # When no token / iCal URL is configured, serve clearly-labelled fixture data.
    moodle_demo_when_unconfigured: bool = True
    moodle_timeout_s: float = 10.0
    moodle_cache_ttl_s: int = 300
    # Course-file download (roadmap D3; CONTRACT §13). Local mode only, off by default. It needs
    # a web-service token: the calendar link cannot download files.
    moodle_files_enabled: bool = False
    moodle_download_interval_s: float = 1.0  # one file at a time, at least this far apart
    moodle_download_max_mb: int = 50  # per file
    moodle_download_timeout_s: float = 60.0  # per file

    # --- Storage ---
    campuspilot_db_path: Path = REPO_ROOT / "data" / "campuspilot.db"
    campuspilot_raw_dir: Path = REPO_ROOT / "data" / "raw"
    campuspilot_registry_csv: Path = REPO_ROOT / "data" / "sources" / "registry.csv"
    # OCR for scanned PDF pages during ingestion (Tesseract, used only when it is installed).
    campuspilot_ocr: bool = True

    # --- API server ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:3000", "http://localhost:3000"]
    )
    # Extra allowed origins, comma separated (hosted: the Vercel production URL).
    allowed_origins: str = ""
    rate_limit_per_min: int = 20
    rate_limit_per_day: int = 400
    # Request body limit. Hosted is 8 KB (the browser trims history); local keeps 32 KB.
    max_body_bytes_local: int = 32 * 1024
    max_body_bytes_hosted: int = 8 * 1024
    tool_timeout_s: float = 15.0
    max_tool_calls: int = 4
    max_history_turns: int = 20
    # --- Hosted (bring-your-own-key) budgets: students are on small free tiers ---
    provider_timeout_s: float = 30.0
    hosted_max_history_turns: int = 6
    hosted_evidence_token_budget: int = 2500  # about 4 characters per token
    hosted_max_evidence_chunks: int = 5
    hosted_max_output_tokens: int = 400

    # --- Retrieval (docs/ROADMAP.md B2) ---
    # bm25   = SQLite FTS5 only (the default, and what the hosted image runs).
    # hybrid = BM25 fused with dense vectors by reciprocal rank fusion. Needs the `embed` extra,
    #          EMBED_MODEL_DIR (tokenizer.json + model.onnx) and vectors in the index
    #          (scripts/embed_index.py). Anything missing means BM25 only, logged once.
    retrieval_mode: Literal["bm25", "hybrid"] = "bm25"
    embed_model_dir: Path | None = None
    embed_model_id: str = "bge-small-en-v1.5"

    # --- Index download (hosted). The DB is a GitHub Release asset, never in Git. ---
    # local    = use campuspilot_db_path as it is (the original behaviour).
    # release  = at startup, download the newest `index-*` release asset, verify SHA256SUMS,
    #            and fall back to the fixture demo index if anything fails.
    index_source: Literal["local", "release"] = "local"
    index_repo: str = "biprabhanu/iitb-campus-assistant"
    index_tag_prefix: str = "index-"
    # Pinned release tag (e.g. "index-2026-11-26"). When set, the index is downloaded straight
    # from github.com/<repo>/releases/download/<tag>/..., with no api.github.com call. Hosts like
    # Render share outbound IPs, so the unauthenticated API (60 requests/hour per IP) often
    # answers 403 there. Empty = look up the newest `index-*` release through the API.
    index_tag: str = ""
    index_download_timeout_s: float = 30.0

    # --- v2 connectors (docs/CONTRACT.md §11). Local mode only: every one of them is forced
    # off when DEPLOY_MODE=hosted, whatever these flags say (see the *_on properties). ---
    webmail_enabled: bool = False
    asc_enabled: bool = False
    gcal_enabled: bool = False
    # Serve clearly labelled fixture data for Webmail / ASC instead of a live account
    # (mock-dev, screenshots). Off by default so a real user never sees fake mail.
    connectors_demo: bool = False
    # Webmail over IMAP (read-only). Checked live on 27 Nov 2026 from the campus network:
    # imap.iitb.ac.in:993, TLS 1.2 only (see mail/imap_client.py), login = LDAP id.
    imap_host: str = "imap.iitb.ac.in"
    imap_port: int = 993
    imap_folder: str = "INBOX"
    imap_timeout_s: float = 20.0
    mail_max_scan: int = 200  # most recent mails looked at per question
    webmail_url: str = "https://webmail.iitb.ac.in"  # base for "open this mail" links
    # Read deadlines from PDF attachments (roadmap D2). Off by default: it fetches whole mails
    # (up to mail_pdf_fetch_bytes each, for at most mail_pdf_max_mails mails per question).
    mail_pdf_deadlines: bool = False
    mail_pdf_max_mails: int = 5
    mail_pdf_fetch_bytes: int = 6_000_000
    # ASC Internal (campus network or IITB VPN; plain LDAP form). CONTRACT §11.8
    asc_base_url: str = "https://asc.iitb.ac.in"
    asc_timeout_s: float = 15.0  # per request
    asc_min_interval_s: float = 1.0  # one request at a time, about 1 s apart
    asc_snapshot_ttl_s: int = 6 * 3600  # personal snapshot, memory only
    asc_public_cache_dir: Path = Path("~/.campuspilot/cache")  # public course lists, on disk
    asc_public_cache_ttl_s: int = 24 * 3600
    # Google Calendar (OAuth "Desktop app" client; the JSON file stays outside the repo).
    gcal_client_file: Path = Path("~/.campuspilot/google_client.json")
    gcal_calendar_id: str = "primary"  # Phase 2 live tests use a separate test calendar
    gcal_timezone: str = "Asia/Kolkata"
    gcal_reminder_minutes: int = 30

    # One short extra model call that decides "ask a clarifying question?" (agent/clarify.py).
    clarify_precheck: bool = True
    # After a document search, also look up registry portal links (agent/orchestrator.py).
    auto_official_links: bool = True
    # Grounding guard (ROADMAP B1, agent/orchestrator.py): the backend makes sure a document
    # search ran, and an institutional answer with no valid citation is regenerated once, then
    # replaced by the abstain sentence. "cloud" = bring-your-own-key and fallback models only
    # (local Gemma keeps its measured behaviour); "all" = every model; "off" = never.
    grounding_guard: Literal["off", "cloud", "all"] = "cloud"

    @property
    def hosted(self) -> bool:
        return self.deploy_mode == "hosted"

    # A connector is on only when its flag is set AND we are in local mode.
    @property
    def webmail_on(self) -> bool:
        return self.webmail_enabled and not self.hosted

    @property
    def asc_on(self) -> bool:
        return self.asc_enabled and not self.hosted

    @property
    def gcal_on(self) -> bool:
        return self.gcal_enabled and not self.hosted

    @property
    def enabled_connectors(self) -> list[str]:
        flags = {"webmail": self.webmail_on, "asc": self.asc_on, "gcal": self.gcal_on}
        return [name for name, on in flags.items() if on]

    @property
    def all_cors_origins(self) -> list[str]:
        extra = [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]
        return list(dict.fromkeys([*self.cors_origins, *extra]))

    @property
    def max_body_bytes(self) -> int:
        return self.max_body_bytes_hosted if self.hosted else self.max_body_bytes_local

    @field_validator(
        "campuspilot_db_path", "campuspilot_raw_dir", "campuspilot_registry_csv", mode="after"
    )
    @classmethod
    def _resolve_against_repo_root(cls, value: Path) -> Path:
        # Relative paths in .env mean "relative to the repo root", whatever the cwd is.
        return value if value.is_absolute() else REPO_ROOT / value

    @field_validator("embed_model_dir", mode="after")
    @classmethod
    def _resolve_model_dir(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        value = value.expanduser()
        return value if value.is_absolute() else REPO_ROOT / value

    @field_validator("gcal_client_file", "asc_public_cache_dir", mode="after")
    @classmethod
    def _expand_home(cls, value: Path) -> Path:
        return value.expanduser()


@lru_cache
def get_settings() -> Settings:
    return Settings()

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PREFIX = "TOOLS_"  # every setting of this service starts with it, except the shared AI provider settings below
SIBLING_PREFIXES = ("AGENT_", "KNOWLEDGE_", "TOOLS_")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix=PREFIX, extra="ignore", populate_by_name=True)
    database_path: str = "data/tools.sqlite3"
    dev_reviewer_id: str = "local-owner"
    session_secret: str = ""
    llm_primary: str = Field("ollama", validation_alias="LLM_PRIMARY")
    llm_fallback: str = Field("none", validation_alias="LLM_FALLBACK")
    ollama_base_url: str = Field("http://127.0.0.1:11434", validation_alias="OLLAMA_BASE_URL")
    ollama_model: str = Field("qwen3:8b", validation_alias="OLLAMA_MODEL")
    ollama_timeout: float = Field(240, validation_alias="OLLAMA_TIMEOUT")
    ollama_context: int = Field(32768, validation_alias="OLLAMA_CONTEXT")
    ollama_think: bool = Field(False, validation_alias="OLLAMA_THINK")
    groq_base_url: str = Field("https://api.groq.com/openai/v1", validation_alias="GROQ_BASE_URL")
    groq_model: str = Field("openai/gpt-oss-120b", validation_alias="GROQ_MODEL")
    groq_api_key: str = Field("", validation_alias="GROQ_API_KEY")
    groq_api_key_2: str = Field("", validation_alias="GROQ_API_KEY_2")
    groq_api_key_3: str = Field("", validation_alias="GROQ_API_KEY_3")
    groq_api_key_4: str = Field("", validation_alias="GROQ_API_KEY_4")
    groq_api_key_5: str = Field("", validation_alias="GROQ_API_KEY_5")
    groq_api_key_6: str = Field("", validation_alias="GROQ_API_KEY_6")
    groq_api_key_7: str = Field("", validation_alias="GROQ_API_KEY_7")
    groq_api_key_8: str = Field("", validation_alias="GROQ_API_KEY_8")
    groq_api_key_9: str = Field("", validation_alias="GROQ_API_KEY_9")
    groq_api_key_10: str = Field("", validation_alias="GROQ_API_KEY_10")
    groq_timeout: float = Field(120, validation_alias="GROQ_TIMEOUT")
    groq_reasoning_effort: str = Field("low", validation_alias="GROQ_REASONING_EFFORT")
    groq_input_tokens: int = Field(8000, validation_alias="GROQ_INPUT_TOKENS")
    openrouter_base_url: str = Field("https://openrouter.ai/api/v1", validation_alias="OPENROUTER_BASE_URL")
    openrouter_model: str = Field("nvidia/nemotron-3-super-120b-a12b:free", validation_alias="OPENROUTER_MODEL")
    openrouter_api_key: str = Field("", validation_alias="OPENROUTER_API_KEY")
    openrouter_timeout: float = Field(120, validation_alias="OPENROUTER_TIMEOUT")
    openrouter_input_tokens: int = Field(24000, validation_alias="OPENROUTER_INPUT_TOKENS")
    max_upload_bytes: int = 10 * 1024 * 1024
    usage_log: str = ""  # a file path: one JSON line per model request (tokens only, never text or keys); empty = off
    usage_run_label: str = ""  # free text written into every usage line
    secret_key: str = ""  # encrypts stored test credentials: a Fernet key, env:NAME or file:PATH; empty: a key file beside the database
    max_operations: int = 1000
    max_model_chars: int = 100_000
    openapi_fetch_hosts: str = ""
    openapi_fetch_timeout: float = 15
    connectors_file: str = ""
    sandbox_hosts: str = ""
    # Code Mode meta-tools (search_tools, describe_tool, invoke_tool) over stdio. Read-only and off by default;
    # --code-mode on the MCP command line wins over this setting.
    mcp_code_mode: bool = False
    # Live Demo execution against an owner-configured real API (see README "Live Demo"). Off unless the operator turns it
    # on; then only hosts listed here (exact host:port) may be live connectors, and each must resolve to public addresses
    # unless it is also in live_demo_private_hosts (a narrow, explicit exception for a development network).
    live_demo_enabled: bool = False
    live_demo_hosts: str = ""
    live_demo_private_hosts: str = ""
    live_demo_calls_per_minute: int = 30  # per live connector, across every tool and identity (MCP calls and live tests)
    # PRODUCTION: tools that act on real customers' data with a business service credential. Off unless the operator turns it
    # on; only hosts listed here (exact host:port) may be production connectors and each must resolve to public addresses.
    # production_private_hosts is a development-only exception (a local production-like deployment): it must stay EMPTY in a
    # real production setup. The service credential itself is never stored: a connector names an environment variable.
    production_enabled: bool = False
    production_hosts: str = ""
    production_private_hosts: str = ""
    production_calls_per_minute: int = 60  # per production connector, across every tool and customer
    production_calls_per_customer_per_minute: int = 20  # per customer (counted by context hash) per production connector
    production_auto_disable_failures: int = 5  # failed / partial / outcome_unknown production calls of one tool within the window
    production_auto_disable_window_seconds: int = 300
    production_smoke_context: str = ""  # JSON object: the internal test customer's trusted context used by the promotion smoke check
    production_smoke_arguments: str = ""  # JSON object: that customer's tool arguments (e.g. an order that customer owns)
    production_audit_dir: str = "data/audit"  # append-only daily log of production executions (ids and hashes, no values)
    # TOOLS_ADMIN_TOKEN: required (header x-tools-admin-token) for production actions on /api/v1
    admin_token: str = ""
    connection_check_timeout: float = 10
    # TOOLS_PRODUCT_URL: where the guided flow lives (the dashboard). Set: this app's start page sends owners there and every page links to it.
    product_url: str = ""
    allowed_project_directory: str = ""
    code_max_files: int = 200
    code_max_entries: int = 3000
    code_max_file_bytes: int = 128 * 1024
    code_max_total_bytes: int = 2 * 1024 * 1024
    code_max_snippets: int = 12
    code_max_context_chars: int = 8000
    code_exploration_steps: int = 2
    suggestion_count: int = 3
    suggestion_max: int = 5
    capability_index_chars: int = 16000
    # Triage starts from a smaller slice: goal ranking puts the likely operations first and further slices
    # are retrieved when the model reports one absent. Measured on AstroCommerce, a 48-operation slice cost
    # ~2.3K more input tokens per call without finding more than a ~22-operation one.
    triage_index_chars: int = 8000
    dev_fast_track: bool = False

    @property
    def groq_api_keys(self):
        """Configured credentials in priority order; blanks and duplicate keys are skipped."""
        return list(dict.fromkeys(key.strip() for key in (self.groq_api_key, self.groq_api_key_2, self.groq_api_key_3, self.groq_api_key_4, self.groq_api_key_5,
                                                                  *(getattr(self, f"groq_api_key_{n}") for n in range(6, 11))) if key.strip()))

    @property
    def model_secrets(self):
        return (*self.groq_api_keys, self.openrouter_api_key, self.session_secret)

    @property
    def llm_chain(self):
        """LLM_PRIMARY, then LLM_FALLBACK: none, one provider, or a comma-separated list tried in order."""
        fallback = [p.strip() for p in self.llm_fallback.split(",")]
        return [self.llm_primary] + ([] if fallback == ["none"] else fallback)


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, details=None):
        self.code, self.message, self.status = code, message, status
        self.details = details or {}
        super().__init__(message)


def setting_names() -> tuple[frozenset[str], frozenset[str]]:
    """(this service's own variable names, the shared provider names it also reads)."""
    own, shared = set(), set()
    for name, field in Settings.model_fields.items():
        alias = field.validation_alias
        if isinstance(alias, str):
            shared.add(alias.upper())
        else:
            own.add(PREFIX + name.upper())
    return frozenset(own), frozenset(shared)


def unknown_setting_warnings(environ=None) -> list[str]:
    """A variable that ends like one of our settings but starts differently is probably an old or mistyped name."""
    import os

    own, shared = setting_names()
    warnings = []
    for name in sorted(os.environ if environ is None else environ):
        upper = name.upper()
        if upper in own or upper in shared or upper.startswith(SIBLING_PREFIXES):
            continue
        for setting in sorted(own, key=len, reverse=True):
            tail = setting[len(PREFIX):]
            if upper == tail or (upper.endswith("_" + tail) and 1 <= len(upper[: -len(tail) - 1].split("_")) <= 2):
                warnings.append(f"Setting {name} is not used. Did you mean {setting}?")
                break
    return warnings

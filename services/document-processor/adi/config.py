"""Environment-driven configuration for ADI-01/02/03.

Rules:
  * Everything is read from an explicit mapping (default `os.environ`). A real `.env` file is never read implicitly; the CLI can load one the operator names (`--env-file`).
  * Every default is the SAFE one: LLM off, notifications off, dry-run on, approval required.
  * Credentials are `Secret` objects; the config object's repr never shows them.
  * No model identifier is hardcoded: LLM_MODEL has no default.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .secret_values import Secret

TRUE = {"1", "true", "yes", "on"}
FALSE = {"0", "false", "no", "off", ""}
LLM_PROVIDERS = ("gemini",)
NOTIFICATION_PROVIDERS = ("mock", "dry_run", "twilio_whatsapp")
WA_NUMBER_RE = re.compile(r"^whatsapp:\+[1-9]\d{6,14}$")
ACCOUNT_SID_RE = re.compile(r"^AC[0-9a-fA-F]{32}$")


class ConfigError(ValueError):
    """A configuration value is present but invalid. The message never contains a credential."""


def _bool(env, key, default):
    raw = env.get(key)
    if raw is None:
        return default
    v = raw.strip().lower()
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    raise ConfigError("%s must be true or false" % key)


def _num(env, key, default, lo, hi, cast):
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    try:
        v = cast(raw.strip())
    except ValueError:
        raise ConfigError("%s must be a number" % key)
    if not lo <= v <= hi:
        raise ConfigError("%s must be between %s and %s" % (key, lo, hi))
    return v


def normalize_whatsapp(number):
    """'+20 100 000 0000' / 'whatsapp:+201000000000' -> 'whatsapp:+201000000000'. Raises ConfigError when it is not an E.164 number."""
    n = (number or "").strip()
    if n.lower().startswith("whatsapp:"):
        n = n[9:]
    n = re.sub(r"[\s().\-]", "", n)
    cand = "whatsapp:" + n
    if not WA_NUMBER_RE.match(cand):
        raise ConfigError("a WhatsApp number must be in international format, for example whatsapp:+<country code><number>")
    return cand


def mask_number(number):
    d = re.sub(r"\D", "", number or "")
    return ("whatsapp:+***%s" % d[-3:]) if len(d) >= 3 else "whatsapp:[unset]"


@dataclass(frozen=True)
class LLMConfig:
    enabled: bool = False
    provider: str = "gemini"
    api_key: Secret = field(default_factory=lambda: Secret(""))
    model: str = ""                      # deliberately no default: model selection is evaluated separately
    timeout_seconds: float = 30.0
    max_retries: int = 2
    temperature: float = 0.0             # deterministic as far as the provider allows; the report never depends on it for any number
    max_output_tokens: int = 1024
    max_calls_per_workflow: int = 12     # hard cap on provider requests for one reflection run (retries count as requests)
    input_cost_per_mtok: float = 0.0     # optional price per million tokens, only used to ESTIMATE cost; 0 = cost not estimated (nothing is hardcoded)
    output_cost_per_mtok: float = 0.0


@dataclass(frozen=True)
class ReflectionConfig:
    enabled: bool = False
    max_iterations: int = 2              # critique -> revise rounds after the initial draft


@dataclass(frozen=True)
class NotificationConfig:
    enabled: bool = False
    provider: str = "dry_run"
    dry_run: bool = True
    require_approval: bool = True
    twilio_account_sid: Secret = field(default_factory=lambda: Secret(""))
    twilio_auth_token: Secret = field(default_factory=lambda: Secret(""))
    whatsapp_from: str = field(default="", repr=False)       # phone numbers stay out of repr and logs; `redacted()` shows them masked
    whatsapp_to: str = field(default="", repr=False)
    timeout_seconds: float = 15.0        # not an operator setting in ADI-02; bounded constant for the provider call


@dataclass(frozen=True)
class AdiConfig:
    llm: LLMConfig
    notifications: NotificationConfig
    state_dir: Path
    reflection: ReflectionConfig = field(default_factory=ReflectionConfig)

    def redacted(self):
        """What `python -m adi config` prints. Credentials appear only as set/unset; numbers are masked."""
        n, m = self.notifications, self.llm
        return {
            "llm": {"enabled": m.enabled, "provider": m.provider, "api_key": "set" if m.api_key else "unset", "model": m.model or "(not set)",
                    "timeout_seconds": m.timeout_seconds, "max_retries": m.max_retries, "temperature": m.temperature,
                    "max_output_tokens": m.max_output_tokens, "max_calls_per_workflow": m.max_calls_per_workflow,
                    "cost_estimate": "configured" if (m.input_cost_per_mtok or m.output_cost_per_mtok) else "not configured"},
            "reflection": {"enabled": self.reflection.enabled, "max_iterations": self.reflection.max_iterations},
            "execution_mode": execution_mode(self).describe(),
            "notifications": {"enabled": n.enabled, "provider": n.provider, "dry_run": n.dry_run, "require_approval": n.require_approval,
                              "twilio_account_sid": "set" if n.twilio_account_sid else "unset", "twilio_auth_token": "set" if n.twilio_auth_token else "unset",
                              "whatsapp_from": mask_number(n.whatsapp_from) if n.whatsapp_from else "(not set)",
                              "whatsapp_to": mask_number(n.whatsapp_to) if n.whatsapp_to else "(not set)"},
            "state_dir": str(self.state_dir),
        }


MODE_NAMES = {"A": "deterministic processing only", "B": "deterministic processing with notification, no LLM",
              "C": "LLM-assisted reflection, no notification", "D": "LLM-assisted reflection with optional authorised notification"}
MIN_CALLS_FOR_ONE_ROUND = 4              # initial draft, one critique, one revision and the closing critique of the revised draft


@dataclass(frozen=True)
class ExecutionMode:
    letter: str
    llm: bool
    notifications: bool

    @property
    def name(self):
        return MODE_NAMES[self.letter]

    def describe(self):
        return "%s: %s" % (self.letter, self.name)


def execution_mode(cfg):
    """A..D from two independent switches (LLM_ENABLED, NOTIFICATIONS_ENABLED). Changing a mode is an environment change, never a code change."""
    llm, notif = cfg.llm.enabled, cfg.notifications.enabled
    return ExecutionMode({(False, False): "A", (False, True): "B", (True, False): "C", (True, True): "D"}[(llm, notif)], llm, notif)


def reflection_problems(cfg):
    """What stops `python -m adi reflect` from running a model-assisted workflow with this configuration -> [(code, explanation)]. Nothing is contacted."""
    out, m = [], cfg.llm
    if not m.enabled:
        out.append(("LLM_DISABLED", "LLM_ENABLED is not true"))
    if not cfg.reflection.enabled:
        out.append(("REFLECTION_DISABLED", "REFLECTION_ENABLED is not true"))
    if m.enabled and not m.api_key:
        out.append(("LLM_NO_API_KEY", "LLM_API_KEY is not set"))
    if m.enabled and not m.model:
        out.append(("LLM_NO_MODEL", "LLM_MODEL is not set; no model is chosen by default"))
    return out


def twilio_problems(n):
    """What stops a Twilio request for configuration reasons alone -> [(code, explanation)]. Nothing here contacts Twilio and no value is ever echoed."""
    out = []
    if not (n.twilio_account_sid and n.twilio_auth_token):
        out.append(("MISSING_CREDENTIALS", "TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN must both be set"))
    elif not ACCOUNT_SID_RE.match(n.twilio_account_sid.reveal()):
        out.append(("INVALID_ACCOUNT_SID", "TWILIO_ACCOUNT_SID must be the Account SID: the letters AC followed by 32 hexadecimal characters (not an API key SID or a message SID)"))
    if not n.whatsapp_from or not n.whatsapp_to:
        out.append(("MISSING_NUMBERS", "TWILIO_WHATSAPP_FROM and TWILIO_WHATSAPP_TO must both be set"))
    elif n.whatsapp_from == n.whatsapp_to:
        out.append(("SAME_NUMBER", "TWILIO_WHATSAPP_FROM and TWILIO_WHATSAPP_TO are the same number; the sender must be the Twilio sandbox or sender number, the recipient your own phone"))
    return out


def live_send_blockers(cfg):
    """Everything that currently keeps `python -m adi send --send` from transmitting -> [(code, explanation)]. Empty means a send is configured (it still needs an approval and --send)."""
    n, out = cfg.notifications, []
    if not n.enabled:
        out.append(("NOTIFICATIONS_DISABLED", "NOTIFICATIONS_ENABLED is not true"))
    if n.dry_run:
        out.append(("DRY_RUN", "NOTIFICATION_DRY_RUN is true: messages are rendered, never sent"))
    if n.provider != "twilio_whatsapp":
        out.append(("PROVIDER", "NOTIFICATION_PROVIDER is %s, not twilio_whatsapp" % n.provider))
    return out + twilio_problems(n)


def default_state_dir(env):
    configured = env.get("GLOBIQ_ADI_STATE_DIR")
    if configured:
        return Path(configured)
    return Path(env.get("LOCALAPPDATA") or Path.home()) / "globiq_adi"     # outside the repository, so a ledger can never be committed


def load_config(env=None):
    env = os.environ if env is None else env
    provider = (env.get("LLM_PROVIDER") or "gemini").strip().lower()
    if provider not in LLM_PROVIDERS:
        raise ConfigError("LLM_PROVIDER must be one of: %s" % ", ".join(LLM_PROVIDERS))
    llm = LLMConfig(enabled=_bool(env, "LLM_ENABLED", False), provider=provider, api_key=Secret(env.get("LLM_API_KEY", "").strip()),
                    model=(env.get("LLM_MODEL") or "").strip(), timeout_seconds=_num(env, "LLM_TIMEOUT_SECONDS", 30.0, 1, 300, float),
                    max_retries=_num(env, "LLM_MAX_RETRIES", 2, 0, 5, int), temperature=_num(env, "LLM_TEMPERATURE", 0.0, 0.0, 2.0, float),
                    max_output_tokens=_num(env, "LLM_MAX_OUTPUT_TOKENS", 1024, 64, 8192, int), max_calls_per_workflow=_num(env, "LLM_MAX_CALLS_PER_WORKFLOW", 12, 1, 50, int),
                    input_cost_per_mtok=_num(env, "LLM_INPUT_COST_PER_MTOK", 0.0, 0.0, 1000.0, float),
                    output_cost_per_mtok=_num(env, "LLM_OUTPUT_COST_PER_MTOK", 0.0, 0.0, 1000.0, float))
    reflection = ReflectionConfig(enabled=_bool(env, "REFLECTION_ENABLED", False), max_iterations=_num(env, "MAX_REFLECTION_ITERATIONS", 2, 1, 5, int))
    if reflection.enabled and not llm.enabled:
        raise ConfigError("REFLECTION_ENABLED=true needs LLM_ENABLED=true (reflection is a model-assisted step); set both or neither")
    if reflection.enabled and llm.max_calls_per_workflow < MIN_CALLS_FOR_ONE_ROUND:
        raise ConfigError("LLM_MAX_CALLS_PER_WORKFLOW must be at least %d when reflection is enabled (draft, critique, revision and closing critique)" % MIN_CALLS_FOR_ONE_ROUND)
    nprov = (env.get("NOTIFICATION_PROVIDER") or "dry_run").strip().lower()
    if nprov not in NOTIFICATION_PROVIDERS:
        raise ConfigError("NOTIFICATION_PROVIDER must be one of: %s" % ", ".join(NOTIFICATION_PROVIDERS))
    wa_from, wa_to = (env.get("TWILIO_WHATSAPP_FROM") or "").strip(), (env.get("TWILIO_WHATSAPP_TO") or "").strip()
    notif = NotificationConfig(enabled=_bool(env, "NOTIFICATIONS_ENABLED", False), provider=nprov, dry_run=_bool(env, "NOTIFICATION_DRY_RUN", True),
                               require_approval=_bool(env, "NOTIFICATION_REQUIRE_APPROVAL", True),
                               twilio_account_sid=Secret(env.get("TWILIO_ACCOUNT_SID", "").strip()), twilio_auth_token=Secret(env.get("TWILIO_AUTH_TOKEN", "").strip()),
                               whatsapp_from=normalize_whatsapp(wa_from) if wa_from else "", whatsapp_to=normalize_whatsapp(wa_to) if wa_to else "")
    return AdiConfig(llm=llm, notifications=notif, state_dir=default_state_dir(env), reflection=reflection)


KNOWN_KEYS = frozenset({"LLM_ENABLED", "LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES", "LLM_TEMPERATURE", "LLM_MAX_OUTPUT_TOKENS",
                        "LLM_MAX_CALLS_PER_WORKFLOW", "LLM_INPUT_COST_PER_MTOK", "LLM_OUTPUT_COST_PER_MTOK", "REFLECTION_ENABLED", "MAX_REFLECTION_ITERATIONS", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
                        "TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_TO", "NOTIFICATIONS_ENABLED", "NOTIFICATION_PROVIDER", "NOTIFICATION_DRY_RUN", "NOTIFICATION_REQUIRE_APPROVAL",
                        "GLOBIQ_ADI_STATE_DIR"})


def parse_env_file(path):
    """Read KEY=VALUE lines from a file the operator names. Only known ADI keys are accepted; values are never printed."""
    values = {}
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise ConfigError("the env file cannot be read as UTF-8 text: %s" % Path(path).name)
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" not in s:
            raise ConfigError("env file line %d is not KEY=VALUE" % n)
        k, v = s.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k not in KNOWN_KEYS:
            raise ConfigError("env file line %d: unknown key %s" % (n, k))
        values[k] = v
    return values

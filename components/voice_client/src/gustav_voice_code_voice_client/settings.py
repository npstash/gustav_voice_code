"""The configuration of the voice client."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from gustav_agent_broker_client import messages

from gustav_voice_code_voice_client import config as cfg
from gustav_voice_code_voice_client.agent_client import AgentSettings
from gustav_voice_code_voice_client.jsontypes import JsonValue
from gustav_voice_code_voice_client.multilingual import METHODS

PROJECT = Path(__file__).resolve().parents[2]
CONFIG_FILE = PROJECT / "config" / "config.yaml"
APP_FOLDER = "gustav_voice_code"


def _xdg(variable: str, default: str) -> Path:
    """The app folder in an XDG folder of the process user, e.g. ~/.config/gustav_voice_code."""
    return Path(os.environ.get(variable) or Path.home() / default) / APP_FOLDER


CONFIG_DIR = _xdg("XDG_CONFIG_HOME", ".config")       # local.yaml and the certificate of the Agent Broker
STATE_DIR = _xdg("XDG_STATE_HOME", ".local/state")    # the logs and the state file
CACHE_DIR = _xdg("XDG_CACHE_HOME", ".cache")          # the model files
LOCAL_CONFIG = CONFIG_DIR / "local.yaml"
DEFAULT_MESSAGES_FILE = PROJECT / "config" / "messages.yaml"     # the spoken messages
MESSAGES_FILE = CONFIG_DIR / "messages.yaml"   # the spoken messages of this machine: texts that override the default
LOG_FILE = STATE_DIR / "logs" / "gustav_voice_code.log"
MODELS_DIR = CACHE_DIR / "models"
STATE_FILE = STATE_DIR / "state" / "agents.json"
HISTORY_FILE = STATE_DIR / "state" / "history.sqlite" # the history store of all conversations
RECORDINGS_DIR = STATE_DIR / "recordings"             # the recordings (REQ-155)
LEGACY_RECORDINGS_DIR = STATE_DIR / "sessions"        # the recordings of an earlier version
COMPONENTS = ("watchdog", "voice_capture", "segmenter", "transcription",
              "server_client", "feedback", "downloader")
LANGUAGES = ("en", "pl")

# A change of these keys from the configuration menu applies at once.
# The bot reads all other keys from StartValues: a change applies only after Restart bot.
LIVE_PREFIXES = (
    "guard.",
    "transcription.agree_below_ms",
    "transcription.agree_min_ratio",
    "transcription.short_speech_min",
    "transcription.repeat_max",
    "transcription.repeat_group_max",
    "transcription.prompt_echo_terms",
    "transcription.hallucinations",
    "feedback.narration_first_s",
    "feedback.narration_interval_s",
    "outputs.",
    "feedback.status_cooldown_s",
    "feedback.multilingual.en.method",
    "feedback.multilingual.pl.method",
    "logging.levels.",
    "debug.recording.",
    "history.retention_days",
    "agents.chat_list_max",
)


def applies_at_restart(key: str) -> bool:
    return not any(key == p or key.startswith(p) for p in LIVE_PREFIXES)


def _model_name(value: JsonValue) -> None:
    if not isinstance(value, str) or not value:
        raise cfg.ConfigError("give the name of a model in the section models")


def _model_names(value: JsonValue) -> None:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise cfg.ConfigError("give a list of names of models in the section models")


def _existing_file(value: JsonValue) -> None:
    if not isinstance(value, str) or not resolve(value).is_file():
        raise cfg.ConfigError(f"no such file: {value}")


def _empty_or_existing_file(value: JsonValue) -> None:
    if value != "":
        _existing_file(value)


def _text(value: JsonValue) -> None:
    if not isinstance(value, str):
        raise cfg.ConfigError("give a text")


def _phrases(value: JsonValue) -> None:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise cfg.ConfigError("give a list of phrases, e.g. [thank you, okay]")


def _socket(value: JsonValue) -> None:
    if not isinstance(value, str) or (value and not Path(value).is_absolute()):
        raise cfg.ConfigError("give an absolute socket path, or an empty text")


def _name(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.strip():
        raise cfg.ConfigError("give a name")


def _url(value: JsonValue) -> None:
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        raise cfg.ConfigError("give an http or https URL")


def _names_map(value: JsonValue) -> None:
    if not isinstance(value, dict) or not all(isinstance(v, str) and v.strip() for v in value.values()):
        raise cfg.ConfigError("give a mapping of agent names to texts, e.g. {opencode: x}")


def _kit_urls(value: JsonValue) -> None:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.startswith("https://") for v in value):
        raise cfg.ConfigError("give a list of https URLs of git repositories")


USER_ID_HINT = "give a user ID: 1 to 32 characters of a-z, 0-9, _ and -"


def user_id(key: str, value: str) -> str:
    """The user of a front end at the Agent Broker, from the key ``key``.

    Raise ConfigError for an empty value and for a value that is not a user ID: the start stops.
    """
    if not value:
        raise cfg.ConfigError(f"{key} is empty: give the user of the front end at the Agent Broker in {LOCAL_CONFIG}")
    if not messages.is_user_id(value=value):
        raise cfg.ConfigError(f"{key}: '{value}' is not a user ID: {USER_ID_HINT}")
    return value


def empty_or_user_id(value: JsonValue) -> None:
    """The validator of the key of a user: empty in the default file, else a user ID of the Agent Broker."""
    if not isinstance(value, str) or (value and not messages.is_user_id(value=value)):
        raise cfg.ConfigError(USER_ID_HINT)


def agent_settings(get_str: Callable[[str], str], get: Callable[[str], JsonValue]) -> AgentSettings:
    """The settings of a new session and of a new chat from the configuration."""
    def names(key: str) -> dict[str, str]:
        value = get(key)
        return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}
    return AgentSettings(get_str("agents.workspace"), get_str("agents.model"),
                         names("agents.workspaces"), names("agents.models"),
                         system_prompt=get_str("agents.system_prompt"),
                         kits=tuple(cfg.as_str_list("agents.kits", get("agents.kits"))),
                         kit_command_template=get_str("agents.kit_command"))


VALIDATORS: dict[str, cfg.Validator] = {
    "server.url": lambda v: None,
    "server.ca_file": _empty_or_existing_file,
    "server.reconnect_s": cfg.number_range(1),
    "server.client_id": _name,
    "agents.default": _name,
    "agents.workspace": _name,
    "agents.model": _name,
    "agents.workspaces": _names_map,
    "agents.models": _names_map,
    "agents.system_prompt": _text,
    "agents.kits": _kit_urls,
    "agents.kit_command": _text,
    "segmenter.vad_threshold": cfg.number_range(0.1, 0.9),
    "segmenter.silence_timeout_ms": cfg.number_range(100),
    "segmenter.post_speech_ms": cfg.number_range(0, 2000),
    "segmenter.min_utterance_ms": cfg.number_range(0),
    "segmenter.max_utterance_ms": cfg.number_range(1000),
    "guard.enabled": lambda v: None,
    "guard.phrase": lambda v: None,
    "language.default": cfg.one_of(*LANGUAGES),
    "transcription.service_url": _url,
    "transcription.model": _name,
    "transcription.vocabulary_prompt": _text,
    "transcription.agree_below_ms": cfg.number_range(0),
    "transcription.agree_min_ratio": cfg.number_range(0, 1),
    "transcription.short_speech_min": cfg.number_range(0, 1),
    "transcription.repeat_max": cfg.number_range(2),
    "transcription.repeat_group_max": cfg.number_range(1),
    "transcription.prompt_echo_terms": cfg.number_range(2),
    "transcription.hallucinations": _phrases,
    "vad.model": _model_name,
    **{f"feedback.voices.{lang}": _model_names for lang in LANGUAGES},
    "feedback.speech_threads": cfg.number_range(1, 64),
    **{f"feedback.multilingual.{lang}.method": cfg.one_of(*METHODS) for lang in LANGUAGES},
    **{f"feedback.multilingual.{lang}.voices.{part}": _model_name for lang in LANGUAGES for part in LANGUAGES},
    "feedback.narration_first_s": cfg.number_range(0),
    "feedback.narration_interval_s": cfg.number_range(1),
    "feedback.status_cooldown_s": cfg.number_range(0),
    "outputs.voice.gap_s": cfg.number_range(0, 10),
    "outputs.text.gap_s": cfg.number_range(0, 10),
    **{f"logging.levels.{c}": cfg.log_level for c in COMPONENTS},
    "debug.recording.enabled": lambda v: None,
    "debug.recording.retention_days": cfg.number_range(1),
    "debug.recording.storage_max_mb": cfg.number_range(1),
    "history.retention_days": cfg.number_range(1),
    "history.load": cfg.number_range(0, 1000),
    "agents.chat_list_max": cfg.number_range(1, 200),
    "credentials.vault": _text,
    "credentials.socket": _socket,
    **{f"credentials.secrets.{n}": cfg.secret_ref
       for n in ("broker_username", "broker_password", "hf_token")},
}



def load(path: Path = CONFIG_FILE, local_path: Path | None = LOCAL_CONFIG, extra_paths: Sequence[Path] = (),
         extra_validators: Mapping[str, cfg.Validator] | None = None) -> cfg.ConfigFile:
    """Load the default values and the local values of this machine.

    ``extra_paths`` are the files of default values of a front end, with ``extra_validators``. One
    local file holds the local values of all files.
    """
    conf = cfg.ConfigFile(path, {**VALIDATORS, **(extra_validators or {})}, local_path=local_path,
                          extra_paths=extra_paths)
    check_models(conf)
    return conf


def check_models(conf: cfg.ConfigFile) -> None:
    """Each model that a key names exists in the section models and has a source.

    Each voice of a sentence language is in the list of the voices of its part language.
    """
    models = conf.section("models")
    voices = {lang: cfg.as_str_list(f"feedback.voices.{lang}", conf.get(f"feedback.voices.{lang}"))
              for lang in LANGUAGES}
    for sentence in LANGUAGES:
        for part in LANGUAGES:
            key = f"feedback.multilingual.{sentence}.voices.{part}"
            if conf.get_str(key) not in voices[part]:
                raise cfg.ConfigError(f"{conf.path}: {key}: the voice '{conf.get_str(key)}' is not in "
                                      f"feedback.voices.{part}")
    for name in (conf.get_str("vad.model"), *(name for names in voices.values() for name in names)):
        entry = models.get(name)
        if not entry or not isinstance(entry, dict):
            raise cfg.ConfigError(f"{conf.path}: the model '{name}' is not in the section models")
        if "repo" in entry:
            if not str(entry.get("revision", "")).strip():
                raise cfg.ConfigError(f"{conf.path}: the model '{name}' has a repo but no revision")
            continue
        files = entry.get("files")
        if not files or not isinstance(files, list):
            raise cfg.ConfigError(f"{conf.path}: the model '{name}' has no repo and no files")
        for item in files:
            if not isinstance(item, dict) or not str(item.get("url", "")).startswith(("https://", "http://")):
                raise cfg.ConfigError(f"{conf.path}: the model '{name}' has a file without a URL")


def resolve_path(base_dir: Path, value: str) -> Path:
    """Resolve a path from a configuration file. A relative path starts at ``base_dir``."""
    path = Path(value)
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def resolve(value: str) -> Path:
    """A path of the configuration. A relative path starts at the configuration folder."""
    return resolve_path(CONFIG_DIR, value)


def ca_file(value: str) -> Path:
    """The certificate of the Agent Broker (server.ca_file). The repository holds none: each machine gives it."""
    if not value:
        raise cfg.ConfigError(f"server.ca_file is empty: give the certificate of the Agent Broker in {LOCAL_CONFIG}")
    return resolve(value)

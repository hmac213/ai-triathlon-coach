"""Paths, settings, and construction of the pieces the app needs."""

import dataclasses
import datetime
import json
import os
import pathlib

from coach import horizon, library
from coach import horizon as horizon_lib
from coach.llm import anthropic_backend, base, offline
from coach.models import operations, profile

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def data_dir() -> pathlib.Path:
    """Returns the data directory (`COACH_DATA_DIR` or `<repo>/data`)."""
    return pathlib.Path(os.environ.get("COACH_DATA_DIR", REPO_ROOT / "data"))


def scenarios_dir() -> pathlib.Path:
    """Returns the directory holding the eval scenario files."""
    return REPO_ROOT / "evals" / "scenarios"


def db_url() -> str:
    """Returns the SQLite URL (`COACH_DB` or `<repo>/backend/coach.db`)."""
    path = os.environ.get("COACH_DB", str(REPO_ROOT / "backend" / "coach.db"))
    return f"sqlite:///{path}"


def today() -> datetime.date:
    """Returns today's date, or `COACH_TODAY` when set (for demos)."""
    override = os.environ.get("COACH_TODAY")
    if override:
        return datetime.date.fromisoformat(override)
    return datetime.date.today()


@dataclasses.dataclass(frozen=True)
class Settings:
    """The contents of `data/config.json`."""

    backend: str
    llm: anthropic_backend.Settings
    max_fill_retries: int
    horizon: horizon_lib.Horizon = horizon_lib.Horizon()
    roll_weekday: int = 6
    roll_hour: int = 18
    roll_auto: bool = True


def load_settings() -> Settings:
    """Loads `data/config.json`. `COACH_LLM` overrides the backend."""
    raw = json.loads((data_dir() / "config.json").read_text())
    llm = raw.get("llm", {})
    tiers = raw.get("horizon", {})
    roll = raw.get("roll", {})
    weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    auto = os.environ.get("COACH_AUTO_ROLL", "").lower()
    return Settings(
        horizon=horizon.Horizon(
            detail_weeks=tiers.get("detailWeeks", 2),
            target_weeks=tiers.get("targetWeeks", 6),
        ),
        roll_weekday=weekdays.index(roll.get("weekday", "sun")),
        roll_hour=roll.get("hour", 18),
        roll_auto=roll.get("auto", True) if auto == "" else auto == "1",
        backend=os.environ.get("COACH_LLM", llm.get("backend", "auto")),
        llm=anthropic_backend.Settings(
            interpret_model=llm["interpretModel"],
            fill_model=llm["fillModel"],
            sketch_model=llm.get("sketchModel", llm["fillModel"]),
            critic_model=llm["criticModel"],
            effort=llm.get("effort", "high"),
            max_tokens=llm.get("maxTokens", 32000),
            refusal_fallback=llm.get("refusalFallback", True),
        ),
        max_fill_retries=raw.get("maxFillRetries", 3),
    )


def load_profile() -> profile.ProfileFile:
    """Loads and validates `data/profile.json`."""
    text = (data_dir() / "profile.json").read_text()
    return profile.ProfileFile.model_validate_json(text)


def load_library() -> library.Library:
    """Loads and validates the templates and the workout library."""
    return library.load(data_dir())


def load_scripts() -> dict[str, operations.InterpretResult]:
    """Loads the scripted interpretations from the eval scenarios."""
    out = {}
    for path in sorted(scenarios_dir().glob("*.json")):
        raw = json.loads(path.read_text())
        if "offlineInterpretation" in raw:
            out[raw["request"]] = operations.InterpretResult.model_validate(
                raw["offlineInterpretation"]
            )
    return out


def make_backend(settings: Settings) -> base.Backend:
    """Builds the LLM backend the settings ask for.

    With `auto`, Anthropic is used when an API key or auth token is in
    the environment, and the offline stand-in otherwise.

    Raises:
        ValueError: If the backend name is unknown.
    """
    name = settings.backend
    if name == "auto":
        has_key = any(
            os.environ.get(k)
            for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        )
        name = "anthropic" if has_key else "offline"
    if name == "anthropic":
        return anthropic_backend.AnthropicBackend(settings.llm)
    if name == "offline":
        return offline.OfflineBackend(load_scripts())
    raise ValueError(f"unknown LLM backend {name!r}")

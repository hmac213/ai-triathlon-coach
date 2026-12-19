"""System prompts as versioned files."""

import pathlib

_DIR = pathlib.Path(__file__).parent


def load(name: str) -> str:
    """Returns the text of a prompt file, e.g. `interpret_v1`."""
    return (_DIR / f"{name}.md").read_text()

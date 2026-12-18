"""Writes the API's OpenAPI spec, the source of the UI's types.

Usage:
    uv run python -m coach.api.export_openapi path/to/openapi.json
"""

import json
import pathlib
import sys

from coach.api import app as app_module


def main() -> None:
    """Writes the OpenAPI spec to the path given on the command line."""
    target = pathlib.Path(sys.argv[1])
    target.write_text(json.dumps(app_module.app.openapi(), indent=2))


if __name__ == "__main__":
    main()

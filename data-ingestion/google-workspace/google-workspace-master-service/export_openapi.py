"""Write the master's OpenAPI document to the contracts folder: the machine-readable scan API contract.

    python export_openapi.py            # rewrites ../contracts/master-api.openapi.json
    python export_openapi.py --check    # exits 1 if the committed file differs from the code

The document is generated from the routes and models themselves, so it cannot describe an API the code does not
serve. A unit test runs the same comparison, so a change to the API that forgets to update the contract fails CI.
Output is deterministic (sorted keys, fixed indentation) so diffs show only real changes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from master_app import build_master_app
from master_settings import MasterSettings

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "contracts" / "master-api.openapi.json"


class _NoDatabase:
    def check_reachable(self) -> None: ...

    def close(self) -> None: ...


class _NoScans:
    """Never called: generating the document only inspects routes and models."""


def render_contract() -> str:
    """The OpenAPI document as stable JSON text. Settings are placeholders: nothing is connected or started."""
    settings = MasterSettings(
        environment="local",
        log_level="INFO",
        database_url="postgresql://unused",
        api_token="unused",
        google_token_file=Path("/unused"),
        google_account_email="unused@example.test",
    )
    document = build_master_app(settings, _NoDatabase(), _NoScans()).openapi()  # type: ignore[arg-type]
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main(argv: list[str]) -> int:
    rendered = render_contract()
    if "--check" in argv:
        current = CONTRACT_PATH.read_text(encoding="utf-8") if CONTRACT_PATH.exists() else ""
        if current != rendered:
            print(f"{CONTRACT_PATH.name} is out of date; run: python export_openapi.py", file=sys.stderr)
            return 1
        return 0
    CONTRACT_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {CONTRACT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

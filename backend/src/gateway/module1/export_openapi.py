"""Export only module-one operations for Nexent API-to-MCP conversion."""
import json
from pathlib import Path

from .main import app


def main() -> None:
    spec = app.openapi()
    spec["servers"] = [{"url": "/api/module1"}]
    path = Path(__file__).with_name("openapi.json")
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Exported {sum(len(methods) for methods in spec['paths'].values())} operations to {path}")


if __name__ == "__main__":
    main()

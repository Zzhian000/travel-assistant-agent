from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import yaml


def main() -> None:
    parser = argparse.ArgumentParser(description="Export or verify the frozen OpenAPI contract")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify backend/openapi_v1.json matches docs/contracts/api-v1.yaml without writing.",
    )
    args = parser.parse_args()
    backend = Path(__file__).resolve().parent.parent
    project = backend.parent
    source = project / "docs" / "contracts" / "api-v1.yaml"
    target = backend / "openapi_v1.json"
    raw = source.read_bytes()
    spec = yaml.safe_load(raw)
    rendered = json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    matches = target.exists() and target.read_text(encoding="utf-8") == rendered
    if args.check:
        print(
            json.dumps(
                {
                    "target": str(target),
                    "source_sha256": hashlib.sha256(raw).hexdigest(),
                    "openapi": spec.get("openapi"),
                    "paths": len(spec.get("paths", {})),
                    "in_sync": matches,
                },
                ensure_ascii=False,
            )
        )
        raise SystemExit(0 if matches else 1)
    target.write_text(rendered, encoding="utf-8")
    print(
        json.dumps(
            {
                "target": str(target),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "openapi": spec.get("openapi"),
                "paths": len(spec.get("paths", {})),
                "in_sync": True,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()

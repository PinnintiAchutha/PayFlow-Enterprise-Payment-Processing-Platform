"""Export and validate PayFlow OpenAPI 3.x specification and Markdown endpoint catalog."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


@dataclass(frozen=True, slots=True)
class OpenAPICatalogSummary:
    """Summary of exported PayFlow OpenAPI paths, operations, and security schemes."""

    title: str
    version: str
    path_count: int
    operation_count: int
    tag_count: int
    security_schemes: list[str]
    schema_dict: dict[str, Any]
    markdown_catalog: str


def build_markdown_catalog(spec: dict[str, Any]) -> str:
    """Render a grouped Markdown endpoint catalog table from an OpenAPI schema dictionary."""
    by_tag: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)

    for path, path_item in sorted(spec.get("paths", {}).items()):
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not op:
                continue
            tags = op.get("tags") or ["Uncategorized"]
            summary = str(op.get("summary") or "").replace("|", "\\|").strip()
            sec = ", ".join(sorted({k for req in op.get("security", []) for k in req})) or "Public"
            for tag in tags:
                by_tag[tag].append((method.upper(), path, summary, sec))

    lines = [
        "# PayFlow API Endpoint Catalog",
        "",
        f"Generated from OpenAPI spec **{spec.get('info', {}).get('title', 'PayFlow')}** "
        f"(version `{spec.get('info', {}).get('version', '0.1.0')}`).",
        "",
    ]

    for tag in sorted(by_tag):
        lines.extend(
            [
                f"## {tag}",
                "",
                "| Method | Path | Summary | Auth |",
                "|---|---|---|---|",
            ]
        )
        for method, path, summary, auth in by_tag[tag]:
            lines.append(f"| `{method}` | `{path}` | {summary} | {auth} |")
        lines.append("")

    return "\n".join(lines)


def extract_openapi_catalog() -> OpenAPICatalogSummary:
    """Compile live FastAPI OpenAPI spec and Markdown catalog cleanly."""
    spec = app.openapi()
    paths = spec.get("paths", {})
    op_count = sum(
        1 for item in paths.values() for m in HTTP_METHODS if m in item
    )
    schemes = sorted(spec.get("components", {}).get("securitySchemes", {}).keys())
    tags = spec.get("tags", [])
    markdown = build_markdown_catalog(spec)
    return OpenAPICatalogSummary(
        title=str(spec.get("info", {}).get("title", "")),
        version=str(spec.get("info", {}).get("version", "")),
        path_count=len(paths),
        operation_count=op_count,
        tag_count=len(tags),
        security_schemes=schemes,
        schema_dict=spec,
        markdown_catalog=markdown,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint validating OpenAPI generation and optionally writing outputs."""
    parser = argparse.ArgumentParser(description="Export and validate PayFlow OpenAPI 3.x spec.")
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Write openapi.json target path",
    )
    parser.add_argument("--md-out", type=Path, default=None, help="Write Markdown catalog path")
    parser.add_argument("--check-only", action="store_true", help="Validate without writing files")
    args = parser.parse_args(argv)

    summary = extract_openapi_catalog()
    if summary.operation_count < 50:
        print(f"Unexpectedly low operation count: {summary.operation_count}", file=sys.stderr)
        return 1

    if not args.check_only:
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(summary.schema_dict, indent=2), encoding="utf-8")
        if args.md_out:
            args.md_out.parent.mkdir(parents=True, exist_ok=True)
            args.md_out.write_text(summary.markdown_catalog, encoding="utf-8")

    print(
        f"OpenAPI OK: paths={summary.path_count}, operations={summary.operation_count}, "
        f"schemes={summary.security_schemes}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

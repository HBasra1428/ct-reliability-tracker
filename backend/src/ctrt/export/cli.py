"""``ctrt export``: write the static JSON API (docs/plan.md section 5)."""

import argparse
from pathlib import Path

from ctrt.config import get_settings
from ctrt.db import connect
from ctrt.export.build import GROUPS, export
from ctrt.export.models import write_schemas


def _export(args: argparse.Namespace) -> int:
    out = Path(args.out or get_settings().export_dir)
    if args.schema_only:
        write_schemas(out)
        return 0
    only = set(args.only.split(",")) if args.only else None
    if only and not only <= GROUPS.keys():
        raise SystemExit(f"--only: unknown group(s) {sorted(only - GROUPS.keys())}")
    with connect("export") as conn:
        export(conn, get_settings(), out, only, args.check)
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("export", help="write the static JSON API")
    p.add_argument("--out", help="output directory (default: EXPORT_DIR)")
    p.add_argument("--only", help=f"comma list of: {','.join(GROUPS)}")
    p.add_argument("--check", action="store_true", help="build and size everything, write nothing")
    p.add_argument("--schema-only", action="store_true", help="write only DIR/schema/*.schema.json")
    p.set_defaults(func=_export)

"""Output tree: safe file names, size budget, atomic swap."""

import shutil
from pathlib import Path
from urllib.parse import quote

from ctrt.export.models import ADAPTERS

MAX_TOTAL_BYTES = 300 * 1024 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024


class BudgetError(RuntimeError):
    pass


def safe_id(s: str) -> str:
    """Percent-encode (uppercase hex, UTF-8) everything outside [A-Za-z0-9._-]."""
    return quote(s, safe="").replace("~", "%7E")  # quote() leaves ~ alone; the contract does not


class Tree:
    """Files go to ``<final>.tmp``; ``commit`` swaps it in, so a failure leaves ``final`` alone."""

    def __init__(self, final: Path, keep: bool = False):
        self.final = final
        self.tmp = final.with_name(final.name + ".tmp")
        shutil.rmtree(self.tmp, ignore_errors=True)
        if keep and final.exists():  # partial export (--only): start from the current tree
            shutil.copytree(final, self.tmp)
        else:
            self.tmp.mkdir(parents=True)

    def drop(self, rel: str) -> None:
        p = self.tmp / rel
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)

    def put(self, rel: str, kind: str, obj) -> None:
        """Validate ``obj`` through its model, then write compact UTF-8 JSON."""
        ta = ADAPTERS[kind]
        data = ta.dump_json(ta.validate_python(obj), by_alias=True)
        if len(data) > MAX_FILE_BYTES:
            raise BudgetError(f"{rel} is {len(data)} bytes (limit {MAX_FILE_BYTES})")
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def sizes(self) -> dict[str, int]:
        """Bytes per top-level directory (files in the root are grouped under '.')."""
        out: dict[str, int] = {}
        for f in self.tmp.rglob("*"):
            if f.is_file():
                rel = f.relative_to(self.tmp)
                top = rel.parts[0] if len(rel.parts) > 1 else "."
                out[top] = out.get(top, 0) + f.stat().st_size
        return out

    def check_budget(self) -> dict[str, int]:
        sizes = self.sizes()
        for name, n in sorted(sizes.items()):
            print(f"{name:>14}  {n / 1e6:9.2f} MB")
        total = sum(sizes.values())
        print(f"{'total':>14}  {total / 1e6:9.2f} MB (budget {MAX_TOTAL_BYTES / 1e6:.0f} MB)")
        if total > MAX_TOTAL_BYTES:
            raise BudgetError(f"export is {total} bytes, over the {MAX_TOTAL_BYTES} byte budget")
        return sizes

    def commit(self) -> None:
        old = self.final.with_name(self.final.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if self.final.exists():
            self.final.rename(old)
        self.tmp.rename(self.final)
        shutil.rmtree(old, ignore_errors=True)

    def discard(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

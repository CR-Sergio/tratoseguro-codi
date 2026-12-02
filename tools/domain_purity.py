"""`pnpm py:check` (step "domain purity"): backend/trato/domain/ is pure and its matches are exhaustive, and the bounty
connector backend (backend/peyconnect/) never imports the escrow core, so it can be assigned to pey alone.

pyright (reportMatchNotExhaustive) proves every variant is listed. This checker adds what pyright
cannot see: no I/O, clock or randomness imports, and no `case _:` that swallows a new variant.
Each error names the fix.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

DOMAIN = Path("backend/trato/domain")
CONNECTOR = Path("backend/peyconnect")
MAX_LINES = 400
ALLOWED_MODULES = frozenset(
    {"__future__", "dataclasses", "typing", "enum", "decimal", "re", "json", "hashlib", "collections.abc", "functools"}
)
BANNED_CALLS = frozenset({"open", "print", "input", "eval", "exec", "__import__", "breakpoint", "id"})
PURE = "domain/ does no I/O, reads no clock and draws no randomness"


def _allowed(module: str) -> bool:
    return module in ALLOWED_MODULES or module == "trato.domain" or module.startswith("trato.domain.")


def _is_assert_never(body: list[ast.stmt]) -> bool:
    if len(body) != 1 or not isinstance(body[0], ast.Expr) or not isinstance(body[0].value, ast.Call):
        return False
    fn = body[0].value.func
    return (isinstance(fn, ast.Name) and fn.id == "assert_never") or (
        isinstance(fn, ast.Attribute) and fn.attr == "assert_never"
    )


def check_source(path: str, source: str) -> list[str]:
    errors: list[str] = []
    lines = source.count("\n") + 1
    if lines > MAX_LINES:
        errors.append(f"{path}: {lines} lines, limit {MAX_LINES}. Split by state into domain/transition_<state>.py.")
    for node in ast.walk(ast.parse(source, path)):
        line = node.pattern.lineno if isinstance(node, ast.match_case) else getattr(node, "lineno", 0)
        where = f"{path}:{line}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not _allowed(alias.name):
                    errors.append(
                        f"{where}: imports '{alias.name}'. {PURE}. Do the I/O in trato/adapters or "
                        f"trato/handlers and pass the value in (time comes in as ctx.now)."
                    )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level > 0:
                continue  # relative import stays inside domain/
            if not _allowed(module):
                errors.append(
                    f"{where}: imports from '{module}'. {PURE}. Do the I/O in trato/adapters or "
                    f"trato/handlers and pass the value in (time comes in as ctx.now)."
                )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BANNED_CALLS:
            errors.append(f"{where}: calls {node.func.id}(). {PURE}. Return an effect and let the outbox do it.")
        elif isinstance(node, ast.Global | ast.Nonlocal):
            errors.append(f"{where}: mutates module state. Return the new value from the function instead.")
        elif isinstance(node, ast.match_case):
            irrefutable = isinstance(node.pattern, ast.MatchAs) and node.pattern.pattern is None
            if irrefutable and node.guard is None and not _is_assert_never(node.body):
                errors.append(
                    f"{where}: `case _:` swallows variants. List every variant (A() | B(): ...) "
                    f"and end with `case _: assert_never(x)` so a new variant breaks the type check."
                )
    return errors


def check_connector_source(path: str, source: str) -> list[str]:
    errors: list[str] = []
    for node in ast.walk(ast.parse(source, path)):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        for name in names:
            if name == "trato" or name.startswith("trato."):
                errors.append(
                    f"{path}:{node.lineno}: imports '{name}'. The bounty connector is assigned to pey and must not "
                    f"contain the TratoSeguro escrow core. Copy the small helper into backend/peyconnect/."
                )
    return errors


def main(root: Path = DOMAIN, connector: Path = CONNECTOR) -> int:
    files = sorted(root.rglob("*.py"))
    errors = [e for f in files for e in check_source(str(f), f.read_text())]
    errors += [e for f in sorted(connector.rglob("*.py")) for e in check_connector_source(str(f), f.read_text())]
    for e in errors:
        print(e, file=sys.stderr)  # noqa: T201
    if not errors:
        print(f"domain purity OK ({len(files)} files)")  # noqa: T201
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

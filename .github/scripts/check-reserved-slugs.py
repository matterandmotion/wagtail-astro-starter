#!/usr/bin/env python3
"""Fail when the backend's and the frontend's reserved top-level slugs differ.

The backend refuses these slugs for pages directly under the home page
(RESERVED_TOP_LEVEL_SLUGS in backend/core/validators.py); the frontend fails
the build on paths that start with them (RESERVED_SEGMENTS in
frontend/src/lib/routes.ts). Run by CI next to check-hygiene.sh, and
runnable locally. Either definition in a form this script cannot read fails
the check rather than passing unread.
"""

import ast
import re
import sys
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parents[2]
BACKEND = Path("backend/core/validators.py")
FRONTEND = Path("frontend/src/lib/routes.ts")

FRONTEND_DEFINITION = re.compile(
    r"\bRESERVED_SEGMENTS\s*=\s*new Set\(\s*\[(?P<items>[^\]]*)\]\s*\)"
)
# One plain string literal, then a comma or the end of the list.
FRONTEND_ITEM = re.compile(r"""\s*(?:'(?P<single>[^'\\\n]*)'|"(?P<double>[^"\\\n]*)")\s*(?:,|$)""")


def fail(path: Path, message: str) -> NoReturn:
    print(f"::error file={path}::{message}")
    sys.exit(1)


def backend_slugs() -> set[str]:
    tree = ast.parse((ROOT / BACKEND).read_text(encoding="utf-8"), filename=str(BACKEND))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "RESERVED_TOP_LEVEL_SLUGS"
            for target in node.targets
        ):
            value = node.value
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id in ("frozenset", "set")
                and len(value.args) == 1
                and not value.keywords
            ):
                value = value.args[0]
            try:
                slugs = ast.literal_eval(value)
            except ValueError:
                slugs = None
            if not isinstance(slugs, set | frozenset | list | tuple) or not all(
                isinstance(slug, str) for slug in slugs
            ):
                fail(BACKEND, "RESERVED_TOP_LEVEL_SLUGS is not a literal collection of strings")
            return set(slugs)
    fail(BACKEND, "no RESERVED_TOP_LEVEL_SLUGS = ... assignment found")


def frontend_slugs() -> set[str]:
    source = (ROOT / FRONTEND).read_text(encoding="utf-8")
    definitions = list(FRONTEND_DEFINITION.finditer(source))
    if len(definitions) != 1:
        fail(FRONTEND, "expected one `RESERVED_SEGMENTS = new Set([...])`")
    items = definitions[0]["items"]
    slugs = set()
    position = 0
    while items[position:].strip():
        item = FRONTEND_ITEM.match(items, position)
        if item is None:
            fail(FRONTEND, "RESERVED_SEGMENTS may hold only plain string literals")
        slugs.add(item["single"] if item["single"] is not None else item["double"])
        position = item.end()
    return slugs


def main() -> None:
    backend, frontend = backend_slugs(), frontend_slugs()
    if backend != frontend:
        if only_backend := sorted(backend - frontend):
            print(f"only in {BACKEND} (RESERVED_TOP_LEVEL_SLUGS): {', '.join(only_backend)}")
        if only_frontend := sorted(frontend - backend):
            print(f"only in {FRONTEND} (RESERVED_SEGMENTS): {', '.join(only_frontend)}")
        fail(FRONTEND, "the reserved top-level slugs differ between backend and frontend")
    print(f"reserved slugs: backend and frontend agree ({', '.join(sorted(backend))})")


if __name__ == "__main__":
    main()

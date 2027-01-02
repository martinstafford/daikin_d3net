"""The d3net package must not depend on Home Assistant or the integration."""

import ast
import pathlib

import d3net

PACKAGE = pathlib.Path(d3net.__file__).parent
FORBIDDEN = {"homeassistant", "custom_components", "daikin_d3net"}


def forbidden_imports(source: str, depth: int = 0) -> list[str]:
    """Return imports that reach outside d3net, for a module depth folders into it."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ["." * node.level + (node.module or "")]
            if node.level > depth + 1:
                found += names
        else:
            continue
        found += [name for name in names if name.split(".")[0] in FORBIDDEN]
    return found


def test_d3net_is_standalone():
    found = {}
    for path in PACKAGE.rglob("*.py"):
        relative = path.relative_to(PACKAGE)
        imports = forbidden_imports(
            path.read_text(encoding="utf-8"), len(relative.parts) - 1
        )
        if imports:
            found[str(relative)] = imports
    assert not found, (
        f"d3net must not import Home Assistant or the integration: {found}"
    )

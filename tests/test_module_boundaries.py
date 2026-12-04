"""Enforce the suite-wide import rule.

Modules talk through the shared records, never by importing each other:

- ``contracts/`` imports no other package in this repository.
- ``sim/`` imports only the contracts.
- a module under ``modules/`` imports only the contracts and itself.
- ``runtime/`` is the composition layer: it may import every module and the
  simulator. No module may import it.
- ``service/`` wraps the runtime for people and other systems, with the same
  rights as the runtime. Nothing else may import it.
- an equipment adapter under ``adapters/`` imports only the contracts and
  itself, like a module; the runtime and service may use it.

This is what lets a site replace or adjust one module without touching the
rest. Packages are found on disk, so a new module is covered automatically.
"""

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONTRACTS = "mfg_contracts"


def _projects():
    """Map each project folder (relative to the root) to its top-level packages."""
    folders = [ROOT / "contracts", ROOT / "sim", ROOT / "runtime", ROOT / "service",
               *sorted(p for p in (ROOT / "modules").iterdir() if p.is_dir()),
               *sorted(p for p in (ROOT / "adapters").iterdir() if p.is_dir())]
    out = {}
    for folder in folders:
        src = folder / "src"
        packages = sorted(p.name for p in src.iterdir() if (p / "__init__.py").exists()) \
            if src.exists() else []
        out[folder.relative_to(ROOT).as_posix()] = packages
    return out


def _imported_top_level(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0]


def test_expected_projects_exist():
    projects = _projects()
    assert projects["contracts"] == [CONTRACTS]
    assert projects["sim"] == ["mfg_sim"]
    assert projects["modules/control"] == ["r2r_control"]
    assert projects["modules/change"] == ["mfg_change"]
    assert projects["modules/recipe"] == ["mfg_recipe"]
    assert projects["runtime"] == ["mfg_runtime"]
    assert projects["service"] == ["mfg_service"]
    assert projects["adapters/opcua"] == ["mfg_opcua"]
    for name in ("access", "collection", "traces", "spc", "fdc", "facility", "maintenance", "quality",
                 "resources", "workbench"):
        assert projects[f"modules/{name}"] == [f"mfg_{name}"], name
    owners = [pkg for pkgs in projects.values() for pkg in pkgs]
    assert len(owners) == len(set(owners)), "two projects define the same package name"


def test_projects_import_only_the_contracts_and_themselves():
    projects = _projects()
    owner = {pkg: folder for folder, pkgs in projects.items() for pkg in pkgs}
    violations = []
    for folder, packages in projects.items():
        if folder == "service":
            allowed = set(owner)
        elif folder == "runtime":
            allowed = set(owner) - {"mfg_service"}
        elif folder == "contracts":
            allowed = set(packages)
        else:
            allowed = {CONTRACTS, *packages}
        for path in (ROOT / folder / "src").rglob("*.py"):
            for name in _imported_top_level(path):
                if name in owner and name not in allowed:
                    violations.append(f"{path.relative_to(ROOT).as_posix()} imports {name} "
                                      f"(owned by {owner[name]})")
    assert not violations, "module-boundary violations:\n" + "\n".join(sorted(set(violations)))


def test_contracts_use_only_the_standard_library():
    import sys
    stdlib = sys.stdlib_module_names
    bad = []
    for path in (ROOT / "contracts" / "src").rglob("*.py"):
        for name in _imported_top_level(path):
            if name not in stdlib and name != CONTRACTS:
                bad.append(f"{path.relative_to(ROOT).as_posix()} imports {name}")
    assert not bad, "\n".join(bad)

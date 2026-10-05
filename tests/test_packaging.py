"""Packaging smoke tests for the overhaust distribution.

These check the install layout only. They do not exercise retrieval, ranking,
indexing, or context assembly.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Core install must stay free of the optional stacks.
_FORBIDDEN_CORE = ("fastembed", "onnxruntime", "pytest", "fastapi", "uvicorn")


def _load_pyproject() -> dict:
    raw = (ROOT / "pyproject.toml").read_bytes()
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        from pip._vendor import tomli as tomllib  # type: ignore
    return tomllib.loads(raw.decode("utf-8"))


def _checkout_templates() -> list[str]:
    base = ROOT / "integrations" / "templates"
    rels = []
    for path in sorted(base.rglob("*")):
        if path.is_file():
            rels.append(path.relative_to(base).as_posix())
    return rels


def test_console_script_is_declared():
    project = _load_pyproject()["project"]
    assert project["name"] == "overhaust"
    assert project["requires-python"] == ">=3.10"
    assert project["scripts"]["overhaust"] == "overhaust.cli:main"
    assert project["version"] == "0.1.0a1"


def test_core_dependencies_omit_optional_stacks():
    project = _load_pyproject()["project"]
    deps = [item.split("[", 1)[0].split("=", 1)[0].split(">", 1)[0].strip().lower()
            for item in project["dependencies"]]
    for name in ("mcp", "tiktoken", "pydantic", "requests", "httpx"):
        assert name in deps
    for name in _FORBIDDEN_CORE:
        assert name not in deps
    extras = project["optional-dependencies"]
    assert any(item.startswith("fastembed") for item in extras["embeddings"])
    assert any(item.startswith("fastapi") for item in extras["api"])
    assert any(item.startswith("uvicorn") for item in extras["api"])
    assert any(item.startswith("pytest") for item in extras["dev"])
    assert "fastembed" not in " ".join(extras["api"] + extras["dev"])


def test_version_matches_package():
    import overhaust
    assert overhaust.__version__ == _load_pyproject()["project"]["version"]


def test_checkout_templates_exist():
    rels = _checkout_templates()
    assert "cursor/mcp.json" in rels
    assert "cursor/rules/overhaust-context.mdc" in rels
    assert "codex/hooks.json" in rels
    assert "claude/settings.json" in rels
    assert "continue/mcpServers/overhaust.yaml" in rels
    assert "continue/rules/overhaust-context.md" in rels
    assert "cline/hooks/UserPromptSubmit" in rels
    assert rels, "integrations/templates is empty"


def test_checkout_template_loader_reads_repo_files():
    from packages.integrations.install import _load_template, repo_root

    text = _load_template("cursor/mcp.json", repo_root())
    assert "mcpServers" in text
    assert "{{PYTHON}}" in text


def test_fixture_root_does_not_fall_back_to_package_data(tmp_path):
    from packages.integrations.install import _load_template

    with pytest.raises(FileNotFoundError):
        _load_template("cursor/mcp.json", tmp_path)


def test_install_tree_falls_back_to_package_data(tmp_path, monkeypatch):
    from packages.integrations import install as install_mod

    empty = tmp_path / "site-packages"
    empty.mkdir()
    monkeypatch.setattr(install_mod, "repo_root", lambda: empty)
    # _load_template imports the helper inside the fallback.
    import overhaust.resources as resources

    monkeypatch.setattr(resources, "packaged_template_text", lambda rel: "PACKAGED:" + rel)
    text = install_mod._load_template("cursor/mcp.json", empty)
    assert text == "PACKAGED:cursor/mcp.json"


def test_hook_script_path_prefers_checkout_file():
    from packages.integrations.install import hook_script_path, repo_root

    path = hook_script_path(repo_root())
    assert path == repo_root() / "scripts" / "integrations" / "overhaust_user_prompt_hook.py"
    assert path.is_file()


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["doctor", "--help"],
        ["status", "--help"],
        ["integrations", "--help"],
        ["connect", "--help"],
        ["disconnect", "--help"],
        ["init", "--help"],
        ["index", "--help"],
    ],
)
def test_cli_help_exits_zero(argv):
    from overhaust.cli import main

    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 0


def test_python_module_help_exits_zero():
    proc = subprocess.run(
        [sys.executable, "-m", "overhaust", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    for name in ("doctor", "status", "integrations", "connect", "disconnect", "init", "index"):
        assert name in proc.stdout


def test_shim_help_exits_zero():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "overhaust_cli.py"), "connect", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--host" in proc.stdout
    assert "--dry-run" in proc.stdout


def test_wheel_ships_entry_point_templates_and_hooks(tmp_path, monkeypatch):
    pytest.importorskip("hatchling")
    from hatchling.build import build_wheel

    monkeypatch.chdir(ROOT)
    filename = build_wheel(str(tmp_path))
    wheel = tmp_path / filename
    assert wheel.is_file()
    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
        metadata = zf.read("overhaust-0.1.0a1.dist-info/METADATA").decode("utf-8")
        entry_points = zf.read("overhaust-0.1.0a1.dist-info/entry_points.txt").decode("utf-8")

    assert "overhaust = overhaust.cli:main" in entry_points
    assert "Requires-Python: >=3.10" in metadata
    for forbidden in _FORBIDDEN_CORE:
        bare = [
            line for line in metadata.splitlines()
            if line.startswith("Requires-Dist: ") and forbidden in line.lower() and "extra ==" not in line
        ]
        assert bare == [], bare

    for rel in _checkout_templates():
        packaged = "overhaust/templates/" + rel
        assert packaged in names, packaged
    for hook in (
        "overhaust/hooks/overhaust_user_prompt_hook.py",
        "overhaust/hooks/overhaust_cline_user_prompt_hook.py",
    ):
        assert hook in names
    assert not any(name.startswith("benchmarks/") or name.startswith("benchmark-runs/") for name in names)
    assert "overhaust/cli.py" in names
    assert "packages/integrations/install.py" in names
    assert "services/mcp_server/server.py" in names
    assert "packages/retrieval/index_ranking.py" in names

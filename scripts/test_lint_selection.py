import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest


SPEC = importlib.util.spec_from_file_location("pageboy_lint", Path(__file__).with_name("lint.py"))
lint = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lint)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)


def write(root, name, text="value = 1\n"):
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


@pytest.fixture
def repository(tmp_path):
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "user.name", "Lint Test")
    git(tmp_path, "config", "user.email", "lint-test@example.invalid")
    for name in ("committed.py", "staged.py", "unstaged.py", "old name.py", "deleted.py"):
        write(tmp_path, name)
    write(tmp_path, ".gitignore", "ignored/\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "--quiet", "-m", "Synthetic fixture baseline")
    git(tmp_path, "tag", "fixture-base")
    return tmp_path


def test_changed_union_covers_all_four_git_states(repository):
    write(repository, "committed.py", "value = 2\n")
    git(repository, "add", "committed.py")
    git(repository, "commit", "--quiet", "-m", "Synthetic committed change")
    write(repository, "staged.py", "value = 3\n")
    git(repository, "add", "staged.py")
    write(repository, "unstaged.py", "value = 4\n")
    write(repository, "new file.py")
    selected, staged, full = lint.select_changes(repository, "fixture-base")
    assert selected == ["committed.py", "new file.py", "staged.py", "unstaged.py"]
    assert staged == ["staged.py"]
    assert full is False


def test_partial_staging_checks_index_and_worktree(repository, monkeypatch):
    write(repository, "staged.py", "value = 'index defect'\n")
    git(repository, "add", "staged.py")
    write(repository, "staged.py", "value = 'working clean'\n")
    examined = []

    def check(root, paths):
        assert paths == ["staged.py"]
        content = (root / "staged.py").read_text()
        examined.append(content)
        return int("index defect" in content)

    monkeypatch.setattr(lint, "ROOT", repository)
    monkeypatch.setattr(lint, "validate_tools", lambda root=None: [])
    monkeypatch.setattr(lint, "check", check)
    monkeypatch.setattr(sys, "argv", ["lint.py", "--changed", "--base", "fixture-base"])
    assert lint.main() == 1
    assert examined == ["value = 'working clean'\n", "value = 'index defect'\n"]
    assert (repository / "staged.py").read_text() == examined[0]
    assert git(repository, "show", ":staged.py").decode() == examined[1]


@pytest.mark.parametrize("full", [False, True])
def test_staged_file_deleted_from_worktree_is_still_checked(repository, monkeypatch, full):
    write(repository, "staged.py", "value = 'index defect'\n")
    git(repository, "add", "staged.py")
    (repository / "staged.py").unlink()
    if full:
        write(repository, "ruff.toml", 'select = ["E9", "F"]\n')
    examined = []

    def check(root, paths):
        for name in paths:
            target = root / name
            if target.is_file() and "index defect" in target.read_text():
                examined.append(name)
                return 1
        return 0

    monkeypatch.setattr(lint, "ROOT", repository)
    monkeypatch.setattr(lint, "validate_tools", lambda root=None: [])
    monkeypatch.setattr(lint, "check", check)
    monkeypatch.setattr(sys, "argv", ["lint.py", "--changed", "--base", "fixture-base"])
    assert lint.main() == 1
    assert examined == ["staged.py"]


def test_rename_delete_and_space_paths(repository):
    git(repository, "mv", "old name.py", "renamed file.py")
    git(repository, "rm", "--quiet", "deleted.py")
    selected, staged, full = lint.select_changes(repository, "fixture-base")
    assert "renamed file.py" in selected
    assert "renamed file.py" in staged
    assert set(selected) <= {"old name.py", "renamed file.py", "deleted.py"}
    assert set(staged) <= {"old name.py", "renamed file.py", "deleted.py"}
    assert full is False
    assert "renamed file.py" in lint.inventory(repository)
    assert "old name.py" not in lint.inventory(repository)
    assert "deleted.py" not in lint.inventory(repository)


def test_inventory_excludes_ignored_legacy_and_vendor(repository):
    for name in ("new.py", "ignored/private.py", "reference/legacy/archive.py", "docs/assets/javascripts/mermaid.min.js"):
        write(repository, name)
    git(repository, "add", "reference/legacy/archive.py", "docs/assets/javascripts/mermaid.min.js")
    (repository / "unstaged.py").unlink()
    paths = lint.inventory(repository)
    assert "new.py" in paths
    assert "staged.py" in paths
    assert "unstaged.py" not in paths
    assert "ignored/private.py" not in paths
    assert "reference/legacy/archive.py" not in paths
    assert "docs/assets/javascripts/mermaid.min.js" not in paths


@pytest.mark.parametrize("name", [
    ".github/actionlint.yaml", ".github/actionlint.yml", "requirements-tools.txt",
    "Makefile", "ruff.toml", "eslint.config.mjs", "requirements-lint.txt",
    "requirements-comments.txt", ".github/workflows/verify.yml", "scripts/lint.py",
    "scripts/check_comments.py", "scripts/comment_policy.json", "tools/lint/package-lock.json",
    "apps/web/package.json", "apps/web/package-lock.json", "apps/web/tsconfig.json",
    "apps/web/tsconfig.tools.json",
])
def test_configuration_and_dependency_changes_force_full(repository, name):
    write(repository, name)
    assert lint.select_changes(repository, "fixture-base")[2] is True


def test_deleted_configuration_forces_full(repository):
    write(repository, "ruff.toml", 'select = ["E9", "F"]\n')
    git(repository, "add", "ruff.toml")
    git(repository, "commit", "--quiet", "-m", "Synthetic lint configuration")
    git(repository, "tag", "config-base")
    git(repository, "rm", "--quiet", "ruff.toml")
    assert lint.select_changes(repository, "config-base")[2] is True


def test_unresolvable_base_fails(repository):
    with pytest.raises(subprocess.CalledProcessError):
        lint.select_changes(repository, "absent-fixture-base")


def diagnostic(root, name, code="F401", row=1, message="`shutong.models` imported but unused"):
    return {"filename": str(root / name), "code": code, "location": {"row": row}, "message": message}


def test_registration_exception_is_limited_to_necessary_import(tmp_path):
    name = "services/api/alembic/env.py"
    write(tmp_path, name, "from shutong import models, guidance, models_other\nimport os\n")
    allowed = [name]
    assert lint.registered_model(diagnostic(tmp_path, name), tmp_path, allowed)
    assert not lint.registered_model(diagnostic(tmp_path, name, message="`shutong.guidance` imported but unused"), tmp_path, allowed)
    assert not lint.registered_model(diagnostic(tmp_path, name, message="`shutong.models_other` imported but unused"), tmp_path, allowed)
    assert not lint.registered_model(diagnostic(tmp_path, name, row=2, message="`os` imported but unused"), tmp_path, allowed)
    assert not lint.registered_model(diagnostic(tmp_path, name, code="F821"), tmp_path, allowed)
    assert not lint.registered_model(diagnostic(tmp_path, name), tmp_path, [])


@pytest.mark.parametrize("source", ["import shutong.models\n", "from another import models\n", "from shutong import models as hidden\n"])
def test_registration_exception_rejects_other_import_forms(tmp_path, source):
    name = "services/api/alembic/env.py"
    write(tmp_path, name, source)
    assert not lint.registered_model(diagnostic(tmp_path, name), tmp_path, [name])


def test_dynamic_source_exception_requires_exact_source_target(tmp_path):
    name = 'infra/backup.sh'
    diagnostic = dict(code=1090, line=1, endLine=1, column=16, endColumn=27)
    write(tmp_path, name, 'set -a; source "$ENV_FILE"; set +a\n')
    assert lint.necessary_source(diagnostic, name, tmp_path, [name])
    assert not lint.necessary_source(diagnostic, name, tmp_path, [])
    write(tmp_path, name, '. "$ARBITRARY" "$ENV_FILE"\n')
    assert not lint.necessary_source(diagnostic, name, tmp_path, [name])
    write(tmp_path, name, 'set -a; source "$ARBITRARY" "$ENV_FILE"; set +a\n')
    assert not lint.necessary_source(diagnostic, name, tmp_path, [name])


def test_snapshot_checks_use_snapshot_policy_and_sanitize_shell_environment(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    root = tmp_path / "snapshot"
    write(root, "tools/lint/exceptions.json", json.dumps({"python_model_registration": [], "shell_dynamic_environment": []}))
    for name, source in [("source.py", "value = 1\n"), ("source.js", "const value = 1\n"), ("source.sh", '#!/bin/sh\nsource "$ARBITRARY"\n')]:
        write(root, name, source)
    calls = []

    def command(argv, cwd, *, capture=False, env=None):
        calls.append((argv, cwd, env))
        if "ruff" in argv:
            return SimpleNamespace(returncode=0, stdout="[]", stderr="")
        if "--format=json1" in argv:
            assert env["SHELLCHECK_OPTS"] == ""
            return SimpleNamespace(returncode=1, stdout=json.dumps({"comments": [{"code": 1090, "level": "warning"}]}), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setenv("SHELLCHECK_OPTS", "--severity=error --exclude=SC1090")
    monkeypatch.setattr(lint, "command", command)
    assert lint.check(root, ["source.py", "source.js", "source.sh"]) == 1
    assert calls[0][0][1] == root / "scripts/check_comments.py"
    assert any(root / "ruff.toml" in argv for argv, _, _ in calls)
    assert any(root / "eslint.config.mjs" in argv for argv, _, _ in calls)
    assert all(cwd == root for _, cwd, _ in calls)


def test_only_deleted_snapshot_files_need_no_comment_autodiscovery(tmp_path, monkeypatch):
    def unexpected_command(*args, **kwargs):
        pytest.fail("Empty index selection must not invoke git autodiscovery")

    monkeypatch.setattr(lint, "command", unexpected_command)
    assert lint.check(tmp_path, ["deleted.py"]) == 0
    assert lint.check(tmp_path, []) == 0

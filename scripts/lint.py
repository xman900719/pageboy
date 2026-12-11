"""Run the same pinned defect and comment gates locally and in CI."""
import argparse
import ast
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = ("reference/legacy/",)
THIRD_PARTY = {"docs/assets/javascripts/mermaid.min.js"}
FULL_TRIGGERS = {".github/actionlint.yaml", ".github/actionlint.yml", "requirements-tools.txt", "Makefile", "ruff.toml", "eslint.config.mjs", "requirements-lint.txt", "requirements-comments.txt", ".github/workflows/verify.yml", "scripts/lint.py", "scripts/check_comments.py", "scripts/install_lint_tools.py", "scripts/comment_policy.json", "apps/web/package.json", "apps/web/package-lock.json"}


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def names(data):
    return {os.fsdecode(name) for name in data.split(b"\0") if name}


def eligible(name):
    return not name.startswith(EXCLUDED) and name not in THIRD_PARTY


def inventory(root):
    return sorted(name for name in names(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")) if eligible(name) and (root / name).is_file())


def select_changes(root, base):
    merge_base = git(root, "merge-base", "HEAD", base).decode().strip()
    committed = names(git(root, "diff", "--name-only", "-z", "--diff-filter=ACDMRT", merge_base, "HEAD"))
    staged = names(git(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACDMRT"))
    unstaged = names(git(root, "diff", "--name-only", "-z", "--diff-filter=ACDMRT"))
    untracked = names(git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    selected = {name for name in committed | staged | unstaged | untracked if eligible(name)}
    full = bool(selected & FULL_TRIGGERS or any(name.startswith("tools/lint/") or name.startswith("apps/web/tsconfig") for name in selected))
    return sorted(selected), sorted(staged), full


def command(argv, cwd, *, capture=False, env=None):
    print("LINT_COMMAND " + json.dumps([str(part) for part in argv]), flush=True)
    return subprocess.run([str(part) for part in argv], cwd=cwd, text=True, capture_output=capture, env=env)


def registered_model(diagnostic, root, allowed):
    path = Path(diagnostic["filename"]).relative_to(root).as_posix()
    if path not in allowed or diagnostic["code"] != "F401":
        return False
    line = diagnostic["location"]["row"]
    tree = ast.parse((root / path).read_bytes())
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module != "shutong" or node.lineno != line:
            continue
        return any(alias.name == "models" and alias.asname in (None, "models") for alias in node.names) and diagnostic["message"] == "`shutong.models` imported but unused"
    return False


def validate_tools(root=None):
    root = ROOT if root is None else root
    checks = [([sys.executable, "-m", "ruff", "--version"], "ruff 0.17.6"),
              (["node", root / "tools/lint/node_modules/eslint/bin/eslint.js", "--version"], "v10.16.0")]
    manifest = json.loads((root / "tools/lint/binaries.json").read_text())
    for name, record in manifest.items():
        checks.append(([root / ".cache/lint-tools" / name, "--version" if name == "shellcheck" else "-version"], record["version"]))
    failures = []
    for requirements in ("requirements-lint.txt", "requirements-comments.txt"):
        for requirement in (root / requirements).read_text().splitlines():
            if not requirement.strip():
                continue
            name, expected = requirement.split("==")
            try:
                actual = version(name)
                if actual != expected:
                    failures.append(f"Wrong Python tool version: {name} {actual}, expected {expected}")
            except PackageNotFoundError:
                failures.append(f"Missing Python tool dependency: {name} {expected}")
    packages = json.loads((root / "tools/lint/package.json").read_text())["devDependencies"]
    for name, expected in packages.items():
        package = root / "tools/lint/node_modules" / name / "package.json"
        if not package.is_file() or json.loads(package.read_text())["version"] != expected:
            failures.append(f"Missing or wrong npm tool version: {name} {expected}")
    for argv, expected in checks:
        try:
            result = subprocess.run([str(part) for part in argv], capture_output=True, text=True)
            if result.returncode or expected not in result.stdout + result.stderr:
                failures.append(f"Missing or wrong version: {argv[0]} ({expected})")
        except OSError as exc:
            failures.append(f"Unavailable tool: {argv[0]}: {exc}")
    return failures


def necessary_source(diagnostic, name, root, allowed):
    if diagnostic["code"] != 1090 or name not in allowed or diagnostic["line"] != diagnostic["endLine"]:
        return False
    line = (root / name).read_text().splitlines()[diagnostic["line"] - 1]
    target = line[diagnostic["column"] - 1:diagnostic["endColumn"] - 1]
    return target == '"$ENV_FILE"' and line.strip() == 'set -a; source "$ENV_FILE"; set +a'


def check(root, paths):
    paths = [name for name in paths if eligible(name) and (root / name).is_file()]
    if not paths:
        print("LINT_RESULT files=0 status=PASS")
        return 0
    comments = command([sys.executable, root / "scripts/check_comments.py", "--root", root, *paths], root)
    failed = comments.returncode != 0
    policy = json.loads((root / "tools/lint/exceptions.json").read_text())
    python = [name for name in paths if name.endswith(".py")]
    if python:
        result = command([sys.executable, "-m", "ruff", "check", "--no-cache", "--ignore-noqa", "--config", root / "ruff.toml", "--output-format", "json", "--", *python], root, capture=True)
        if result.returncode not in (0, 1):
            print(result.stderr)
            failed = True
        else:
            for diagnostic in json.loads(result.stdout):
                if registered_model(diagnostic, root, policy["python_model_registration"]):
                    print(f"NECESSARY_REGISTRATION {diagnostic['filename']}:{diagnostic['location']['row']}")
                else:
                    print(json.dumps(diagnostic))
                    failed = True
    web = [name for name in paths if name.endswith((".js", ".mjs", ".cjs", ".ts", ".vue"))]
    if web:
        result = command(["node", root / "tools/lint/node_modules/eslint/bin/eslint.js", "--no-config-lookup", "--no-inline-config", "--config", root / "eslint.config.mjs", "--", *web], root)
        failed |= result.returncode != 0
    shell = []
    for name in paths:
        with (root / name).open("rb") as source:
            header = source.read(64)
        if name.endswith(".sh") or header.startswith((b"#!/bin/bash", b"#!/usr/bin/env bash", b"#!/bin/sh")):
            shell.append(name)
    for name in shell:
        result = command([root / ".cache/lint-tools/shellcheck", "--norc", "--format=json1", "--", name], root, capture=True, env=os.environ | {"SHELLCHECK_OPTS": ""})
        if result.returncode not in (0, 1):
            print(result.stderr)
            failed = True
            continue
        for diagnostic in json.loads(result.stdout)["comments"]:
            if necessary_source(diagnostic, name, root, policy["shell_dynamic_environment"]):
                print(f"NECESSARY_DYNAMIC_SOURCE {name}:{diagnostic['line']}")
                continue
            print(json.dumps(diagnostic))
            failed |= diagnostic["level"] in ("error", "warning")
    workflows = [name for name in paths if name.startswith(".github/workflows/") and name.endswith((".yaml", ".yml"))]
    if workflows:
        argv = [root / ".cache/lint-tools/actionlint", "-shellcheck", root / ".cache/lint-tools/shellcheck", "-pyflakes=", *workflows]
        report = command(argv, root, capture=True, env=os.environ | {"SHELLCHECK_OPTS": "--severity=info"})
        print("ACTIONLINT_ALL_LEVELS_REPORT", report.stdout, report.stderr)
        result = command(argv, root, env=os.environ | {"SHELLCHECK_OPTS": "--severity=warning"})
        failed |= result.returncode != 0
    if any(name.endswith((".ts", ".vue")) or name.startswith("apps/web/tsconfig") for name in paths):
        result = command(["npm", "run", "typecheck"], root / "apps/web")
        failed |= result.returncode != 0
    print(f"LINT_RESULT files={len(paths)} status={'FAIL' if failed else 'PASS'}")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--changed", action="store_true")
    parser.add_argument("--base", default="origin/main")
    args = parser.parse_args()
    failures = validate_tools()
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 2
    if not args.changed:
        return check(ROOT, inventory(ROOT))
    selected, staged, full = select_changes(ROOT, args.base)
    result = check(ROOT, inventory(ROOT) if full else selected)
    if staged:
        with tempfile.TemporaryDirectory(prefix="pageboy-lint-index-") as directory:
            snapshot = Path(directory)
            command(["git", "checkout-index", "--all", f"--prefix={snapshot}/"], ROOT).check_returncode()
            for rel in ("apps/web/node_modules", "tools/lint/node_modules", ".cache/lint-tools"):
                link = snapshot / rel
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(ROOT / rel, target_is_directory=True)
            failures = validate_tools(snapshot)
            if failures:
                print("\n".join(failures), file=sys.stderr)
                return 2
            indexed = sorted(name for name in names(git(ROOT, "ls-files", "--cached", "-z")) if eligible(name) and (snapshot / name).is_file())
            result |= check(snapshot, indexed if full else staged)
    return result


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"LINT_ERROR: {exc}")

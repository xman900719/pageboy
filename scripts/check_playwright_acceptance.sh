#!/usr/bin/env bash
# Run only from a clean, isolated checkout with npm ci and API/browser dependencies prepared.
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$repo/apps/web"
export PY_CMD="${PY_CMD:-$repo/.venv/bin/python}"
test -x "$PY_CMD"
logs=$(mktemp -d /tmp/pageboy-acceptance-check.XXXXXX)
echo "ACCEPTANCE_CHECK_DIR=$logs"
node --test acceptance/owner-checklist.test.mjs
export SHUTONG_ENV=prod
export PAGEBOY_HOME="$logs/forbidden-home"
export DATABASE_URL="sqlite+pysqlite:////$logs/forbidden.sqlite3"
export SHUTONG_STANDARDS_DIR="$logs/forbidden-standards"
export ST008_API_BASE=http://127.0.0.1:1

mode_args=()
if [[ ${ACCEPTANCE_HEADED:-0} == 1 ]]; then mode_args+=(--headed); fi
run_positive() {
  local name=$1; shift
  npm run test:acceptance -- "${mode_args[@]}" "$@" 2>&1 | tee "$logs/$name.log"
}
run_positive desktop cases/school-exam.spec.ts
run_positive ipad --ipad cases/school-exam.spec.ts
run_negative() {
  local name=$1; shift
  local rc
  set +e
  npm run test:acceptance -- "${mode_args[@]}" "$@" --negative-probe 2>&1 | tee "$logs/$name.log"
  rc=${PIPESTATUS[0]}
  set -e
  test "$rc" -ne 0
}
run_negative negative
run_negative negative-ipad --ipad

# Prove an occupied port causes a preflight stop, without stopping existing services.
"$PY_CMD" -B - "$logs" <<'PY'
import pathlib, socket, subprocess, sys
root = pathlib.Path(sys.argv[1])
with socket.socket() as s:
    s.bind(("127.0.0.1", 5173))
    s.listen(1)
    p = subprocess.run(["npm", "run", "test:acceptance"], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, timeout=30)
(root / "occupied-port.log").write_text(p.stdout)
assert p.returncode == 2 and "ACCEPTANCE_BLOCKED:" in p.stdout, p.stdout
assert "ACCEPTANCE_RUN_DIR=" not in p.stdout, p.stdout
print("ACCEPTANCE_OCCUPIED_PORT_BLOCKED")
PY

"$PY_CMD" -B - "$logs" "$(git rev-parse HEAD)" <<'PY'
import json, pathlib, re, sys
logs, sha = pathlib.Path(sys.argv[1]), sys.argv[2]
def walk(suites):
    for s in suites:
        yield from s.get("specs", [])
        yield from walk(s.get("suites", []))
for name in ("desktop", "ipad", "negative", "negative-ipad"):
    text = (logs / (name + ".log")).read_text()
    roots = re.findall(r"^ACCEPTANCE_RUN_DIR=(/tmp/pageboy-acceptance-[A-Za-z0-9]+)$", text, re.M)
    assert len(roots) == 1, (name, roots)
    root = pathlib.Path(roots[0])
    meta = json.loads((root / "run.json").read_text())
    assert meta["source_git_sha"] == sha and meta["environment"] == "test"
    ipad = name in ("ipad", "negative-ipad")
    negative = name.startswith("negative")
    assert meta["device"] == ("ipad" if ipad else "desktop")
    assert meta["negative_probe"] == negative
    exit_code = json.loads((root / "exit.json").read_text())["exit_code"]
    report = json.loads((root / "report.json").read_text())
    assert report["config"]["metadata"]["video_policy"] == ("off" if ipad else "retain-on-failure")
    errors = report.get("errors", [])
    if negative and errors:
        # Playwright maxFailures=1 emits this exact stop notification via onError.
        assert len(errors) == 1 and re.sub(r"\x1b\[[0-9;]*m", "", errors[0].get("message", "")) == "Testing stopped early after 1 maximum allowed failures.", errors
    else:
        assert not errors, (name, errors)
    specs = list(walk(report["suites"]))
    assert len(specs) == 1, (name, len(specs))
    tests = specs[0]["tests"]
    assert len(tests) == 1 and len(tests[0]["results"]) == 1
    result = tests[0]["results"][0]
    attachments = {a["name"]: a for a in result.get("attachments", [])}
    def evidence(key):
        assert key in attachments, (name, key, list(attachments))
        p = pathlib.Path(attachments[key]["path"])
        if not p.is_absolute():
            p = root / p
        assert p.is_file() and p.stat().st_size > 0, p
    evidence("trace")
    assert (root / "html" / "index.html").is_file()
    if negative:
        assert exit_code != 0 and result["status"] == "failed"
        assert "NEGATIVE_PROBE" in specs[0]["title"]
        assert "NEGATIVE_EXPECTATION_MISMATCH" in json.dumps(result.get("errors", []))
        evidence("negative-before")
        evidence("screenshot")
        assert not (root / "owner-checklist.json").exists()
        assert not (root / "owner-checklist.md").exists()
        if ipad:
            assert "video" not in attachments
        else:
            evidence("video")
        print(f"ACCEPTANCE_FAILURE_EVIDENCE_VERIFIED {name}")
    else:
        assert exit_code == 0 and result["status"] == "passed"
        for key in ("01-admin", "02-created", "03-uploaded", "04-pending", "05-unconfirmed"):
            evidence(key)
        owner = json.loads((root / "owner-checklist.json").read_text())
        assert owner["source_git_sha"] == sha and owner["owner_confirmed"] is False
        assert [i["suggested"] for i in owner["items"]] == ["pass"] * 5 + ["review"], owner
        md = (root / "owner-checklist.md").read_text()
        assert md.count("- [x] 建议通过") == 5 and md.count("- [ ] Owner 已复核本项") == 6
        assert "- [x] 通过" not in md
        print(f"OWNER_CHECKLIST_VERIFIED {root / 'owner-checklist.md'}")
    print(f"ACCEPTANCE_{name.upper()}_VERIFIED {root}")
for name in ("forbidden-home", "forbidden.sqlite3", "forbidden-standards"):
    assert not (logs / name).exists(), name
print("ACCEPTANCE_ENV_OVERRIDE_ISOLATED")
print("ACCEPTANCE_VERIFICATION_OK")
PY

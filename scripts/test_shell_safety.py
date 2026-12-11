from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PIPELINE_FILES = (
    "scripts/check_env_isolation.sh",
    "infra/setup-pageboy-home.sh",
    "infra/rollback.sh",
    "infra/reseed_prod_corpus.sh",
    "infra/provision-prod.sh",
    "infra/migrate-prod-root.sh",
)


class ShellSafety(unittest.TestCase):
    def run_shell(self, source, **values):
        with tempfile.TemporaryDirectory(prefix="pageboy-shell-synthetic-") as temporary:
            environment = {
                "PATH": "/usr/bin:/bin",
                "HOME": temporary,
                "TMPDIR": temporary,
                "PROD_USER": "shutong-prod",
                "ROOT": "/tmp/synthetic-production",
                "NEW_ROOT": "/tmp/synthetic-production",
                "PROD_HOME": "/tmp/synthetic-production",
                "dir": "/tmp/synthetic-production/release.git",
                **values,
            }
            return subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", source],
                cwd=temporary, env=environment, capture_output=True, text=True, timeout=15,
            )

    def test_pipeline_consumers_drain_output_and_preserve_producer_failure(self):
        producer = (
            "import os,sys; "
            "sys.stdout.write('user:shutong-prod:--x\\n/tmp/synthetic-production/release.git\\n'"
            "+'/tmp/synthetic-production/repo\\ndocker\\n'"
            "+'\"status\":\"ready\"\\n\"math\"\\nalive\\nready\\n'"
            "+'synthetic padding\\n'*65536); "
            "sys.stdout.flush(); sys.exit(int(os.environ['PRODUCER_STATUS']))"
        )
        checked = set()
        for name in PIPELINE_FILES:
            for line in (ROOT / name).read_text().splitlines():
                if "| grep" not in line or "| head" in line:
                    continue
                consumer = "grep" + line.rsplit("| grep", 1)[1]
                for suffix in (" || ", " && ", "; then"):
                    consumer = consumer.split(suffix, 1)[0]
                consumer = consumer.rstrip().removesuffix("\\").rstrip().removesuffix(")")
                for status in (0, 23):
                    with self.subTest(file=name, consumer=consumer, producer_status=status):
                        source = "set -o pipefail\n" + shlex.quote(sys.executable) + " -c " + shlex.quote(producer) + " | " + consumer
                        result = self.run_shell(source, PRODUCER_STATUS=str(status))
                        self.assertEqual(result.returncode, status, result.stderr)
                checked.add(name)
        self.assertEqual(checked, set(PIPELINE_FILES))

    def docker_blocks(self):
        source = (ROOT / "infra/setup-pageboy-home.sh").read_text()
        first = source.index('  if [[ -n "$active_proj" && "$active_proj" != "shutong-prod" ]]; then')
        first_end = source.index('  if [[ -z "$active_proj" ]]; then', first)
        second = source.index('  for proj in "$active_proj" infra shutong-prod; do')
        second_end = source.index('\n  done', second) + len('\n  done')
        third = source.index('  local port_cids', second_end)
        third_end = source.index('  install -d -o "$PROD_USER"', third)
        return source[first:first_end], source[second:second_end], source[third:third_end]

    def test_docker_removal_preserves_separate_ids_and_empty_lists(self):
        fake = '''
set -euo pipefail
sudo() {
  [[ "$1" == -u && "$2" == "$PROD_USER" ]] || return 99
  shift 2
  [[ "$1" == docker ]] || return 99
  shift
  case "$1" in
    ps) printf '%s' "$CONTAINER_IDS"; return "$PRODUCER_STATUS" ;;
    rm) shift; printf '<%s>\\n' "$@" ;;
    compose) return 0 ;;
    *) return 99 ;;
  esac
}
active_proj=legacy
OLD_PROD_ROOT="$TMPDIR/missing"
'''
        for index, block in enumerate(self.docker_blocks()):
            for identifiers, status in (("abc123\ndef456\n", 0), ("", 0), ("", 23)):
                with self.subTest(block=index, identifiers=identifiers, producer_status=status):
                    result = self.run_shell(
                        fake + '\nexercise() {\n' + block + '\n}\nexercise\n',
                        CONTAINER_IDS=identifiers, PRODUCER_STATUS=str(status),
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    repetitions = 3 if index == 1 else 1
                    expected = "<-f>\n<abc123>\n<def456>\n" * repetitions if identifiers else ""
                    self.assertEqual(result.stdout, expected)

    def test_quarantined_restore_refuses_before_external_commands(self):
        source = ROOT / "scripts/restore_drill.sh"
        with tempfile.TemporaryDirectory(prefix="pageboy-shell-quarantine-") as temporary:
            root = Path(temporary)
            for name in ("docker", "restic", "python3"):
                fake = root / name
                fake.write_text('#!/bin/bash\nprintf called >> "$CALLS"\nexit 99\n')
                fake.chmod(0o700)
            calls = root / "calls"
            result = subprocess.run(
                ["/bin/bash", str(source)],
                cwd=root, env={"PATH": str(root), "HOME": str(root), "CALLS": str(calls)},
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("REFUSED: R2 restore disabled", result.stderr)
            self.assertFalse(calls.exists())


if __name__ == "__main__":
    unittest.main()

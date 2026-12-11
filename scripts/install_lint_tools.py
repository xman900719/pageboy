"""Install pinned Linux x86_64 lint binaries after verifying archive hashes."""
import hashlib
import io
import json
from pathlib import Path
import platform
import tarfile
import urllib.request


def install(root):
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise SystemExit("Pinned lint binaries require Linux x86_64")
    manifest = json.loads((root / "tools/lint/binaries.json").read_text())
    destination = root / ".cache/lint-tools"
    destination.mkdir(parents=True, exist_ok=True)
    for name, record in manifest.items():
        with urllib.request.urlopen(record["url"], timeout=90) as response:
            archive = response.read()
        if hashlib.sha256(archive).hexdigest() != record["sha256"]:
            raise SystemExit(f"Archive SHA256 mismatch: {name}")
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as bundle:
            member = bundle.getmember(record["member"])
            if not member.isfile():
                raise SystemExit(f"Non-regular binary: {name}")
            binary = bundle.extractfile(member).read()
        target = destination / name
        target.write_bytes(binary)
        target.chmod(0o755)
        print(f"Installed {name} {record['version']}; archive SHA256 verified")


if __name__ == "__main__":
    install(Path(__file__).resolve().parents[1])

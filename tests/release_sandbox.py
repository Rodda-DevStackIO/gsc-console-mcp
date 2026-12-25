"""Offline release rehearsal. Run from the repo root with Python, PyYAML and Bash."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import yaml


jobs = yaml.safe_load(Path(".github/workflows/release.yml").read_text())["jobs"]
build = jobs["build"]
matrix = build["strategy"]["matrix"]["include"]
release = jobs["release"]["steps"]
download = next(s for s in release if "download-artifact" in s.get("uses", ""))
errors = []
expected = {
    "x86_64-unknown-linux-gnu": "gsc-console-mcp-linux-x64",
    "aarch64-unknown-linux-gnu": "gsc-console-mcp-linux-arm64",
    "x86_64-pc-windows-msvc": "gsc-console-mcp-windows-x64.exe",
    "x86_64-apple-darwin": "gsc-console-mcp-macos-x64",
    "aarch64-apple-darwin": "gsc-console-mcp-macos-arm64",
}
if len(matrix) != len(expected) or {m["target"]: m["artifact-name"] for m in matrix} != expected:
    errors.append("Expected Linux and macOS on x64 and ARM64, plus Windows x64")
if not any(m["target"] == "aarch64-unknown-linux-gnu" and
           m["os"] == "ubuntu-24.04-arm" for m in matrix):
    errors.append("Linux ARM64 needs a native runner")
if download["with"].get("merge-multiple") is not True:
    errors.append("download would place binaries in nested directories")
if errors:
    sys.exit("\n".join(errors))

prepare = next(s for s in build["steps"] if s.get("name") == "Prepare artifact")
validate = next(s for s in release if s.get("name") == "Verify release assets")
bash = os.getenv("BASH_EXE", "bash")
sources = Path(sys.argv[1])
readme = Path("README.md").read_text(encoding="utf-8")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    dist = root / download["with"]["path"]
    dist.mkdir()
    for row in matrix:
        name = row["artifact-name"]
        assert f"`{name}`" in readme
        binary = "gsc-console-mcp" + (".exe" if name.endswith(".exe") else "")
        dest = root / "target" / row["target"] / "release" / binary
        dest.parent.mkdir(parents=True)
        shutil.copyfile(sources / name, dest)
        command = prepare["run"]
        for key, value in row.items():
            command = command.replace("${{ matrix." + key + " }}", value)
        assert prepare["shell"] == "bash"
        subprocess.run([bash, "-eo",
                        "pipefail", "-c", command], cwd=root, check=True)
        shutil.move(root / name, dist / name)

    def verify():
        return subprocess.run([bash, "-eo", "pipefail", "-c", validate["run"]],
                              cwd=root, capture_output=True, text=True)

    arm = dist / "gsc-console-mcp-linux-arm64"
    arm.rename(root / "saved")
    assert verify().returncode, "accepted missing ARM64 binary"
    arm.touch()
    assert verify().returncode, "accepted empty ARM64 binary"
    shutil.copyfile(dist / "gsc-console-mcp-linux-x64", arm)
    assert verify().returncode, "accepted x64 as ARM64"
    arm.unlink()
    (root / "saved").rename(arm)
    result = verify()
    assert result.returncode == 0, result.stdout + result.stderr
    sums = (dist / "SHA256SUMS").read_text().splitlines()
    assert sorted(sums) == sorted(
        hashlib.sha256(p.read_bytes()).hexdigest() + " *" + p.name
        for p in sources.glob("gsc-console-mcp-*")
    )
    # Exercise the actual publishing step with a local stand-in for GitHub.
    capture = r'''
    GITHUB_REF_NAME=v0.1.1
    GH_REPO=example/repo
    gh() {
      if [[ $1 == api ]]; then
        printf 'HTTP/2.0 %s Test\r\n\r\n' "$STATUS"
        cat response.tsv
        [[ $STATUS == 200 ]]
      else
        printf '%s\n' "$*" >> writes
      fi
    }
    '''
    hashes = {p.name: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
              for p in dist.iterdir()}

    def publish(status, assets, success=True):
        (root / "response.tsv").write_bytes("".join(
            f"{name}\t{digest}\n" for name, digest in assets.items()
        ).encode())
        writes = root / "writes"
        writes.write_text("")
        result = subprocess.run(
            [bash, "-eo", "pipefail", "-c", capture + release[-1]["run"]],
            cwd=root, env={**os.environ, "STATUS": str(status)}, capture_output=True, text=True,
        )
        assert (result.returncode == 0) == success, result.stderr
        return writes.read_text().splitlines()

    assert publish(200, hashes) == [], "matching release must not be recreated"
    create, = publish(404, {})
    args = create.split()
    assert args[:5] == ["release", "create", "v0.1.1", "--verify-tag", "--generate-notes"]
    assert sorted(args[5:]) == sorted("dist/" + name for name in hashes)
    partial = hashes.copy()
    del partial[arm.name]
    assert publish(200, partial) == [f"release upload v0.1.1 dist/{arm.name}"]
    for bad in ("sha256:" + "0" * 64, ""):
        assert publish(200, {**partial, "SHA256SUMS": bad}, success=False) == []
    for status in (403, 500):
        assert publish(status, {}, success=False) == []
    print("Packaging, checksums, create, resume, no-op and safe failure cases passed.")

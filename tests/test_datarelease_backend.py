import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

datarelease = pytest.importorskip("datarelease")

from datarelease import archives  # noqa: E402
from datarelease.release import package, sha256  # noqa: E402

from pixiu import datarelease as backend  # noqa: E402


class FakeStore:
    """The PixiuStore surface the backend uses: ls, upload, download (one bucket in memory)."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def ls(self, prefix):
        prefix = prefix.strip("/") + "/"
        names = [k[len(prefix):] for k in self.objects if k.startswith(prefix)]
        if not names:
            raise RuntimeError(f"Could not list objects {prefix!r}: FileNotFoundError: bucket/{prefix}")
        return sorted({n.split("/")[0] for n in names if "/" in n}), sorted(n for n in names if "/" not in n)

    def upload(self, local_path, key):
        self.objects[key] = Path(local_path).read_bytes()

    def download(self, *, key, local_path):
        Path(local_path).write_bytes(self.objects[key])
        return Path(local_path)


@pytest.fixture
def store(monkeypatch):
    s = FakeStore()
    monkeypatch.setattr(backend, "STORE", lambda alias: s)
    return s


@pytest.fixture
def release_zip(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "data/obs").mkdir(parents=True)
    (root / "data/obs/a.csv").write_text("x\n1\n")
    (root / "datasets.toml").write_text(
        'schema = 1\n[releases.demo]\nversion = "v1-provisional"\ntitle = "Demo"\ndescription = "d"\nlicense = "CC0-1.0"\n'
        'archive = "pixiu"\ncreators = [{ name = "Doe, Jane" }]\n[data.obs]\npath = "data/obs"\nrelease = "demo"\n')
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    monkeypatch.chdir(root)
    z = package(root, "demo", released=dt.date(2026, 1, 2)).zip
    return z


ENV = {"DATARELEASE_PIXIU": "grow:data/releases"}


def test_publish_then_resolve(store, release_zip, tmp_path):
    arch = backend.archive(ENV, sandbox=False)
    assert arch.public is False and arch.name == "pixiu"
    rec = arch.publish(release_zip, {}, None, final=True)
    assert rec.record == "grow/data/releases/demo-v1-provisional.zip" and rec.doi is None and not rec.draft
    assert set(store.objects) == {"data/releases/demo-v1-provisional.zip", "data/releases/demo-v1-provisional.release.json"}
    side = json.loads(store.objects["data/releases/demo-v1-provisional.release.json"])
    assert side["sha256"] == sha256(release_zip) and side["release"]["name"] == "demo"
    [rf] = arch.resolve(rec.record)
    assert rf.name == "demo-v1-provisional.zip" and rf.checksum == f"sha256:{sha256(release_zip)}"
    assert [r.name for r in arch.resolve("grow/data/releases/")] == ["demo-v1-provisional.zip"]
    out = arch.download(rf, tmp_path / "dl/demo.zip")
    assert sha256(out) == sha256(release_zip)


def test_never_replaced(store, release_zip):
    arch = backend.archive(ENV, sandbox=False)
    arch.publish(release_zip, {}, None, final=True)
    arch.publish(release_zip, {}, None, final=True)  # same bytes: nothing happens
    (release_zip.parents[1] / "data/obs/a.csv").write_text("x\n2\n")
    package(release_zip.parents[1], "demo", released=dt.date(2026, 1, 2))
    with pytest.raises(FileExistsError):
        backend.PixiuArchive(ENV).publish(release_zip, {}, None, final=True)


def test_publish_needs_location(store, release_zip):
    with pytest.raises(ValueError, match="DATARELEASE_PIXIU"):
        backend.archive({}, sandbox=False).publish(release_zip, {}, None, final=True)


def test_resolve_plain_file(store, tmp_path):
    store.objects["data/raw/borders.geojson"] = b"{}"
    [rf] = backend.archive({}, sandbox=False).resolve("grow/data/raw/borders.geojson")
    assert rf.name == "borders.geojson" and rf.checksum is None


def test_entry_point_found():
    assert isinstance(archives.get_archive("pixiu", ENV), backend.PixiuArchive)

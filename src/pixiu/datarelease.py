"""Pixiu as a datarelease archive (``pip install "pixiu-wrapper[datarelease]"``; registered under the entry-point group
``datarelease.archives`` as ``pixiu``).

Publishing puts a release under ``DATARELEASE_PIXIU=<bucket alias>:<prefix>`` (the alias from ``~/.pixiu/config.toml``) as two objects:
``<prefix>/<release>-<version>.zip`` and ``<prefix>/<release>-<version>.release.json`` (the zip's sha256 and its RELEASE.json), the
sidecar written after the zip. A release there is never replaced: the same bytes again do nothing, other bytes are refused.
Provisional releases are allowed (Pixiu is not a public archive).

Sources are ``pixiu:<alias>/<prefix>/<file>`` (one file: a release zip, checked against its sidecar, or any other object) or
``pixiu:<alias>/<prefix>/`` (every release there).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from datarelease.archives import PublishedRecord, RemoteFile, verify
from datarelease.release import read_release_json, sha256

SIDECAR = ".release.json"
URL = "pixiu://"


def _store(alias: str) -> Any:
    from pixiu import PixiuStore

    return PixiuStore(alias)


#: Factory of stores by bucket alias (replaced in tests).
STORE = _store


def _files(store: Any, prefix: str) -> list[str]:
    try:
        return store.ls(prefix)[1]
    except Exception as exc:  # the wrapper raises on a prefix that does not exist yet: nothing is there
        if isinstance(exc, FileNotFoundError) or "FileNotFoundError" in str(exc):
            return []
        raise


def _read_json(store: Any, key: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "sidecar.json"
        store.download(key=key, local_path=p)
        return json.loads(p.read_text())


def _split(location: str) -> tuple[str, str]:
    """``"grow/data/releases/x.zip"`` → ``("grow", "data/releases/x.zip")``."""
    alias, sep, key = location.partition("/")
    if not alias or not sep:
        raise ValueError(f"pixiu:{location}: expected pixiu:<bucket alias>/<prefix>/<file> or pixiu:<bucket alias>/<prefix>/")
    return alias, key


class PixiuArchive:
    name = "pixiu"
    public = False
    required_metadata: tuple[str, ...] = ()

    def __init__(self, env: dict[str, str], sandbox: bool = False):
        self.spec = env.get("DATARELEASE_PIXIU")

    def _target(self) -> tuple[str, str]:
        alias, sep, prefix = (self.spec or "").partition(":")
        if not sep or not alias or not prefix.strip("/"):
            raise ValueError("set DATARELEASE_PIXIU=<bucket alias>:<prefix> (e.g. grow:data/releases) in .env or the environment")
        return alias, prefix.strip("/")

    def publish(self, zip_path: Path, meta: dict, previous=None, *, final: bool) -> PublishedRecord:
        zip_path = Path(zip_path)
        rel, digest = read_release_json(zip_path), sha256(zip_path)
        fname = f"{rel['name']}-{rel['version']}.zip"
        if zip_path.name != fname:
            raise ValueError(f"{zip_path.name}: a release zip is named <release>-<version>.zip ({fname})")
        alias, prefix = self._target()
        store = STORE(alias)
        key, side_key = f"{prefix}/{fname}", f"{prefix}/{fname.removesuffix('.zip')}{SIDECAR}"
        record = f"{alias}/{key}"
        if fname.removesuffix(".zip") + SIDECAR in _files(store, prefix):
            there = _read_json(store, side_key)["sha256"]
            if there != digest:
                raise FileExistsError(f"pixiu:{record} holds other bytes (sha256 {there[:12]}, this zip {digest[:12]}): a release is never "
                                      "replaced; bump the version")
        else:
            store.upload(zip_path, key)
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "sidecar.json"
                p.write_text(json.dumps({"sha256": digest, "release": rel}, indent=2, ensure_ascii=False) + "\n")
                store.upload(p, side_key)
        return PublishedRecord(record=record, doi=None, url=f"{URL}{record}", draft=False)

    def resolve(self, location: str) -> list[RemoteFile]:
        alias, key = _split(location)
        store = STORE(alias)
        if key.endswith("/") or not key:
            prefix = key.strip("/")
            sides = [f for f in _files(store, prefix) if f.endswith(SIDECAR)]
            out = []
            for s in sorted(sides):
                side = _read_json(store, f"{prefix}/{s}")
                fname = s.removesuffix(SIDECAR) + ".zip"
                out.append(RemoteFile(fname, f"{URL}{alias}/{prefix}/{fname}", None, f"sha256:{side['sha256']}"))
            return out
        prefix, _, fname = key.rpartition("/")
        present = _files(store, prefix)
        if fname not in present:
            raise FileNotFoundError(f"pixiu:{location}: no such object")
        checksum = None
        if fname.endswith(".zip") and fname.removesuffix(".zip") + SIDECAR in present:
            checksum = "sha256:" + _read_json(store, f"{prefix}/{fname.removesuffix('.zip')}{SIDECAR}")["sha256"]
        return [RemoteFile(fname, f"{URL}{alias}/{key}", None, checksum)]

    def download(self, remote: RemoteFile, dest: Path) -> Path:
        alias, key = _split(remote.url.removeprefix(URL))
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        try:
            STORE(alias).download(key=key, local_path=part)
            verify(part, remote.checksum)
            os.replace(part, dest)
        finally:
            if part.exists():
                part.unlink()
        return dest


def archive(env: dict[str, str], sandbox: bool = False) -> PixiuArchive:
    """The ``datarelease.archives`` entry point."""
    return PixiuArchive(env, sandbox=sandbox)

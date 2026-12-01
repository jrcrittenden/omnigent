"""Tests for the RunAs runner bootstrap's payload handling."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from omnigent.runner._run_as_entry import (
    RunAsPayloadError,
    build_exec_env,
    parse_payload,
    remap_path,
)


def test_parse_payload_accepts_env_and_files() -> None:
    env, files, daemon_home = parse_payload(
        json.dumps({"env": {"A": "1"}, "files": {"F": "x"}, "daemon_home": "/Users/d"}).encode()
    )
    assert env == {"A": "1"}
    assert files == {"F": "x"}
    assert daemon_home == "/Users/d"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]",
        b'{"files": {}}',
        b'{"env": {"A": 1}}',
        b'{"env": {}, "files": []}',
        b'{"env": {}, "daemon_home": 1}',
    ],
)
def test_parse_payload_rejects_malformed(raw: bytes) -> None:
    with pytest.raises(RunAsPayloadError):
        parse_payload(raw)


def test_build_exec_env_uses_target_identity_and_private_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)
    env = build_exec_env(
        {"HOME": "/Users/daemon", "RUNNER_SERVER_URL": "http://x"},
        {"OMNIGENT_INFERENCE_CONFIG": '{"a": 1}'},
        {"HOME": "/Users/svc", "USER": "svc", "PATH": "/usr/bin"},
    )
    assert env["HOME"] == "/Users/svc"
    assert env["USER"] == "svc"
    assert env["PATH"] == "/usr/bin"
    assert env["RUNNER_SERVER_URL"] == "http://x"
    written = Path(env["OMNIGENT_INFERENCE_CONFIG"])
    assert written.parent == tmp_path
    assert written.read_text() == '{"a": 1}'
    assert stat.S_IMODE(written.stat().st_mode) == 0o600


def test_bootstrap_reports_bad_payload_and_exits_nonzero() -> None:
    result = subprocess.run(
        [sys.executable, "-P", "-m", "omnigent.runner._run_as_entry"],
        input=b"not json",
        capture_output=True,
        env={**os.environ},
        timeout=60,
        check=False,
    )
    assert result.returncode == 2
    assert b"run-as bootstrap failed" in result.stderr


def test_remap_path_shares_daemon_dirs_before_target_dirs(tmp_path: Path) -> None:
    daemon, target = tmp_path / "daemon", tmp_path / "svc"
    for home in (daemon, target):
        (home / ".local" / "bin").mkdir(parents=True)
    (daemon / ".bun" / "bin").mkdir(parents=True)
    path = os.pathsep.join(
        [
            str(daemon / ".local" / "bin"),
            str(daemon / ".bun" / "bin"),
            str(daemon / "gone"),
            "/usr/bin",
        ]
    )
    assert remap_path(path, str(daemon), str(target)) == os.pathsep.join(
        [
            str(daemon / ".local" / "bin"),
            str(target / ".local" / "bin"),
            str(daemon / ".bun" / "bin"),
            "/usr/bin",
        ]
    )


def test_remap_path_drops_daemon_dirs_the_target_cannot_search(tmp_path: Path) -> None:
    daemon, target = tmp_path / "daemon", tmp_path / "svc"
    (daemon / "bin").mkdir(parents=True)
    (target / "bin").mkdir(parents=True)
    (daemon / "bin").chmod(0o600)
    try:
        assert remap_path(f"{daemon}/bin:/usr/bin", str(daemon), str(target)) == (
            f"{target}/bin:/usr/bin"
        )
    finally:
        (daemon / "bin").chmod(0o700)


def test_build_exec_env_remaps_payload_path_onto_target_home(tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    env = build_exec_env(
        {"PATH": "/Users/daemon/bin:/usr/bin"},
        {},
        {"HOME": str(tmp_path), "PATH": "/sudo/secure"},
        "/Users/daemon",
    )
    # /Users/daemon/bin does not exist here, so only the target's dir remains.
    assert env["PATH"] == os.pathsep.join([str(tmp_path / "bin"), "/usr/bin"])

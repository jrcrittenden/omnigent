"""Tests for host RunAs policy, sudo argv, env sanitization and spool logs."""

from __future__ import annotations

import os
import pwd
import sys
from pathlib import Path

import pytest

from omnigent.host.run_as import (
    RUN_AS_BOOTSTRAP_MODULE,
    RunAsConfig,
    RunAsConfigError,
    RunAsRefused,
    open_spool_log,
    parse_run_as_map,
    runner_env_for_target,
    sudo_argv,
)
from omnigent.process_logging import LOG_TTY_FD_ENV_VAR
from omnigent.runner.identity import RUNNER_PRIVILEGE_HOP_ENV_VAR

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="RunAs is POSIX-only")


def _config(
    *,
    tmp_path: Path,
    default: str | None = None,
    allowed: set[str] | None = None,
    workspace_map: str = "",
) -> RunAsConfig:
    parsed = parse_run_as_map(workspace_map)
    users = {user for _, user in parsed} | ({default} if default else set())
    return RunAsConfig(
        workspace_map=parsed,
        default_user=default,
        allowed_users=frozenset(users if allowed is None else allowed),
        python="/usr/bin/python3",
        spool_root=tmp_path,
    )


def _other_existing_user() -> str:
    """Return a non-root account that exists and is not the test runner."""
    for entry in pwd.getpwall():
        if entry.pw_uid not in (0, os.geteuid()) and entry.pw_name.isidentifier():
            return entry.pw_name
    pytest.skip("no second non-root account on this machine")


def test_from_env_is_disabled_without_configuration() -> None:
    assert RunAsConfig.from_env({}) is None


def test_from_env_allowlist_defaults_to_map_and_default_users() -> None:
    config = RunAsConfig.from_env(
        {"OMNIGENT_HOST_RUN_AS": "svc-a", "OMNIGENT_HOST_RUN_AS_MAP": "/srv/b=svc-b"}
    )
    assert config is not None
    assert config.default_user == "svc-a"
    assert config.allowed_users == frozenset({"svc-a", "svc-b"})
    assert config.python == sys.executable


def test_from_env_reads_allowlist_python_and_spool() -> None:
    config = RunAsConfig.from_env(
        {
            "OMNIGENT_HOST_RUN_AS_USERS": " svc-a, svc-b ,",
            "OMNIGENT_HOST_RUN_AS_MAP": "/srv/a=svc-a",
            "OMNIGENT_HOST_RUN_AS_PYTHON": "/opt/py",
            "OMNIGENT_HOST_RUN_AS_SPOOL": "/srv/spool",
        }
    )
    assert config is not None
    assert config.default_user is None
    assert config.allowed_users == frozenset({"svc-a", "svc-b"})
    assert config.python == "/opt/py"
    assert config.spool_root == Path("/srv/spool")


def test_from_env_refuses_map_user_outside_explicit_allowlist() -> None:
    with pytest.raises(RunAsConfigError, match="svc-b"):
        RunAsConfig.from_env(
            {"OMNIGENT_HOST_RUN_AS_USERS": "svc-a", "OMNIGENT_HOST_RUN_AS_MAP": "/srv/b=svc-b"}
        )


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("/srv/a", "must be <path>=<user>"),
        ("/srv/a=", "must be <path>=<user>"),
        ("relative/a=svc", "must be absolute"),
        ("/srv/a=svc-a,/srv/a/=svc-b", "two users"),
    ],
)
def test_parse_run_as_map_rejects_malformed_entries(raw: str, message: str) -> None:
    with pytest.raises(RunAsConfigError, match=message):
        parse_run_as_map(raw)


def test_user_for_workspace_prefers_longest_component_prefix(tmp_path: Path) -> None:
    (tmp_path / "proj" / "api").mkdir(parents=True)
    (tmp_path / "projX").mkdir()
    config = _config(
        tmp_path=tmp_path,
        default="svc-default",
        workspace_map=f"{tmp_path}/proj=svc-proj, {tmp_path}/proj/api=svc-api",
    )
    assert config.user_for_workspace(tmp_path / "proj" / "api" / "src") == "svc-api"
    assert config.user_for_workspace(tmp_path / "proj") == "svc-proj"
    # Component match: /proj must not claim /projX.
    assert config.user_for_workspace(tmp_path / "projX") == "svc-default"


def test_user_for_workspace_follows_symlinks_before_matching(tmp_path: Path) -> None:
    (tmp_path / "mapped").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "mapped" / "escape").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "alias").symlink_to(tmp_path / "mapped")
    config = _config(tmp_path=tmp_path, workspace_map=f"{tmp_path}/mapped=svc-m")
    assert config.user_for_workspace(tmp_path / "mapped" / "escape") is None
    assert config.user_for_workspace(tmp_path / "alias") == "svc-m"


def test_resolve_user_refuses_unlisted_user(tmp_path: Path) -> None:
    config = _config(tmp_path=tmp_path, default="svc-b", allowed={"svc-a"})
    with pytest.raises(RunAsRefused, match="not allowed"):
        config.resolve_user(tmp_path)


def test_resolve_user_refuses_missing_account(tmp_path: Path) -> None:
    config = _config(tmp_path=tmp_path, default="no-such-omnigent-user")
    with pytest.raises(RunAsRefused, match="does not exist"):
        config.resolve_user(tmp_path)


def test_resolve_user_refuses_root(tmp_path: Path) -> None:
    config = _config(tmp_path=tmp_path, default=pwd.getpwuid(0).pw_name)
    with pytest.raises(RunAsRefused, match="root"):
        config.resolve_user(tmp_path)


def test_resolve_user_same_account_needs_no_hop(tmp_path: Path) -> None:
    config = _config(tmp_path=tmp_path, default=pwd.getpwuid(os.geteuid()).pw_name)
    assert config.resolve_user(tmp_path) is None


def test_resolve_user_maps_workspace_to_other_account(tmp_path: Path) -> None:
    other = _other_existing_user()
    (tmp_path / "proj").mkdir()
    config = _config(tmp_path=tmp_path, workspace_map=f"{tmp_path}/proj={other}")
    assert config.resolve_user(tmp_path / "proj") == other
    assert config.resolve_user(tmp_path) is None


def test_sudo_argv_is_the_fixed_sudoers_command() -> None:
    assert sudo_argv("svc-a", "/opt/py") == [
        "/usr/bin/sudo",
        "-n",
        "-H",
        "-u",
        "svc-a",
        "--",
        "/opt/py",
        "-P",
        "-m",
        RUN_AS_BOOTSTRAP_MODULE,
    ]


def test_runner_env_for_target_strips_daemon_identity_and_home_paths() -> None:
    env = {
        "HOME": "/Users/daemon",
        "USER": "daemon",
        "TMPDIR": "/var/folders/xy/T/",
        LOG_TTY_FD_ENV_VAR: "7",
        "PATH": "/Users/daemon/.local/bin:/usr/local/bin:/usr/bin",
        "CODEX_HOME": "/Users/daemon/.codex",
        "OMNIGENT_RUNNER_WORKSPACE": "/Users/daemon/proj",
        "ANTHROPIC_API_KEY": "sk-x",
        "OTHER_HOME_PREFIX": "/Users/daemonic/x",
    }
    result = runner_env_for_target(
        env, daemon_home="/Users/daemon", keep=frozenset({"OMNIGENT_RUNNER_WORKSPACE"})
    )
    assert result == {
        "PATH": "/Users/daemon/.local/bin:/usr/local/bin:/usr/bin",
        "OMNIGENT_RUNNER_WORKSPACE": "/Users/daemon/proj",
        "ANTHROPIC_API_KEY": "sk-x",
        "OTHER_HOME_PREFIX": "/Users/daemonic/x",
        RUNNER_PRIVILEGE_HOP_ENV_VAR: "1",
    }


def test_open_spool_log_creates_private_listing_and_appendable_log(tmp_path: Path) -> None:
    spool = tmp_path / "spool"
    log_path, handle = open_spool_log(spool, "runner-conv-")
    with handle:
        handle.write(b"hello\n")
    assert (spool.stat().st_mode & 0o7777) == 0o711
    assert (log_path.parent.stat().st_mode & 0o7777) == 0o1733
    assert (log_path.stat().st_mode & 0o777) == 0o622
    assert log_path.read_bytes() == b"hello\n"


def test_open_spool_log_refuses_symlinked_spool(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(OSError, match="must be a directory"):
        open_spool_log(link, "runner-")

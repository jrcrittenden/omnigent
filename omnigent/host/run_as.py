"""Host RunAs: launch session runners as a different OS user via ``sudo -u``.

The host daemon stays the same user; each runner it launches can run as an
allowlisted target account. The daemon runs::

    sudo -n -H -u <user> -- <python> -P -m omnigent.runner._run_as_entry

and writes the runner environment to its stdin (see
:mod:`omnigent.runner._run_as_entry`), so the operator's sudoers rule names a
single fixed command and secrets never appear in ``argv``.

Configuration is host-owned (environment of the host daemon):

* ``OMNIGENT_HOST_RUN_AS_MAP`` — comma-separated ``<path>=<user>`` entries. A
  runner whose resolved workspace is at or under ``<path>`` runs as ``<user>``;
  the longest matching path wins. Projects pick a user through their default
  workspace.
* ``OMNIGENT_HOST_RUN_AS`` — user for workspaces no map entry matches; unset
  keeps those runners on the daemon user.
* ``OMNIGENT_HOST_RUN_AS_USERS`` — optional comma-separated allowlist. When
  unset, it is the map's users plus ``OMNIGENT_HOST_RUN_AS``.
* ``OMNIGENT_HOST_RUN_AS_PYTHON`` — interpreter the target user can execute;
  defaults to the daemon's own ``sys.executable``.
* ``OMNIGENT_HOST_RUN_AS_SPOOL`` — directory for per-launch logs and markers
  the target user can write; defaults to ``/var/tmp/omnigent-run-as-<uid>``.
"""

from __future__ import annotations

import os
import pwd
import stat
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from omnigent.process_logging import LOG_TO_STDERR_ENV_VAR, LOG_TTY_FD_ENV_VAR
from omnigent.runner.identity import RUNNER_PRIVILEGE_HOP_ENV_VAR

RUN_AS_USER_ENV_VAR = "OMNIGENT_HOST_RUN_AS"
RUN_AS_MAP_ENV_VAR = "OMNIGENT_HOST_RUN_AS_MAP"
RUN_AS_ALLOWED_USERS_ENV_VAR = "OMNIGENT_HOST_RUN_AS_USERS"
RUN_AS_PYTHON_ENV_VAR = "OMNIGENT_HOST_RUN_AS_PYTHON"
RUN_AS_SPOOL_ENV_VAR = "OMNIGENT_HOST_RUN_AS_SPOOL"
RUN_AS_BOOTSTRAP_MODULE = "omnigent.runner._run_as_entry"
SUDO_EXECUTABLE = "/usr/bin/sudo"
# Environment for the sudo process itself; the runner's env travels on stdin.
SUDO_PROCESS_ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C.UTF-8"}

# Daemon-user identity and session-bus vars that must not describe the target.
_DAEMON_IDENTITY_VARS = frozenset(
    {
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "MAIL",
        "TMPDIR",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        LOG_TO_STDERR_ENV_VAR,
        LOG_TTY_FD_ENV_VAR,
    }
)


class RunAsRefused(ValueError):
    """A RunAs launch was refused by host policy or OS account checks."""


class RunAsConfigError(ValueError):
    """The host's RunAs environment configuration is malformed."""


def _resolve_dir(path: str | Path) -> Path:
    """Resolve symlinks (``/tmp`` → ``/private/tmp``) without requiring existence."""
    return Path(os.path.realpath(os.path.expanduser(path)))


def parse_run_as_map(raw: str) -> tuple[tuple[Path, str], ...]:
    """Parse ``OMNIGENT_HOST_RUN_AS_MAP`` into resolved ``(path, user)`` pairs.

    :param raw: e.g. ``"/srv/projA=svc-a, ~svc/work=svc"``.
    :returns: Pairs ordered longest path first, so the first match wins.
    :raises RunAsConfigError: On an entry without ``=``, a relative path, an
        empty user, or the same path mapped twice.
    """
    pairs: dict[Path, str] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        path_text, sep, user = entry.rpartition("=")
        path_text, user = path_text.strip(), user.strip()
        if not sep or not path_text or not user:
            raise RunAsConfigError(f"{RUN_AS_MAP_ENV_VAR} entry {entry!r} must be <path>=<user>")
        if not os.path.isabs(os.path.expanduser(path_text)):
            raise RunAsConfigError(f"{RUN_AS_MAP_ENV_VAR} path {path_text!r} must be absolute")
        path = _resolve_dir(path_text)
        if path in pairs and pairs[path] != user:
            raise RunAsConfigError(f"{RUN_AS_MAP_ENV_VAR} maps {str(path)!r} to two users")
        pairs[path] = user
    return tuple(sorted(pairs.items(), key=lambda pair: len(pair[0].parts), reverse=True))


@dataclass(frozen=True)
class RunAsConfig:
    """Host-owned RunAs policy.

    :param workspace_map: ``(resolved path, user)`` pairs, longest path first.
    :param default_user: User for workspaces no map entry matches, e.g.
        ``"svc-agent"``; ``None`` keeps those on the daemon user.
    :param allowed_users: Users a launch may target.
    :param python: Interpreter path the target user can execute.
    :param spool_root: Directory for per-launch logs and connect markers.
    """

    workspace_map: tuple[tuple[Path, str], ...]
    default_user: str | None
    allowed_users: frozenset[str]
    python: str
    spool_root: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RunAsConfig | None:
        """Read RunAs policy from the daemon environment.

        :param env: Daemon environment, e.g. ``os.environ``.
        :returns: The policy, or ``None`` when RunAs is not configured.
        :raises RunAsConfigError: If the map is malformed or names a user
            outside an explicit allowlist.
        """
        workspace_map = parse_run_as_map(env.get(RUN_AS_MAP_ENV_VAR, ""))
        default_user = env.get(RUN_AS_USER_ENV_VAR, "").strip() or None
        allowed = frozenset(
            name.strip()
            for name in env.get(RUN_AS_ALLOWED_USERS_ENV_VAR, "").split(",")
            if name.strip()
        )
        configured = {user for _, user in workspace_map}
        if default_user is not None:
            configured.add(default_user)
        if not configured and not allowed:
            return None
        if allowed:
            outside = sorted(configured - allowed)
            if outside:
                raise RunAsConfigError(
                    f"run-as users {outside} are not in {RUN_AS_ALLOWED_USERS_ENV_VAR}"
                )
        else:
            allowed = frozenset(configured)
        spool = env.get(RUN_AS_SPOOL_ENV_VAR, "").strip()
        return cls(
            workspace_map=workspace_map,
            default_user=default_user,
            allowed_users=allowed,
            python=env.get(RUN_AS_PYTHON_ENV_VAR, "").strip() or sys.executable,
            spool_root=Path(spool) if spool else Path(f"/var/tmp/omnigent-run-as-{os.geteuid()}"),
        )

    def user_for_workspace(self, workspace: str | Path) -> str | None:
        """Return the configured user for *workspace*, before account checks.

        :param workspace: Session workspace, e.g. ``"/srv/projA/api"``.
        :returns: The longest-prefix map user, else the default user, else
            ``None``.
        """
        resolved = _resolve_dir(workspace)
        for path, user in self.workspace_map:
            if resolved == path or path in resolved.parents:
                return user
        return self.default_user

    def resolve_user(self, workspace: str | Path) -> str | None:
        """Return the OS user a runner for *workspace* runs as.

        :param workspace: Session workspace, e.g. ``"/srv/projA/api"``.
        :returns: Target user name, or ``None`` to launch as the daemon user.
        :raises RunAsRefused: If the user is not allowlisted, does not exist,
            or is root.
        """
        user = self.user_for_workspace(workspace)
        if user is None:
            return None
        if user not in self.allowed_users:
            raise RunAsRefused(f"run-as user {user!r} is not allowed on this host")
        try:
            entry = pwd.getpwnam(user)
        except KeyError as exc:
            raise RunAsRefused(f"run-as user {user!r} does not exist on this host") from exc
        if entry.pw_uid == 0:
            raise RunAsRefused("run-as user must not be root")
        if entry.pw_uid == os.geteuid():
            # Same account: no hop needed, keep the normal (zygote) launch path.
            return None
        return user


def sudo_argv(user: str, python: str) -> list[str]:
    """Return the fixed command an operator's sudoers rule must permit.

    :param user: Target OS user, e.g. ``"svc-agent"``.
    :param python: Interpreter path, e.g. ``"/opt/omnigent/.venv/bin/python"``.
    :returns: The argv for :class:`subprocess.Popen`.
    """
    return [
        SUDO_EXECUTABLE,
        "-n",
        "-H",
        "-u",
        user,
        "--",
        python,
        "-P",
        "-m",
        RUN_AS_BOOTSTRAP_MODULE,
    ]


def runner_env_for_target(
    env: Mapping[str, str],
    *,
    daemon_home: str,
    keep: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Strip daemon-user identity and home-relative paths from a runner env.

    PATH passes through unchanged; the bootstrap keeps its usable daemon-home
    entries and adds the target-home equivalents. Other values that point inside the daemon's home
    (config dirs, caches) are dropped so the target's tools use their defaults.

    :param env: Runner environment built for a same-user launch.
    :param daemon_home: The daemon user's home, e.g. ``"/Users/alice"``.
    :param keep: Names kept even when they reference the daemon home, e.g.
        the workspace path.
    :returns: Environment to send to the target user's bootstrap.
    """
    home = daemon_home.rstrip("/")

    def _inside_home(value: str) -> bool:
        return bool(home) and (value == home or f"{home}/" in value)

    result: dict[str, str] = {}
    for key, value in env.items():
        if key in _DAEMON_IDENTITY_VARS:
            continue
        if key != "PATH" and key not in keep and _inside_home(value):
            continue
        result[key] = value
    result[RUNNER_PRIVILEGE_HOP_ENV_VAR] = "1"
    return result


def open_spool_log(spool_root: Path, prefix: str) -> tuple[Path, BinaryIO]:
    """Create a per-launch directory and log the target user can write.

    The spool root is ``0711`` (no listing); each launch directory is ``1733``
    so the runner can create its connect markers without reading or removing
    other launches' files. The log is pre-created ``0622`` for append.

    :param spool_root: RunAs spool directory.
    :param prefix: Launch directory name prefix, e.g. ``"runner-conv_ab12-"``.
    :returns: ``(log_path, binary_append_handle)``.
    :raises OSError: If the spool root is not a directory owned by this user.
    """
    spool_root.mkdir(mode=0o711, parents=True, exist_ok=True)
    info = os.lstat(spool_root)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise OSError(f"run-as spool {spool_root} must be a directory owned by this user")
    os.chmod(spool_root, 0o711)
    launch_dir = Path(tempfile.mkdtemp(prefix=prefix, dir=spool_root))
    os.chmod(launch_dir, 0o1733)
    log_path = launch_dir / "runner.log"
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o622)
    os.fchmod(fd, 0o622)
    return log_path, os.fdopen(fd, "ab", buffering=0)

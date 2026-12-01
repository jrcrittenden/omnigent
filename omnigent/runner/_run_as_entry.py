"""Bootstrap for a runner the host launched as another OS user (host RunAs).

The host daemon runs ``sudo -n -H -u <user> -- <python> -P -m
omnigent.runner._run_as_entry`` and writes a JSON payload to this process's
stdin. sudo resets the environment, and the payload carries the runner wiring
(binding token, server URL, …) without exposing it in ``argv``. The payload is::

    {"env": {...}, "files": {"ENV_NAME": "file contents", ...}, "daemon_home": "/Users/x"}

``files`` entries are materialized as private (0600) files owned by the target
user, and each named env var is pointed at its file — used for host-private
files such as the session inference config. ``PATH`` entries inside
``daemon_home`` stay when this user can use them, so agent CLIs installed by the
daemon user (e.g. ``~/.local/bin/claude``) are shared; the matching dirs in this
user's home follow and only fill gaps. This module then execs the real runner.


Keep imports minimal: this runs once per launch before the runner graph loads.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Mapping

RUNNER_ENTRY_MODULE = "omnigent.runner._entry"
# Generous bound on the payload so a misbehaving parent cannot exhaust memory.
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
# Identity vars that must describe the target user. sudo -H sets them; the
# host strips its own copies from the payload, and these win regardless.
TARGET_IDENTITY_VARS = ("HOME", "USER", "LOGNAME", "SHELL")


class RunAsPayloadError(ValueError):
    """The host's stdin payload is missing or malformed."""


def parse_payload(raw: bytes) -> tuple[dict[str, str], dict[str, str], str | None]:
    """Decode and validate the host's stdin payload.

    :param raw: Bytes read from stdin.
    :returns: ``(env, files, daemon_home)``.
    :raises RunAsPayloadError: If the payload is not the documented shape.
    """
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise RunAsPayloadError("payload too large")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RunAsPayloadError(f"payload is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RunAsPayloadError("payload must be an object")
    env = payload.get("env")
    files = payload.get("files", {})
    for label, mapping in (("env", env), ("files", files)):
        if not isinstance(mapping, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in mapping.items()
        ):
            raise RunAsPayloadError(f"payload {label} must map strings to strings")
    daemon_home = payload.get("daemon_home")
    if daemon_home is not None and not isinstance(daemon_home, str):
        raise RunAsPayloadError("payload daemon_home must be a string")
    return dict(env), dict(files), daemon_home  # type: ignore[arg-type]


def remap_path(path: str, daemon_home: str | None, target_home: str | None) -> str:
    """Share usable daemon-home PATH entries, then add the target-home equivalents.

    :param path: ``PATH`` from the host, e.g. ``"/Users/d/.local/bin:/usr/bin"``.
    :param daemon_home: The daemon user's home, e.g. ``"/Users/d"``.
    :param target_home: This user's home, e.g. ``"/Users/svc"``.
    :returns: e.g. ``"/Users/d/.local/bin:/Users/svc/.local/bin:/usr/bin"``,
        keeping only existing directories this user can search.
    """
    source = (daemon_home or "").rstrip("/")
    entries: list[str] = []
    for entry in path.split(os.pathsep):
        candidates = [entry]
        if source and (entry == source or entry.startswith(f"{source}/")):
            candidates = [entry] if _searchable(entry) else []
            if target_home:
                remapped = target_home.rstrip("/") + entry[len(source) :]
                if _searchable(remapped):
                    candidates.append(remapped)
        for candidate in candidates:
            if candidate and candidate not in entries:
                entries.append(candidate)
    return os.pathsep.join(entries)


def _searchable(directory: str) -> bool:
    return os.path.isdir(directory) and os.access(directory, os.X_OK)


def build_exec_env(
    payload_env: Mapping[str, str],
    files: Mapping[str, str],
    sudo_env: Mapping[str, str],
    daemon_home: str | None = None,
) -> dict[str, str]:
    """Merge the payload with the target user's identity and write private files.

    :param payload_env: Runner environment sent by the host.
    :param files: Env var name → file contents to materialize as 0600 files.
    :param sudo_env: This process's environment as set up by sudo.
    :param daemon_home: The host daemon user's home, for ``PATH`` remapping.
    :returns: The environment to exec the runner with.
    """
    env = dict(payload_env)
    for name in TARGET_IDENTITY_VARS:
        if name in sudo_env:
            env[name] = sudo_env[name]
        else:
            env.pop(name, None)
    if "PATH" in env:
        env["PATH"] = remap_path(env["PATH"], daemon_home, env.get("HOME"))
    elif "PATH" in sudo_env:
        env["PATH"] = sudo_env["PATH"]
    for name, contents in files.items():
        fd, path = tempfile.mkstemp(prefix="omnigent-run-as-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(contents)
        env[name] = path
    return env


def main() -> None:
    """Read the payload from stdin and exec the runner as this user."""
    try:
        env, files, daemon_home = parse_payload(sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1))
        exec_env = build_exec_env(env, files, os.environ, daemon_home)
    except (RunAsPayloadError, OSError) as exc:
        print(f"omnigent run-as bootstrap failed: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)
    # The runner expects a clean /dev/null stdin, matching the direct launch.
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    os.execve(
        sys.executable,
        [sys.executable, "-P", "-m", RUNNER_ENTRY_MODULE],
        exec_env,
    )


if __name__ == "__main__":
    main()

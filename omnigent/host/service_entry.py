"""Process entry point used by launchd and systemd host services."""

from __future__ import annotations

import argparse
import time

import click

from omnigent.host import HOST_FATAL_EXIT_CODE

# How often a service host waiting behind another daemon checks whether it still runs.
_STANDBY_POLL_S = 60.0
# How often a host stopped by a permanent failure checks for a new login.
_CREDENTIAL_POLL_S = 5.0
# Exit code asking the service manager to start a fresh host after a new login.
_RESTART_EXIT_CODE = 1


def _login_fingerprint() -> tuple[int, int] | None:
    """Return the stored-login file's (mtime_ns, size), or None when absent."""
    from omnigent.cli_auth import _token_file_path

    try:
        stat = _token_file_path().stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _wait_for_new_login() -> None:
    """Block until the stored login changes, e.g. after ``omnigent login``.

    A permanent auth failure used to stop the service for good, so recovery
    needed a privileged service restart on top of the re-login. Waiting here
    keeps the service idle (no restart loop) and lets a re-login alone heal it.
    """
    initial = _login_fingerprint()
    click.echo(
        "Host stopped by a permanent failure; waiting for a new login "
        "(run `omnigent login <server>`) to restart automatically.",
        err=True,
    )
    while _login_fingerprint() == initial:
        time.sleep(_CREDENTIAL_POLL_S)
    click.echo("Stored login changed; restarting the host.", err=True)


def _wait_while_workspace_is_served(server: str) -> None:
    """Wait while another live daemon already serves *server*'s workspace.

    The host would be refused and exit, and the service manager would restart
    it every few seconds. Waiting keeps the other daemon as the only one and
    lets this service take over once it stops, up to a minute later.

    :param server: Remote Omnigent server URL, e.g.
        ``"https://example.databricks.com/omnigent"``.
    """
    from omnigent.cli import _resolve_host_server, _same_workspace_daemon

    resolved = _resolve_host_server(server)
    announced = False
    while (sibling := _same_workspace_daemon(resolved)) is not None:
        if not announced:
            click.echo(
                f"Host daemon pid {sibling.pid} already serves this workspace through "
                f"{sibling.target}; waiting until it stops.",
                err=True,
            )
            announced = True
        time.sleep(_STANDBY_POLL_S)


def run(server: str) -> int:
    """Run the foreground host command and normalize permanent failures.

    :param server: Remote Omnigent server URL, e.g. ``"https://example.com"``,
        or ``""`` for local mode.
    :returns: Exit code for the service manager.
    """
    from omnigent.cli import cli

    try:
        if server:
            _wait_while_workspace_is_served(server)
        cli.main(
            args=["host", "--server", server, "--non-interactive"],
            prog_name="omnigent",
            standalone_mode=False,
        )
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except click.Abort:
        click.echo("Aborted!", err=True)
        return 1
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code != HOST_FATAL_EXIT_CODE:
            return code
        # A permanent auth/config failure idles instead of entering a
        # supervisor restart loop, then exits non-zero once a new login lands
        # so the supervisor starts a fresh host.
        _wait_for_new_login()
        return _RESTART_EXIT_CODE
    return 0


def main() -> int:
    """Parse the service mode and run the host."""
    parser = argparse.ArgumentParser(description="Omnigent host service")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--server", help="Remote Omnigent server URL.")
    mode.add_argument("--local", action="store_true", help="Run a local Omnigent server.")
    args = parser.parse_args()
    return run("" if args.local else args.server)


if __name__ == "__main__":
    raise SystemExit(main())

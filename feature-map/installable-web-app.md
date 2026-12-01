# Installable web app

The standalone website can be installed in desktop Chrome and Edge and opened
in independent windows. Windows share server data and authentication while
keeping their own navigation, workspace panels, and unsent draft text.

## Sub-features

- `install`: browser installation or the optional Install app action, including
  unavailable, dismissed, and already-installed states.
- `windows`: launch again, start a new window, or open a conversation in another
  window without replacing the current conversation.
- `window-state`: separate drafts and workspace selections survive reload; sending
  a message updates the conversation without clearing another window's draft.
- `notifications`: a focused conversation suppresses other windows' alerts;
  notifications for the same unseen conversation replace each other.
- `authentication`: accounts logout invalidates peers; refocusing checks for OIDC
  sign-out or a different authenticated identity.

## How to get to it (user POV)

- Use the browser's Install control or Settings → General → Install app.
- Launch the installed app from its OS shortcut again to request a new window.
- Choose New window in the sidebar.
- Choose Open conversation in new window from either the sidebar conversation
  menu (kebab or right-click) or the conversation header menu.
- Type drafts, switch workspace tabs, reload, send, or close either window.
- Allow browser notifications and leave a conversation running in another window.
- Sign out from Settings, or change the login cookie elsewhere and refocus.

## Driving it with the repro environment

Preconditions: build this checkout. Installation needs HTTPS or localhost and
current desktop Chrome or Edge. Browser-only tests do not need a runner.

- Window links and separate draft/layout persistence:
  `tests/browser_ui/chat/test_session_contract.py::test_app_windows_keep_drafts_and_workspace_independent`
  uses the built SPA and the existing browser chat contract. Run with
  `--browser-ui-skip-build --video=on --output=/tmp/omnigent-pwa-evidence`.
- Settings installation action and a prompt arriving before General mounts:
  `tests/browser_ui/test_sessions_appearance.py::test_install_prompt_survives_navigation_to_general_settings`.
- Prefixed manifest fetch from home and deep links:
  `tests/e2e_ui/base_path/test_base_path.py::test_root_loads_under_base_path` and
  `tests/e2e_ui/base_path/test_base_path.py::test_deep_link_navigation_loads_assets_under_base_path`.
- Standalone manifest, scoped URLs, and icon dimensions:
  `tests/e2e_ui/test_embed_service_worker.py::test_standalone_installation_assets`.
  Embedded build exclusion:
  `tests/e2e_ui/test_embed_service_worker.py::test_embed_build_ships_no_service_worker`.
- Unit coverage for installation lifecycle, menu actions, notification presence,
  and authentication is colocated with the corresponding web components.
- Manual installed-app checks: follow the numbered verification steps in
  `web/README.md`. Check browser installation, Settings installation, repeat OS
  launches, New window, sidebar kebab/right-click, and header menu separately.
  Capture the actions and resulting standalone windows on Windows, macOS, and Linux.
- Manual notifications and auth: follow the same README sequence with two windows,
  granted notification permission, and accounts or OIDC authentication as applicable.

## Gotchas

- Two Playwright pages prove local state isolation, not actual OS installation.
  Link handling settings can send app links to browser tabs; record those settings.
- The app is online-only. It registers no service worker and has no background push.
- File attachments are not restored on reload. Duplicate/Restore can copy a draft
  initially; fresh app-created windows use opener isolation and start empty.
- Native and embedded shells do not expose these installation/window actions and
  retain their existing workspace persistence.
- Root and prefixed deployments have distinct installation start URLs. Verify both;
  refreshing a conversation URL must still load the correct manifest and assets.
- Several HTTP/1.1 windows share the existing origin-wide stream budget. A missing
  live stream when slots are occupied is not proof of a failed window launch.

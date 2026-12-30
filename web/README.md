# web

The web UI for `omnigent server --agent <agent>`. SPA built with Vite + React + TypeScript +
Tailwind v4 + shadcn/ui. Talks to the current Omnigent API surface
(`/v1/agents`, `/v1/sessions`, session-scoped
`/v1/sessions/{id}/resources/files`).

## Develop

In one terminal, start the omnigent server (default port `6767`). Use
`--agent` to pre-register one or more agents at startup (accepts a YAML file or
an agent-image directory; can be repeated):

```bash
.venv/bin/omnigent server --agent examples/hello_world.yaml
```

In another terminal, start the Vite dev server (port `5173`):

```bash
cd web
pnpm install
pnpm run dev
```

The Vite dev server proxies `/v1` and `/api` to `http://localhost:6767`. Set
`OMNIGENT_URL` to override the proxy target:

```bash
OMNIGENT_URL=http://localhost:9000 pnpm run dev
```

To develop against a Databricks workspace-hosted server, point `OMNIGENT_URL`
at the bare workspace origin — the dev proxy fills in the `/api/2.0/omnigent`
mount and authenticates with your `databricks auth login` token automatically:

```bash
OMNIGENT_URL=https://my-workspace.databricks.com pnpm run dev
```

The workspace web-UI URL (`https://<workspace>/omnigent`) works too. A
`?o=<org-id>` selector in `OMNIGENT_URL` is sent as the `X-Databricks-Org-Id`
header and picks the `~/.databrickscfg` profile whose `workspace_id` matches,
when several profiles share the host. Set `OMNIGENT_DATABRICKS_PROFILE=<name>`
to choose the profile yourself. These tokens are never sent
over plain `http://`, except to localhost. `just dev ui` (`omnidev ui`, see
`dev/omnidev/README.md`) wraps this with a recent-server picker, plus `--prod`
to serve the production build and `--https` to serve over HTTP/2.

Additional `omnigent server` options:

| Flag                  | Default                | Description                          |
| --------------------- | ---------------------- | ------------------------------------ |
| `--host`              | `127.0.0.1`            | Host to bind to                      |
| `-p` / `--port`       | `6767`                 | Port to listen on                    |
| `--database-uri`      | `<data-dir>/chat.db`   | Database URI for stores              |
| `--artifact-location` | `<data-dir>/artifacts` | Path for artifact storage            |
| `-c` / `--config`     | (none)                 | Path to YAML config file             |
| `--execution-timeout` | `7200`                 | Max wall-clock seconds per execution |
| `--agent`             | (none)                 | Pre-register an agent (repeatable)   |

## Build + serve from the Omnigent server

```bash
cd web
pnpm run build
```

Vite writes the bundle to `../omnigent/server/static/web-ui/` (configured in
`vite.config.ts`). When that directory exists and contains `index.html`, the
FastAPI app in `omnigent/server/app.py` mounts it at `/`. After a build:

```bash
.venv/bin/omnigent server --agent examples/hello_world.yaml
# open http://localhost:6767/
```

## Lint + format

```bash
pnpm run lint          # oxlint .
pnpm run lint:fix      # oxlint --fix .
pnpm run format        # prettier --write .
pnpm run format:check  # prettier --check .
pnpm run type-check    # tsc -b
```

`pnpm run type-check` runs in CI as part of the `Pre-commit checks`
job (`.github/workflows/lint.yml`) and gates merge. Run it locally
before committing any change under `web/`.

## Test

New test files for pure logic should start with `// @vitest-environment node`.

```bash
pnpm run test          # vitest run
pnpm run test:watch    # vitest in watch mode
```

## Reducer parity

The TypeScript reducer at `src/lib/blockStream.ts` is a hand-mirror of
the Python reducer at
`sdks/python-client/omnigent_client/_stream.py`. Same for:

| TS file                       | Mirrors                                       |
| ----------------------------- | --------------------------------------------- |
| `src/lib/blocks.ts`           | `omnigent_client/_blocks.py`                  |
| `src/lib/events.ts`           | `omnigent_client/_events.py`                  |
| `src/lib/types.ts`            | minimal subset of `omnigent_client/_types.py` |
| `src/lib/sse.ts`              | `omnigent_client/_sse.py`                     |
| `src/lib/blockStream.ts`      | `omnigent_client/_stream.py`                  |
| `src/lib/blockStream.test.ts` | `tests/frontends/sdk/test_stream.py`          |

There is **no cross-language CI gate** today. When `_stream.py`
changes for a real bug (e.g. new harness quirk, dedup edge case), the
TypeScript port can lag — drift surfaces only when someone next runs
`pnpm run test` after a behavioral change. Workflow when `_stream.py`
changes:

1. Read the diff to `_stream.py` (or `_blocks.py` / `_events.py`).
2. Update `blockStream.ts` (or `blocks.ts` / `events.ts`) to match.
3. Add or update a case in `blockStream.test.ts` that pins the new
   behavior — same shape as `test_stream.py`.
4. `pnpm run test` → green.

If we ever decide cross-language fixture parity is worth the
maintenance burden, we'd port the captured-fixture approach used
for `test_stream.py`.

### web-only divergences

web carries a few constructs the Python SDK doesn't, on purpose.
They're listed here so a future maintainer doesn't try to "restore
parity" by mirroring them across.

- `UserMessageBlock` (in `blocks.ts`) — surfaces persisted user
  message items as blocks so the bubble walker sees a single flat
  list. The SDK's `BlockStream.stream()` never emits user messages
  (its consumers receive the user input as the caller's own argument,
  not back through the stream).
- `BlockContext.responseId` + `BlockContext.itemId` — populated by the
  TS reducer from the SSE wire format (`response.created.response.id`
  and `event.item.id` / `event.item.response_id` on
  `output_item.done`) so each block knows its server origin. The TS
  events `ToolCall` / `ToolResult` / `MessageDone` / `NativeToolCall`
  carry `itemId` + `responseId` to thread the values through.
- Flat block storage in `chatStore.blocks`, grouped at render time by
  `buildBubbles` keyed on `ctx.responseId`. The SDK has no equivalent
  — its consumers iterate the block stream procedurally without a
  stateful store.

When `_stream.py` / `_events.py` / `_blocks.py` change for a
substantive reason (new event type, new dedup edge case), continue to
mirror the _behavioral_ changes here; just leave the divergences above
alone.

## Stack

- Vite + React 19 + TypeScript
- Tailwind v4 (`@import "tailwindcss"`, no config file)
- shadcn/ui (`radix-nova` preset, neutral base, CSS variables)
- TanStack Query, Zustand, React Router v7
- streamdown (+ `@streamdown/math`, `@streamdown/mermaid`),
  shiki, framer-motion, cmdk, react-hotkeys-hook, use-stick-to-bottom,
  next-themes, react-hook-form, zod
- Lint: oxlint. Format: prettier.

## Installable web app and windows

Desktop Chrome and Edge can install the standalone UI from an HTTPS deployment
(or localhost). Use the browser's Install control, or **Settings → General →
Install app** when the browser offers installation. The action is hidden after
installation and inside native or embedded clients. The PWA needs a network
connection; it does not register a service worker or provide offline chat or push.

Launching the installed app again requests a fresh window. Use **New window** in
the sidebar, or **Open conversation in new window** in a conversation's sidebar
menu or header menu. Enable the installed app's link handling in your browser's
app settings if links open browser tabs instead. Browser preferences control
whether a new browsing context becomes an app window or a tab; this cannot be
forced by the website. Safari and mobile installation are best effort.

Windows share authentication and server messages. Each keeps its own navigation,
workspace panels, draft text, and reply quotes, including across reloads. Unsent
file attachments remain in memory and do not survive reload. A fresh app window
starts with empty drafts and the most recently saved workspace layout. Browser
Duplicate/Restore may copy session storage initially; subsequent edits diverge.
Closing a window does not guarantee recovery of its unsent draft on a new launch.

The existing origin-wide stream budget remains active across windows. HTTPS
proxies should support HTTP/2 for more simultaneous streams; localhost HTTP/1.1
continues to use the bounded stream slots. Plain HTTP LAN origins cannot install.

### Verify installation and multiple windows

Build with `pnpm --filter web run build`, then serve the build with
`.venv/bin/omnigent server --no-open`. Use a configured host to create or open
a conversation. Open
`http://localhost:6767/` in Chrome or Edge and:

1. Install using the browser or Settings, then launch from the installed icon twice.
2. Confirm two standalone windows open. Open one conversation in both and enter
   different draft text. Reload each: its own text and workspace selection remain.
3. Send from one window: both show server updates and the other unsent draft stays.
4. Close one window: the other remains usable. Repeat with different conversations.
5. With notifications allowed, focus a conversation in one window and finish a turn
   there: the other window must not alert for that conversation. For an unseen
   conversation, only one visible notification per conversation should remain.
6. Sign out in one window: the other clears its authenticated view. For OIDC or a
   cookie changed outside the app, refocus the other window to revalidate identity.
7. Repeat installation and deep-link refresh behind a configured base path, then
   test several windows and a deployment update without losing typed text.

Record installed browser versions, OS, and link-handling settings. Real installed
window behavior needs manual checks on Windows, macOS, and Linux; the automated
browser suite exercises the same links and state using separate pages.

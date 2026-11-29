# codeSnap

A four-line, live change card for the **lower-right corner of the current Rex tab**. It opens without requesting focus or taking a split. Focus the card and press **Enter** to expand that same layer: direct package dependencies and the processes attached to this Rex window. **Esc** brings it back to four lines.

[![Lower-right card design study, with illustrative data](design/corner-card.svg)](design/corner-card.svg)

## Try it

Local macOS Rex, Git, and Python 3.9+ with curses. No third-party Python packages. The Rex launcher uses `/usr/bin/python3` on the terminal's host. No project installation, agent hooks, GitHub access, server restart, or Tank core needed in the checkout being inspected.

**Standalone:** run `./bin/codesnap --source /path/to/checkout` from this project, or add `--once` for exactly four text lines. `--once --details` also prints dependencies and window processes; add `--session-wide` for every window in the originating Rex session. Outside Rex the Git/package view still works; Rex processes are marked unavailable.

**Option+S in Rex (macOS):** add the following line to your Rex account’s `init.lua`, using the absolute path on the terminal’s host. This installs the palette action **codeSnap: Toggle Change Card** and its in-app shortcut:

```lua
dofile("/absolute/path/to/codeSnap/rex/option-s.lua")
```

Run `rex config check`, then `rex config reload`. In a Rex terminal, press **⌥S** to open the card for that tab; press it again to close it. Rex spells Option as `alt`. This claims Option+S while Rex is handling keys, not globally across macOS. To keep the normal Option+S character or terminal shortcut, load `rex/codesnap.lua` instead (palette only), and optionally bind a different key to `codesnap`. Shortcuts recorded in the app can override the Lua binding.

**One-shot popup (no config changes):** in the Rex terminal whose checkout you want to inspect:

```sh
app=/absolute/path/to/codeSnap
rex --autostart=false do -b "$REX_BLOCK" "$app/rex/codesnap.lua" \
    --action codesnap "helper=$app/bin/codesnap"
```

By default the action uses the originating foreground process's cwd (then the terminal child's cwd) and resolves the enclosing worktree. Append `"path=/absolute/path/to/checkout"` to override. A plain folder gets **no Git worktree**, not invented zeroes.

The registered action only closes a layer it opened. If a card was opened by a one-shot script or before a config reload, focus it and use **q** to close it; Rex won’t close another layer by its label alone. Rex owns the pane header and outer appearance.

| In the focused card | Result |
| --- | --- |
| **Enter** or **e** | Expand/collapse in place (no second tab or split) |
| **d** / **p** | Jump to dependencies / processes in the expanded view |
| **s** | Switch processes between the originating window and its entire session |
| **↑ ↓**, **Page Up/Down** | Scroll detail |
| **m** / **r** | Mark the current worktree as reviewed / refresh |
| **Esc** | Collapse detail, or close from the card |
| **q** | Close from either view |

## What the numbers mean

- **`+` / `−`** are net **text-line changes**, not code-only LOC and not attribution to an agent. First open pins the current `HEAD` (or the empty tree for an unborn repo) and includes existing staged, unstaged and unignored untracked changes. A commit doesn't erase the diff. **m** sets a new baseline, including already-dirty text and new/deleted paths. Later opens of the same worktree use that mark. An unrelated branch history is labeled *history diverged* rather than reporting a false commit count.
- **Scope:** renames count as deletion + addition; binary files affect file counts, not line totals. Skip `.git`, `.tank`, `node_modules`, common build/vendor directories and common lockfiles. Untracked reads are limited to 2 MiB/file and 16 MiB/scan; incomplete counts are labeled *partial*. Large/incomplete dirty marks are refused without replacing the previous mark. Scans are best-effort samples of a moving worktree, not atomic snapshots.
- **Checkpoint storage:** a small private per-worktree file in `${XDG_STATE_HOME:-$HOME/.local/state}/codesnap/`, outside the inspected repo. It stores a base commit and, for explicit dirty marks, path names and fingerprints of file contents, text lines and dependency specs, not copies of source files. No staging or commits. Delete that worktree's checkpoint while codeSnap is closed to start from HEAD again.
- **Packages:** direct runtime/dev/peer/optional declarations from tracked and unignored `package.json` files (up to 128). The card shows changed package boundaries and added/removed/changed declarations. Detail gives the manifest path, kind, name and declared spec. It is not an installed/transitive graph; no package manager or repo scripts are run. In a non-Git folder only the root manifest is inspected.
- **Processes:** default to terminal panes in the originating **window**, including its other layers. Session mode includes the other windows in that same **session**, never other sessions. Rex reports the foreground process, its chain back to the terminal child, and processes holding listening TCP ports; these are not *all* background jobs. No system-wide `ps`, raw argument lists, signals, or process controls. The popup excludes its own block. Missing/partial data is labeled. Moving the originating tab out of the session invalidates the scope instead of silently switching targets.
- **Refresh:** one scan on open, then a **60-second pause** between scans. Press **r** to refresh without moving your checkpoint. The process list reads on expansion or scope change, and otherwise uses the same interval only while expanded. Use `--refresh 0` (standalone) or append `refresh=0` to the Rex action for manual-only mode. A positive value sets the interval in seconds (e.g. `300` for five minutes). `--once` still reads once and exits. Closing the card ends the helper; minimizing it keeps the selected cadence.

## Checks

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tests/smoke_rex.py  # optional: real, disposable Rex server on a private Unix socket
```

The Rex smoke test checks lower-right placement, focus, four live lines, in-place expansion, window/session scope, collapse and close. It doesn't reload a running Rex installation or send input to your workspace.

## Earlier design and research

The [original full overview study](design/overview.svg) includes ideas beyond this first implementation. Contributors using Tank may also have local research notes in `.tank/knowledge-base/`; those notes are not part of the Git checkout.

# codeSnap

codeSnap shows how big a project is today and what has changed since you last reviewed it.
In Rex on macOS, **Option+S** opens a four-line card over the pane you're working in.
Press **Enter** for the breakdown or **q** to close it. You can also run it in an ordinary terminal.

[![Example: a card showing project size and changes over a Rex pane](design/corner-card.svg)](design/corner-card.svg)

## Try it in a terminal

From the codeSnap checkout, print a snapshot of the current project:

```sh
./bin/codesnap --once
```

To open the interactive card for a different project:

```sh
./bin/codesnap --source /path/to/your/project
```

You'll need Python 3.9+ with curses, but no third-party packages. Git adds history and ignore rules.
A plain folder still gets line counts and, if it has npm manifests, a package breakdown. Nothing needs to be installed in the folder you're inspecting.

## Set up Option+S in Rex

1. Add this line to your Rex account's `init.lua`, using the absolute path to your codeSnap checkout on the terminal host:

   ```lua
   dofile("/absolute/path/to/codeSnap/rex/option-s.lua")
   ```

2. Check the configuration before reloading it:

   ```sh
   rex config check && rex config reload
   ```

3. In the pane you want to inspect, press **Option+S**. The card opens centered and focused, without creating a split.
   Press **Option+S** again to close it. Reopen it from another pane to see that pane's project. Closing doesn't erase your review mark.

The launcher uses `/usr/bin/python3`. The shortcut applies inside Rex, not across macOS.
If you'd rather use the command palette, load `rex/codesnap.lua` instead and select **codeSnap: Toggle Change Card**.
If a shortcut doesn't work, check for an app-recorded binding that overrides it.

<details>
<summary>Try the Rex popup without changing your configuration</summary>

Run this from the Rex pane whose project you want to inspect:

```sh
app=/absolute/path/to/codeSnap
rex --autostart=false do -b "$REX_BLOCK" "$app/rex/codesnap.lua" \
    --action codesnap "helper=$app/bin/codesnap"
```

By default, codeSnap uses the foreground process's working directory, falling back to the terminal child's directory.
Append `"path=/absolute/path/to/project"` to choose another folder. There's one card per tab.
To close a one-shot card, or one left open across a config reload, focus it and press **q**:
the registered action won't close a pane it didn't open.

</details>

## Read the card

- **LOC** counts physical text lines on disk, including comments and blank lines. **src** is the subset in recognized source files.
  Even with no changes to review, a clean checkout still shows its line count. Press **Enter** to see the breakdown by language, folder, and package.
- **+ / −** shows lines added and removed since your review mark. The first comparison is against `HEAD`, so work you haven't committed yet shows up immediately.
  Press **m** to mark what you see now as reviewed. Neither marking nor refreshing stages or commits anything.
- **Dependencies and processes** are in the expanded view. Dependencies come from `package.json`; processes come from terminal panes in the originating Rex window.
  Outside Rex, only the process view is unavailable. For the same breakdown as text, use `--once --details`; add `--session-wide` to include other windows in the same Rex session.

### Keys

| Key | Action |
| --- | --- |
| **Enter** or **e** | Expand or collapse the card in place |
| **l**, **d**, **p** | Jump to line counts, dependencies, or processes while expanded |
| **↑**, **↓**, **Page Up**, **Page Down** | Scroll the expanded view |
| **s** | Switch the process list between the window and its session |
| **m** / **r** | Set the review mark / refresh without moving it |
| **Esc** | Collapse the expanded view, or close the compact card |
| **q** | Close from either view |

The card scans on open and then waits **60 seconds** between scans. Use `--refresh 300` for five minutes or `--refresh 0` for manual refresh only.
On the Rex action, use `refresh=300` or `refresh=0`.
Closing the card stops automatic updates; there's no background indexer.
See [counting rules and limits](docs/counting.md) for what gets skipped, what *partial* means, and where review marks are stored.

## Development

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tests/smoke_rex.py  # optional; requires Rex
```

The Rex smoke test uses a disposable server and a private socket, not your live workspace.

[Changelog](CHANGELOG.md) · [Original design study](design/overview.svg)

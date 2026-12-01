# codeSnap

Press **⌥S** in [Rex](https://www.superlogical.com/rex) to see how big your current project is and what changed since your last review.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="design/codesnap-still.svg">
  <source media="(prefers-color-scheme: dark)" srcset="design/codesnap-demo-dark.gif">
  <img src="design/codesnap-demo.gif" alt="Option+S opens a four-line snapshot over Pi in Rex: orchard has 26 lines, nine added and two removed. Enter reveals the folder and language tables at the same 44-column width. Enter collapses the card; Option+S returns to Pi.">
</picture>

## Requirements

- Rex on macOS, with the `rex` CLI on your `PATH`.
- Python 3.9+ with `curses` at `/usr/bin/python3` on the terminal host. No third-party Python packages are required.
- Optional: Git for change counts and review marks. Without Git, the card still shows project size.

## Set up in Rex

1. Clone or download this repository on the host that runs your Rex terminal.
2. Add this line to your [Rex account config](https://www.superlogical.com/rex/docs/customize/config) (usually `~/.config/rex/init.lua`). Replace `/absolute/path/to/codeSnap` with the full path to your copy:

   ```lua
   dofile("/absolute/path/to/codeSnap/rex/option-s.lua")
   ```

3. Check and reload the config:

   ```sh
   rex config check && rex config reload
   ```

4. Press **⌥S** in a project pane. The card opens with keyboard focus. Press **Enter** to expand it and **Enter** again to collapse it. **⌥S** closes the card from any pane in the same Rex tab.

Prefer the command palette without a shortcut? In step 2, use `rex/codesnap.lua` instead of `rex/option-s.lua`, then choose **codeSnap: Toggle Change Card** after reloading.

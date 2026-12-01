# Changelog

Notable changes to codeSnap are recorded here, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Changed

- The README demo shows Enter revealing the folder and language tables without widening the card in the example project.

### Fixed

- The compact Rex snapshot stays centered at 44 columns by four text rows where space allows. Enter expands it vertically, keeping the same width unless a breakdown table needs more room for its numbers (up to 52 columns). Scrolling and long paths don't stretch the card. Both views fit inside smaller panes and recover when space returns; tight layouts shorten labels rather than cutting through counts or Git hashes.

## v0.0.2 - 2026-11-29

### Added

- `bin/codesnap --version` prints the current version.
- The README shows the Rex shortcut in a captioned Pi session demo, with light, dark, and reduced-motion versions.

### Changed

- The expanded card keeps totals, changes, breakdowns, dependencies, and processes in one scrollable overview. A shallow folder tree now comes before languages. Narrow tables keep names and LOC first. `--once --details` prints the same overview without keyboard hints.

### Fixed

- An unreadable package manifest no longer labels complete Git change totals as partial. The manifest warning still appears in the overview.

## v0.0.1 - 2026-11-29

### Added

- A four-line change card for Rex or the terminal, with per-worktree review marks that survive closing the card and committing changes.
- Current line and file counts for Git worktrees and plain folders. Expand the card to see lines by language, top-level folder, and nearest npm package.
- Direct package dependencies and a window- or session-scoped Rex process list in the expanded view. Use `--once --details` for text output.

### Changed

- The example illustrations follow the viewer’s appearance: Catppuccin Latte in light mode and Frappé in dark mode.
- The Rex card now opens centered over the invoking pane instead of in the tab's lower-right corner. It takes keyboard focus, so Enter expands it without a click.
- Plain folders now include nested package manifests instead of just the root manifest.
- Git change listings have path, byte, and time limits. If a listing is incomplete, the card reports changes as unavailable while still showing project size.

### Fixed

- If a review checkpoint can't be read, the card now opens, shows project size, and leaves the checkpoint untouched.
- Closing with Option+S targets only the card's own terminal block, not the entire floating layer.

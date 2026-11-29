# Changelog

Notable changes to codeSnap are recorded here, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Added

- A four-line change card for Rex or the terminal, with per-worktree review marks that survive closing the card and committing changes.
- Current line and file counts for Git worktrees and plain folders. Expand the card to see lines by language, top-level folder, and nearest npm package.
- Direct package dependencies and a window- or session-scoped Rex process list in the expanded view. Use `--once --details` for text output.

### Changed

- The Rex card now opens centered over the invoking pane instead of in the tab's lower-right corner. It takes keyboard focus, so Enter expands it without a click.
- Plain folders now include nested package manifests instead of just the root manifest.
- Git change listings have path, byte, and time limits. If a listing is incomplete, the card reports changes as unavailable while still showing project size.

### Fixed

- If a review checkpoint can't be read, the card now opens, shows project size, and leaves the checkpoint untouched.
- Closing with Option+S targets only the card's own terminal block, not the entire floating layer.

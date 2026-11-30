# How codeSnap counts

## Which files count toward LOC?

In a Git worktree, codeSnap lists tracked files and unignored untracked files, then reads their **current contents on disk**.
It counts a path once, even if the index contains a different version. Deleted paths, binaries, symlinks, special files, and submodule directories don't contribute lines.

Without Git, codeSnap walks the selected folder. It skips hidden directories and nested checkouts, doesn't descend through symlinks, and doesn't apply Git ignore patterns.
Both modes exclude metadata such as `.git` and `.tank`, common dependency and build directories, and common lockfiles. The [file scope](../lib/codesnap/scope.py) lists the exclusions.

**LOC** counts blanks, comments, and a final line without a newline. An empty file counts as one file with zero lines.
A NUL byte anywhere in a file excludes it (including many UTF-16 files). The binary-control-byte check only examines the first 8 KiB; see [`measure`](../lib/codesnap/project.py).
**src** counts lines in files recognized by extension, filename, or script shebang. Documentation and configuration can contribute to LOC without contributing to src.

The folder tree, languages, and packages describe the **same files**. The tree shows up to three directory levels, largest siblings first by LOC. A folder’s counts include its descendants, even those below the displayed depth; don’t add a child’s numbers to its parent’s. `(root files)` counts files directly in the project root.
Each file belongs to its nearest enclosing readable `package.json`. If the project has packages, files not owned by one appear under “outside packages.”

## What changes when I mark a review?

The first open uses the current commit as the baseline, or the empty tree if there are no commits yet.
The comparison is against the files now on disk: staged and unstaged edits to the same path do not count twice. Unignored untracked files are included. A later commit doesn't reset the baseline.
Pressing **m** sets a new mark that includes edits already on disk. It changes the comparison, not LOC.
If the marked commit isn't an ancestor of the current commit, the card reports *history diverged* instead of a commit count.

Renames count as a deletion and an addition; binary changes affect file counts, not line totals.
For text files already edited at the mark, codeSnap compares line fingerprints rather than storing the text.
Long runs of repeated lines can make those added and removed counts too high.

The first snapshot, even with `--once`, can initialize a review mark. Each worktree has its own checkpoint under `${XDG_STATE_HOME:-$HOME/.local/state}/codesnap/`, outside the checkout.
It holds the base commit and, for files edited at the mark, paths and fingerprints of files, lines, and dependency specs. It doesn't contain source copies.
A large or incomplete mark is refused without replacing the previous one. To start again from HEAD, close the cards for that worktree and remove its checkpoint.
If you make a new mark in one tab, reopen any other card for the same worktree to pick it up. Plain folders have no checkpoint.

## Why does the card say “partial” or “unavailable”?

A scan samples a worktree that may be changing. If some files can't be read or don't fit in a budget, the card can show a **partial** result.
A manifest warning concerns dependencies and package ownership; it doesn't make otherwise complete Git line counts partial. If Git can't finish listing changes, the change totals are **unavailable**, not zero. The project-size row is independent. Expand the card for the reason.

| Work per scan | Limit |
| --- | --- |
| Git inventory for LOC | 20,000 distinct paths, 8 MiB of Git output, 5 seconds |
| Plain-folder walk for LOC | 20,000 directory entries |
| Reading contents for LOC | 2 MiB per file, 32 MiB total; unchanged file counts can be reused while the card is open |
| Git diff and untracked path listings for changes | A separate 20,000 paths, 8 MiB of output, and 5 seconds shared by both listings |
| Reading untracked contents for changes | 2 MiB per file, 16 MiB total |
| Reading today's package manifests | Up to 128 manifests, 2 MiB per file, 4 MiB total |

These are limits on individual passes, not a limit on the whole scan or on Git's own memory or disk reads.

## What's in the expanded view?

**Enter** expands the snapshot into one scrollable overview. Size and review changes appear once at the top, followed by the folder tree, languages, packages, dependencies, and Rex processes. A single group is named instead of repeating the totals, unless it has subfolders to show. Narrow tables keep the name and LOC first.

Use **↑/↓** or **Page Up/Down** to scroll. For a long report, **l** jumps to the totals, **c** to review changes, **d** to dependencies, and **p** to processes without changing views. **Esc** collapses, **r** refreshes, and **q** closes. `--once --details` prints the full report with all table columns.

**Dependencies** are the direct runtime, development, peer, and optional declarations in readable `package.json` files.
The view shows the manifest, dependency name, and declared spec. With Git history it also shows changed declarations and touched packages.
It doesn't run a package manager or report an installed or transitive dependency tree.

**Processes** come from Rex, not a system-wide process scan. The default scope is the originating window, including its other layers; **s** includes the rest of that session.
The popup excludes itself. Rex reports foreground processes, their parent chain back to the terminal child, and processes listening on TCP ports, not every background job.
The live card reads the list on expansion or scope change and refreshes it only while expanded. If the originating window leaves the session, codeSnap reports it as unavailable instead of inspecting a different window.

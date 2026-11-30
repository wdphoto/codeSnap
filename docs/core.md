# Core code map

Follow one snapshot from input to output. [Counting rules](counting.md) covers the user-facing definitions and limits; the symbols below own them.

| Section | Implementation | What to check when changing it |
| --- | --- | --- |
| Entry and dispatch | [`bin/codesnap`](../bin/codesnap) loads the sibling `lib/`, not code from the inspected folder. [`ui.main`](../lib/codesnap/ui.py) selects curses or plain text (`--once` or non-TTY). | [CLI tests](../tests/test_cli.py): the launcher works from another folder, printed output has no live controls, and the compact report needs no Rex process query. |
| Inventory and reads | [`scope.py`](../lib/codesnap/scope.py): `git_inventory` or `folder_inventory` chooses paths; `regular` bounds file reads. `GitListing` limits NUL-delimited Git output, time and distinct paths. | [Git stream tests](../tests/test_git_listing.py) cover shared limits, odd filenames and child cleanup. LOC may use a labeled partial inventory; a failed change listing must not produce plausible zeroes. |
| Current packages and size | [`Worktree.snapshot`](../lib/codesnap/repo.py) supplies the same inventory to [`ManifestScanner.scan`](../lib/codesnap/packages.py) and [`ProjectScanner.scan`](../lib/codesnap/project.py). Readable manifests establish today's package roots. `measure` counts text; `Overview.count_folder` rolls counted files up the tree. | [Project tests](../tests/test_project.py): independent read budgets and caches, nearest-package ownership, subtree totals, plain folders and exclusions. |
| Review marks and changes | [`repo.py`](../lib/codesnap/repo.py): `review` / `save` fingerprint dirty files and replace the checkpoint. `_delta` overlays those fingerprints on Git's comparison; `_package_delta` also considers removed manifests when identifying touched packages. | [Worktree tests](../tests/test_card.py): dirty marks, reopen after commit, unreadable checkpoints and package changes. Marking a review must not change today's LOC. |
| Rendering and refresh | [`views.py`](../lib/codesnap/views.py): `summary_lines` feeds both the compact card and `overview`; the TUI scrolls that one buffer and `report` prints it at full width. [`ui.interactive`](../lib/codesnap/ui.py) owns keys, viewport and worker deadlines. | [Refresh tests](../tests/test_card.py): entering/leaving the overview, scroll anchors, manual refresh, and not polling processes while compact. |
| Rex lifecycle | [`option-s.lua`](../rex/option-s.lua) binds the opt-in shortcut. [`codesnap.lua`](../rex/codesnap.lua) opens a focused layer or closes its owned block. It passes session, window and invoking-block IDs to the helper. [`rex.Context`](../lib/codesnap/rex.py) handles scoped process reads and hosted resizes. | [Private-server smoke test](../tests/smoke_rex.py): initial placement in Lua happens **before** Python starts; resizing in Python rechecks the origin and the card's own block. A matching label alone is not ownership. |

From the project root:

```sh
python3 -B -m unittest discover -v
python3 -B tests/smoke_rex.py       # optional: requires Rex, uses a private server/socket
```

[GitHub Actions](../.github/workflows/tests.yml) is configured to run the unit suite on Linux without Rex. The optional smoke test exercises the action resolved from the shortcut, not physical keyboard input.

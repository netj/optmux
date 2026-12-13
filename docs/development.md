# Developing OPTMUX

For people hacking on OPTMUX itself; if you only use it, you can skip this.

```bash
# install the latest main branch
uvx git+https://github.com/netj/optmux.git

# local editable install for development
uv tool install -e .

# test any local changes directly (best for testing branches)
uv run optmux ./example.optmux.yaml

# run tests
uv run pytest                  # all tests
uv run pytest -m "not e2e"     # skip E2E tests (no tmux needed)
uv run pytest -m e2e           # E2E only (requires tmux)
```

## Opening panes

Everything that opens a pane goes through `optmux/data/bin/optmux-pane`: the `+shortcuts:` and `+menu:`
actions (compiled by `optmux/actions.py` into `run-shell` calls), eXtract's C-e, and Find's Enter. It owns
placement (above, or across the window's edge when `optmux-split-fits` says the pane is too short), the
directory, zoom, holding the pane open after its command, and the fallbacks. See `optmux-pane --help`.

A new caller should know that tmux expands `#` formats in `run-shell`'s text, and that a menu item's text
is expanded once more when the menu is drawn (`pane_parts` in `actions.py` handles both).

The project's conventions, the docs layout, and the release checklist are in [`CLAUDE.md`](../CLAUDE.md).

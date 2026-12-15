# optmux — Claude Code Notes

## Project

- Python CLI tool wrapping tmuxp, packaged with `uv`
- Entry point: `optmux/cli.py` → `optmux.cli:main`
- Build system: `uv_build` (see `pyproject.toml`)

## Docs Layout

- `README.md` is the front door (pitch, key → outcome table, get started, then short paragraphs pointing on); keep it short and put details in `docs/`: `usage.md` (feature overview + CLI reference), `usage-review.md`, `usage-extract.md` (with clipboard/OSC 52), `usage-find.md`, `usage-pick.md` (with tmux-resurrect), `usage-warp.md`, `config.md` (`+optmux:` reference, what optmux generates, environment variables), `development.md`, `troubleshooting/`. `OPTMUX-WAY.md` stays at the top level.
- README is also the PyPI description, so its links use absolute `https://github.com/netj/optmux/blob/main/...` URLs; links within `docs/` stay relative. Its tagline line is read by `tests/test_tips_script.py`.

## Wording

- **Don't call AI coding tools "agents"** (README, `docs/`, tips, messages, comments). The maintainer avoids personifying AI, following Jaron Lanier's framing of AI as a new way for people to collaborate at massive scale rather than as a being of its own. Say "AI coding tool" or "coding tool" for the software, "task" when the sentence is really about a window or worktree, and "Claude Code" for a concrete example. The one deliberate exception is the sentence in `OPTMUX-WAY.md` about leading "your brilliant AI agents like an insightful mentor"; keep any other use to a minimum in marketing copy (README, The OPTMUX Way). "ssh-agent" and the like are fine.
- **Write OPTMUX in capitals in prose**, like TMUX ("The OPTMUX Way", "OPTMUX Find", "OPTMUX's settings"). Commands (`optmux`), file names, paths, URLs, package names, and `optmux-*` scripts stay lowercase.

- **Copy leads with the payoff**, not features; crisp sentences, no padding. Where a one-liner is needed, use the tagline. The OPTMUX Way's metaphor is a manager who knows the work: judging changes at the level of key source code and keeping a sense of reality at AI pace.
- Say the `C-t` prefix early in usage docs (TMUX's own is `C-b`), and "Ctrl+Alt, or Control+Option on a Mac".
- **Terminal screens** (tips): Setext headings (`Title` then `=====`), aligned `(.)` bullets and `[!]` warnings, related items clustered, a rule above the footer.

## YAML Style

- **`+` marks optmux's own words** (`+optmux:`, `+shortcuts:`, `+command:`, `+find:`, `+tip_url:`); names the user picks (shortcut keys, plugins, env vars, languages, `ignore_files` groups) stay bare, and so does everything under `+lazygit:` (lazygit's schema). Use it in every example, test fixture, and message. The bare `optmux:` form still loads, with a deprecation warning (`read_optmux_section` in `cli.py`); new reserved words go in the `KNOWN_*` sets there.
- README and `docs/` YAML examples use indentless lists (`yq --indentless` style): the `-` sits at the same indent as its parent key, not nested under it.
- **Prefer YAML block scalars over quoting** for anything with shell or tmux syntax (`command:`, `tmux:`, `tip:`, in `optmux-defaults.yaml`, README examples, tests). Use the **literal** style `|` (keeps newlines, so a script reads as written) and, for long prose, the **folded** style `>` (joins lines). Quoting (`'...'`, `"..."`) fights with the `$`, quotes, and `\` already in shell commands, and plain scalars choke on `: `, `#`, or a leading quote. Quote only what a block can't hold (e.g. a `"\x10..."` escape).

- `transform.optmux.yaml` is a hand-written showcase ("more than meets the eye") of plugin options, shortcut ideas, and tool settings for users to take to their own config (not exhaustive, no generator; plugin options come from the plugins' READMEs); a test checks that it loads without warnings.

## Git and Pull Requests

- PRs are **squash-merged** with the subject `Title (#N)`. Before merging, update the PR's title and description to the final state.
- **Always get an independent review before merging**, however small the change and even when told just "merge": the `code-review` skill at `high`, naming the branch or worktree. Fix what holds up, with tests.
- The loop: a worktree per change, review, fix, merge `origin/main` in, push, PR describing the final state, wait for CI (`gh pr checks --watch`), then ask before squash-merging, unless already told "PR and merge" or "wrap this PR". Neither covers a release.
- CI has tmux and fzf only; tests needing other tools skip via `skip_no_*` markers in `tests/conftest.py`. A racy test gets fixed, not re-run.

## Design Constraints

- tmux's `default-shell` may rebuild `PATH` (a `~/.zshenv`, say), so **bindings call helpers by absolute path** (`"$OPTMUX_DIR/bin/..."`).
- Sessions are often remote (mosh or SSH, from tablets too): icons must have a choice that needs no special font, and **every right-click menu action also has a prefix key**, as right-click is unreliable on some terminals. Prefer TMUX's default bindings over plugin rebinds.
- Find keeps each source's own query, cursor and history, and carries the typed query when switching; a single unified history was tried and rejected. Language servers are installed only on Enter, never automatically, and not per project.
- The `C-r` history popup (`optmux_recall.py`) is a floating-pane lookalike on purpose: a nested TMUX server would work but is not wanted.

## Pending

- Once lazygit can view a branch's diff (jesseduffield/lazygit#6183), retire C-M-g's `tmux send-keys Enter '*' Enter` trick in `optmux-defaults.yaml`.
- `tmux` drops the zoom when a pane closes. `+detached` shortcuts get it back from a `pane-exited` hook (`optmux-pane`; it needs a tmux that fires the hook after the layout is fixed, 3.8a does), but eXtract's C-e (`--keep-zoom`) still doesn't keep it (expected failure in `tests/test_pane.py`).

## Release Checklist

1. Bump `version` in `pyproject.toml`
2. `uv sync && uv build`
3. `git commit` (include `uv.lock`), `git tag vX.Y.Z`, `git push origin main --tags`
4. Clean old builds: `rm dist/optmux-0.1.* ...` (keep only current version to avoid re-uploading old ones)
5. `uv publish --token "$(python3 -c "import configparser; c=configparser.ConfigParser(); c.read('$HOME/.pypirc'); print(c['pypi']['password'])")"`
6. `gh release create vX.Y.Z --title "vX.Y.Z" --generate-notes dist/*`
7. Update `homebrew/optmux.rb`: new `url`/`version`, tarball sha256 (`curl -sL TARBALL_URL | shasum -a 256`). Homepage stays `https://pypi.org/project/optmux/`. Commit it, then `homebrew/upload.sh` to push it to the tap

## Homebrew Tap

- Repo: `netj/homebrew-tap` (on GitHub); `homebrew/optmux.rb` in this repo is the source of truth for its `optmux.rb`
- `optmux.rb` runs `uv sync --frozen --no-dev --no-editable` at install time into `libexec` (deps pinned by `uv.lock`, nothing fetched at runtime), and depends on `tmux`, `netj/tap/wtcode`, `lazygit`, `git-delta`, `less`, `fzf`, `universal-ctags`, `gh`
- Shebangs recommended as `#!/usr/bin/env optmux` (not `uvx`, which hits PyPI on every run)
- Update via `homebrew/upload.sh` (uploads `homebrew/optmux.rb` with `gh api ... --method PUT`; no-op when unchanged)

## tmux-fingers Plugin

- Plugin: `Morantron/tmux-fingers` (TPM-managed)
- The install wizard downloads pre-built binaries from GitHub releases
- **Critical:** Pre-built binaries require `bdw-gc` (Boehm GC) and other runtime dependencies
- `optmux/data/plugins-update.sh` now auto-installs missing dependencies via Homebrew
- Dependencies: `bdw-gc`, `pcre2`, `libevent`, `libyaml`
- Config: `set -g @fingers-skip-wizard '1'` in `optmux-tmux.conf` to skip the install wizard after initial setup

## Testing

```bash
uv run optmux ./example.optmux.yaml
```

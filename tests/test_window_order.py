"""Window placement and reordering from optmux-tmux.conf (real tmux, private socket):
new windows open after the current one, N/P move a window and wrap around the ends,
and the window menu has Move To First / Move To Last."""

import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from optmux import cli, menu

TMUX_CONF = Path(__file__).parent.parent / "optmux" / "data" / "tmux.conf"


def conf_line(pattern):
    lines = [l for l in TMUX_CONF.read_text().splitlines() if re.match(pattern, l)]
    assert len(lines) == 1, (pattern, lines)
    return lines[0]


@pytest.fixture
def tmux(tmp_path):
    if shutil.which("tmux") is None:
        pytest.skip("tmux not installed")
    sock = "optmux-test-" + uuid.uuid4().hex[:8]

    def run(*args):
        return subprocess.run(["tmux", "-f", "/dev/null", "-L", sock, *args],
                              capture_output=True, text=True)

    def source(text):
        f = tmp_path / ("cmd-%s.conf" % uuid.uuid4().hex[:8])
        f.write_text(text + "\n")
        out = run("source-file", str(f))
        assert out.returncode == 0, out.stderr

    def press(key):
        # replay what the prefix key is bound to (no client is attached to send the key itself)
        bound = run("list-keys", "-T", "prefix", key).stdout
        source(re.sub(r"^bind-key\s+(-r\s+)?-T\s+prefix\s+\S+\s+", "", bound.strip()))

    def windows():
        out = run("list-windows", "-F", "#{window_index}:#{window_name}#{?window_active,*,}").stdout
        return " ".join(out.split())

    run("new-session", "-d", "-s", "t", "-n", "A", "-x", "80", "-y", "24")
    source("\n".join([
        conf_line(r"set -g renumber-windows "),
        conf_line(r"unbind  c; bind  c "),
        conf_line(r"unbind \^C; bind \^C "),
        conf_line(r"bind -r N "),
        conf_line(r"bind -r P "),
    ]))
    run.source, run.press, run.windows = source, press, windows
    yield run
    run("kill-server")


def add_windows(tmux, *names):
    for name in names:
        tmux("new-window", "-n", name)


def test_new_window_opens_right_after_the_current_one(tmux):
    add_windows(tmux, "B", "C")
    tmux("select-window", "-t", ":A")
    tmux.press("c")
    tmux("rename-window", "new")
    assert tmux.windows() == "0:A 1:new* 2:B 3:C"
    tmux.press("C-c")
    assert tmux.windows().startswith("0:A 1:new 2:")
    assert tmux.windows().endswith(" 3:B 4:C")


def test_closing_a_window_renumbers_the_rest(tmux):
    add_windows(tmux, "B", "C")
    tmux("kill-window", "-t", ":B")
    assert tmux.windows() == "0:A 1:C*"


def test_N_moves_right_and_wraps_from_last_to_first(tmux):
    add_windows(tmux, "B", "C")
    tmux("select-window", "-t", ":B")
    tmux.press("N")
    assert tmux.windows() == "0:A 1:C 2:B*"
    tmux.press("N")
    assert tmux.windows() == "0:B* 1:A 2:C"
    tmux.press("N")
    assert tmux.windows() == "0:A 1:B* 2:C"


def test_P_moves_left_and_wraps_from_first_to_last(tmux):
    add_windows(tmux, "B", "C")
    tmux("select-window", "-t", ":B")
    tmux.press("P")
    assert tmux.windows() == "0:B* 1:A 2:C"
    tmux.press("P")
    assert tmux.windows() == "0:A 1:C 2:B*"


def test_N_and_P_leave_a_lone_window_alone(tmux):
    tmux.press("N")
    tmux.press("P")
    assert tmux.windows() == "0:A*"


def test_window_menu_has_move_to_first_and_last_after_swaps():
    items = menu.render_context("window", cli.load_bundled_defaults()["menu"]["window"])
    swap_right = items.index("Swap Right'")
    first = items.index("'Move To First' '<' { move-window -b -t :^")
    last = items.index("'Move To Last' '>' { move-window -a -t :$")
    assert swap_right < first < last < items.index("Swap Marked'")

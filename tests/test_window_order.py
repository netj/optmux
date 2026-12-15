"""Window placement and reordering from optmux-tmux.conf (real tmux, private socket):
new windows open after the current one, N/P move a window and wrap around the ends,
H/L move it to the first/last place, and the window menu does the same to the window
it was opened on. Also which of its prefix keys repeat (bind -r)."""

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
        conf_line(r"unbind H; bind H "),
        conf_line(r"unbind L; bind L "),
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


def test_H_and_L_move_to_the_first_and_last_place(tmux):
    add_windows(tmux, "B", "C", "D")
    tmux("select-window", "-t", ":C")
    tmux.press("H")
    assert tmux.windows() == "0:C* 1:A 2:B 3:D"
    tmux.press("L")
    assert tmux.windows() == "0:A 1:B 2:D 3:C*"


REPEATING = {"C-n": "next-window", "C-p": "previous-window", "C-o": "select-pane -t :.+",
             "O": "rotate-window", "M-o": "rotate-window -D"}
ONCE = ["n", "p", "o", "H", "L", "c", "C-c"]


def test_keys_pressed_in_a_row_repeat(tmux):
    # tmux-sensible binds C-n/C-p without -r before this config re-binds them
    tmux.source("bind C-n next-window\nbind C-p previous-window")
    tmux.source("\n".join(conf_line(r"bind (-r )?\s*%s\s" % re.escape(k)) for k in [*REPEATING, "n", "p", "o"]))
    for key, command in REPEATING.items():
        bound = tmux("list-keys", "-T", "prefix", key).stdout.split(None, 5)
        assert bound[1] == "-r" and " ".join(bound[5].split()) == command, (key, bound)
    for key in ONCE:
        assert " -r " not in tmux("list-keys", "-T", "prefix", key).stdout, key


def window_menu_items():
    return menu.render_context("window", cli.load_bundled_defaults()["menu"]["window"])


def menu_command(items, title):
    """The command block of the menu item titled `title`, without its outer braces."""
    start = items.index("{", items.index(title))
    depth = 0
    for end in range(start, len(items)):
        depth += {"{": 1, "}": -1}.get(items[end], 0)
        if depth == 0:
            return items[start + 1:end].strip()


def test_window_menu_moves_use_the_prefix_keys_in_order():
    items = window_menu_items()
    order = [items.index(t) for t in (
        "Swap Left' 'P'", "Swap Right' 'N'", "'Move To First' 'H'", "'Move To Last' 'L'", "Swap Marked'")]
    assert order == sorted(order)
    assert items.count("Swap Left'") == 1 and items.count("Swap Right'") == 1  # "*" didn't add tmux's own


@pytest.mark.parametrize("title, on, expected", [
    ("Swap Right'", "B", "0:A 1:C 2:B* 3:D"),
    ("Swap Right'", "D", "0:D* 1:A 2:B 3:C"),
    ("Swap Left'", "C", "0:A 1:C* 2:B 3:D"),
    ("Swap Left'", "A", "0:B 1:C 2:D 3:A*"),
    ("'Move To First'", "C", "0:C* 1:A 2:B 3:D"),
    ("'Move To Last'", "B", "0:A 1:C 2:D 3:B*"),
])
def test_window_menu_moves_the_window_it_was_opened_on(tmux, title, on, expected):
    # a right-click menu's commands see its window in formats, while :+1/:-1 count from the
    # current window: replay the item with the menu's window filled in, from another window
    add_windows(tmux, "B", "C", "D")
    target = tmux("display-message", "-p", "-t", ":" + on, "#{window_id}").stdout.strip()
    tmux("select-window", "-t", ":A" if on != "A" else ":B")
    command = menu_command(window_menu_items(), title)
    command = command.replace("#{window_id}", target, 1)
    tmux.source(command)
    assert tmux.windows() == expected

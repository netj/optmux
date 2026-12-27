"""optmux-join: move a pane or a window into the previous window (real tmux, private socket)"""

import os
import subprocess
from pathlib import Path

import pytest

from tests.conftest import skip_no_tmux

SCRIPT = Path(__file__).parent.parent / "optmux" / "data" / "bin" / "optmux-join"

pytestmark = skip_no_tmux


@pytest.fixture
def server(tmp_path_factory):
    sock = str(tmp_path_factory.mktemp("jn") / "s")
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "OPTMUX_JOIN_MIN_WIDTH")}

    def tmux(*args):
        return subprocess.run(["tmux", "-S", sock, "-f", "/dev/null", *args],
                              capture_output=True, text=True, check=True, env=env).stdout.strip()

    def join(what, pane):
        subprocess.run([str(SCRIPT), what, pane], check=True, env={**env, "TMUX": f"{sock},0,0"})

    yield tmux, join
    subprocess.run(["tmux", "-S", sock, "kill-server"], capture_output=True, env=env)


def panes(tmux, fmt="#{window_index} #{pane_id}"):
    return tmux("list-panes", "-s", "-t", "s", "-F", fmt).splitlines()


def start(tmux, width=200, height=50):
    """Window 1 with one pane; returns a maker of further windows, each returning its pane."""
    tmux("new-session", "-d", "-s", "s", "-x", str(width), "-y", str(height), "sleep 60")
    tmux("set", "-g", "base-index", "1")
    tmux("move-window", "-r", "-t", "s")
    return lambda: tmux("new-window", "-t", "s", "-P", "-F", "#{pane_id}", "sleep 60")


@pytest.mark.parametrize("width, beside", [(200, True), (100, False)])
def test_pane_joins_the_previous_window(server, width, beside):
    tmux, join = server
    window = start(tmux, width=width)
    second = window()
    window()
    join("pane", second)
    first = panes(tmux)[0].split()[1]
    assert panes(tmux)[:2] == [f"1 {first}", f"1 {second}"]
    assert tmux("display-message", "-p", "-t", "s", "#{window_index} #{pane_id}") == f"1 {second}"
    top, left = tmux("display-message", "-p", "-t", second, "#{pane_top} #{pane_left}").split()
    assert (int(left) > 0, int(top) > 0) == (beside, not beside)


def test_window_merges_in_order_and_keeps_its_active_pane(server):
    tmux, join = server
    window = start(tmux)
    a = window()
    b = tmux("split-window", "-t", a, "-P", "-F", "#{pane_id}", "sleep 60")
    c = tmux("split-window", "-t", b, "-P", "-F", "#{pane_id}", "sleep 60")
    tmux("select-pane", "-t", b)
    order = [l.split()[1] for l in panes(tmux)]
    join("window", b)
    assert panes(tmux) == [f"1 {p}" for p in order]
    assert tmux("display-message", "-p", "-t", "s", "#{pane_id}") == b
    heights = [int(tmux("display-message", "-p", "-t", p, "#{pane_height}")) for p in (a, b, c)]
    assert max(heights) - min(heights) <= 1


def test_first_window_wraps_to_the_last(server):
    tmux, join = server
    window = start(tmux)
    window()
    last = window()
    first = panes(tmux)[0].split()[1]
    join("pane", first)
    on = dict(reversed(l.split()) for l in panes(tmux))
    assert on[first] == on[last]


def test_only_window_stays_as_it_is(server):
    tmux, join = server
    start(tmux)
    tmux("split-window", "-t", "s", "sleep 60")
    before = panes(tmux)
    join("window", before[0].split()[1])
    assert panes(tmux) == before


def test_merges_even_when_panes_get_small(server):
    tmux, join = server
    window = start(tmux, width=80, height=12)
    a = window()
    for _ in range(3):
        tmux("split-window", "-t", a, "sleep 60")
        tmux("select-layout", "-t", a, "tiled")
    join("window", a)
    assert {l.split()[0] for l in panes(tmux)} == {"1"} and len(panes(tmux)) == 5


def size(tmux, pane):
    return tuple(map(int, tmux("display-message", "-p", "-t", pane, "#{pane_width} #{pane_height}").split()))


def test_merging_one_pane_leaves_the_columns_there_as_they_were(server):
    tmux, join = server
    window = start(tmux)
    first = panes(tmux)[0].split()[1]
    narrow = tmux("split-window", "-h", "-l", "49", "-t", first, "-P", "-F", "#{pane_id}", "sleep 60")
    second = window()
    before = size(tmux, narrow)[0] / size(tmux, first)[0]
    join("window", second)
    assert size(tmux, narrow)[0] / size(tmux, first)[0] == pytest.approx(before, rel=0.1)


def test_merging_many_panes_on_a_small_terminal_keeps_the_rows_there(server):
    tmux, join = server
    window = start(tmux, width=80, height=24)
    tall = panes(tmux)[0].split()[1]
    short = tmux("split-window", "-l", "4", "-t", tall, "-P", "-F", "#{pane_id}", "sleep 60")
    a = window()
    for _ in range(4):
        tmux("split-window", "-t", a, "sleep 60")
        tmux("select-layout", "-t", a, "tiled")
    join("window", a)
    assert len(panes(tmux)) == 7
    assert size(tmux, tall)[0] == size(tmux, short)[0] == 80  # not re-tiled
    widths = [size(tmux, p)[0] for p in (l.split()[1] for l in panes(tmux)) if p not in (tall, short)]
    assert max(widths) - min(widths) <= 1


def test_the_size_that_counts_is_the_window_looked_at(server):
    tmux, join = server
    window = start(tmux, width=200)
    second = window()
    tmux("resize-window", "-t", second, "-x", "90", "-y", "50")
    join("pane", second)
    assert tmux("display-message", "-p", "-t", second, "#{pane_left}") == "0"

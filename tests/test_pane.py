"""optmux-pane: where a new pane goes and what it gets (real tmux, private socket)."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

from conftest import skip_no_tmux
from optmux import menu
from optmux.actions import literal
from optmux.cli import generate_shortcut_line

DATA = Path(__file__).parent.parent / "optmux" / "data"
sys.dont_write_bytecode = True  # (a __pycache__ in data/bin would be installed as if it were a script)
pytestmark = [pytest.mark.e2e, skip_no_tmux]


def wait_for(check, seconds=10):
    deadline = time.time() + seconds
    while not (value := check()):
        assert time.time() < deadline, "timed out"
        time.sleep(0.05)
    return value


class Server:
    def __init__(self, root):
        self.root = Path(root)
        self.socket = str(self.root / "s")
        self.optmux_dir = self.root / "optmux"
        shutil.copytree(DATA / "bin", self.optmux_dir / "bin")
        self.work = self.root / "a #{b} ##[c] dir é"  # (formats, and non-ASCII, in the pane's directory)
        self.work.mkdir()
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "LC_ALL", "LC_CTYPE", "LANG")}
        self.env.update(OPTMUX_DIR=str(self.optmux_dir), SHELL="/bin/bash", TERM="screen")

    def tmux(self, *args, check=True):
        return subprocess.run(["tmux", "-u", "-f", "/dev/null", "-S", self.socket, *args],
                              check=check, capture_output=True, text=True, env=self.env).stdout.rstrip("\n")

    def run(self, *args, cwd=None):
        """Run optmux-pane as from a pane or a binding (its `tmux` finds this server through $TMUX)."""
        env = dict(self.env, TMUX=f"{self.socket},0,0")
        return subprocess.run([str(self.optmux_dir / "bin" / "optmux-pane"), "--from", self.origin, *args],
                              capture_output=True, text=True, env=env, cwd=cwd)

    def pane(self, *args):
        p = self.run(*args)
        assert (p.returncode, p.stdout, p.stderr) == (0, "", "")

    def panes(self):
        rows = self.tmux("list-panes", "-s", "-F", "#{pane_id} #{window_id} #{pane_active} #{window_zoomed_flag} #{pane_top}")
        return {r.split()[0]: dict(zip(("window", "active", "zoomed", "top"), r.split()[1:])) for r in rows.splitlines()}

    def new(self):
        ids = [p for p in self.panes() if p != self.origin]
        assert len(ids) == 1, ids
        return ids[0]

    def show(self, pane, fmt):
        return self.tmux("display-message", "-p", "-t", pane, fmt)

    def zoomed(self):
        return self.show(self.origin, "#{window_zoomed_flag}") == "1"


@pytest.fixture
def server():
    root = tempfile.mkdtemp(prefix="op", dir="/tmp")  # (a socket's path must be short)
    s = Server(root)
    s.tmux("new-session", "-d", "-x", "100", "-y", "30", "-c", literal(str(s.work)), "sleep 600")
    s.tmux("set-option", "-g", "default-shell", "/bin/bash")
    s.origin = s.show("", "#{pane_id}")
    # optmux-pane reads the origin's directory, which tmux cannot tell until the pane's process has got there
    wait_for(lambda: s.show(s.origin, "#{pane_current_path}") == os.path.realpath(s.work))
    yield s
    s.tmux("kill-server", check=False)
    shutil.rmtree(root, ignore_errors=True)


def test_splits_above_in_the_panes_directory_and_zooms(server):
    server.pane("--zoom")
    new = server.new()
    panes = server.panes()
    assert panes[new]["active"] == "1" and panes[new]["zoomed"] == "1" and panes[new]["top"] == "0"
    wait_for(lambda: server.show(new, "#{pane_current_path}") == os.path.realpath(server.work))


def test_below_and_session_directory_without_zoom(server, tmp_path):
    server.pane("--below", "--cwd", str(tmp_path), "--", "sleep 600")
    new = server.new()
    assert int(server.panes()[new]["top"]) > 0 and not server.zoomed()
    wait_for(lambda: server.show(new, "#{pane_current_path}") == os.path.realpath(tmp_path))


def test_a_short_pane_is_split_across_the_window(server):
    server.tmux("split-window", "-h", "-d", "sleep 600")
    server.tmux("split-window", "-v", "-b", "-d", "-l", "26", "-t", server.origin, "sleep 600")  # 3 rows left
    before = set(server.panes())
    server.pane()
    new, = set(server.panes()) - before
    assert server.show(new, "#{pane_width}") == "100"


@pytest.mark.parametrize("zoomed, lone, expect", [(False, True, True), (True, False, True), (False, False, False)])
def test_a_detached_split_keeps_the_origin_zoomed(server, zoomed, lone, expect):
    if not lone:
        server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    if zoomed:
        server.tmux("resize-pane", "-Z", "-t", server.origin)
    server.pane("--zoom", "--detached", "--", "sleep 600")
    assert server.panes()[server.origin]["active"] == "1" and server.zoomed() == expect


DIES_UNZOOMED = pytest.mark.xfail(strict=True, reason="tmux unzooms a window again when a pane in it dies")


@pytest.mark.parametrize("zoomed", [pytest.param(True, marks=DIES_UNZOOMED), False])
def test_keep_zoom_hands_the_zoom_back_and_rm_cleans_up(server, tmp_path, zoomed):
    server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    if zoomed:
        server.tmux("resize-pane", "-Z", "-t", server.origin)
    temp = tmp_path / "t"
    temp.write_text("x")
    server.pane("--zoom", "--keep-zoom", "--rm", str(temp), "--", f"sleep 0.3; cp {temp} {tmp_path}/copy")
    wait_for(lambda: len(server.panes()) == 2)
    assert (tmp_path / "copy").exists() and not temp.exists()
    assert server.zoomed() == zoomed


def test_a_detached_split_keeps_the_zoom_after_it_ends(server):
    server.pane("--zoom", "--detached", "--", "sleep 0.3")
    wait_for(lambda: len(server.panes()) == 1)
    server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    server.tmux("resize-pane", "-Z", "-t", server.origin)
    server.pane("--zoom", "--detached", "--", "sleep 0.3")
    wait_for(lambda: len(server.panes()) == 2)
    wait_for(server.zoomed)
    assert "pane-exited[" not in server.tmux("show-hooks", "-w", "-t", server.origin)  # the hook removed itself


@pytest.mark.parametrize("remain, status, stays", [("never", 1, False), ("on-error", 0, False), ("on-error", 1, True), ("always", 0, True)])
def test_remain_holds_the_pane_open(server, remain, status, stays):
    server.pane("--remain", remain, "--", f"sleep 0.2; exit {status}")
    new = server.new()
    if stays:
        wait_for(lambda: "Press Return/Enter" in server.tmux("capture-pane", "-p", "-J", "-t", new))
    else:
        wait_for(lambda: new not in server.panes())


def test_finds_editor_starts_once_its_pane_is_zoomed(server, tmp_path):
    loader = SourceFileLoader("optmux_find_for_pane", str(DATA / "bin" / "optmux-find"))
    find = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(find)
    server.pane("--zoom", "--", find.after_zoom(f"sh -c 'stty size >{tmp_path}/size; sleep 600'"))
    wait_for(lambda: (tmp_path / "size").exists() and (tmp_path / "size").read_text().endswith("\n"))
    assert (tmp_path / "size").read_text().split()[0] == server.show(server.new(), "#{pane_height}")


def test_several_command_words_and_the_temp_file_names_are_quoted(server, tmp_path):
    temp = tmp_path / "it's a temp"
    temp.write_text("x")
    server.pane("--rm", str(temp), "--", "sh", "-c", 'printf "%s|" "$@" >"$0"', str(tmp_path / "out"), "a b", "it's", "$HOME #{x}")
    wait_for(lambda: not temp.exists())
    assert (tmp_path / "out").read_text() == "a b|it's|$HOME #{x}|"


@pytest.mark.parametrize("place", ["--window", "--float"])
def test_a_window_goes_right_after_the_one_it_was_opened_from(server, place):
    server.tmux("new-window", "-d", "-n", "later", "sleep 600")
    server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    server.tmux("resize-pane", "-Z", "-t", server.origin)  # (so --float is a window too)
    before = set(server.panes())
    server.pane(place, "--detached", "--", "sleep 600")
    new, = set(server.panes()) - before
    order = server.tmux("list-windows", "-F", "#{window_id}").split()
    origin, later = order[0], order[-1]
    assert order == [origin, server.panes()[new]["window"], later]


def test_window_and_detached_window(server):
    server.pane("--window", "--detached", "--", "sleep 600")
    new = server.new()
    panes = server.panes()
    assert panes[new]["window"] != panes[server.origin]["window"] and panes[new]["active"] == "1"
    assert server.show("", "#{pane_id}") == server.origin
    server.tmux("kill-pane", "-t", new)
    server.pane("--window")
    assert server.show("", "#{pane_id}") == server.new()


def test_float_is_a_window_while_zoomed(server):
    server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    server.tmux("resize-pane", "-Z", "-t", server.origin)
    before = set(server.panes())
    server.pane("--float", "--detached", "--", "sleep 600")
    new, = set(server.panes()) - before
    assert server.panes()[new]["window"] != server.panes()[server.origin]["window"] and server.zoomed()


@pytest.mark.parametrize("args, prompt", [
    (["--float", "--detached"], "Select this pane, then press Return/Enter"),
    (["--detached"], "Select this pane, then press Return/Enter"),
    (["--window", "--detached"], "$?. Press Return/Enter"),
    (["--float"], "$?. Press Return/Enter"),
])
def test_a_held_pane_without_the_focus_says_to_select_it(server, args, prompt):
    server.pane(*args, "--remain", "on-error", "--", "exit 3")
    new = server.new()
    screen = lambda: server.tmux("capture-pane", "-p", "-J", "-t", new)  # noqa: E731
    wait_for(lambda: "to dismiss" in screen())
    assert prompt.replace("$?", "Exit status 3") in screen()


def test_send_keys_types_each_line_into_the_new_pane(server, tmp_path):
    server.pane("--detached", "--send-keys", f"echo '#{{x}}' >{tmp_path}/a\n\necho -n >{tmp_path}/b")
    wait_for(lambda: (tmp_path / "b").exists())
    assert (tmp_path / "a").read_text() == "#{x}\n"


@pytest.mark.parametrize("quiet", [False, True])
def test_when_nothing_can_be_opened_it_says_so_and_cleans_up(server, tmp_path, quiet):
    temp = tmp_path / "t"
    temp.write_text("x")
    server.tmux("resize-window", "-y", "2")
    server.tmux("split-window", "-v", "-d", "sleep 600", check=False)
    before = set(server.panes())
    p = server.run(*(["--quiet"] if quiet else []), "--print", "--rm", str(temp), "--", "sleep 600")
    assert set(server.panes()) == before and not temp.exists()
    assert p.stdout == ""
    if quiet:
        assert (p.returncode, p.stderr) == (0, "")
    else:
        assert p.returncode == 1 and p.stderr.startswith("optmux-pane: ")


@pytest.mark.parametrize("place", ["--above", "--window", "--float"])
def test_print_gives_the_new_panes_id(server, place):
    p = server.run(place, "--print", "--", "sleep 600")
    assert (p.returncode, p.stdout, p.stderr) == (0, server.new() + "\n", "")


def test_relative_paths_are_the_callers(server, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "t").write_text("x")
    p = server.run("--cwd", "sub", "--rm", "t", "--", "pwd >here", cwd=tmp_path)
    assert (p.returncode, p.stderr) == (0, "")
    wait_for(lambda: not (tmp_path / "t").exists())
    assert os.path.realpath((tmp_path / "sub" / "here").read_text().strip()) == os.path.realpath(tmp_path / "sub")


# tmux takes an argument's trailing `;` for the end of the command
def test_a_trailing_semicolon_is_the_callers(server, tmp_path):
    server.pane("--", f"find {tmp_path} -maxdepth 0 -exec touch {tmp_path}/found \\;")
    wait_for(lambda: (tmp_path / "found").exists())
    server.pane("--detached", "--send-keys", f"echo hi >{tmp_path}/typed;\n;")
    wait_for(lambda: (tmp_path / "typed").exists())


@pytest.mark.parametrize("command", ["true # note", "sleep 0.1 &", "cat >/dev/null <<E\nx\nE"])
def test_the_temp_file_is_removed_however_the_command_ends(server, tmp_path, command):
    temp = tmp_path / "t"
    temp.write_text("x")
    server.pane("--rm", str(temp), "--", command)
    wait_for(lambda: not temp.exists())


def test_a_temp_file_needs_a_command_to_remove_it_after(server, tmp_path):
    (tmp_path / "t").write_text("x")
    p = server.run("--rm", str(tmp_path / "t"))
    assert p.returncode == 2 and "--rm" in p.stderr and len(server.panes()) == 1


def test_a_detached_split_from_another_pane_leaves_the_focus_and_zoom(server):
    server.tmux("split-window", "-d", "-l", "8", "sleep 600")
    active, other = server.origin, next(p for p in server.panes() if p != server.origin)
    server.tmux("resize-pane", "-Z", "-t", active)
    server.origin = other
    server.pane("--zoom", "--detached", "--", "sleep 600")
    server.origin = active
    assert server.panes()[active]["active"] == "1" and server.zoomed()


@pytest.mark.parametrize("command", ["exec true", "exit 3", "set -e; false"])
def test_the_temp_file_is_removed_when_the_command_ends_its_shell(server, tmp_path, command):
    temp = tmp_path / "it's t"
    temp.write_text("x")
    server.pane("--rm", str(temp), "--", command)
    wait_for(lambda: not temp.exists())


@pytest.mark.parametrize("option", ["--zoom=false", "--detached=no", "--quiet=1"])
def test_a_switch_takes_no_value(server, option):
    p = server.run(option, "--", "sleep 600")
    assert p.returncode == 2 and "unknown option" in p.stderr and len(server.panes()) == 1


def test_from_by_index_still_means_that_pane_after_the_split(server):
    server.tmux("split-window", "-d", "-l", "5", "sleep 600")
    server.tmux("resize-pane", "-Z", "-t", server.origin)
    origin = server.origin
    server.origin = ":." + server.show(origin, "#{pane_index}")
    before = set(server.panes())
    server.pane("--keep-zoom", "--", "sleep 600")
    new, = set(server.panes()) - before
    assert f"select-pane -Z -t '{origin}'" in server.show(new, "#{pane_start_command}").replace("\\", "")


def test_a_held_open_command_may_use_the_wrappers_own_heredoc_word(server, tmp_path):
    server.pane("--remain", "on-error", "--", f"cat >{tmp_path}/out <<EOC\nhi\nEOC\ntouch {tmp_path}/done")
    wait_for(lambda: (tmp_path / "done").exists())
    assert (tmp_path / "out").read_text() == "hi\n"


def test_a_directory_that_is_not_there_is_an_error(server):
    p = server.run("--cwd", "/no/such/dir")
    assert p.returncode == 1 and "no such directory" in p.stderr and len(server.panes()) == 1


# -- the bindings and menu items as tmux reads them, pressed in an attached client ------------------------

# formats, style brackets, every kind of quote, `$`, `;`, `\`, and more than one line
AWKWARD = """printf '%s|' '#{pane_id}' '##' '#[fg=red]' '##[x]' "#S" '$HOME' "a\\"b" 'c;d' 'e\\f' '#(echo no)' "it's" ~ >OUT
echo "${SHELL##*/}" >>OUT"""


def expected(out):
    env = dict(os.environ, SHELL="/bin/bash")
    subprocess.run(["bash", "-c", AWKWARD.replace("OUT", str(out))], check=True, env=env)
    return out.read_text()


@pytest.fixture
def client(server):
    outer = str(server.root / "o")

    def tmux(*args):
        return subprocess.run(["tmux", "-f", "/dev/null", "-S", outer, *args], check=True, capture_output=True, text=True, env=server.env).stdout

    tmux("new-session", "-d", "-x", "100", "-y", "30", f"tmux -u -S {server.socket} attach")
    wait_for(lambda: server.tmux("list-clients"))
    yield tmux
    tmux("kill-server")


def press_binding(server, client, value, tmp_path):
    conf = tmp_path / "bind.conf"
    conf.write_text(generate_shortcut_line("C-M-x", value))
    server.tmux("source-file", str(conf))
    client("send-keys", "C-M-x")


@pytest.mark.parametrize("opts", [{}, {"new_window": True}, {"detached": True, "remain": False}])
def test_a_shortcut_runs_its_command_as_written(server, client, tmp_path, opts):
    out = tmp_path / "out"
    want = expected(tmp_path / "want")
    press_binding(server, client, {"command": AWKWARD.replace("OUT", str(out)), **opts}, tmp_path)
    wait_for(lambda: out.exists() and out.read_text().count("\n") == want.count("\n"))
    assert out.read_text() == want


@pytest.mark.parametrize("command, want", [
    (AWKWARD.replace('"#S" ', ""), None),  # (literal text, apart from what a menu expands itself)
    ("echo '#{pane_id}' '##{pane_id}' >OUT", "{origin} #{{pane_id}}\n"),  # formats get their values once, as ever
    ("echo plain >OUT", "plain\n"),
])
def test_a_menu_item_expands_its_command_once(server, client, tmp_path, command, want):
    out = tmp_path / "out"
    item = menu.render_context("pane", [{"key": "e", "command": command.replace("OUT", str(out))}])
    conf = tmp_path / "menu.conf"
    conf.write_text(f"bind -n C-M-x display-menu -x C -y C {item}\n")
    server.tmux("source-file", str(conf))
    client("send-keys", "C-M-x")
    wait_for(lambda: "(e)" in client("capture-pane", "-p"))
    client("send-keys", "e")
    wait_for(lambda: out.exists() and out.read_text().endswith("\n"))
    if want is not None:
        assert out.read_text() == want.format(origin=server.origin)


@pytest.mark.parametrize("name", ["Vertical Split", "Split Below"])
def test_the_default_menu_splits_open_in_the_session_directory(server, client, tmp_path, name):
    item = menu.render_context("pane", [{"default": name, "key": "e"}])
    conf = tmp_path / "menu.conf"
    conf.write_text(f"bind -n C-M-x display-menu -x C -y C {item}\n")
    server.tmux("source-file", str(conf))
    client("send-keys", "C-M-x")
    wait_for(lambda: "(e)" in client("capture-pane", "-p"))
    client("send-keys", "e")
    wait_for(lambda: len(server.panes()) == 2)
    wait_for(lambda: server.show(server.new(), "#{pane_current_path}") == os.path.realpath(server.work))

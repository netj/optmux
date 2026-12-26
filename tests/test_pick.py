import os
import shutil
import subprocess
from unittest.mock import patch

import pytest

from optmux import cli, pick
from tests.conftest import skip_no_tmux


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


def make_dir(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    return d


def test_record_upserts_by_target(tmp_path):
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/s/1", now=100)
    pick.record_project("dir", a, "a", "/s/2", now=200)
    [p] = pick.load_registry()
    assert (p.last_used, p.sock) == (200, "/s/2")


def test_record_prunes_vanished_targets(tmp_path):
    a, b = make_dir(tmp_path, "a"), make_dir(tmp_path, "b")
    pick.record_project("dir", a, "a", "/s/a", now=1)
    a.rmdir()
    pick.record_project("dir", b, "b", "/s/b", now=2)
    assert [p.target for p in pick.load_registry()] == [str(b)]


def test_forget(tmp_path):
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/s/a")
    pick.forget_project(a)
    assert pick.load_registry() == []


@pytest.mark.parametrize("answer, kept", [(False, 1), (True, 0)])
def test_ctrl_x_forgets_a_stopped_project_only_on_yes(tmp_path, answer, kept):
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", str(tmp_path / "no.sock"))
    with patch.object(pick, "confirm", return_value=answer) as asked:
        assert pick.run(["--stop-or-forget", str(a)]) == 0
    assert "Forget" in asked.call_args[0][0]
    assert len(pick.load_registry()) == kept


@pytest.mark.parametrize("answer, stops", [(False, 0), (True, 1)])
def test_ctrl_x_stops_a_live_project_only_on_yes(tmp_path, answer, stops):
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/s/a")
    live = lambda p: setattr(p, "live", True) or p
    with patch.object(pick, "probe", side_effect=live), \
         patch.object(pick, "confirm", return_value=answer) as asked, \
         patch.object(pick.subprocess, "run") as run:
        pick.run(["--stop-or-forget", str(a)])
    assert "Stop" in asked.call_args[0][0]
    assert run.call_count == stops and (not stops or run.call_args[0][0][-2:] == [str(a), "stop"])
    assert len(pick.load_registry()) == 1  # (stopping never forgets)


def test_ctrl_x_forgets_a_non_canonical_entry(tmp_path):
    a = make_dir(tmp_path, "a")
    odd = str(a) + "/."  # (resolves elsewhere, so forget_project wouldn't match it)
    pick.save_registry([pick.Project(1, "dir", odd, "a", "/nope")])
    with patch.object(pick, "confirm", return_value=True):
        pick.run(["--stop-or-forget", odd])
    assert pick.load_registry() == []


def _answer(keys):
    """confirm() in a child with a pty as its terminal; returns (yes?, what's left unread on the terminal)."""
    import os, pty, select, time
    pid, fd = pty.fork()
    if pid == 0:
        yes = pick.confirm("Forget?")
        r, _, _ = select.select([0], [], [], 0.2)
        os.write(1, b"LEFT:" + (os.read(0, 16) if r else b"") + b"\n")
        os._exit(0 if yes else 1)
    out, status, deadline = b"", None, time.time() + 5
    while b"[y/N]" not in out and time.time() < deadline:  # (keys typed before the prompt are dropped)
        if select.select([fd], [], [], 0.1)[0]:
            out += os.read(fd, 1024)
    os.write(fd, keys)
    while status is None and time.time() < deadline:
        if select.select([fd], [], [], 0.1)[0]:
            try:
                out += os.read(fd, 1024)
            except OSError:
                pass
        done, st = os.waitpid(pid, os.WNOHANG)
        status = st if done else None
    if status is None:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        pytest.fail(f"confirm() hung on {keys!r}: {out!r}")
    return os.waitstatus_to_exitcode(status) == 0, out.split(b"LEFT:")[-1].strip()


@pytest.mark.parametrize("keys, yes", [(b"y", True), (b"Y", True), (b"\r", False), (b"\x04", False), (b"\x03", False), (b"\x1b[A", False)])
def test_confirm_takes_one_key_and_leaves_nothing_behind(keys, yes):
    assert _answer(keys) == (yes, b"")


def test_picker_binds_ctrl_d_to_quit_and_ctrl_x_to_ask(tmp_path):
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    with patch.object(pick.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 130, stdout="")
        pick.choose_with_fzf(pick.pickable())
    binds = [a for a in run.call_args[0][0] if a.startswith("ctrl-")]
    assert "ctrl-d:abort" in binds
    [ctrl_x] = [b for b in binds if b.startswith("ctrl-x:")]
    assert "--stop-or-forget" in ctrl_x and "execute(" in ctrl_x and "execute-silent" not in ctrl_x


def test_picker_prompt_names_the_host(tmp_path):
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    with patch.object(pick.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 130, stdout="")
        pick.choose_with_fzf(pick.pickable(), "auto-optmux", "mybox")
    cmd = run.call_args[0][0]
    assert cmd[cmd.index("--prompt") + 1] == "auto-optmux@mybox> "
    assert cmd[cmd.index("--header") + 1].startswith("choose an optmux project")


@pytest.mark.parametrize("name, short", [("mybox.example.com", "mybox"), ("mybox", "mybox"), ("192.168.1.5", "192.168.1.5"), ("", "localhost")])
def test_short_hostname_drops_the_domain(name, short):
    with patch.object(pick.socket, "gethostname", return_value=name):
        assert pick.short_hostname() == short


@pytest.mark.parametrize("host, prompt", [("mybox", "auto-optmux@mybox> "), (None, "auto-optmux> ")])
def test_menu_prompt_names_the_host(tmp_path, host, prompt):
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    with patch("builtins.input", return_value="1") as ask:
        target = pick.choose_with_menu(pick.pickable(), "auto-optmux", host)
    ask.assert_called_once_with(prompt)
    assert target == str(tmp_path / "a")


@pytest.mark.parametrize("flags, prompt", [([], "auto-optmux@mybox> "), (["--title-without-hostname"], "auto-optmux> ")])
def test_title_without_hostname_opts_out(tmp_path, monkeypatch, flags, prompt):
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    monkeypatch.setattr(pick.shutil, "which", lambda _: "/usr/bin/fzf")
    monkeypatch.setattr(pick.sys.stdin, "isatty", lambda: True, raising=False)
    with patch.object(pick, "short_hostname", return_value="mybox"), patch.object(pick, "choose_with_fzf", return_value=None) as fzf:
        assert pick.run(["--title", "auto-optmux", *flags]) == pick.EXIT_CANCELLED
    host = fzf.call_args[0][2]
    assert (f"auto-optmux@{host}> " if host else "auto-optmux> ") == prompt


def test_confirm_without_a_terminal_is_no():
    with patch.object(pick.os, "open", side_effect=OSError):
        assert pick.confirm("Forget?") is False


def test_garbage_lines_ignored(state):
    (state / "optmux").mkdir(parents=True)
    (state / "optmux" / "projects.tsv").write_text("junk\nx\tdir\t/a\ts\t/k\n")
    assert pick.load_registry() == []


def test_idle_projects_ordered_by_last_use(tmp_path, capsys):
    for i, n in enumerate(["old", "new", "mid"]):
        pick.record_project("dir", make_dir(tmp_path, n), n, str(tmp_path / f"{n}.sock"), now=[1, 3, 2][i])
    assert pick.run(["--list"]) == 0
    sessions = [l.split("\t")[3] for l in capsys.readouterr().out.splitlines()]
    assert sessions == ["new", "mid", "old"]


def test_query_filters_and_empty_exits_1(tmp_path, capsys):
    pick.record_project("dir", make_dir(tmp_path, "alpha"), "alpha", "/nope")
    assert pick.run(["--list", "alp"]) == 0
    assert "alpha" in capsys.readouterr().out
    assert pick.run(["--list", "zzz"]) == pick.EXIT_NOTHING


def test_nothing_registered_exits_1(capsys):
    assert pick.run([]) == pick.EXIT_NOTHING
    assert "no projects" in capsys.readouterr().err


def test_select_launches_start_as_child(tmp_path):
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/nope")
    with patch("subprocess.run") as run:
        assert pick.run(["--select", "1"]) == 0
    argv = run.call_args.args[0]
    assert argv[-2:] == [str(a), "start"]


def _pick_repeatedly(tmp_path, argv, choices, status=0):
    """Run the picker with these answers in turn; returns (exit status, launches, picker calls, pauses)."""
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/nope")
    answers = [str(a) if c else None for c in choices]
    with patch.object(pick.shutil, "which", return_value="/usr/bin/fzf"), \
         patch.object(pick.sys.stdin, "isatty", return_value=True, create=True), \
         patch.object(pick, "choose_with_fzf", side_effect=answers) as fzf, \
         patch.object(pick, "probe", side_effect=lambda p: p), \
         patch.object(pick, "pause", return_value=True) as pause, \
         patch.object(pick.subprocess, "run", return_value=subprocess.CompletedProcess([], status)) as run:
        rc = pick.run(argv)
    launches = sum(c.args[0][-1] == "start" for c in run.call_args_list)
    return rc, launches, fzf.call_count, pause.call_count


def test_picker_comes_back_after_each_detach_until_cancelled(tmp_path, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    assert _pick_repeatedly(tmp_path, [], [True, True, False]) == (pick.EXIT_CANCELLED, 2, 3, 0)


def test_single_match_is_auto_picked_only_the_first_time(tmp_path, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    assert _pick_repeatedly(tmp_path, ["-1"], [False]) == (pick.EXIT_CANCELLED, 1, 1, 0)


def test_failed_launch_waits_for_a_key_before_the_picker_covers_it(tmp_path, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    assert _pick_repeatedly(tmp_path, [], [True, False], status=1) == (pick.EXIT_CANCELLED, 1, 2, 1)


def test_picker_does_not_come_back_after_switching_the_current_server(tmp_path, monkeypatch):
    monkeypatch.setenv("TMUX", "/nope,1,0")
    assert _pick_repeatedly(tmp_path, [], [True]) == (0, 1, 1, 0)


def test_launch_after_the_current_directory_is_removed(tmp_path, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    home, gone = make_dir(tmp_path, "home"), make_dir(tmp_path, "gone")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(gone)
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    cwds = []

    def launch(argv, **_):
        cwds.append(os.getcwd())  # raises if the loop left us in a removed directory
        if gone.exists():
            gone.rmdir()
        return subprocess.CompletedProcess(argv, 0)

    with patch.object(pick.shutil, "which", return_value="/usr/bin/fzf"), \
         patch.object(pick.sys.stdin, "isatty", return_value=True, create=True), \
         patch.object(pick, "choose_with_fzf", side_effect=[str(tmp_path / "a")] * 2 + [None]), \
         patch.object(pick, "probe", side_effect=lambda p: p), \
         patch.object(pick.subprocess, "run", side_effect=launch):
        assert pick.run([]) == pick.EXIT_CANCELLED
    assert cwds == [str(gone), str(home)]


def test_ctrl_x_reload_keeps_the_filters(tmp_path):
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    with patch.object(pick.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 130, stdout="")
        pick.choose_with_fzf(pick.pickable(), filters=["--live", "my (app)"])
    [ctrl_x] = [b for b in run.call_args[0][0] if b.startswith("ctrl-x:")]
    assert ctrl_x.split("+reload:")[1].endswith("--rows --live 'my (app)'")


def test_failed_launch_with_no_terminal_gives_up(tmp_path, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    a = make_dir(tmp_path, "a")
    pick.record_project("dir", a, "a", "/nope")
    with patch.object(pick, "probe", side_effect=lambda p: p), \
         patch.object(pick, "choose_with_menu", return_value=str(a)), \
         patch.object(pick, "pause", return_value=False), \
         patch.object(pick.shutil, "which", return_value=None), \
         patch.object(pick.subprocess, "run", return_value=subprocess.CompletedProcess([], -9)):
        assert pick.run([]) == pick.EXIT_NOTHING


def test_main_dispatches_pick_without_resolving(tmp_path, capsys):
    with patch.object(cli, "resolve_paths") as resolve, pytest.raises(SystemExit) as e:
        cli.main(["pick", "--list"])
    assert e.value.code == pick.EXIT_NOTHING
    resolve.assert_not_called()


@skip_no_tmux
def test_live_session_detected_and_listed_first(tmp_path, capsys):
    short = tmp_path.parent / f"pk{abs(hash(str(tmp_path))) % 10**6}"
    short.mkdir(exist_ok=True)
    sock = str(short / "t.sock")
    try:
        subprocess.run(["tmux", "-S", sock, "-f", "/dev/null", "new-session", "-d", "-s", "live"], check=True)
        pick.record_project("dir", make_dir(tmp_path, "live"), "live", sock, now=1)
        pick.record_project("dir", make_dir(tmp_path, "idle"), "idle", str(short / "none.sock"), now=9)
        assert pick.run(["--list"]) == 0
        lines = [l.split("\t") for l in capsys.readouterr().out.splitlines()]
        assert [(l[0], l[3]) for l in lines] == [("live", "live"), ("idle", "idle")]
        assert pick.run(["--list", "--live"]) == 0
        assert capsys.readouterr().out.count("\n") == 1
    finally:
        subprocess.run(["tmux", "-S", sock, "kill-server"], capture_output=True)


def test_picker_preview_targets_the_exact_session_in_any_shell(tmp_path):
    """fzf quotes {3}; a word starting with `=` would be path expansion in zsh, so the `=` is quoted."""
    pick.record_project("dir", make_dir(tmp_path, "a"), "a", "/nope")
    with patch.object(pick.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 130, stdout="")
        pick.choose_with_fzf(pick.pickable())
    cmd = run.call_args[0][0]
    preview = cmd[cmd.index("--preview") + 1]
    assert "-t '='{3}:" in preview
    zsh = shutil.which("zsh")
    if zsh:
        out = subprocess.run([zsh, "-c", "echo " + preview.split("list-windows ")[1].split(" -F")[0].replace("{3}", "'foo//bar'")],
                             capture_output=True, text=True)
        assert out.stdout.strip() == "-t =foo//bar:", out.stderr

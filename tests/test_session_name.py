import subprocess
import tempfile
from pathlib import Path

import pytest

from optmux.cli import resolve_paths, session_name_for

from conftest import skip_no_tmux


@pytest.mark.parametrize(
    "name, expected",
    [
        ("myproject", "myproject"),
        ("mazic.org", "mazic_org"),
        (".dotfiles", "_dotfiles"),
        ("a:b.c", "a_b_c"),
        ("sp ace#1", "sp ace#1"),
    ],
)
def test_session_name_for(name, expected):
    assert session_name_for(name) == expected


@pytest.mark.parametrize("dirname, expected", [("mazic.org", "mazic_org"), (".dotfiles", "dotfiles")])
def test_dir_mode_session_name(dirname, expected, tmp_path, monkeypatch):
    project = tmp_path / dirname
    project.mkdir()
    monkeypatch.chdir(project)
    assert resolve_paths(None)["session_name"] == expected


@skip_no_tmux
@pytest.mark.parametrize("name", ["mazic.org", ".dotfiles", "a:b"])
def test_tmux_finds_the_session_by_name(name, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    session = session_name_for(name)
    with tempfile.TemporaryDirectory(dir="/tmp") as short:  # (socket paths have a length limit)
        tmux = ["tmux", "-S", str(Path(short) / "s"), "-f", "/dev/null"]
        try:
            subprocess.run([*tmux, "new-session", "-d", "-s", session], check=True)
            subprocess.run([*tmux, "has-session", "-t", session], check=True)
            subprocess.run([*tmux, "set-hook", "-t", session, "client-attached", "display ok"], check=True)
        finally:
            subprocess.run([*tmux, "kill-server"], capture_output=True)


@skip_no_tmux
def test_exact_targets_ignore_prefix_matches(monkeypatch):
    """With only `foo//bar` running, `foo` is not running: tmux's bare `-t foo` would say it is."""
    from optmux.cli import exact, exact_in

    monkeypatch.delenv("TMUX", raising=False)
    with tempfile.TemporaryDirectory(dir="/tmp") as short:
        tmux = ["tmux", "-S", str(Path(short) / "s"), "-f", "/dev/null"]

        def run(*args):
            return subprocess.run([*tmux, *args], capture_output=True, text=True)

        try:
            run("new-session", "-d", "-s", "foo//bar")
            assert run("has-session", "-t", "foo").returncode == 0  # the bug
            assert run("has-session", "-t", exact("foo")).returncode != 0
            assert run("has-session", "-t", exact("foo//bar")).returncode == 0
            assert run("list-panes", "-s", "-t", exact_in("foo")).returncode != 0
            assert run("list-panes", "-s", "-t", exact_in("foo//bar")).returncode == 0
            assert run("set-hook", "-t", exact_in("foo"), "client-attached", "display ok").returncode != 0
            assert run("set-hook", "-t", exact_in("foo//bar"), "client-attached", "display ok").returncode == 0
            assert run("kill-session", "-t", exact("foo")).returncode != 0
            assert run("has-session", "-t", exact("foo//bar")).returncode == 0

            # warp: linking `main//api` windows needs `main//api_v2` not to count as `main//api`
            run("new-session", "-d", "-s", "main")
            run("new-session", "-d", "-s", "main//api_v2")
            assert run("has-session", "-t", exact("main//api")).returncode != 0
            assert run("link-window", "-s", f"{exact_in('main')}0", "-t", exact_in("main//api")).returncode != 0
            assert run("link-window", "-s", f"{exact_in('main')}0", "-t", exact_in("main//api_v2")).returncode == 0
            assert run("has-session", "-t", exact("main//api")).returncode != 0
        finally:
            subprocess.run([*tmux, "kill-server"], capture_output=True)

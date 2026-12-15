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
        (".dotfiles", "dotfiles"),
        ("a:b.c", "a_b_c"),
        ("back\\slash", "back_slash"),
        ("$=@%x", "x"),
        ("sp ace#1", "sp ace#1"),
        ("", "optmux"),
    ],
)
def test_session_name_for(name, expected):
    assert session_name_for(name) == expected


def test_dir_mode_session_name_has_no_dot(tmp_path, monkeypatch):
    project = tmp_path / "mazic.org"
    project.mkdir()
    monkeypatch.chdir(project)
    assert resolve_paths(None)["session_name"] == "mazic_org"


@skip_no_tmux
@pytest.mark.parametrize("name", ["mazic.org", ".dotfiles", "a:b", "back\\slash", "$x", "=y", "@z", "%w"])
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

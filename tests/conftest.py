import re
import shutil
import subprocess

import pytest

HAS_TMUX = shutil.which("tmux") is not None
skip_no_tmux = pytest.mark.skipif(not HAS_TMUX, reason="tmux not found on PATH")


def tmux_at_least(major, minor):
    """Whether tmux is at least major.minor (a `next-3.8` build counts as that)."""
    if not HAS_TMUX:
        return False
    found = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout)
    return bool(found) and (int(found[1]), int(found[2])) >= (major, minor)


skip_old_tmux = pytest.mark.skipif(not tmux_at_least(3, 8), reason="needs tmux 3.8+ (pane-exited fires after the layout is fixed)")
skip_no_fzf = pytest.mark.skipif(shutil.which("fzf") is None, reason="fzf not found on PATH")


@pytest.fixture(autouse=True)
def _not_the_developers_optmux(monkeypatch):
    """Tests run inside an optmux session too: its OPTMUX_DIR (with the developer's own find.json, icons...) is not theirs."""
    monkeypatch.delenv("OPTMUX_DIR", raising=False)
    monkeypatch.delenv("OPTMUX_ICONS", raising=False)


@pytest.fixture
def bundled_defaults():
    """Mirrors optmux-defaults.yaml content (subset for testing)."""
    return {
        "shortcuts": {
            "C-M-c": {"command": "wtcode", "new_window": True, "tip": "wtcode"},
            "C-M-f": {"command": "${VISUAL:-${EDITOR:-vim}} $(fzf || echo .)", "tip": "find file to edit"},
            "C-M-g": {"command": "lazygit", "tip": "lazygit"},
            "C-M-s": {"command": "", "tip": "shell in same dir"},
        }
    }


@pytest.fixture
def sample_optmux_config():
    """Config with various shortcut types + tmux_config."""
    return {
        "shortcuts": {
            "C-M-s": "",
            "C-M-g": "lazygit",
            "C-M-e": {"command": "vim README.md", "new_window": True},
            "E": {"send_keys": "vim .", "zoom": False},
        },
        "tmux_config": {
            "project-settings": "set -g status-style bg=blue\n",
        },
    }


@pytest.fixture
def project_yaml_file(tmp_path):
    """Create a temporary .optmux.yaml project file, return its path."""
    content = """\
session_name: myproject
start_directory: .
+optmux:
  +shortcuts:
    C-M-b: gh browse .
  +tmux_config:
    project-settings: |
      set -g status-style bg=blue
windows:
  - window_name: editor
    panes:
      - vim .
"""
    p = tmp_path / "myproject.optmux.yaml"
    p.write_text(content)
    return p


@pytest.fixture
def personal_yaml_file(tmp_path):
    """Create a temporary personal ~/.optmux.yaml, return its path."""
    content = """\
+optmux:
  +shortcuts:
    C-M-x: htop
"""
    p = tmp_path / ".optmux.yaml"
    p.write_text(content)
    return p


def pytest_addoption(parser):
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="Update golden files with actual output",
    )


@pytest.fixture
def update_golden(request):
    return request.config.getoption("--update-golden")


@pytest.fixture(autouse=True)
def _isolated_state_home(tmp_path_factory, monkeypatch):
    """Starting optmux records the project for `optmux pick`; keep that out of the real home."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))

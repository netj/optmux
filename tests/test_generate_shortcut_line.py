import shlex

from optmux.cli import generate_shortcut_line


def opened(line):
    """The optmux-pane arguments (after --from) a bind line runs: what tmux, then the shell, make of it."""
    quoted = line.rstrip("\n").split("run-shell ", 1)[1]
    assert quoted.startswith("'") and quoted.endswith("'")
    words = shlex.split(quoted[1:-1].replace("'\\''", "'"))
    assert words[:4] == ["$OPTMUX_DIR/bin/optmux-pane", "--from", "#{pane_id}", "--quiet"]
    return words[4:]


def args(key, value):
    return opened(generate_shortcut_line(key, value))


def test_ctrl_meta_uses_bind_n():
    line = generate_shortcut_line("C-M-s", "")
    assert line.startswith("bind -n C-M-s ")


def test_regular_key_uses_bind():
    line = generate_shortcut_line("E", "vim")
    assert line.startswith("bind E ")
    assert "bind -n" not in line


def test_command_string():
    assert args("C-M-g", "lazygit") == ["--zoom", "--", "lazygit"]


def test_command_dict():
    assert args("C-M-e", {"command": "vim"}) == ["--zoom", "--", "vim"]


def test_new_window():
    # no zoom for a window; it is held open on error
    assert args("C-M-c", {"command": "wtcode", "new_window": True}) == ["--window", "--remain", "on-error", "--", "wtcode"]


def test_send_keys():
    assert args("E", {"send_keys": "vim ."}) == ["--zoom", "--send-keys=vim ."]


def test_zoom_false():
    assert args("E", {"send_keys": "vim", "zoom": False}) == ["--send-keys=vim"]


def test_empty_string_split():
    assert args("C-M-s", "") == ["--zoom"]


def test_quoting_and_formats():
    assert args("C-M-x", "echo 'hello'") == ["--zoom", "--", "echo 'hello'"]
    # run-shell expands formats, so `#` is doubled (but not before `[`)
    assert args("C-M-x", "echo '#{x}' ##[y]")[-1] == "echo '##{x}' ##[y]"


def test_detached_split():
    assert args("C-M-b", {"command": "htop", "detached": True}) == ["--zoom", "--detached", "--remain", "on-error", "--", "htop"]


def test_detached_split_no_zoom():
    assert args("C-M-b", {"command": "htop", "detached": True, "zoom": False}) == ["--detached", "--remain", "on-error", "--", "htop"]


def test_detached_split_send_keys():
    # typed into the new pane, so no wrapper around a command
    assert args("C-M-b", {"send_keys": "make test", "detached": True}) == ["--zoom", "--detached", "--send-keys=make test"]


def test_remain():
    assert args("C-M-b", {"command": "htop", "detached": True, "remain": False}) == ["--zoom", "--detached", "--", "htop"]
    assert "always" in args("C-M-b", {"command": "htop", "detached": True, "remain": True})
    # a plain split closes with its command
    assert args("C-M-b", {"command": "htop", "remain": True}) == ["--zoom", "--", "htop"]


def test_float_window():
    assert args("C-M-b", {"command": "htop", "float_window": True, "detached": True}) == [
        "--float", "--detached", "--remain", "on-error", "--", "htop"]
    assert args("C-M-b", {"command": "htop", "float_window": True}) == ["--float", "--remain", "on-error", "--", "htop"]


def test_float_window_send_keys_rejected(capsys):
    # no target names a floating pane
    result = generate_shortcut_line("C-M-b", {"send_keys": "make test", "float_window": True})
    assert result is None
    err = capsys.readouterr().err
    assert "send_keys" in err and "float_window" in err and "C-M-b" in err


def test_float_window_wins_over_new_window(capsys):
    assert args("C-M-b", {"command": "htop", "float_window": True, "new_window": True})[0] == "--float"
    err = capsys.readouterr().err
    assert "mutually exclusive" in err and "C-M-b" in err


def test_detached_window():
    assert args("C-M-b", {"command": "htop", "new_window": True, "detached": True}) == [
        "--window", "--detached", "--remain", "on-error", "--", "htop"]
    assert args("C-M-d", {"send_keys": "echo hi", "new_window": True, "detached": True}) == [
        "--window", "--detached", "--send-keys=echo hi"]


def test_invalid_value_type():
    assert generate_shortcut_line("C-M-x", 42) is None


def test_send_keys_with_remain_rejected(capsys):
    # send_keys implicitly keeps the shell alive; combining with remain is rejected
    result = generate_shortcut_line("C-M-x", {"send_keys": "cmd", "remain": True, "detached": True})
    assert result is None
    err = capsys.readouterr().err
    assert "send_keys" in err and "remain" in err and "C-M-x" in err


def test_tmux_raw_action():
    line = generate_shortcut_line("C-M-z", {"tmux": "resize-pane -Z"})
    assert line == "bind -n C-M-z resize-pane -Z\n"


def test_tmux_raw_action_regular_key():
    line = generate_shortcut_line("z", {"tmux": "resize-pane -Z"})
    assert line == "bind z resize-pane -Z\n"


def test_tip_only_returns_none():
    assert generate_shortcut_line("C-t C-t", {"tip": "last window"}) is None


def test_tip_field_ignored_in_bind():
    assert args("C-M-g", {"command": "lazygit", "tip": "git UI"}) == ["--zoom", "--", "lazygit"]


def test_empty_command_with_tip():
    assert args("C-M-s", {"command": "", "tip": "shell"}) == ["--zoom"]

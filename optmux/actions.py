"""Shared tmux-action compiler for optmux.yaml's `+shortcuts:` and `+menu:` items.

Both sections describe the same vocabulary -- run a shell command or
send_keys, optionally in a new window or floating pane, with zoom/detached/
remain tweaks -- so both compile through build_action_parts() into the same
list of tmux sub-commands. The caller decides how to join them: a shortcut's
bind line joins with ' \\; ' (tmux's separator outside a { } block); a menu
item is already inside '{ }' and joins with plain ' ; '.
"""

import re
import shlex
import sys


def sq(s):  # escape ' for single-quoted tmux string (a title like 2024 arrives from YAML as an int)
    return str(s).replace("'", "'\\''")


def shell_word(s):
    """`s` as one word of a shell command, quoted as lightly as possible to keep bindings readable."""
    if re.fullmatch(r"[\w./:=+-]+", s):
        return s
    return shlex.quote(s) if set('"$`\\!') & set(s) else '"%s"' % s


def literal(s):
    """`s` for run-shell, which expands formats: `#` doubled, except before `[`, which tmux leaves as is."""
    return re.sub(r"#+(?![#\[])", lambda m: m.group() * 2, s)


def pane_parts(flags, command=None, send_keys=None, menu=False):
    """tmux commands that open a pane with optmux-pane (which owns placement, directory and zoom).

    A key binding's text is expanded once, by run-shell, so `#` is escaped. A menu item's is expanded
    once when the menu is drawn (formats in your +command: get their values then) and once more by
    run-shell: text with a `#` goes through a tmux option instead, which the second pass leaves alone.
    """
    parts, words = [], ['"$OPTMUX_DIR/bin/optmux-pane"', '--from "#{pane_id}"', "--quiet", *flags]
    for text, flag, option, value in (
        (send_keys, "--send-keys=", "--send-keys-option", "@_optmux_keys"),
        (command, "-- ", "--command-option", "@_optmux_command"),
    ):
        if text is None:
            continue
        if menu and "#" in text:
            parts.append("set-option -g %s '%s'" % (value, sq(text)))
            words.append("%s %s" % (option, value))
        else:
            words.append(flag + shell_word(literal(text)))
    parts.append("run-shell '%s'" % sq(" ".join(words)))
    return parts


def build_action_parts(opts, label, menu=False):
    """Build the tmux command parts for an action opts dict.

    Supports: +command, +send_keys, +new_window, +float_window, +zoom, +detached,
    +remain. `label` (e.g. "shortcut 'C-M-x'") names the entry in warnings.
    `menu`: the parts are for a display-menu item (see pane_parts). Returns None when the combination is invalid.
    """
    if "send_keys" in opts and "remain" in opts:
        print(
            f"optmux: ignoring {label}: '+remain' is incompatible with "
            "'+send_keys' (the shell stays alive after the command — +send_keys "
            "implicitly means +remain: true; drop '+remain' to silence)",
            file=sys.stderr,
        )
        return None
    use_window = opts.get("new_window", False)
    use_float = opts.get("float_window", False)
    use_zoom = opts.get("zoom", True)
    detached = opts.get("detached", False)
    if use_float and use_window:
        print(
            f"optmux: {label}: '+float_window' and '+new_window' are mutually "
            "exclusive — using +float_window",
            file=sys.stderr,
        )
        use_window = False
    if use_float and "send_keys" in opts:
        print(
            f"optmux: ignoring {label}: '+send_keys' is incompatible with "
            "'+float_window' (no tmux target names a floating pane — it is appended "
            "past ':.+' and sits outside the layout that '{bottom}' & co. walk; use "
            "'+command:' instead, or '+new_window: true')",
            file=sys.stderr,
        )
        return None
    is_split = not (use_window or use_float)
    command = str(opts["command"]).rstrip() if opts.get("command") else None
    send_keys = str(opts["send_keys"]) if "send_keys" in opts else None

    flags = ["--float"] if use_float else ["--window"] if use_window else []
    if is_split and use_zoom:
        flags.append("--zoom")
    if detached:
        flags.append("--detached")
    # Hold open detached actions and new_window/float_window ones (so they don't
    # close before the user sees output/errors).
    remain = opts.get("remain", "on-error") if (detached or use_window or use_float) else False
    if command and send_keys is None and not (remain is False or remain == "never"):
        flags.append("--remain " + ("always" if remain is True or remain == "always" else "on-error"))
    return pane_parts(flags, None if send_keys is not None else command, send_keys, menu)

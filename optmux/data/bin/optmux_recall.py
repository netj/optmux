"""What OPTMUX eXtract and OPTMUX Find share to recall queries: how long the last one stays the starting point, the
log of those typed in the last weeks, and `C-r`, which lists them in a popup "on top of" the picker's.

A popup cannot open another popup (tmux just changes the one it is in), so C-r puts a lookalike of the picker in its
place, in floating panes (tmux 3.7+): its rounded, titled frame, and in it the same fzf with the same list, query
and cursor, given no keys. The picker's popup closes, and from outside any popup the history opens as a popup with
its prompt on the picker's prompt row (this file, run as a script). Then the picker opens again as a popup on the
query picked (showing a copy of the lookalike until its fzf draws), and the lookalike goes. Older tmux: no lookalike.

A picker's side of it, with `d` a directory from `session()`:
1. bind fzf to `binding(d, argv)`, and write `d`'s config with `configure()` before running it;
2. `argv` (run by fzf, the picker still on screen) calls `prepare(d, query, lookalike)`;
3. once fzf is gone, `pressed(d)` says it was C-r, and `hand_off()` leaves the rest to a detached process;
4. which reopens the picker with `--resume D`, where `chosen(d)` gives back what the picker kept and the query.
"""

import contextlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
MAX_QUERY = 200  # characters remembered of a query
RESUME_MINUTES = 5  # how long the last query stays the starting point

QUERY_LOG_DAYS = 28  # how long C-r remembers a query (each one with when it was used)
QUERY_LOG_USES = 50  # times kept per query (enough to count a busy week)

HISTORY_ROWS = 12  # most rows the history popup takes
HISTORY_STYLE = "bg=colour237"  # the history popup's own look, so it reads as something on top, not the picker
HISTORY_FZF_COLORS = "bg:237,bg+:239"
HISTORY_META_WIDTH = 7  # `now ×50`; (+ the tab, shown as one column, + fzf's 2-column gutter = the width of HISTORY_PROMPT)
HISTORY_PROMPT = "history > "  # the queries start under what you type


def is_stale(at, env):
    """Whether a query left at `at` (epoch seconds, 0 when unknown) is too old to start from: more than
    RESUME_MINUTES ago, or what the environment variable `env` says (-1: never)."""
    try:
        minutes = float(os.environ.get(env, RESUME_MINUTES))
    except ValueError:
        minutes = RESUME_MINUTES
    age = time.time() - at
    return age < 0 or (minutes >= 0 and age > minutes * 60)  # (a clock that stepped back is no reason to keep it fresh)


# ---- the log of queries ------------------------------------------------------------------------------------

def load_query_log(path):
    """{query: [epoch seconds it was used, newest first]}, or {} when there is none (or it is unreadable)."""
    try:
        with open(path) as f:
            log = json.load(f)
        times = lambda ts: [float(t) for t in ts if isinstance(t, (int, float)) and math.isfinite(t)]
        return {q: ts for q, ts in ((q, times(ts)) for q, ts in log.items() if isinstance(q, str) and isinstance(ts, list))
                if ts}  # (an entry without a time is of no use)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError):
        try:  # (unreadable: keep it aside, so the next write does not replace 28 days with one query)
            os.replace(path, f"{path}~")
        except OSError:
            pass
        return {}


def log_query(query, path, now=None):
    """Remember that `query` was used now (one line, as typed; blank ones are not worth recalling), and forget
    whatever was last used longer ago than QUERY_LOG_DAYS."""
    query = CONTROL_CHARS.sub(" ", query)[:MAX_QUERY]
    if not query.strip():
        return
    now = time.time() if now is None else now
    log = load_query_log(path)
    log[query] = [now, *log.get(query, [])][:QUERY_LOG_USES]
    cutoff = now - QUERY_LOG_DAYS * 86400
    log = {q: ts for q, ts in log.items() if ts and ts[0] >= cutoff}
    tmp = f"{path}.{os.getpid()}"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(log, f, ensure_ascii=False)
        os.replace(tmp, path)  # (whole or not at all: two popups may be leaving at once)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass  # (no history is no reason to lose what you picked)


def ago(seconds):
    """`now`, `5m`, `3h`, `2d`, `3w`: how long ago, roughly."""
    for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return "now"


def history_rows(log, now=None, extra=()):
    """C-r's list, most recently used first, one row per query: `last used, uses this week \\t query`.
    The first column is a fixed HISTORY_META_WIDTH wide, so the queries start where HISTORY_PROMPT ends, under what you type. Queries in
    `extra` (the M-p histories, e.g. from before the log existed) follow, once, without a time."""
    now = time.time() if now is None else now
    rows = []
    for q, ts in sorted(log.items(), key=lambda kv: -kv[1][0]):
        week = sum(1 for t in ts if now - t < 604800)
        meta = f"{ago(max(0, now - ts[0])):<4}" + (f"×{week}" if week > 1 else "")
        rows.append(f"\x1b[2m{meta:<{HISTORY_META_WIDTH}}\x1b[0m\t{q}")
    rows += [" " * HISTORY_META_WIDTH + "\t" + q for q in dict.fromkeys(CONTROL_CHARS.sub(" ", q) for q in extra) if q.strip() and q not in log]
    return rows


# ---- where things are on screen ----------------------------------------------------------------------------

def tmux(*args, **kw):
    return subprocess.run(["tmux", *args], check=True, **kw)


def has_floating_panes(version):
    """tmux 3.7+ (`new-pane`), going by the server's version (`3.8`, `3.7a`, `next-3.8`)."""
    m = re.search(r"(\d+)\.(\d+)", version)
    return bool(m) and (int(m[1]), int(m[2])) >= (3, 7)


def show_format(fmt, *target):
    return tmux("display-message", "-p", *target, fmt, capture_output=True, text=True).stdout.strip()


def popup_box(client_width, client_height, cols, rows):
    """(left, top, width, height) of the popup this runs in, border included, on the client: tmux centers a popup
    by its last row and column, (size - 1) / 2 + extent / 2 (measured: rows 25-103 of 132 for -h 60%)."""
    width, height = cols + 2, rows + 2
    return (max(0, (client_width - 1) // 2 + width // 2 - width), max(0, (client_height - 1) // 2 + height // 2 - height),
            width, height)


def status_rows(status, position, side):
    """Rows the status line takes on `side` ("top" or "bottom") of the client: `status` is on, off or a number
    of lines, `position` top or bottom."""
    lines = 0 if status == "off" else int(status) if status.isdigit() else 1
    return lines if position == side else 0


def frame(width, height, title):
    """The popup's border, as text: ╭─ TITLE ──╮, │ │ down the sides, ╰──╯."""
    inner = width - 2
    top = ("─" + title + "─" * inner)[:inner]
    return "\x1b[?25l" + "\n".join(["╭" + top + "╮", *(["│" + " " * inner + "│"] * (height - 2)), "╰" + "─" * inner + "╯"])


def shell(script, *args):
    """A popup or pane command: `sh -c script`, so the user's own shell (fish ...) never reads it."""
    return shlex.join(["sh", "-c", script, "sh", *args])


def directory_flags(flag, directory):
    """`flag directory` for a tmux command that expands formats in it (`#` doubled), if there is one."""
    return [flag, directory.replace("#", "##")] if directory and os.path.isdir(directory) else []


# ---- C-r ---------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def session(prefix):
    """A private directory for what C-r needs from this run; gone with it, unless handed over."""
    d = tempfile.mkdtemp(prefix=prefix)
    try:
        yield d
    finally:
        if not os.path.exists(os.path.join(d, "handoff")):
            shutil.rmtree(d, ignore_errors=True)


def binding(d, argv):
    """fzf's option for C-r: run `argv` while the picker is still on screen, leave a mark, and leave."""
    return f"--bind=ctrl-r:execute-silent({shlex.join(argv)}; touch {shlex.quote(os.path.join(d, 'ctrl-r'))})+accept"


def pressed(d):
    """Whether fzf was left by C-r (a binding, not a key fzf reports: it left a mark, taken away here)."""
    try:
        os.unlink(os.path.join(d, "ctrl-r"))
        return True
    except FileNotFoundError:
        return False


def configure(d, **config):
    """What `prepare` needs to know of the picker about to run: `pane`, `title`, `cols` and `rows` of its popup, and
    whatever the picker wants to read back with `config` (e.g. its fzf command line)."""
    pressed(d)
    with open(os.path.join(d, "config.json"), "w") as f:
        json.dump(config, f)


def config(d):
    with open(os.path.join(d, "config.json")) as f:
        return json.load(f)


def prepare(d, argv, items, drawn):
    """C-r, while the picker is still on screen (fzf runs this and waits): the lookalike behind the popup (tmux 3.7+),
    drawn before the popup goes, so there is nothing to see in between. `argv` is its fzf, `items()` what that lists
    (asked only when there is to be a lookalike), and `drawn` text that shows once it is up (its prompt; no trailing
    space, which `capture-pane` trims). A lookalike that cannot be made is done without."""
    conf = config(d)
    # (one question, not five)
    client, cw, ch, version, status, position = show_format(
        "#{client_tty}\t#{client_width}\t#{client_height}\t#{version}\t#{status}\t#{status-position}").split("\t")
    box = popup_box(int(cw), int(ch), conf["cols"], conf["rows"])
    state = dict(client=client, box=box, title=conf["title"], panes=[], status_below=status_rows(status, position, "bottom"))
    if has_floating_panes(version):
        try:
            lookalike(d, conf, state, status_rows(status, position, "top"), argv, items(), drawn)
        except Exception:  # (whatever goes wrong: the history is what was asked for)
            for pane in state["panes"]:
                tmux("kill-pane", "-t", pane, capture_output=True)
            state["panes"] = []
    save(d, state)


def lookalike(d, conf, state, status_above, argv, items, drawn):
    """The floating panes (added to `state["panes"]` as they are made): the frame, and in it the same fzf with the
    same list, which no key reaches."""
    left, top, width, height = state["box"]
    y = top - status_above
    with open(os.path.join(d, "frame"), "w") as f:
        f.write(frame(width, height, conf["title"]))
    with open(os.path.join(d, "items"), "w") as f:
        f.write(items)
    new = ["new-pane", "-d", "-B", "none", "-t", conf["pane"], "-P", "-F", "#{pane_id}", *directory_flags("-c", os.getcwd())]
    for size, command in (
        (["-x", str(width), "-y", str(height), "-X", str(left), "-Y", str(y)],
         shell('cat "$1"; exec sleep 600', os.path.join(d, "frame"))),
        (["-x", str(width - 2), "-y", str(height - 2), "-X", str(left + 1), "-Y", str(y + 1)],
         f"{shlex.join(argv)} < {shlex.quote(os.path.join(d, 'items'))} > /dev/null; exec sleep 600"),
    ):
        state["panes"].append(tmux(*new, *size, command, capture_output=True, text=True).stdout.strip())
    for _ in range(30):  # (a moment: it is only fzf)
        if drawn in tmux("capture-pane", "-p", "-t", state["panes"][1], capture_output=True, text=True).stdout:
            break
        time.sleep(0.01)


def prepared(d):
    return os.path.exists(os.path.join(d, "state.json"))


def save(d, state):
    with open(os.path.join(d, "state.json"), "w") as f:
        json.dump(state, f)


def load(d):
    with open(os.path.join(d, "state.json")) as f:
        return json.load(f)


def hand_off(d, resume, query, log_path, extra=(), keep=None):
    """C-r, after fzf has left: the history step, detached, to open as soon as this popup is gone. (`prepare` ran
    while fzf was still up; see `prepared`.) `resume` is the command that opens the picker again (`D` is added),
    `query` the one typed, `extra` queries to list besides the log's, and `keep` what `chosen` is to give back."""
    state = load(d)
    state.update(resume=[*resume, d], query=query, log=log_path, extra=list(extra), keep=keep or {}, directory=os.getcwd())
    save(d, state)
    open(os.path.join(d, "handoff"), "w").close()  # (the history step cleans up the directory, not this process)
    subprocess.Popen([sys.executable, os.path.abspath(__file__), d], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def chosen(d):
    """The picker again, after the history: (what it kept, the query picked or else the one it had, whether that is
    the same query). Done with `d`."""
    state = load(d)
    try:
        with open(os.path.join(d, "chosen")) as f:
            query = f.read()
    except OSError:
        query = state["query"]
    shutil.rmtree(d, ignore_errors=True)
    return state["keep"], query, query == state["query"]


def picker_popup(state, command):
    _, _, width, height = state["box"]
    subprocess.run(["tmux", "display-popup", "-c", state["client"], "-E", *directory_flags("-d", state["directory"]),
                    "-w", str(width), "-h", str(height), "-b", "rounded", "-T", state["title"], command])


def show_history(d):
    """Detached from the picker's popup: the history popup, then the picker again (whatever goes wrong in between)."""
    state = load(d)
    try:
        show_history_popup(d, state)
    except Exception:
        for pane in filter(None, state["panes"]):
            tmux("kill-pane", "-t", pane, capture_output=True)
        picker_popup(state, shell('exec "$@"', *state["resume"]))


def show_history_popup(d, state):
    """The history popup itself, then the new popup of the picker."""
    left, top, width, height = state["box"]
    def at(name):
        return os.path.join(d, name)
    rows = history_rows(load_query_log(state["log"]), extra=state["extra"])
    with open(at("history"), "w") as f:
        f.write("\n".join(rows) + "\n" if rows else "")
    prompt_row = top + height - 2  # the picker's prompt: the last row inside its border
    lines = max(8, min(HISTORY_ROWS, len(rows) + 2))  # (room for a few more, even while the list is short)
    client_height = int(show_format("#{client_height}", "-c", state["client"]))
    below = client_height - state["status_below"] - prompt_row  # (rows from the prompt down to the status line)
    layout, first = ("reverse", prompt_row) if below >= lines else ("default", prompt_row - lines + 1)
    with open(at("paint"), "w") as f:  # (the look and the prompt, put up before fzf is, so the popup never shows empty)
        f.write(f"\x1b[48;5;237m\x1b[2J\x1b[{1 if layout == 'reverse' else lines};1H{HISTORY_PROMPT}")
    script = (f'cat "$1/paint"; : > "$1/started"; fzf --ansi --layout="$2" --no-info --delimiter="\t" --nth=2 --tabstop=1 --tiebreak=index '
              f'--prompt="{HISTORY_PROMPT}" --color="{HISTORY_FZF_COLORS}" --print-query --no-scrollbar '
              f'< "$1/history" > "$1/out"; echo $? > "$1/status"')
    # display-popup's -y is the row under the popup (as for menus). While the picker's popup is still closing, tmux
    # ignores this one (and we never started): so try again a moment later
    for _ in range(100):
        subprocess.run(["tmux", "display-popup", "-c", state["client"], "-B", "-s", HISTORY_STYLE, "-x", str(left + 1),
                        "-y", str(first + lines), "-w", str(width - 2), "-h", str(lines), "-E",
                        shell(script, d, layout)])
        if os.path.exists(at("started")):
            break
        time.sleep(0.03)
    try:
        with open(at("status")) as f:
            accepted = f.read().strip() in ("0", "1")  # (1: Enter on a typed query nothing in the history matches)
        with open(at("out")) as f:
            typed, *picked = f.read().split("\n")[:-1] or [""]
        query = (picked[0].split("\t", 1)[-1] if picked else typed) if accepted else ""
    except OSError:
        query = ""
    with open(at("chosen"), "w") as f:
        f.write(query or state["query"])  # (left with Esc, or never opened: the picker as it was)
    command = shell('exec "$@"', *state["resume"])
    if state["panes"] and all(state["panes"]):  # the copy the picker shows until its fzf draws, and the lookalike goes once it's up
        with open(at("snapshot"), "w") as f:
            f.write("\x1b[?25l" + tmux("capture-pane", "-e", "-p", "-t", state["panes"][1],
                                       capture_output=True, text=True).stdout.rstrip("\n"))
        kill = "; ".join(shlex.join(["tmux", "kill-pane", "-t", p]) for p in state["panes"])
        tmux("run-shell", "-b", f"sleep 0.15; {kill}".replace("#", "##"))
        command = shell('cat "$1" 2>/dev/null; shift; exec "$@"', at("snapshot"), *state["resume"])
    picker_popup(state, command)


if __name__ == "__main__":
    show_history(sys.argv[1])

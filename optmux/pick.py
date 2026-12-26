"""optmux pick: choose a known project (live TMUX session or not) and drop into it.

Every project has its own TMUX server, so there is no global view of what's running. A small registry
of projects optmux was started in (updated on every start) stands in for it, and each entry's socket
tells whether its server is up.
"""

import ipaddress
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

EXIT_CANCELLED = 130
EXIT_NOTHING = 1

LIST_SESSIONS_FORMAT = "#{session_name}\t#{session_windows}\t#{session_attached}\t#{session_activity}"
LIST_WINDOWS_FORMAT = "#I #{b:pane_current_path} #{?window_bell_flag,[bell],}"


@dataclass
class Project:
    last_used: int
    kind: str  # "yaml" or "dir"
    target: str  # absolute path of the YAML file or directory
    session: str
    sock: str
    windows: int = 0  # filled in by liveness checks
    attached: int = 0
    activity: int = 0
    live: bool = False

    @property
    def label(self):
        """What to show for the project: its directory (or YAML's directory) with the session name."""
        base = Path(self.target)
        where = base if self.kind == "dir" else base.parent
        return f"{self.session}  {tilde(where)}" + (f"  ({base.name})" if self.kind == "yaml" else "")


def tilde(path):
    home = str(Path.home())
    s = str(path)
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def registry_path():
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "optmux" / "projects.tsv"


def _parse_line(line):
    parts = line.rstrip("\n").split("\t")
    if len(parts) != 5 or parts[1] not in ("yaml", "dir"):
        return None
    try:
        return Project(int(parts[0]), parts[1], parts[2], parts[3], parts[4])
    except ValueError:
        return None


def load_registry():
    try:
        lines = registry_path().read_text().splitlines()
    except OSError:
        return []
    return [p for p in map(_parse_line, lines) if p]


def save_registry(projects):
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".projects.")
    with os.fdopen(fd, "w") as f:
        for p in projects:
            f.write(f"{p.last_used}\t{p.kind}\t{p.target}\t{p.session}\t{p.sock}\n")
    os.replace(tmp, path)


def record_project(kind, target, session, sock, now=None):
    """Upsert a project (identified by its absolute target) as just used; prune vanished ones."""
    target = str(target)
    entry = Project(int(now if now is not None else time.time()), kind, target, session, str(sock))
    projects = [p for p in load_registry() if p.target != target and Path(p.target).exists()]
    projects.append(entry)
    save_registry(projects)


def forget_project(target):
    target = str(Path(target).resolve()) if Path(target).exists() else str(target)
    save_registry([p for p in load_registry() if p.target != target])


def confirm(question, hint="[y/N]"):
    """Ask y/N on the terminal, one keystroke; anything but y (Enter, Esc, C-c, C-d, an arrow) is no."""
    try:
        fd = os.open("/dev/tty", os.O_RDWR)
    except OSError:
        return False
    try:
        try:
            import termios
            import tty
            saved = termios.tcgetattr(fd)
            tty.setcbreak(fd)  # (one key, no echo; drops keys typed ahead, which shouldn't answer this)
            mode = termios.tcgetattr(fd)
            mode[3] &= ~termios.ISIG  # (C-c is an answer, not a kill)
            termios.tcsetattr(fd, termios.TCSANOW, mode)
        except (ImportError, OSError):
            saved = None
        os.write(fd, f"{question} {hint} ".encode())
        try:
            answer = os.read(fd, 1)
            if saved is not None:
                time.sleep(0.05)  # (let the rest of a multi-byte key arrive, so none of it lands in fzf's query)
                termios.tcflush(fd, termios.TCIFLUSH)
        finally:
            if saved is not None:
                termios.tcsetattr(fd, termios.TCSANOW, saved)
        os.write(fd, b"\r\033[K")  # (no prompt left behind on the screen fzf returns from)
        return answer.lower() == b"y"
    finally:
        os.close(fd)


def stop_or_forget(target):
    """The picker's C-x: stop the project's session if it's running, else forget the project; asks first."""
    project = next((p for p in load_registry() if p.target == target), None)
    if project is None:
        return
    if probe(project).live:
        if confirm(f"Stop {project.session} ({tilde(project.target)})?"):
            subprocess.run([sys.executable, "-c", "from optmux.cli import main; main()", project.target, "stop"])
    elif confirm(f"Forget {tilde(project.target)}? (it comes back when optmux starts there)"):
        save_registry([p for p in load_registry() if p.target != target])  # (this exact entry, even if not canonical)


def probe(project):
    """Fill in the project's live state from its TMUX server; not running leaves it not live."""
    try:
        out = subprocess.run(
            ["tmux", "-S", project.sock, "list-sessions", "-F", LIST_SESSIONS_FORMAT],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return project
    if out.returncode != 0:
        return project
    for line in out.stdout.splitlines():
        name, windows, attached, activity = (line.split("\t") + ["0"] * 4)[:4]
        if name == project.session:
            project.live = True
            project.windows = int(windows or 0)
            project.attached = int(attached or 0)
            project.activity = int(activity or 0)
    return project


def pickable():
    """Projects whose target still exists: live ones first (latest activity), then by last use."""
    projects = [probe(p) for p in load_registry() if Path(p.target).exists()]
    projects.sort(key=lambda p: (not p.live, -(p.activity if p.live else p.last_used)))
    return projects


def describe(project):
    if not project.live:
        return "not running"
    state = f"{project.windows} windows"
    return state + (", attached" if project.attached else "")


def list_lines(projects):
    """TSV for scripts: state, kind, target, session, socket."""
    return [
        "\t".join(["live" if p.live else "idle", p.kind, p.target, p.session, p.sock])
        for p in projects
    ]


def launch_command(project):
    """argv that starts or attaches the project, as a child process."""
    return [sys.executable, "-c", "from optmux.cli import main; main()", project.target, "start"]


def self_command(*args):
    # fzf placeholders like {1} are left for fzf to quote
    quoted = [a if a.startswith("{") else shlex.quote(a) for a in args]
    return " ".join([shlex.quote(sys.executable), "-c", shlex.quote("from optmux.cli import main; main()"), *quoted])


def shell_path(path):
    """A path as typed at a shell: with ~ for home, quoted only where needed."""
    t = tilde(path)
    return "~" + shlex.quote(t[1:]) if t.startswith("~/") else shlex.quote(t)


def fzf_rows(projects):
    """Rows for fzf: target, socket, session, then the visible text: the command that would run, and its state."""
    paths = [shell_path(p.target) for p in projects]
    width = max(map(len, paths), default=0)
    return [
        "\t".join([p.target, p.sock, p.session, f"{'●' if p.live else '○'} optmux {w.ljust(width)} start  # {describe(p)}"])
        for p, w in zip(projects, paths)
    ]


def short_hostname():
    """This machine's name without its domain (like `hostname -s`, but an IP address stays whole), so the picker says which machine it's on."""
    name = socket.gethostname()
    try:
        ipaddress.ip_address(name)
        return name
    except ValueError:
        return name.split(".")[0] or "localhost"


def pause(message):
    """Wait for a key, so what the failed launch printed can be read; False if there's no terminal."""
    try:
        with open("/dev/tty"):
            pass
    except OSError:
        return False
    confirm(message, hint="press any key")
    return True


def inside(sock):
    """Whether we're running in a pane of the TMUX server on this socket."""
    outer = os.environ.get("TMUX")
    return bool(outer) and os.path.realpath(outer.split(",")[0]) == os.path.realpath(sock)


def choose_with_fzf(projects, title="optmux pick", host=None, filters=()):
    """Run fzf over the projects (already filtered by the query); returns the chosen target, or None when cancelled."""
    preview = (
        f"tmux -S {{2}} list-windows -t '='{{3}}: -F {shlex.quote(LIST_WINDOWS_FORMAT)} 2>/dev/null"
        " || echo '(not running)'"
    )
    # the same filters as the list it replaces; last in the bind, as `reload:` takes the rest of it (`)` and all)
    reload = " ".join([self_command("pick", "--rows"), *map(shlex.quote, filters)])
    cmd = [
        "fzf", "--delimiter", "\t", "--with-nth", "4", "--no-sort", "--ansi",
        "--prompt", f"{title}@{host}> " if host else f"{title}> ",
        "--header", "choose an optmux project to launch\nEnter: attach/start   C-x: stop/forget   Esc/C-d: quit",
        "--preview", preview, "--preview-window", "right,40%",
        "--bind", "ctrl-d:abort",  # (like Esc: C-d hangs up, never forgets)
        "--bind", f"ctrl-x:execute({self_command('pick', '--stop-or-forget', '{1}')})+reload:{reload}",
    ]
    result = subprocess.run(cmd, input="\n".join(fzf_rows(projects)) + "\n", stdout=subprocess.PIPE, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.split("\n")[0].split("\t")[0]


def choose_with_menu(projects, title="optmux pick", host=None):
    """Numbered-menu fallback when fzf is missing."""
    for i, p in enumerate(projects, 1):
        print(f"{i:3}) {'●' if p.live else '○'} {p.label}  {describe(p)}", file=sys.stderr)
    try:
        answer = input(f"{title}@{host}> " if host else f"{title}> ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if answer.isdigit() and 1 <= int(answer) <= len(projects):
        return projects[int(answer) - 1].target
    return None


USAGE = """\
usage: optmux pick [--list] [--live] [-1] [--title TITLE] [--title-without-hostname] [QUERY]

  Choose a project optmux has been started in, and attach to (or start) its TMUX session.
  Comes back to the picker when you detach or exit, until you quit it.
  ● has a running session, ○ doesn't. Inside the picker:
  Enter attaches or starts, C-x stops the session (or forgets the project once stopped)
  after a y/N, Esc or C-d quits.

  --list      print projects as TSV (state, kind, target, session, socket) and exit
  --live      only projects with a running session
  -1          if exactly one project matches QUERY, pick it without asking (the first time)
  --title T   name the picker (its prompt) after the caller, e.g. auto-optmux;
              the machine's short hostname follows it (auto-optmux@myhost>)
  --title-without-hostname
              leave the hostname out of the prompt (auto-optmux>)

exit status: 130 quit the picker, 1 nothing to pick (or a failed launch with no terminal),
0 nothing left to pick after detaching
"""


def run(argv):
    """The `optmux pick` command; returns the exit status."""
    list_only = live_only = auto_single = False
    query = []
    select = None  # hidden, for tests: pick the Nth project without any UI
    rows = False  # hidden, for the picker's reload
    forget = None
    stop_or_forget_target = None
    title = None
    with_hostname = True
    args = list(argv)
    while args:
        a = args.pop(0)
        if a in ("-h", "--help"):
            print(USAGE)
            return 0
        elif a == "--list":
            list_only = True
        elif a == "--live":
            live_only = True
        elif a == "-1":
            auto_single = True
        elif a == "--select":
            select = int(args.pop(0))
        elif a == "--rows":
            rows = True
        elif a == "--title":
            title = args.pop(0)
        elif a == "--title-without-hostname":
            with_hostname = False
        elif a == "--forget":
            forget = args.pop(0)
        elif a == "--stop-or-forget":
            stop_or_forget_target = args.pop(0)
        else:
            query.append(a)

    if forget is not None:
        forget_project(forget)
        return 0
    if stop_or_forget_target is not None:
        stop_or_forget(stop_or_forget_target)
        return 0

    needle = " ".join(query).lower()

    def matching():
        projects = pickable()
        if live_only:
            projects = [p for p in projects if p.live]
        words = needle.split()
        return [p for p in projects if all(w in f"{p.label} {p.target}".lower() for w in words)]

    projects = matching()
    if rows:
        print("\n".join(fzf_rows(projects)))
        return 0
    if list_only:
        print("\n".join(list_lines(projects)))
        return 0 if projects else EXIT_NOTHING
    if not projects:
        print("optmux pick: no projects" + (" match" if needle or live_only else " yet (start optmux in one first)"), file=sys.stderr)
        return EXIT_NOTHING

    host = short_hostname() if with_hostname else None
    filters = (["--live"] if live_only else []) + query
    while True:
        if select is not None:
            target = projects[select - 1].target
        elif auto_single and len(projects) == 1:
            target = projects[0].target
        elif shutil.which("fzf") and sys.stdin.isatty():
            target = choose_with_fzf(projects, title or "optmux pick", host, filters=filters)
        else:
            target = choose_with_menu(projects, title or "optmux pick", host)
        if target is None:
            return EXIT_CANCELLED

        chosen = next(p for p in projects if p.target == target)
        status = subprocess.run(launch_command(chosen)).returncode  # a child, so we return after detach
        # once is enough for --select, and after switching the client of the server we're in (nothing to come back from)
        if select is not None or inside(chosen.sock):
            return 0
        if status != 0 and not pause(f"optmux pick: {chosen.session} exited with status {status};"):
            return EXIT_NOTHING
        try:
            os.getcwd()
        except FileNotFoundError:  # removed while attached (a worktree, say): nothing could be launched from it
            os.chdir(Path.home())
        auto_single = False  # (or detaching would attach right back)
        projects = matching()
        if not projects:
            return 0

import datetime
import html as _html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import pygetwindow as gw
except Exception:
    gw = None

PROJEKTE = os.path.join(os.path.expanduser("~"), "Documents", "JarvisProjekte")
MEMORY_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_memory.json")
AGENT_MODEL = ""
BEVORZUGT = ["qwen3-coder", "gpt-oss"]
NUM_CTX = 16384
MAX_AKTIONEN = 45
CMD_TIMEOUT = 120
VSCODE_OEFFNEN = True
OLLAMA = "http://localhost:11434"

_prof = {}
_st = {"proj": None, "stop": False, "running": False, "todo": []}

SAFE_CMD = re.compile(r"^\s*(?:python3?|py|pytest|pip3?|node|npm|npx|dotnet|cargo|go|"
                      r"git\s+(?:status|diff|log|add|commit|init)|dir|ls|type|cat|echo)\b", re.I)
BLOCK_CMD = re.compile(r"\brm\s+-\w*r|\bdel\s+/[sq]|\brd\s+/s|\brmdir\s+/s|\bformat\s+[a-z]:|\bshutdown\b|"
                       r"\breg\s+(?:add|delete)|\bdiskpart\b|\bbcdedit\b|\bnet\s+user\b|\bschtasks\b|"
                       r"curl[^|]*\|\s*(?:sh|bash)|powershell\s+-e\w*\s|\bmkfs\b|:\(\)\s*\{", re.I)
SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", ".jarvis_backup", "bin", "obj",
             "Library", "Temp", ".idea", ".vs", "dist", "build"}

SYSTEM_PLAN = ("You are a senior software architect. Break the task into a short numbered plan (max 8 steps) "
               "for an autonomous coding agent that can create files and run commands in the project folder. "
               "Name the files to create, the main design decisions, and how to verify the result "
               "(which command runs the program or the tests). Be concrete and compact. No code.")

SYSTEM_AGENT = """You are an autonomous coding agent working inside ONE project folder. Use the tools to do the task.
Rules:
- Work through the plan step by step. Prefer small, complete files over huge ones.
- Look before you change: use list_files / read_file for existing code, and use edit_file for small changes
  instead of rewriting a whole file.
- After writing code, ALWAYS run it (run_command) - start the program, run its tests, or at least import it.
  If something fails, read the error, fix the cause, and run again. Do not give up after the first error.
- Write a few simple tests (pytest or unittest) for non-trivial logic and run them.
- Games or GUIs cannot be watched: verify what you can (imports, a headless self-test, logic tests).
- Use only the standard library unless a package is clearly needed; install with pip via run_command if so.
- Commands run in the project folder on Windows (cmd). Use `python`, not `python3`. No interactive commands.
- Search before you edit: grep / glob find things in big projects, overview gives the big picture. For unknown
  libraries or error messages you cannot explain, use web_search and web_fetch instead of guessing.
- Keep a visible to-do list with the todo tool for jobs with 3+ steps and update it when a step is done.
- Use git (status/diff/add/commit) when the project is a git repository and the user asked for it; never push.
- When everything works, call finish with a short German summary and how to run the project.
- If the task is impossible or you are stuck after several attempts, call finish with success=false and say why.
Answer text outside of tool calls is not shown, so always act through tools."""

TOOLS = [
    {"type": "function", "function": {
        "name": "list_files", "description": "List the files in the project folder.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a text file of the project (with line numbers).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "start_line": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Create or completely overwrite a file with the given content.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file", "description": "Replace one exact piece of text in a file (old must occur exactly once).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
            "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "run_command", "description": "Run a shell command in the project folder and return its output.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "grep", "description": "Search all project files for a regular expression. Returns file:line: text.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}, "glob": {"type": "string", "description": "optional file pattern, e.g. *.py"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "glob", "description": "Find files by name pattern (e.g. **/*.cs, test_*.py).",
        "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "overview", "description": "Short overview of the project: languages, entry points, dependencies, README, git state.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "move_file", "description": "Rename or move a file inside the project (a backup is kept).",
        "parameters": {"type": "object", "properties": {"src": {"type": "string"}, "dst": {"type": "string"}},
                       "required": ["src", "dst"]}}},
    {"type": "function", "function": {
        "name": "delete_file", "description": "Delete a file of the project (it is moved to the backup folder, not lost).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "git", "description": "Run git in the project: status, diff, log, add, commit, branch, switch, restore, "
                                      "stash, init. Example args: 'status', 'commit -m \"msg\"', 'switch -c feature'.",
        "parameters": {"type": "object", "properties": {"args": {"type": "string"}}, "required": ["args"]}}},
    {"type": "function", "function": {
        "name": "web_search", "description": "Search the web (DuckDuckGo). Returns titles, URLs and snippets. Use it for "
                                             "documentation, error messages, library usage, current facts.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "web_fetch", "description": "Download a web page (http/https) and return its text (shortened).",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "todo", "description": "Set the visible to-do list for this job (replaces the list). Mark finished "
                                       "items with a leading 'x ' and keep the order; update it as you progress.",
        "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}},
                       "required": ["items"]}}},
    {"type": "function", "function": {
        "name": "remember", "description": "Save a short note about this project or a user preference "
                                           "(decisions, how to run, conventions) for future sessions.",
        "parameters": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}}},
    {"type": "function", "function": {
        "name": "finish", "description": "Finish the job with a short German summary.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string"}, "success": {"type": "boolean"}}, "required": ["summary"]}}},
]


def mem_load():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("praeferenzen", [])
    d.setdefault("projekte", {})
    return d


def mem_save(d):
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def mem_add(name, note, glob=False):
    d = mem_load()
    note = note.strip()[:400]
    if not note:
        return
    lst = d["praeferenzen"] if glob else d["projekte"].setdefault(name, {"notizen": []}).setdefault("notizen", [])
    if note not in lst:
        lst.append(note)
    del lst[:-40]
    if not glob:
        d["projekte"][name]["geändert"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    mem_save(d)


def mem_context(name):
    d = mem_load()
    out = []
    if d["praeferenzen"]:
        out.append("User preferences: " + " | ".join(d["praeferenzen"][-10:]))
    notes = d["projekte"].get(name, {}).get("notizen", [])
    if notes:
        out.append("Notes from earlier sessions on this project: " + " | ".join(notes[-12:]))
    return "\n".join(out)


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def proj_name(task):
    t = re.sub(r"^(?:baue?|erstell\w*|programmier\w*|schreib\w*|entwickl\w*|generier\w*|mach\w*)\s+"
               r"(?:mir\s+)?(?:bitte\s+)?(?:ein\w*\s+)?(?:neue\w*\s+)?(?:kleine\w*\s+|einfache\w*\s+)?", "", task.strip(), flags=re.I)
    return slug(" ".join(t.split()[:4]) or task, 28)


def slug(text, n=28):
    s = re.sub(r"[^a-z0-9äöüß]+", "_", text.lower()).strip("_")
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return s[:n].strip("_") or "projekt"


def safe_path(proj, rel):
    base = os.path.abspath(proj)
    p = os.path.abspath(os.path.join(base, str(rel).replace("\\", "/").lstrip("/")))
    try:
        if os.path.commonpath([p, base]) != base:
            raise ValueError
    except ValueError:
        raise ValueError("Pfad liegt außerhalb des Projektordners: " + str(rel))
    return p


def ask_yes_no(jarvis, title, text):
    ans, ev = {}, threading.Event()

    def _ask():
        try:
            from tkinter import messagebox
            jarvis.root.attributes("-topmost", False)
            ans["v"] = messagebox.askyesno(title, text, parent=jarvis.root)
            jarvis.root.attributes("-topmost", True)
        except Exception:
            ans["v"] = False
        finally:
            ev.set()
    jarvis.root.after(0, _ask)
    ev.wait()
    return ans.get("v", False)


def check_syntax(path, text):
    low = path.lower()
    try:
        if low.endswith(".py"):
            compile(text, path, "exec")
        elif low.endswith(".json"):
            json.loads(text)
    except SyntaxError as e:
        return f"SYNTAXFEHLER in {os.path.basename(path)} Zeile {e.lineno}: {e.msg}"
    except ValueError as e:
        return f"UNGÜLTIGES JSON in {os.path.basename(path)}: {e}"
    return ""


def tree(proj, limit=150):
    out = []
    for root, dirs, files in os.walk(proj):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            p = os.path.join(root, f)
            try:
                out.append(f"{os.path.relpath(p, proj).replace(os.sep, '/')} ({os.path.getsize(p)} B)")
            except OSError:
                pass
            if len(out) >= limit:
                return "\n".join(out) + "\n... (gekürzt)"
    return "\n".join(out) or "(Projektordner ist leer)"


def cmd_allowed(jarvis, command):
    if BLOCK_CMD.search(command):
        return False, "Dieser Befehl ist aus Sicherheitsgründen blockiert."
    parts = [p for p in re.split(r"&&|\|\||;|\|", command) if p.strip()]
    if re.search(r"[`$]\(|>|<", command) or not all(SAFE_CMD.match(p) for p in parts):
        if not ask_yes_no(jarvis, "Jarvis Agent – Befehl erlauben?",
                          "Der Agent möchte diesen Befehl ausführen:\n\n" + command[:400] + "\n\nErlauben?"):
            return False, "Der Nutzer hat den Befehl abgelehnt. Nimm einen anderen Weg."
    return True, ""


_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis/1.0"}


def _alog(jarvis, msg):
    jarvis.log(msg)
    _hook(jarvis, "log", msg)


def _hook(jarvis, kind, data):
    f = getattr(jarvis, "agent_hook", None)
    if f:
        try:
            f(kind, data)
        except Exception:
            pass


def _public_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False
    return True


def _html_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d|pre)>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = _html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    raw = re.sub(r"\n\s*\n+", "\n", raw)
    return raw.strip()


def web_fetch(url, limit=6000):
    url = url.strip()
    if not _public_url(url):
        return "Diese Adresse darf ich nicht abrufen (nur öffentliche http/https-Seiten)."
    try:
        req = urllib.request.Request(url, headers=_UA)
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = r.headers.get("content-type", "")
            data = r.read(1500000)
        if not re.search(r"text|json|xml|html", ctype, re.I) and ctype:
            return f"Kein Text ({ctype})."
        enc = re.search(r"charset=([\w-]+)", ctype)
        raw = data.decode(enc.group(1) if enc else "utf-8", "replace")
        txt = _html_text(raw) if re.search(r"html", ctype, re.I) or "<html" in raw[:500].lower() else raw
        return txt[:limit] + ("\n... (gekürzt)" if len(txt) > limit else "") or "(leere Seite)"
    except Exception as e:
        return f"Abruf fehlgeschlagen: {e}"


def parse_ddg(raw, n=6):
    out = []
    parts = re.split(r'(?=<a[^>]+class="result__a")', raw)
    for part in parts[1:]:
        m = re.match(r'(?s)<a[^>]+class="result__a"[^>]+href="(?P<u>[^"]+)"[^>]*>(?P<t>.*?)</a>', part)
        if not m:
            continue
        u = _html.unescape(m.group("u"))
        q = re.search(r"uddg=([^&]+)", u)
        if q:
            u = urllib.parse.unquote(q.group(1))
        elif u.startswith("//"):
            u = "https:" + u
        t = _html_text(m.group("t"))
        sm = re.search(r'(?s)class="result__snippet"[^>]*>(.*?)</(?:a|td|div)>', part)
        sn = _html_text(sm.group(1)) if sm else ""
        if t and u.startswith("http") and "duckduckgo.com/y.js" not in u:
            out.append(f"{len(out) + 1}. {t}\n   {u}\n   {sn[:220]}")
        if len(out) >= n:
            break
    return out


def web_search(query):
    try:
        data = urllib.parse.urlencode({"q": query, "kl": "de-de"}).encode()
        req = urllib.request.Request("https://html.duckduckgo.com/html/", data=data, headers=_UA)
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"Websuche fehlgeschlagen: {e} (kein Internet?)"
    res = parse_ddg(raw)
    return "\n".join(res) if res else "Keine Treffer."


GIT_OK = re.compile(r"^(status|diff|log|add|commit|branch|switch|checkout|restore|stash|init|show|blame|tag|merge|rebase)\b", re.I)


def git_run(jarvis, proj, args):
    args = args.strip()
    if args.lower().startswith("git "):
        args = args[4:]
    if not GIT_OK.match(args):
        return "Erlaubt: status, diff, log, add, commit, branch, switch, restore, stash, init, show, merge. (push gibt es nicht.)"
    if re.search(r"--force|-f\b|\breset\s+--hard|\bclean\b|[;&|`$<>]", args) and not re.match(r"^(?:commit|log|diff|show)\b", args):
        return "Dieser Git-Befehl ist zu riskant."
    import shlex
    try:
        argv = ["git"] + shlex.split(args, posix=(os.name != "nt"))
    except ValueError as e:
        return f"Argumente unlesbar: {e}"
    if re.match(r"^(?:restore|switch|checkout|merge|rebase|stash)\b", args, re.I):
        if not ask_yes_no(jarvis, "Jarvis Agent – Git", "Der Agent möchte ausführen:\n\ngit " + args + "\n\nErlauben?"):
            return "Der Nutzer hat abgelehnt."
    try:
        r = subprocess.run(argv, cwd=proj, capture_output=True, text=True, errors="replace", timeout=60,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        return "Git ist nicht installiert (Jarvis kann es mit 'installiere Git' einrichten)."
    except subprocess.TimeoutExpired:
        return "Git hat zu lange gebraucht."
    out = ((r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")).strip()
    return (f"Exit-Code {r.returncode}\n" + out[-3500:]) if out else f"Exit-Code {r.returncode} (keine Ausgabe)"


def project_overview(proj):
    exts, total = {}, 0
    for root, dirs, files in os.walk(proj):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            e = os.path.splitext(f)[1].lower() or f
            exts[e] = exts.get(e, 0) + 1
            total += 1
    top = ", ".join(f"{e} ×{n}" for e, n in sorted(exts.items(), key=lambda x: -x[1])[:8])
    lines = [f"Ordner: {proj}", f"Dateien: {total} ({top})"]
    marks = {"package.json": "Node/JS", "requirements.txt": "Python-Pakete", "pyproject.toml": "Python-Projekt",
             "Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java/Maven", "build.gradle": "Gradle",
             "ProjectSettings": "Unity-Projekt", "CMakeLists.txt": "C/C++", "index.html": "Webseite", "Makefile": "Make"}
    found = [v + f" ({k})" for k, v in marks.items() if os.path.exists(os.path.join(proj, k))]
    if found:
        lines.append("Typ: " + ", ".join(found))
    mains = [f for f in ("main.py", "app.py", "__main__.py", "index.js", "main.js", "server.js", "Program.cs", "main.go", "main.rs")
             if os.path.exists(os.path.join(proj, f)) or os.path.exists(os.path.join(proj, "src", f))]
    if mains:
        lines.append("Einstieg: " + ", ".join(mains))
    for rd in ("README.md", "readme.md", "README.txt", "PLAN.md"):
        p = os.path.join(proj, rd)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    lines.append(f"{rd}:\n" + f.read(700).strip())
            except OSError:
                pass
            break
    if os.path.isdir(os.path.join(proj, ".git")):
        try:
            r = subprocess.run(["git", "status", "--short", "-b"], cwd=proj, capture_output=True, text=True, errors="replace",
                               timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            lines.append("Git:\n" + (r.stdout or "").strip()[:500])
        except Exception:
            pass
    return "\n".join(lines)


class Session:
    def __init__(self, jarvis, proj):
        self.j, self.proj = jarvis, proj
        self.name = os.path.basename(proj.rstrip("\\/"))
        self.writes = 0
        self.verified = False
        self.rejections = 0
        self.done = None
        self.backup = os.path.join(proj, ".jarvis_backup", datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))

    def call(self, name, a):
        try:
            fn = getattr(self, "t_" + name, None)
            if not fn:
                return f"Unbekanntes Werkzeug: {name}"
            return fn(**{k: v for k, v in a.items() if k in fn.__code__.co_varnames})
        except TypeError as e:
            return f"Falsche Argumente für {name}: {e}"
        except Exception as e:
            return f"FEHLER: {e}"

    def t_list_files(self):
        return tree(self.proj)

    def t_read_file(self, path, start_line=1):
        p = safe_path(self.proj, path)
        if not os.path.isfile(p):
            return f"Datei nicht gefunden: {path}"
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        s = max(1, int(start_line or 1))
        out, n = [], 0
        for i, line in enumerate(lines[s - 1:], s):
            n += len(line) + 8
            if n > 12000:
                out.append(f"... (gekürzt, weiter mit start_line={i})")
                break
            out.append(f"{i:4d}| {line}")
        return "\n".join(out) or "(leere Datei)"

    def _backup(self, p):
        if os.path.isfile(p):
            dst = os.path.join(self.backup, os.path.relpath(p, self.proj))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if not os.path.exists(dst):
                shutil.copy2(p, dst)

    def t_write_file(self, path, content):
        p = safe_path(self.proj, path)
        self._backup(p)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        self.writes += 1
        self.verified = False
        err = check_syntax(p, content)
        return f"{path} geschrieben ({content.count(chr(10)) + 1} Zeilen)." + (("\n" + err) if err else "")

    def t_edit_file(self, path, old, new):
        p = safe_path(self.proj, path)
        if not os.path.isfile(p):
            return f"Datei nicht gefunden: {path}"
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
        n = text.count(old)
        if n == 0:
            return "Der alte Text kommt in der Datei nicht vor (genau abschreiben, inkl. Einrückung)."
        if n > 1:
            return f"Der alte Text kommt {n}x vor. Nimm mehr Umgebung, damit er eindeutig ist."
        self._backup(p)
        text = text.replace(old, new, 1)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        self.writes += 1
        self.verified = False
        err = check_syntax(p, text)
        return f"{path} geändert." + (("\n" + err) if err else "")

    def t_run_command(self, command):
        ok, why = cmd_allowed(self.j, command)
        if not ok:
            return why
        try:
            r = subprocess.run(command, shell=True, cwd=self.proj, capture_output=True, text=True,
                               errors="replace", timeout=CMD_TIMEOUT, stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return (f"Zeitüberschreitung nach {CMD_TIMEOUT} s (Endlosschleife? Programm wartet auf Eingabe? "
                    "GUI/Spiel-Fenster?). Teste stattdessen die Logik ohne Fenster.")
        out = ((r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")).strip()
        if len(out) > 3500:
            out = "... (gekürzt)\n" + out[-3500:]
        if r.returncode == 0:
            self.verified = True
        return f"Exit-Code {r.returncode}\n{out}" if out else f"Exit-Code {r.returncode} (keine Ausgabe)"

    def t_grep(self, pattern, glob=""):
        try:
            rx = re.compile(pattern, re.I)
        except re.error as e:
            return f"Ungültiger regulärer Ausdruck: {e}"
        import fnmatch
        out = []
        for root, dirs, files in os.walk(self.proj):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if glob and not fnmatch.fnmatch(f, glob):
                    continue
                p = os.path.join(root, f)
                try:
                    if os.path.getsize(p) > 600000:
                        continue
                    with open(p, encoding="utf-8") as fh:
                        for n, line in enumerate(fh, 1):
                            if rx.search(line):
                                out.append(f"{os.path.relpath(p, self.proj)}:{n}: {line.strip()[:160]}")
                                if len(out) >= 60:
                                    return "\n".join(out) + "\n... (nur die ersten 60 Treffer)"
                except (OSError, UnicodeDecodeError):
                    continue
        return "\n".join(out) or "Keine Treffer."

    def t_glob(self, pattern):
        import fnmatch
        pat = pattern.replace("\\", "/")
        out = []
        for root, dirs, files in os.walk(self.proj):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), self.proj).replace("\\", "/")
                if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(f, pat) or fnmatch.fnmatch(rel, "*/" + pat):
                    out.append(rel)
                    if len(out) >= 100:
                        return "\n".join(out) + "\n... (gekürzt)"
        return "\n".join(out) or "Keine Dateien gefunden."

    def t_overview(self):
        return project_overview(self.proj)

    def t_move_file(self, src, dst):
        a, b = safe_path(self.proj, src), safe_path(self.proj, dst)
        if not os.path.exists(a):
            return f"Nicht gefunden: {src}"
        self._backup(a)
        os.makedirs(os.path.dirname(b), exist_ok=True)
        shutil.move(a, b)
        self.writes += 1
        self.verified = False
        return f"{src} -> {dst}"

    def t_delete_file(self, path):
        p = safe_path(self.proj, path)
        if not os.path.isfile(p):
            return f"Datei nicht gefunden: {path}"
        self._backup(p)
        os.remove(p)
        self.writes += 1
        self.verified = False
        return f"{path} gelöscht (Sicherung in .jarvis_backup)."

    def t_git(self, args):
        return git_run(self.j, self.proj, args)

    def t_web_search(self, query):
        return web_search(query)

    def t_web_fetch(self, url):
        return web_fetch(url)

    def t_todo(self, items):
        items = [str(x)[:120] for x in (items or [])][:20]
        _st["todo"] = items
        _hook(self.j, "todo", items)
        return "To-do-Liste aktualisiert."

    def t_remember(self, note):
        mem_add(self.name, note)
        return "Gemerkt."

    def t_finish(self, summary, success=True):
        if self.writes and not self.verified and self.rejections < 2:
            self.rejections += 1
            return ("NICHT FERTIG: Du hast Dateien geändert, aber danach keinen Befehl erfolgreich ausgeführt "
                    "(Exit-Code 0). Starte das Programm bzw. die Tests mit run_command und korrigiere Fehler, "
                    "bevor du finish aufrufst.")
        self.done = (summary, bool(success) and (self.verified or not self.writes))
        if self.writes and not self.verified:
            self.done = (summary + " (Achtung: nicht erfolgreich getestet)", False)
        return "OK"


def pick_model(jarvis):
    with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=5) as r:
        names = [m["name"] for m in json.loads(r.read()).get("models", [])]
    names = [n for n in names if "embed" not in n.lower()]
    pm = _prof.get("agent_model") or AGENT_MODEL
    if pm:
        for n in names:
            if n == pm or n.split(":")[0] == pm.split(":")[0]:
                return n
    for pref in BEVORZUGT:
        for n in names:
            if n.lower().startswith(pref):
                return n
    return jarvis._ollama_model()


def chat(model, messages, tools=None, think=None, num_predict=8192):
    body = {"model": model, "stream": False, "keep_alive": _prof.get("keep_alive", "5m"), "messages": messages,
            "options": {"temperature": 0.2, "num_ctx": _prof.get("num_ctx", NUM_CTX), "num_predict": num_predict}}
    if tools:
        body["tools"] = tools
    if model.lower().startswith("gpt-oss"):
        body["think"] = think or "medium"
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=1200) as r:
            return json.loads(r.read()).get("message", {})
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        if tools and ("tool" in detail.lower()):
            raise RuntimeError(f"Das Modell {model} unterstützt keine Werkzeug-Aufrufe. Nimm gpt-oss, qwen3 "
                               f"oder qwen3-coder (AGENT_MODEL oben in codingagent.py). {detail}")
        raise


def trim(messages, limit=70000):
    total = sum(len(m.get("content") or "") for m in messages)
    if total <= limit:
        return
    for m in messages[2:-8]:
        if m.get("role") == "tool" and len(m.get("content") or "") > 300:
            m["content"] = m["content"][:250] + "\n... [alt, gekürzt]"


def run_agent(jarvis, proj, task):
    s = Session(jarvis, proj)
    os.makedirs(proj, exist_ok=True)
    try:
        if not (jarvis._ollama_up() or jarvis.start_ollama()):
            return
        model = pick_model(jarvis)
    except Exception as e:
        _alog(jarvis, f"Agent: Ollama-Fehler: {e}")
        return
    jarvis.busy = True
    _prof.update(getattr(jarvis, "profile", None) or {})
    _st["running"], _st["stop"] = True, False
    _st["todo"] = []
    _hook(jarvis, "status", {"running": True, "task": task, "proj": proj})
    try:
        _alog(jarvis, f"Agent: Projekt {proj} | Modell {model}")
        ctx = mem_context(s.name)
        files = tree(proj)
        brief = f"Task: {task}\n\nProject folder contents:\n{files}" + (("\n\n" + ctx) if ctx else "")

        _alog(jarvis, "Agent: plane die Schritte ...")
        plan_msg = chat(model, [{"role": "system", "content": SYSTEM_PLAN}, {"role": "user", "content": brief}],
                        think="high", num_predict=3000)
        plan = re.sub(r"<think>.*?</think>", "", plan_msg.get("content") or "", flags=re.S).strip()
        if plan:
            _alog(jarvis, "Agent: Plan:\n" + plan[:900])
            try:
                with open(os.path.join(proj, "PLAN.md"), "w", encoding="utf-8") as f:
                    f.write(f"# Aufgabe\n{task}\n\n# Plan\n{plan}\n")
            except OSError:
                pass

        messages = [{"role": "system", "content": SYSTEM_AGENT},
                    {"role": "user", "content": brief + (f"\n\nPlan:\n{plan}" if plan else "")}]
        nudges = 0
        for i in range(MAX_AKTIONEN):
            if _st["stop"]:
                _alog(jarvis, "Agent: abgebrochen.")
                _say(jarvis, "Ich habe abgebrochen.")
                return
            trim(messages)
            msg = chat(model, messages, tools=TOOLS)
            calls = msg.get("tool_calls") or []
            am = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("thinking"):
                am["thinking"] = msg["thinking"]
            if calls:
                am["tool_calls"] = calls
            messages.append(am)
            if not calls:
                nudges += 1
                if nudges > 2:
                    s.done = ((msg.get("content") or "Der Agent hat ohne Ergebnis aufgehört.")[:400], False)
                    break
                messages.append({"role": "user", "content": "Arbeite nur mit Werkzeugen. Wenn du fertig bist, "
                                                            "rufe finish auf; sonst mache mit dem nächsten Schritt weiter."})
                continue
            for c in calls:
                fn = c.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                short = args.get("path") or args.get("command") or ""
                _alog(jarvis, f"Agent [{i + 1}]: {name} {str(short)[:90]}")
                res = s.call(name, args)
                if name in ("write_file", "edit_file", "run_command") and ("FEHLER" in res or "Exit-Code" in res and
                                                                           "Exit-Code 0" not in res):
                    jarvis.log("   -> " + res.splitlines()[0][:110] + (" ... " + res.splitlines()[1][:90]
                                                                     if len(res.splitlines()) > 1 else ""))
                messages.append({"role": "tool", "tool_name": name, "content": res})
            if s.done:
                break
        if not s.done:
            s.done = (f"Nach {MAX_AKTIONEN} Aktionen noch nicht fertig. Sag 'Agent mach weiter', "
                      "dann arbeite ich im Projekt weiter.", False)
        summary, ok = s.done
        mem_add(s.name, ("Letzter Auftrag: " + task[:150] + " -> " + summary[:200]))
        jarvis.log(("Agent fertig: " if ok else "Agent (nicht vollständig): ") + summary)
        _say(jarvis, summary if len(summary) < 300 else summary[:300])
        jarvis.notify(("Agent fertig: " if ok else "Agent: nicht ganz fertig. ") + summary[:200])
        if VSCODE_OEFFNEN and s.writes:
            try:
                subprocess.Popen(f'code "{proj}"', shell=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                pass
    except Exception as e:
        _alog(jarvis, f"Agent-Fehler: {e}")
    finally:
        jarvis.busy = False
        _st["running"] = False
        _hook(jarvis, "status", {"running": False, "task": task, "proj": proj})


def find_dir(name):
    low = name.lower().strip()
    roots = [PROJEKTE, os.path.join(os.path.expanduser("~"), "Documents"), os.path.join(os.path.expanduser("~"), "Desktop"),
             os.path.join(os.path.expanduser("~"), "source", "repos"), os.path.join(os.path.expanduser("~"), "Documents", "GitHub"),
             os.path.expanduser("~")]
    hits = []
    for r in roots:
        try:
            for d in os.listdir(r):
                p = os.path.join(r, d)
                if os.path.isdir(p) and not d.startswith(".") and (low == d.lower() or slug(low) == slug(d)):
                    return p
                if os.path.isdir(p) and low and (low in d.lower() or slug(low) in slug(d)) and r == PROJEKTE:
                    hits.append(p)
        except OSError:
            pass
    return hits[0] if hits else None


def vscode_project():
    if gw is None:
        return None
    try:
        for w in gw.getAllWindows():
            t = w.title or ""
            if "visual studio code" in t.lower():
                parts = [p.strip() for p in t.split(" - ")]
                if len(parts) >= 2:
                    name = re.sub(r"\s*\[.*?\]\s*$", "", parts[-2]).strip("● ")
                    hit = find_dir(name)
                    if hit:
                        return hit
    except Exception:
        pass
    return None


def agent_cmd(jarvis, m, text):
    task = m.group("task").strip(" ,.:;")
    low = task.lower()
    if re.match(r"^(?:stopp?\w*|abbrech\w*|halt\w*|brich\s+ab)\b", low):
        _st["stop"] = True
        jarvis.log("Agent: Stopp angefordert (nach dem aktuellen Schritt).")
        return
    mm = re.match(r"^merk\w*\s+(?:dir)?\s*[:,]?\s*(?P<n>.+)$", task, re.I)
    if mm:
        mem_add("", mm.group("n"), glob=True)
        jarvis.log("Agent: gemerkt: " + mm.group("n")[:120])
        _say(jarvis, "Gemerkt.")
        return
    if re.match(r"^(?:was\s+weißt\s+du|welches\s+projekt|zeig\w*\s+(?:das\s+)?(?:projekt|gedächtnis))", low):
        name = os.path.basename(_st["proj"]) if _st["proj"] else ""
        d = mem_load()
        notes = d["projekte"].get(name, {}).get("notizen", [])
        jarvis.log(f"Agent: aktuelles Projekt: {_st['proj'] or '(keins)'}\nNotizen: " + (" | ".join(notes[-8:]) or "(keine)")
                   + ("\nVorlieben: " + " | ".join(d['praeferenzen'][-6:]) if d["praeferenzen"] else ""))
        return
    if _st["running"]:
        jarvis.log("Agent: es läuft schon ein Auftrag ('Agent stopp' bricht ihn ab).")
        return
    mo = re.match(r"^(?:öffne|wechsle\s+zu|arbeite\s+(?:an|im|in))\s+(?:dem\s+|das\s+)?(?:projekt|ordner)\s+(?P<n>.+)$", task, re.I)
    if mo:
        p = find_dir(mo.group("n"))
        if p:
            _st["proj"] = p
            jarvis.log(f"Agent: Projekt gewählt: {p}")
            _say(jarvis, "Projekt gewählt.")
        else:
            jarvis.log(f"Agent: Projekt '{mo.group('n')}' nicht gefunden (gesucht in {PROJEKTE}, Dokumente, Desktop).")
        return
    if re.match(r"^arbeite\s+(?:am|an\s+dem)\s+(?:projekt\s+)?(?:in\s+)?(?:vs\s?code|visual\s+studio\s+code)\b", low):
        p = vscode_project()
        if p:
            _st["proj"] = p
            jarvis.log(f"Agent: Projekt aus VS Code: {p}")
            _say(jarvis, "Projekt gewählt.")
        else:
            jarvis.log("Agent: Ich finde den in VS Code offenen Ordner nicht. Sag 'Agent öffne Projekt <Name>'.")
        return
    mn = re.match(r"^(?:neues|neuen|erstelle\s+ein\s+neues)\s+projekt\s+(?P<n>[\w -]{2,40}?)\s*[:,]\s*(?P<t>.+)$", task, re.I)
    if mn:
        _st["proj"] = os.path.join(PROJEKTE, slug(mn.group("n")))
        task = mn.group("t")
    elif re.match(r"^(?:mach\s+weiter|weiter)\b", low):
        task = "Continue the unfinished work from the notes and PLAN.md in the project folder."
        if not _st["proj"]:
            jarvis.log("Agent: Es gibt noch kein aktuelles Projekt.")
            return
    elif not _st["proj"]:
        _st["proj"] = vscode_project() or os.path.join(PROJEKTE, proj_name(task))
    elif re.match(r"^(?:baue?|erstell\w*|programmier\w*|schreib\w*|entwickl\w*|generier\w*)\s+(?:mir\s+)?"
                  r"(?:ein\w*\s+)?neue\w*\s+", low):
        _st["proj"] = os.path.join(PROJEKTE, proj_name(task))
    proj = _st["proj"]
    threading.Thread(target=run_agent, args=(jarvis, proj, task), daemon=True).start()


SYSTEM_RESEARCH = """You research a question on the web for the user. Use web_search first, then web_fetch on the 1-3
most promising results (prefer official documentation and reputable sites), compare them, then call finish with a
concise answer IN GERMAN (at most 8 sentences, concrete facts, numbers and dates if relevant) and mention the source
URLs at the end. If the web is not reachable, say so honestly. Never invent facts."""

RESEARCH_TOOLS = [t for t in TOOLS if t["function"]["name"] in ("web_search", "web_fetch", "finish")]
RECHERCHE_DIR = os.path.join(os.path.expanduser("~"), "Documents", "JarvisRecherche")


def run_research(jarvis, question):
    try:
        if not (jarvis._ollama_up() or jarvis.start_ollama()):
            return
        model = pick_model(jarvis)
    except Exception as e:
        jarvis.log(f"Recherche: Ollama-Fehler: {e}")
        return
    jarvis.busy = True
    _prof.update(getattr(jarvis, "profile", None) or {})
    _hook(jarvis, "status", {"running": True, "task": "Recherche: " + question, "proj": ""})
    s = Session(jarvis, os.path.expanduser("~"))
    messages = [{"role": "system", "content": SYSTEM_RESEARCH},
                {"role": "user", "content": f"Question: {question}\nToday: {datetime.date.today().isoformat()}"}]
    answer = ""
    try:
        _alog(jarvis, f"Recherche: {question}")
        for i in range(10):
            if _st["stop"]:
                break
            msg = chat(model, messages, tools=RESEARCH_TOOLS, num_predict=3000)
            calls = msg.get("tool_calls") or []
            am = {"role": "assistant", "content": msg.get("content") or ""}
            if calls:
                am["tool_calls"] = calls
            messages.append(am)
            if not calls:
                answer = (msg.get("content") or "").strip()
                break
            for c in calls:
                fn = c.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if name == "finish":
                    answer = str(args.get("summary", "")).strip()
                    break
                _alog(jarvis, f"Recherche [{i + 1}]: {name} {str(args.get('query') or args.get('url') or '')[:90]}")
                messages.append({"role": "tool", "tool_name": name, "content": s.call(name, args)})
            if answer:
                break
        if not answer:
            answer = "Ich habe keine brauchbare Antwort gefunden."
        os.makedirs(RECHERCHE_DIR, exist_ok=True)
        path = os.path.join(RECHERCHE_DIR, slug(question, 40) + ".md")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# {question}\n\n{answer}\n")
        except OSError:
            path = ""
        _alog(jarvis, "Recherche fertig:\n" + answer + (f"\n(gespeichert: {path})" if path else ""))
        _hook(jarvis, "research", {"q": question, "a": answer})
        first = re.split(r"(?<=[.!?])\s+", re.sub(r"https?://\S+", "", answer))[:3]
        _say(jarvis, " ".join(first)[:380])
    except Exception as e:
        jarvis.log(f"Recherche-Fehler: {e}")
    finally:
        jarvis.busy = False
        _hook(jarvis, "status", {"running": False, "task": question, "proj": ""})


def research_cmd(jarvis, m, text):
    q = m.group("q").strip(" ,.?!")
    if _st["running"]:
        jarvis.log("Agent: es läuft schon ein Auftrag.")
        return
    threading.Thread(target=run_research, args=(jarvis, q), daemon=True).start()


def _cur_proj(jarvis):
    p = _st["proj"] or vscode_project()
    if not p or not os.path.isdir(p):
        jarvis.log("Agent: Kein Projekt gewählt. Sag 'Agent öffne Projekt <Name>' oder öffne den Ordner in VS Code.")
        return None
    return p


def git_cmd(jarvis, m, text):
    proj = _cur_proj(jarvis)
    if not proj:
        return
    g = m.group("g").strip()
    low = g.lower()
    def work():
        if re.match(r"^(?:commit|committe\w*|speicher\w*)\b", low):
            msg = re.sub(r"^\w+\s*(?:mit\s+(?:der\s+)?(?:nachricht|message)\s*)?", "", g, count=1, flags=re.I).strip(" :\"'")
            if msg.lower() in ("das", "es", "alles", "jetzt", "mal", "bitte"):
                msg = ""
            if not msg:
                diff = git_run(jarvis, proj, "diff HEAD --stat") if os.path.isdir(os.path.join(proj, ".git")) else ""
                try:
                    msg = (chat(pick_model(jarvis), [{"role": "system", "content": "Write ONE short git commit message "
                           "(max 60 chars, English, imperative). Reply with the message only."},
                           {"role": "user", "content": diff[:2500] or "initial commit"}], num_predict=200).get("content") or "").strip()
                except Exception:
                    msg = ""
                msg = (re.sub(r"[\r\n\"]+", " ", msg)[:70]) or "Update"
            if not os.path.isdir(os.path.join(proj, ".git")):
                jarvis.log("Git: " + git_run(jarvis, proj, "init"))
            git_run(jarvis, proj, "add -A")
            r = git_run(jarvis, proj, f'commit -m "{msg}"')
            jarvis.log(f"Git: commit '{msg}'\n" + r)
            _say(jarvis, "Committed." if "Exit-Code 0" in r else "Der Commit hat nicht geklappt.")
            return
        mapping = {"status": "status -s -b", "änderungen": "diff --stat", "aenderungen": "diff --stat", "diff": "diff --stat",
                   "verlauf": "log --oneline -10", "log": "log --oneline -10", "branches": "branch", "branch": "branch"}
        key = low.split()[0] if low else "status"
        args = mapping.get(key, g)
        r = git_run(jarvis, proj, args)
        jarvis.log("Git: " + r)
        _say(jarvis, "Das steht im Log.")
    threading.Thread(target=work, daemon=True).start()


def overview_cmd(jarvis, m, text):
    proj = _cur_proj(jarvis)
    if not proj:
        return
    def work():
        info = project_overview(proj)
        jarvis.log("Projekt:\n" + info)
        try:
            ans = (chat(pick_model(jarvis), [{"role": "system", "content": "Explain this software project to its owner in "
                   "German in at most 4 short spoken sentences. No lists, no markdown."},
                   {"role": "user", "content": info + "\n\nFiles:\n" + tree(proj, 60)}], num_predict=600).get("content") or "")
            ans = re.sub(r"<think>.*?</think>", "", ans, flags=re.S).strip()
            if ans:
                jarvis.log("Jarvis: " + ans)
                _say(jarvis, ans[:400])
        except Exception as e:
            jarvis.log(f"Überblick: {e}")
    threading.Thread(target=work, daemon=True).start()


def register(jarvis):
    jarvis.commands.insert(0, (re.compile(
        r"^(?:coding\s?-?\s?agent|agent(?:en)?|entwickler)\b[ ,:]*(?P<task>.+)$", re.I), agent_cmd))
    jarvis.commands.insert(0, (re.compile(r"^(?:recherchier\w*|suche?\s+im\s+(?:internet|netz|web)\s+(?:nach\s+)?|"
                                          r"finde\s+(?:im\s+(?:internet|netz|web)\s+)?heraus\s*(?:,?\s*(?:ob|was|wie|wer|wann|wo|warum))?)"
                                          r"[ ,:]*(?P<q>.+)$", re.I), research_cmd))
    jarvis.commands.insert(0, (re.compile(r"^git\b[ ,:]*(?P<g>.+)$", re.I), git_cmd))
    jarvis.commands.insert(0, (re.compile(r"^(?:committe\w*|commit)\b[ ,:]*(?P<g>.*)$", re.I),
                               lambda j, m, t: git_cmd(j, re.match(r"(?P<g>.*)", "commit " + m.group("g")), t)))
    jarvis.commands.insert(0, (re.compile(r"^(?:erklär\w*|erkläre|zeig\w*|gib)\s+(?:mir\s+)?(?:einen\s+|den\s+|das\s+)?"
                                          r"(?:projekt|projektüberblick|überblick)\w*\b.*$", re.I), overview_cmd))
    jarvis.agent_set_project = lambda p: _st.__setitem__("proj", p)
    jarvis.agent_get_project = lambda: _st["proj"]
    jarvis.agent_stop = lambda: _st.__setitem__("stop", True)
    jarvis.agent_todo = lambda: list(_st["todo"])
    jarvis.research = lambda q: threading.Thread(target=run_research, args=(jarvis, q), daemon=True).start()
    jarvis.coding_agent = lambda task, proj=None: threading.Thread(
        target=run_agent, args=(jarvis, proj or _st["proj"] or os.path.join(PROJEKTE, proj_name(task)), task),
        daemon=True).start()
    jarvis.log('Coding-Agent bereit: "Jarvis Agent baue ein Tetris in Python", "Jarvis recherchiere ...", "Jarvis git status", '
               '"Jarvis erkläre mir das Projekt"')
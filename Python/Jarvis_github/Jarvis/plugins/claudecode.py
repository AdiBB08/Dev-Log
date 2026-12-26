import collections
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

PROJECT_DIR = os.environ.get("JARVIS_PROJECT_DIR") or os.path.join(os.path.expanduser("~"), "Desktop", "CODING", "python", "KI", "ClaudeCode")
SUCHORDNER = [os.path.join(os.path.expanduser("~"), "Documents", "JarvisProjekte"),
              os.path.join(os.path.expanduser("~"), "Documents"), os.path.join(os.path.expanduser("~"), "Desktop")]
FRAGE_TOOLS = "Read,Grep,Glob"
FRAGE_TIMEOUT = 300


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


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


MARKER = (".git", "package.json", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "go.mod", "pom.xml",
          "build.gradle", "ProjectSettings", "CMakeLists.txt", "main.py", "index.html", "CLAUDE.md", ".sln")
SKIP = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin", "system volume information",
        "node_modules", ".git", "__pycache__", "venv", ".venv", "site-packages", "library", "temp", "tmp", "bin", "obj",
        ".gradle", ".cache", ".npm", ".vscode", ".ollama", ".jdks", ".lunarclient", ".mcreator", "recovery", "msocache"}
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_claudecode.json")
BEVORZUGT = ["qwen3-coder", "qwen3.5", "gpt-oss", "qwen3"]
INDEX_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_projekte.json")
INDEX_MAX_ALTER = 24 * 3600
SCAN_SEKUNDEN = 25
MAX_TIEFE = 6
_set = {"backend": "ollama", "model": "", "bg": False}
FCC_URL = "http://127.0.0.1:8082"
FCC_INSTALL = "https://raw.githubusercontent.com/Alishahryar1/free-claude-code/main/scripts/install.ps1"
NVIDIA_KEYS = "https://build.nvidia.com/settings/api-keys"
_idx = {"projekte": [], "roots": [], "zeit": 0.0, "scanning": False}


def scan_roots():
    home = os.path.expanduser("~")
    roots = [home, os.path.join(home, "Desktop"), os.path.join(home, "Documents"), os.path.join(home, "OneDrive"),
             os.path.join(home, "source"), os.path.join(home, "repos"), os.path.dirname(os.path.dirname(PROJECT_DIR))]
    if os.name == "nt":
        for c in "DEFGH":
            if os.path.isdir(c + ":\\"):
                roots.append(c + ":\\")
    out = []
    for r in roots:
        if r and os.path.isdir(r) and r not in out:
            out.append(r)
    return out


def _is_project(path, names):
    return any(m in names for m in MARKER if m != ".sln") or any(n.endswith(".sln") for n in names)


def scan_projects(deadline_s=SCAN_SEKUNDEN):
    t_end = time.time() + deadline_s
    found, seen = [], set()
    roots = scan_roots()
    for root in roots:
        stack = collections.deque([(root, 0)])
        while stack and time.time() < t_end:
            path, depth = stack.popleft()
            try:
                names = os.listdir(path)
            except OSError:
                continue
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            if depth > 0 and _is_project(path, names):
                found.append(path)
                continue
            if depth >= MAX_TIEFE:
                continue
            for n in names:
                if n.lower() in SKIP or n.startswith("$"):
                    continue
                p = os.path.join(path, n)
                if os.path.isdir(p) and not os.path.islink(p):
                    stack.append((p, depth + 1))
    return sorted(set(found)), roots


def load_index():
    try:
        with open(INDEX_FILE, encoding="utf-8") as f:
            d = json.load(f)
        _idx.update(projekte=d.get("projekte", []), roots=d.get("roots", []), zeit=float(d.get("zeit", 0)))
    except (OSError, ValueError):
        pass


def refresh_index(jarvis=None, force=False):
    if _idx["scanning"] or (not force and time.time() - _idx["zeit"] < INDEX_MAX_ALTER and _idx["projekte"]):
        return
    _idx["scanning"] = True
    def work():
        try:
            found, roots = scan_projects()
            _idx.update(projekte=found, roots=roots, zeit=time.time())
            try:
                with open(INDEX_FILE, "w", encoding="utf-8") as f:
                    json.dump({"projekte": found, "roots": roots, "zeit": _idx["zeit"]}, f, ensure_ascii=False, indent=1)
            except OSError:
                pass
            if jarvis:
                jarvis.log(f"Claude Code: {len(found)} Projekte auf dem PC gefunden.")
        finally:
            _idx["scanning"] = False
    threading.Thread(target=work, daemon=True).start()


def _norm(s):
    return re.sub(r"[^a-z0-9äöüß]+", "", s.lower())


def find_matches(name, limit=4):
    n = _norm(name)
    if not n:
        return []
    scored = []
    for p in _idx["projekte"]:
        base = _norm(os.path.basename(p))
        if n == base:
            sc = 1.0
        elif n in base or base in n and len(base) >= 4:
            sc = 0.9 - 0.2 * (len(base) - len(n)) / max(len(base), len(n)) if n in base else 0.8
        elif n in _norm(p):
            sc = 0.7
        else:
            sc = difflib.SequenceMatcher(None, n, base).ratio() * 0.85
        scored.append((sc, p))
    scored.sort(key=lambda x: (-x[0], len(x[1])))
    return [(sc, p) for sc, p in scored[:limit] if sc >= 0.55]


def find_dir(name):
    m = find_matches(name, 1)
    if m:
        return m[0][1]
    n = _norm(name)
    for base in SUCHORDNER:
        try:
            for d in sorted(os.listdir(base)):
                p = os.path.join(base, d)
                if os.path.isdir(p) and n in _norm(d):
                    return p
        except OSError:
            continue
    return None


def project_dir(jarvis, name=None):
    if name:
        return find_dir(name)
    cur = getattr(jarvis, "agent_get_project", lambda: None)()
    if cur and os.path.isdir(cur):
        return cur
    return PROJECT_DIR if os.path.isdir(PROJECT_DIR) else os.path.expanduser("~")


def claude_path(jarvis):
    p = shutil.which("claude")
    if not p:
        jarvis.log("Claude Code: Der Befehl 'claude' wurde nicht gefunden. Installieren: npm install -g @anthropic-ai/claude-code "
                   "(braucht Node.js), dann einmal 'claude' im Terminal starten und anmelden.")
        _say(jarvis, "Claude Code ist nicht installiert.")
    return p


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("backend") in ("anthropic", "ollama"):
            _set["backend"] = d["backend"]
        _set["model"] = str(d.get("model", ""))
        _set["bg"] = bool(d.get("bg", False))
    except (OSError, ValueError):
        pass


def save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(_set, f)
    except OSError:
        pass


def ollama_models():
    import urllib.request
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", []) if "embed" not in m["name"].lower()]
    except Exception:
        return []


def pick_ollama_model(jarvis):
    if _set["model"]:
        return _set["model"]
    names = ollama_models()
    prof = getattr(jarvis, "profile", None) or {}
    if prof.get("name") == "sparsam" and prof.get("agent_model") in names:
        return prof["agent_model"]
    for pref in BEVORZUGT:
        for n in names:
            if n.lower().startswith(pref):
                return n
    return names[0] if names else ""


_cool = {"until": 0.0, "step": 0, "warned": False}
COOL_MIN = [2, 10, 30, 60]
LIMIT_RX = re.compile(r"\b429\b|rate.?limit|too many requests|quota|exceeded|overloaded|capacity|resource.?exhausted|"
                      r"insufficient|credits?\b|try again later", re.I)


def effective():
    b = _set["backend"]
    if b != "auto":
        return b
    if time.time() < _cool["until"]:
        return "ollama"
    if not (shutil.which("fcc-claude") or shutil.which("fcc-server") or fcc_up()):
        return "ollama"
    return "nvidia"


def trip_limit(jarvis, why=""):
    mins = COOL_MIN[min(_cool["step"], len(COOL_MIN) - 1)]
    _cool["step"] += 1
    _cool["until"] = time.time() + mins * 60
    back = time.strftime("%H:%M", time.localtime(_cool["until"]))
    jarvis.log(f"Claude Code: NVIDIA-Limit erreicht{(' (' + why[:80] + ')') if why else ''}. Ich nehme das lokale Modell, "
               f"NVIDIA probiere ich ab {back} wieder.")
    _say(jarvis, f"Das Limit ist erreicht, ich nehme das lokale Modell bis {back}.")


def fcc_up():
    import urllib.request
    try:
        urllib.request.urlopen(FCC_URL + "/v1/models?view=messages", timeout=2).close()
        return True
    except Exception:
        return False


def fcc_start(jarvis):
    if fcc_up():
        return True
    exe = shutil.which("fcc-server")
    if not exe:
        jarvis.log("Claude Code: Free Claude Code ist nicht gestartet. Öffne die App 'Free Claude Code' (Startmenü) "
                   "oder sag 'Claude Code installiere Free Claude Code'.")
        return False
    jarvis.log("Claude Code: starte den Free-Claude-Code-Proxy ...")
    try:
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        jarvis.log(f"Claude Code: Proxy ließ sich nicht starten: {e}")
        return False
    for _ in range(30):
        time.sleep(0.5)
        if fcc_up():
            return True
    jarvis.log("Claude Code: Der Proxy antwortet nicht (fcc-doctor im Terminal zeigt den Grund).")
    return False


def backend_setup(jarvis, interactive=False, backend=None):
    b = backend or effective()
    if b == "nvidia":
        if interactive:
            return {}, [], "NVIDIA 550B (fcc-claude)"
        if not fcc_start(jarvis):
            return None, [], ""
        return {"ANTHROPIC_BASE_URL": FCC_URL, "ANTHROPIC_AUTH_TOKEN": "fcc", "ANTHROPIC_API_KEY": ""}, [], "NVIDIA 550B"
    if b != "ollama":
        return {}, [], ""
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        jarvis.log("Claude Code: Ollama läuft nicht und ließ sich nicht starten.")
        return None, [], ""
    model = pick_ollama_model(jarvis)
    if not model:
        jarvis.log("Claude Code: kein Ollama-Modell gefunden. Installiere eins (z.B. ollama pull qwen3-coder:30b) "
                   "oder sag 'Claude Code Modell <name>:cloud'.")
        return None, [], ""
    env = {"ANTHROPIC_BASE_URL": "http://localhost:11434", "ANTHROPIC_AUTH_TOKEN": "ollama", "ANTHROPIC_API_KEY": ""}
    try:
        hm = getattr(jarvis, "hold_models", None)
        if hm is None:
            hm = jarvis.hold_models = {}
        hm[model] = time.time() + 3 * 3600
    except Exception:
        pass
    return env, ["--model", model], model


def open_session(jarvis, cwd, prompt="", continue_=False, skip=False, extra=()):
    if effective() != "nvidia" and not claude_path(jarvis):
        return
    exe = "claude"
    eff = effective()
    if _set["backend"] == "auto":
        jarvis.log(f"Claude Code (AUTO): nutze {'NVIDIA 550b' if eff == 'nvidia' else 'das lokale Modell'}"
                   + (f", NVIDIA wieder ab {time.strftime('%H:%M', time.localtime(_cool['until']))}" if time.time() < _cool['until'] else ""))
    if eff == "nvidia":
        if not shutil.which("fcc-claude"):
            jarvis.log("Claude Code: 'fcc-claude' fehlt. Sag 'Claude Code installiere Free Claude Code'.")
            _say(jarvis, "Free Claude Code ist noch nicht installiert.")
            return
        exe = "fcc-claude"
    env, margs, model = backend_setup(jarvis, interactive=True)
    if env is None:
        return
    args = ""
    for a in margs:
        args += " '" + a.replace("'", "''") + "'"
    for d in extra:
        args += " --add-dir '" + d.replace("'", "''") + "'"
    if continue_:
        args += " --continue"
    if skip:
        args += " --dangerously-skip-permissions"
    pf = ""
    if prompt:
        fd, pf = tempfile.mkstemp(prefix="jarvis_cc_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(prompt)
    q = lambda s: s.replace("'", "''")
    envs = "".join(f"$env:{k}='{q(v)}'; " for k, v in env.items())
    cmd = f"{envs}Set-Location -LiteralPath '{q(cwd)}'; {exe}{args}"
    if pf:
        cmd += f" (Get-Content -Raw -Encoding UTF8 -LiteralPath '{q(pf)}')"
    try:
        if os.name == "nt":
            subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", cmd], cwd=cwd,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            subprocess.Popen(["bash", "-lc", f"cd '{cwd}' && {exe}{args} " + (f"\"$(cat '{pf}')\"" if pf else "")], cwd=cwd,
                             env=dict(os.environ, **env))
    except Exception as e:
        jarvis.log(f"Claude Code: konnte das Terminal nicht öffnen: {e}")
        return
    jarvis.log(f"Claude Code gestartet in {cwd}" + (f" [{model}]" if model else "") + (" (fortgesetzt)" if continue_ else "")
               + (" - OHNE Rückfragen" if skip else "") + (f"\nAuftrag: {prompt[:200]}" if prompt else ""))
    _say(jarvis, "Claude Code läuft in einem neuen Fenster.")


def ask_headless(jarvis, cwd, question, extra=()):
    cp = claude_path(jarvis)
    if not cp:
        return
    first = effective()
    attempts = [first] + (["ollama"] if _set["backend"] == "auto" and first == "nvidia" else [])
    jarvis.busy = True
    out = ""
    try:
        for b in attempts:
            env, margs, model = backend_setup(jarvis, backend=b)
            if env is None:
                continue
            jarvis.log(f"Claude Code fragt (nur lesen){' [' + model + ']' if model else ''}: {question[:100]}")
            ok = True
            try:
                r = subprocess.run([cp, "-p", "--allowedTools", FRAGE_TOOLS] + margs + [x for d in extra for x in ("--add-dir", d)],
                                   env=dict(os.environ, **env), input=question, cwd=cwd, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=FRAGE_TIMEOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                out = (r.stdout or "").strip() or (r.stderr or "").strip() or "(keine Antwort)"
                head = out[:300]
                ok = r.returncode == 0 and not (len(out) < 500 and LIMIT_RX.search(head) and re.match(r"(?i)\s*(?:api\s*)?error", head))
            except subprocess.TimeoutExpired:
                out, ok = "Zeitüberschreitung: Claude Code hat zu lange gebraucht.", False
            except Exception as e:
                out, ok = f"Fehler: {e}", False
            if b == "nvidia" and not ok and "ollama" in attempts and (LIMIT_RX.search(out[:300]) or "Zeitüberschreitung" in out):
                trip_limit(jarvis, out.splitlines()[0] if out else "")
                continue
            if b == "nvidia" and ok:
                _cool["step"] = 0
            break
    finally:
        jarvis.busy = False
    if not out:
        return
    jarvis.log("Claude Code antwortet:\n" + out[:1500])
    hook = getattr(jarvis, "agent_hook", None)
    if hook:
        try:
            hook("research", {"q": "Claude Code: " + question[:80], "a": out[:3000]})
        except Exception:
            pass
    first_s = re.split(r"(?<=[.!?])\s+", re.sub(r"```.*?```|https?://\S+", "", out, flags=re.S))[:3]
    _say(jarvis, " ".join(first_s)[:380])


HINTERGRUND_TOOLS = ("Read,Grep,Glob,Edit,Write,Bash(python:*),Bash(py:*),Bash(blender:*),Bash(git status:*),"
                      "Bash(git diff:*),Bash(git log:*),Bash(dir:*),Bash(ls:*),Bash(npm test:*),Bash(pytest:*)")
HINTERGRUND_TIMEOUT = 1800
_job = {"proc": None, "task": ""}


def work_background(jarvis, cwd, task, extra=(), skip=False):
    cp = claude_path(jarvis)
    if not cp:
        return
    if _job["proc"] and _job["proc"].poll() is None:
        jarvis.log("Claude Code: Im Hintergrund läuft schon eine Aufgabe: " + _job["task"][:80] + "  ('Claude Code Hintergrund stopp' bricht sie ab)")
        _say(jarvis, "Im Hintergrund läuft schon eine Aufgabe.")
        return
    first = effective()
    attempts = [first] + (["ollama"] if _set["backend"] == "auto" and first == "nvidia" else [])
    out, model = "", ""
    for b in attempts:
        env, margs, model = backend_setup(jarvis, backend=b)
        if env is None:
            continue
        perm = ["--dangerously-skip-permissions"] if skip else ["--permission-mode", "acceptEdits", "--allowedTools", HINTERGRUND_TOOLS]
        jarvis.log(f"Claude Code arbeitet im Hintergrund{' [' + model + ']' if model else ''} in {cwd}\nAuftrag: {task[:200]}")
        _say(jarvis, "Claude Code arbeitet im Hintergrund.")
        hook = getattr(jarvis, "agent_hook", None)
        if hook:
            try:
                hook("start", {"goal": "Claude Code: " + task[:80]})
            except Exception:
                pass
        try:
            p = subprocess.Popen([cp, "-p"] + perm + margs + [x for d in extra for x in ("--add-dir", d)],
                                 env=dict(os.environ, **env), cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _job.update(proc=p, task=task)
            try:
                out, _ = p.communicate(task, timeout=HINTERGRUND_TIMEOUT)
            except subprocess.TimeoutExpired:
                p.kill()
                out = "Zeitüberschreitung: nach 30 Minuten abgebrochen."
            out = (out or "").strip() or "(keine Antwort)"
            if p.returncode in (-9, -15, 1) and _job.get("stopped"):
                out = "Abgebrochen."
        except Exception as e:
            out = f"Fehler: {e}"
        finally:
            _job["proc"] = None
        if b == "nvidia" and "ollama" in attempts and not _job.get("stopped") and LIMIT_RX.search(out[:400]) and len(out) < 800:
            trip_limit(jarvis, out.splitlines()[0] if out else "")
            continue
        if b == "nvidia":
            _cool["step"] = 0
        break
    _job["stopped"] = False
    if not out:
        return
    jarvis.log("Claude Code ist fertig:\n" + out[:2500])
    if hook:
        try:
            hook("research", {"q": "Claude Code (Hintergrund): " + task[:80], "a": out[:3000]})
        except Exception:
            pass
    first_s = re.split(r"(?<=[.!?])\s+", re.sub(r"```.*?```|https?://\S+", "", out, flags=re.S))[:2]
    _say(jarvis, "Claude Code ist fertig. " + " ".join(first_s)[:300])


def stop_background(jarvis):
    p = _job.get("proc")
    if p and p.poll() is None:
        _job["stopped"] = True
        p.kill()
        jarvis.log("Claude Code: Hintergrundaufgabe abgebrochen.")
        _say(jarvis, "Abgebrochen.")
    else:
        jarvis.log("Claude Code: Im Hintergrund läuft nichts.")


def install_fcc(jarvis):
    cmd = f'& ([scriptblock]::Create((irm "{FCC_INSTALL}")))'
    if not ask_yes_no(jarvis, "Free Claude Code installieren?",
                      "Das ist ein Projekt von Dritten (GitHub: Alishahryar1/free-claude-code, AGPL). Der Installer lädt ein "
                      "Skript aus dem Internet und führt es aus. Der Proxy sieht deinen Code und deinen NVIDIA-Schlüssel.\n\n"
                      "Vorher kannst du den Quelltext auf GitHub ansehen.\n\nIn einem PowerShell-Fenster installieren?"):
        jarvis.log("Claude Code: Installation abgebrochen.")
        return
    try:
        if os.name == "nt":
            subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", cmd], creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            jarvis.log("Claude Code: Der Windows-Installer läuft nur unter Windows. Anleitung: github.com/Alishahryar1/free-claude-code")
            return
    except Exception as e:
        jarvis.log(f"Claude Code: Installer ließ sich nicht starten: {e}")
        return
    jarvis.log("Claude Code: Der Installer läuft im neuen Fenster. Danach: 'Claude Code NVIDIA Schlüssel', dann 'Claude Code benutze Nvidia'.")
    _say(jarvis, "Der Installer läuft im neuen Fenster.")


def alle_ordner(jarvis):
    cnt = {}
    for p in _idx["projekte"]:
        par = os.path.dirname(p)
        cnt[par] = cnt.get(par, 0) + 1
    top = [d for d, _ in sorted(cnt.items(), key=lambda x: -x[1])][:8]
    return top or scan_roots()[:4]


def cc_cmd(jarvis, m, text):
    task = " ".join((m.group("task") or "").split()).strip(" ,.:;")
    low = task.lower()
    if re.match(r"^(?:suche|such|scanne|aktualisiere)\w*\s+(?:die\s+)?projekte?\s*(?:neu)?\b", low):
        jarvis.log("Claude Code: durchsuche den PC nach Projekten ...")
        refresh_index(jarvis, force=True)
        return
    if re.match(r"^(?:welche|zeig\w*|liste)\s+(?:\w+\s+)?projekte", low):
        pr = _idx["projekte"]
        jarvis.log(f"Claude Code kennt {len(pr)} Projekte:\n" + "\n".join("  " + p for p in pr[:40]) + ("\n  ..." if len(pr) > 40 else ""))
        _say(jarvis, f"Ich kenne {len(pr)} Projekte, die Liste steht im Log.")
        return
    if re.match(r"^installier\w*\s+(?:free\s*claude\s*code|fcc|nvidia|gratis\w*)", low):
        threading.Thread(target=install_fcc, args=(jarvis,), daemon=True).start()
        return
    if re.match(r"^(?:nvidia|nvidia\s*(?:schlüssel|key)|api\s*(?:schlüssel|key)|schlüssel)\b", low) and re.search(r"schlüssel|key", low):
        import webbrowser
        webbrowser.open(NVIDIA_KEYS)
        jarvis.log("Claude Code: Auf der NVIDIA-Seite einen kostenlosen API-Schlüssel erzeugen. Dann im Admin-Fenster von "
                   "Free Claude Code: Providers > Add key > einfügen > Save, danach Apply.")
        _say(jarvis, "Ich habe die Seite für den NVIDIA Schlüssel geöffnet.")
        return
    if re.match(r"^(?:das\s+)?(?:nvidia\s+)?limit\s+(?:ist\s+)?(?:erreicht|voll|drin)|^nvidia\s+(?:ist\s+)?(?:voll|limit\w*|überlastet|gesperrt)", low):
        if _set["backend"] != "auto":
            _set["backend"] = "auto"
            save_settings()
        trip_limit(jarvis)
        return
    if re.match(r"^nvidia\s+wieder|^limit\s+(?:ist\s+)?(?:vorbei|weg|zurückgesetzt)|^(?:wieder\s+)?nvidia\s+probier\w*", low):
        _cool.update(until=0.0, step=0)
        jarvis.log("Claude Code: NVIDIA wird ab jetzt wieder benutzt.")
        _say(jarvis, "Ich nehme wieder NVIDIA.")
        return
    mb = re.match(r"^(?:benutz\w*|nimm|nutz\w*|verwend\w*|wechsle?\s+zu)\s+(?:mit\s+)?(?:(?P<o>ollama|lokal\w*|cloud)|(?P<n>nvidia|free\s*claude\s*code|fcc|gratis\w*|kostenlos\w*)|(?P<au>auto\w*|beides|kombiniert\w*|wechsel\w*)|(?P<a>mein\w*\s+konto|anthropic|abo|claude))\b", low)
    if mb:
        _set["backend"] = ("ollama" if mb.group("o") else "nvidia" if mb.group("n") else "auto" if mb.group("au") else "anthropic")
        save_settings()
        if _set["backend"] == "auto":
            jarvis.log("Claude Code: AUTO. Erst NVIDIA 550b, bei Limit lokal (" + (pick_ollama_model(jarvis) or "KEIN Ollama-Modell gefunden!")
                       + "), später wieder NVIDIA.")
            _say(jarvis, "Claude Code wechselt jetzt automatisch zwischen NVIDIA und lokal.")
        elif _set["backend"] == "nvidia":
            have = bool(shutil.which("fcc-claude"))
            jarvis.log("Claude Code läuft ab jetzt über Free Claude Code (NVIDIA, Standardmodell nemotron-3-ultra-550b)."
                       + ("" if have else " ACHTUNG: noch nicht installiert, sag 'Claude Code installiere Free Claude Code'."))
            _say(jarvis, "Claude Code nutzt jetzt NVIDIA." if have else "Free Claude Code ist noch nicht installiert.")
        elif _set["backend"] == "ollama":
            jarvis.log(f"Claude Code läuft ab jetzt über Ollama (Modell: {_set['model'] or 'automatisch: ' + (pick_ollama_model(jarvis) or 'keins gefunden')}).")
            _say(jarvis, "Claude Code nutzt jetzt Ollama.")
        else:
            jarvis.log("Claude Code läuft wieder über dein Anthropic-Konto.")
            _say(jarvis, "Claude Code nutzt wieder dein Konto.")
        return
    mm_ = re.match(r"^modell\s+(?P<m>\S+)$", task, re.I)
    if mm_:
        _set["model"] = "" if mm_.group("m").lower() in ("auto", "automatisch") else mm_.group("m")
        save_settings()
        jarvis.log(f"Claude Code: Modell für Ollama: {_set['model'] or 'automatisch'}" +
                   ("  (':cloud' = rechnet auf Ollamas Servern, Ollama-Konto nötig)" if _set["model"].endswith("cloud") else ""))
        return
    if re.match(r"^einstellung\w*|^status\b", low):
        rest = max(0, int(_cool["until"] - time.time()))
        jarvis.log(f"Claude Code: Zugang = {_set['backend']}" + (f" (gerade: {effective()}" + (f", NVIDIA wieder in {rest // 60 + 1} Min" if rest else "") + ")"
                   if _set["backend"] == "auto" else "") + f", lokales Modell = {_set['model'] or 'automatisch'}, "
                   f"Projekte bekannt: {len(_idx['projekte'])}")
        return
    mbg = re.match(r"^(?:hintergrund|background)\s*(?:stopp?\w*|abbrech\w*|ab|beende\w*)\b", low)
    if mbg:
        stop_background(jarvis)
        return
    mset = re.match(r"^(?:immer\s+)?(?:nur\s+)?(?:im\s+)?hintergrund\s+(?P<s>an|aus|ein|immer|nie)\s*$|^(?:immer|nur)\s+im\s+hintergrund\s*$", low)
    if mset:
        on = (mset.group("s") or "an") not in ("aus", "nie")
        _set["bg"] = on
        save_settings()
        jarvis.log("Claude Code läuft ab jetzt " + ("immer im Hintergrund (ohne Fenster). Für ein Fenster: 'Claude Code starte'." if on else "wieder in einem eigenen Fenster."))
        _say(jarvis, "Claude Code läuft jetzt im Hintergrund." if on else "Claude Code läuft wieder in einem Fenster.")
        return
    bg = _set["bg"]
    mh = re.match(r"^(?:(?:im\s+)?hintergrund|background)\s*[,:]?\s+(?P<r>.+)$", task, re.I)
    if mh:
        bg, task = True, mh.group("r").strip()
        low = task.lower()
    mh2 = re.match(r"^(?P<r>.+?)[\s,]+(?:im\s+hintergrund|unsichtbar|ohne\s+fenster)\s*$", task, re.I)
    if mh2:
        bg, task = True, mh2.group("r").strip()
        low = task.lower()
    skip = False
    ms = re.match(r"^(?:ohne\s+rückfragen|ohne\s+nachfrage\w*|ohne\s+erlaubnis)\s*[,:]?\s*(?P<r>.*)$", task, re.I)
    if ms:
        skip, task = True, ms.group("r").strip()
        low = task.lower()
    extra, name = (), None
    ma = re.match(r"^(?:überall|in\s+allen\s+(?:projekten|ordnern)|auf\s+dem\s+(?:ganzen\s+)?pc|im\s+ganzen\s+pc)\s*[,:]?\s*(?P<r>.*)$", task, re.I)
    if ma:
        task = ma.group("r").strip()
        low = task.lower()
        extra = tuple(alle_ordner(jarvis))
        cwd = os.path.expanduser("~")
    else:
        mp = re.match(r"^(?:im|in\s+dem|in|am)\s+(?:projekt|ordner|spiel|programm)\s+(?P<n>.+?)(?:\s*[,:]\s*|\s+(?=(?:baue?|mach\w*|erstell\w*|fix\w*|frag\w*|starte|schreib\w*|änder\w*|füge|refactor\w*|erkläre?|prüf\w*|such\w*|finde\w*|verbesser\w*|repar\w*)\b)|$)(?P<r>.*)$", task, re.I)
        ms2 = None if mp else re.match(r"^(?P<r>.+?)\s+(?:im|in\s+dem|in|am)\s+(?:projekt|ordner)\s+(?P<n>[\w\-äöüÄÖÜ ]{2,40})$", task, re.I)
        mm = mp or ms2
        if mm and mm.group("n"):
            name = mm.group("n").strip()
            task = (mm.group("r") or "").strip()
            low = task.lower()
        cwd = None
        if name:
            cands = find_matches(name)
            if not cands:
                jarvis.log(f"Claude Code: Projekt '{name}' nicht gefunden (bekannt: {len(_idx['projekte'])}). "
                           "'Claude Code suche Projekte neu' durchsucht den PC nochmal.")
                _say(jarvis, "Ich finde dieses Projekt nicht.")
                return
            cwd = cands[0][1]
            if len(cands) > 1 and cands[1][0] >= cands[0][0] - 0.06:
                jarvis.log("Claude Code: mehrere ähnliche Projekte, ich nehme " + cwd + "\n  Andere: " +
                           " | ".join(p for _, p in cands[1:]))
        else:
            cwd = project_dir(jarvis)
    if skip and not ask_yes_no(jarvis, "Claude Code ohne Rückfragen?",
                               f"Claude Code darf dann in\n{cwd}" + (f"\n(und {len(extra)} weiteren Ordnern)" if extra else "")
                               + "\nDateien ändern und Befehle ausführen, OHNE vorher zu fragen.\n\nWirklich so starten?"):
        jarvis.log("Claude Code: abgebrochen.")
        return
    if re.match(r"^(?:starte?\w*|öffne\w*|auf|los|start|neu\w*)?\s*$", low):
        open_session(jarvis, cwd, skip=skip, extra=extra)
    elif re.match(r"^(?:mach\w*\s+weiter|weiter\w*|fortsetz\w*|setz\w*\s+fort)\b", low):
        open_session(jarvis, cwd, continue_=True, skip=skip, extra=extra)
    else:
        mq = re.match(r"^(?:frag\w*|erkläre?\w*|wie\s+funktioniert|was\s+(?:macht|ist|steht)|wo\s+(?:ist|steht|finde)|zeig\w*\s+mir)\b", low)
        if mq and not skip:
            q = re.sub(r"^frag\w*\s+", "", task, flags=re.I)
            threading.Thread(target=ask_headless, args=(jarvis, cwd, q, extra), daemon=True).start()
        else:
            if bg:
                threading.Thread(target=work_background, args=(jarvis, cwd, task, extra, skip), daemon=True).start()
            else:
                open_session(jarvis, cwd, prompt=task, skip=skip, extra=extra)


def register(jarvis):
    jarvis.commands.insert(0, (re.compile(r"^claude[\s-]*code\b[ ,:]*(?P<task>.*)$", re.I | re.S), cc_cmd))
    load_settings()
    load_index()
    refresh_index(jarvis)
    jarvis.commands.insert(0, (re.compile(r"^welche\s+projekte\b.*$", re.I),
                               lambda j, m, t: cc_cmd(j, re.match(r"(?P<task>.*)", "welche projekte"), t)))
    jarvis.claude_code = lambda task="", cwd=None: open_session(jarvis, cwd or project_dir(jarvis), prompt=task)
    jarvis.log('Claude-Code-Plugin bereit: "Jarvis Claude Code starte", "... mach weiter", "... baue ...", "... frage ..."')

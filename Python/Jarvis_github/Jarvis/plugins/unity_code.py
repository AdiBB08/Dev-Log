import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

SETTINGS = os.path.join(os.path.expanduser("~"), ".jarvis_unity_profi.json")
MAX_SCHRITTE = 45
CODE_CTX = 16384
VERLAUF_ZEICHEN = 38000
OLLAMA_URL = "http://localhost:11434"
MODELL_NAME = "jarvis-unity"


class KeineTools(Exception):
    pass


def _load():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**kw):
    d = _load()
    d.update(kw)
    try:
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _tool(name, desc, props, required=()):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(required)}}}


S = {"type": "string"}
I = {"type": "integer"}
TOOLS = [
    _tool("scene", "Show the current scene (objects, positions, environment/terrain, selected object, play state) and "
          "the project classes. Call this first and again after changes.", {}),
    _tool("list_files", "List project files under Assets (scripts, scenes, prefabs). Optional folder filter.",
          {"folder": S}),
    _tool("read_file", "Read a text file with line numbers. Paths: Assets/..., ProjectSettings/..., "
          "Packages/manifest.json.", {"path": S, "start": I, "end": I}, ["path"]),
    _tool("search", "Find a word or text in all C# scripts of the project. Returns file:line: text.",
          {"text": S}, ["text"]),
    _tool("write_file", "Create or completely replace a C# script (path like Assets/Scripts/Name.cs). The file name must "
          "equal the MonoBehaviour class name. Unity compiles it and the compiler errors come back in the result. "
          "For small changes to existing files use edit_file instead.", {"path": S, "content": S}, ["path", "content"]),
    _tool("edit_file", "Replace exact text in an existing file. 'old' must occur exactly once (include enough "
          "surrounding lines). Compiles afterwards and returns compiler errors.",
          {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
    _tool("ops", "Change the scene with a JSON list of operations (create, set, delete, add_component, set_props, link, "
          "animate, character, terrain, snap, ...; see the operation reference). Pass a JSON array as string.",
          {"ops": S}, ["ops"]),
    _tool("inspect", "Measure objects right now (works in edit and play mode): position, real size, distance to the "
          "ground, public script values. names = comma separated object names (prefix match), empty = root objects.",
          {"names": S}),
    _tool("compile", "Refresh Unity, wait for compilation and return the compiler errors ('ok' if none).", {}),
    _tool("play_test", "Run the game in play mode and test it. 'steps' is a JSON array of steps executed in order: "
          "{\"do\":\"wait\",\"s\":3} | {\"do\":\"set\",\"name\":\"Obj\",\"component\":\"Script\",\"field\":\"hp\",\"value\":\"0\"} | "
          "{\"do\":\"set\",\"name\":\"Obj\",\"field\":\"position\",\"value\":\"0,5,0\"} | "
          "{\"do\":\"invoke\",\"name\":\"Obj\",\"component\":\"Script\",\"method\":\"TakeDamage\",\"value\":\"10\"} | "
          "{\"do\":\"inspect\",\"names\":\"Player,Enemy\"}. Returns console output (Debug.Log lines, errors), what "
          "moved, object counts and the inspect results. Always stops play mode at the end.",
          {"steps": S, "seconds": I}),
    _tool("add_test", "Define ONE acceptance test BEFORE building (test-first). It runs in play mode via run_tests. "
          "steps = JSON array like play_test (wait/set/invoke/inspect). Expectations (all optional): expect_log = texts "
          "that must appear in Debug.Log output; expect_count = object name -> count like \"Enemy\": \">=1\" "
          "(needs an inspect step with that name); expect_moved = object names that must move; expect_snap = texts "
          "that must appear in inspect output. Runtime errors always fail a test.",
          {"name": S, "steps": S, "seconds": I, "expect_log": {"type": "array", "items": S},
           "expect_count": {"type": "object"}, "expect_moved": {"type": "array", "items": S},
           "expect_snap": {"type": "array", "items": S}}, ["name"]),
    _tool("run_tests", "Run all tests defined with add_test and return PASS/FAIL with the reason for each. "
          "Call after every build step until all pass.", {}),
    _tool("console", "Show the latest compiler errors and runtime log/errors from Unity.", {}),
    _tool("finish", "Call when the task is done AND tested (or truly impossible). 'summary' = 2-4 sentences in German "
          "for the user: what was built, what was tested, what is still open.", {"summary": S}, ["summary"]),
]

SYSTEM = """You are Jarvis, an autonomous Unity engineer working inside the user's open Unity project (Unity Editor,
file bridge). You work like Claude Code: you use tools in a loop until the task is really done.

WORKFLOW
1. scene() first. Then read the relevant existing scripts (list_files / search / read_file). NEVER invent classes,
   methods or fields of the project - look them up. Prefer edit_file on an existing script over a new duplicate.
2. TEST FIRST: define 1-4 small acceptance tests for the task with add_test (what must be true in play mode:
   an object exists/count, something moves, a Debug.Log line appears, a value changes after invoke/set).
   Scripts must log ONE short English line per key event with Debug.Log so tests can see it.
3. Build: scripts with write_file/edit_file (compile errors come back immediately - fix them right away), scene changes
   with ops. Wire references with ops: add_component + set_props / link.
4. run_tests. If a test fails, find the reason in the code or scene and fix it, then run_tests again. If a test itself is
   wrong, replace it with add_test (same name). Use play_test for free exploration (inspect, console output).
5. finish(summary) - German, short, honest (what works, which tests passed, what is open). Never claim success
   without a passing run_tests/play_test.

RULES
- One tool call at a time is fine; do not repeat the same call with the same arguments.
- Unity C# only; public class = file name; no namespaces needed; Update-based logic must be frame-rate independent.
- Never touch JarvisBridge*.cs. Never write outside Assets/.
- Keep changes small and focused on the task; do not rewrite unrelated scripts.
- If something repeatedly fails (3 times), change the approach or finish() and say honestly what is missing.

PROJECT FACTS
{facts}

OPERATION REFERENCE for the ops tool (ignore any 'reply with JSON' line in it, you call the tool instead):
{ops_ref}
"""


def _clip(s, n):
    s = s or ""
    return s if len(s) <= n else s[:n] + f"\n... [{len(s) - n} Zeichen gekürzt]"


def _balanced(code):
    c = re.sub(r"//[^\n]*", "", code)
    c = re.sub(r"/\*.*?\*/", "", c, flags=re.S)
    c = re.sub(r'@"(?:[^"]|"")*"', '""', c)
    c = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', c)
    c = re.sub(r"'(?:\\.|[^'\\\n])'", "''", c)
    for a, b in ("{}", "()", "[]"):
        if c.count(a) != c.count(b):
            return f"Klammern passen nicht: {c.count(a)}x '{a}' aber {c.count(b)}x '{b}'"
    return ""


def _json_any(text):
    if isinstance(text, (list, dict)):
        return text
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        pass
    m = re.search(r"(\[.*\]|\{.*\})", t, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except ValueError:
            return None
    return None


class Lauf:

    def __init__(self, jarvis, proj, g, goal):
        self.j, self.p, self.g, self.goal = jarvis, proj, g, goal
        self.tested = False
        self.wrote = False
        self.last_compile_ok = None
        self.summary = None
        self.gesehen = {}
        self.tests = []
        self.tests_green = None
        self.finish_refusals = 0
        self.untested_refused = False
        self.limit = False

    def log(self, msg):
        self.g["agent_log"](self.j, self.p, msg)

    def check(self):
        self.g["agent_check"]()

    def abs(self, rel, write=False):
        rel = (rel or "").replace("\\", "/").strip().lstrip("/")
        if ".." in rel.split("/"):
            return None, "Pfad nicht erlaubt"
        low = rel.lower()
        if write:
            if not low.startswith("assets/"):
                return None, "Schreiben nur unter Assets/"
            if os.path.basename(low).startswith("jarvisbridge"):
                return None, "JarvisBridge-Dateien sind tabu"
            if not low.endswith((".cs", ".shader", ".cginc", ".hlsl")):
                return None, "Nur .cs/.shader-Dateien"
        else:
            ok = (low.startswith(("assets/", "projectsettings/", "jarvisbridge/")) or low == "packages/manifest.json")
            if not ok:
                return None, "Lesen nur unter Assets/, ProjectSettings/, Packages/manifest.json"
        return os.path.join(self.p, *rel.split("/")), ""

    def facts(self):
        g, proj = self.g, self.p
        ver, inp = g["project_info"](proj)
        sc = g["scene_text"](proj)
        pipe = re.search(r"Render-Pipeline=([^\s,;]+)", sc)
        pk = []
        try:
            with open(os.path.join(proj, "Packages", "manifest.json"), encoding="utf-8") as f:
                deps = json.load(f).get("dependencies", {})
            pk = sorted(k.replace("com.unity.", "") for k in deps if k.startswith("com.unity.")
                        and not k.startswith(("com.unity.modules", "com.unity.feature", "com.unity.ide")))
        except (OSError, ValueError):
            pass
        ui = "UnityEngine.UI available (ugui)" if "ugui" in pk else "UnityEngine.UI NOT installed: draw HUD with OnGUI"
        tmp = "TextMeshPro available" if any(k.startswith("textmeshpro") for k in pk) else "no TextMeshPro"
        ih = {"legacy": "old Input class (Input.GetKey)", "new": "NEW Input System only (UnityEngine.InputSystem, "
              "Keyboard.current) - Input.GetKey throws", "both": "both input systems (Input.GetKey works)"}.get(inp, inp)
        return (f"Unity {ver or '?'}; render pipeline {pipe.group(1) if pipe else 'unknown (see scene)'}; input: {ih}; "
                f"{ui}; {tmp}. Packages: {', '.join(pk[:25]) or '-'}. Language of the user: German.")

    def compile_wait(self, t0):
        g, proj = self.g, self.p
        if not g["alive"](proj):
            return "Unity antwortet nicht (Bridge). Warte oder bitte den Nutzer, Unity zu öffnen."
        g["refresh"](proj)
        g["wait_compile2"](proj, t0)
        errs = g["compile_errors"](proj)
        if errs:
            self.last_compile_ok = False
            lines = [l[:230] for l in errs.splitlines()][:22]
            return "COMPILERFEHLER:\n" + "\n".join(lines)
        self.last_compile_ok = True
        return "kompiliert sauber"

    def t_scene(self, a):
        g, proj = self.g, self.p
        if not g["alive"](proj):
            return "Unity antwortet nicht (Bridge)."
        return _clip(g["scene_text"](proj), 5200) + "\n\nPROJEKT-KLASSEN:\n" + _clip(g["project_classes"](proj, 2500), 2600)

    def t_list_files(self, a):
        sub = (a.get("folder") or "").strip().replace("\\", "/").strip("/")
        base = os.path.join(self.p, "Assets")
        out = []
        for root, dirs, fs in os.walk(base):
            dirs[:] = [d for d in dirs if d not in self.g["SKIP_DIRS"]]
            for f in fs:
                if f.endswith((".cs", ".unity", ".prefab", ".shader", ".asmdef")) and not f.startswith("JarvisBridge"):
                    rel = os.path.relpath(os.path.join(root, f), self.p).replace("\\", "/")
                    if not sub or sub.lower() in rel.lower():
                        out.append(rel)
        out.sort()
        return "\n".join(out[:150]) + (f"\n... ({len(out)} Dateien)" if len(out) > 150 else "") if out else "keine Dateien"

    def t_read_file(self, a):
        path, err = self.abs(a.get("path"))
        if err:
            return err
        if not os.path.isfile(path):
            return "Datei nicht gefunden: " + str(a.get("path"))
        lines = self.g["_read"](path).splitlines()
        try:
            s = max(1, int(a.get("start") or 1))
            e = int(a.get("end") or s + 219)
        except (TypeError, ValueError):
            s, e = 1, 220
        e = min(e, s + 299, len(lines))
        body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
        more = f"\n... (Datei hat {len(lines)} Zeilen)" if e < len(lines) else ""
        return _clip(body, 7000) + more

    def t_search(self, a):
        needle = (a.get("text") or "").strip().lower()
        if len(needle) < 2:
            return "Suchtext zu kurz"
        out = []
        for root, dirs, fs in os.walk(os.path.join(self.p, "Assets")):
            dirs[:] = [d for d in dirs if d not in self.g["SKIP_DIRS"]]
            for f in fs:
                if not f.endswith(".cs") or f.startswith("JarvisBridge"):
                    continue
                path = os.path.join(root, f)
                rel = os.path.relpath(path, self.p).replace("\\", "/")
                for i, line in enumerate(self.g["_read"](path, 200000).splitlines(), 1):
                    if needle in line.lower():
                        out.append(f"{rel}:{i}: {line.strip()[:150]}")
                        if len(out) >= 40:
                            return "\n".join(out) + "\n... (weitere Treffer abgeschnitten)"
        return "\n".join(out) or "keine Treffer"

    def _after_write(self, path, existed, t0):
        res = self.compile_wait(t0)
        self.wrote = True
        self.tested = False
        self.tests_green = None
        return res

    def t_write_file(self, a):
        path, err = self.abs(a.get("path"), write=True)
        if err:
            return err
        code = a.get("content") or ""
        if not code.strip() or "class" not in code and "shader" not in code.lower():
            return "Inhalt fehlt oder enthält keine Klasse"
        bad = _balanced(code)
        if bad and path.endswith(".cs"):
            return "NICHT geschrieben: " + bad + ". Schreibe die komplette Datei erneut, vollständig."
        g = self.g
        existed = os.path.exists(path)
        if path.endswith(".cs"):
            mine = {m.group(1) for m in re.finditer(r"\b(?:class|struct|enum|interface)\s+([A-Za-z_]\w*)", code)}
            cmap = g["class_map"](self.p)
            for n in mine:
                other = cmap.get(n)
                if other and os.path.normcase(other) != os.path.normcase(path):
                    return (f"NICHT geschrieben: Klasse '{n}' gibt es schon in {os.path.relpath(other, self.p)} "
                            f"(würde CS0101 erzeugen). Ändere diese Datei mit edit_file oder wähle einen anderen Namen.")
            mb = re.search(r"class\s+(\w+)\s*:\s*(?:\w+\.)*MonoBehaviour", code)
            stem = os.path.splitext(os.path.basename(path))[0]
            if mb and mb.group(1) != stem:
                return f"NICHT geschrieben: MonoBehaviour-Klasse '{mb.group(1)}' muss in Datei '{mb.group(1)}.cs' liegen, nicht '{stem}.cs'."
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if existed:
            _b = g["backup_file"](self.p, path)
            g["_run"]["modified"].append([path, _b])
        else:
            g["_run"]["created"].append(path)
        t0 = time.time()
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(code.rstrip() + "\n")
        g["state_save"](self.p, goal=self.goal, mode="profi", finished=False)
        self.log(("überschrieben: " if existed else "neu: ") + os.path.relpath(path, self.p).replace("\\", "/"))
        return ("Datei geschrieben. " + self._after_write(path, existed, t0))

    def t_edit_file(self, a):
        path, err = self.abs(a.get("path"), write=True)
        if err:
            return err
        if not os.path.isfile(path):
            return "Datei nicht gefunden (neue Dateien mit write_file anlegen)."
        old, new = a.get("old") or "", a.get("new")
        if new is None:
            return "Parameter 'new' fehlt"
        raw = self.g["_read"](path)
        txt = raw.replace("\r\n", "\n")
        old_n = old.replace("\r\n", "\n")
        if not old_n.strip():
            return "'old' ist leer"
        cnt = txt.count(old_n)
        if cnt == 0:
            norm = lambda s: "\n".join(l.strip() for l in s.split("\n"))
            first = old_n.strip().split("\n")[0].strip()
            near = [i + 1 for i, l in enumerate(txt.split("\n")) if first and first in l][:3]
            hint = f" Erste Zeile von 'old' steht in Zeile {near}." if near else ""
            if norm(old_n) in norm(txt):
                hint += " Der Text ist vorhanden, aber Einrückung/Leerzeichen weichen ab - lies die Stelle mit read_file."
            return "'old' nicht gefunden." + hint
        if cnt > 1:
            return f"'old' kommt {cnt}x vor - nimm mehr Zeilen drumherum, damit es eindeutig ist."
        newtxt = txt.replace(old_n, new, 1)
        bad = _balanced(newtxt) if path.endswith(".cs") else ""
        if bad:
            return "NICHT geändert: Ergebnis hätte " + bad
        g = self.g
        b = g["backup_file"](self.p, path)
        if path not in [x for x in g["_run"]["created"]]:
            g["_run"]["modified"].append([path, b])
        t0 = time.time()
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(newtxt)
        g["state_save"](self.p, goal=self.goal, mode="profi", finished=False)
        self.log("geändert: " + os.path.relpath(path, self.p).replace("\\", "/"))
        return "Änderung gespeichert. " + self._after_write(path, True, t0)

    def t_ops(self, a):
        g, proj = self.g, self.p
        if not g["alive"](proj):
            return "Unity antwortet nicht (Bridge)."
        raw = _json_any(a.get("ops"))
        if isinstance(raw, dict):
            raw = raw.get("ops", [raw])
        if not isinstance(raw, list) or not raw:
            return "ops muss ein JSON-Array von Objekten sein, z.B. [{\"op\":\"create\",\"type\":\"Cube\",\"name\":\"Box\"}]"
        ops = g["clean_ops"](raw)
        dropped = len(raw) - len(ops)
        if not ops:
            return "Keine gültige Aktion erkannt (unbekannter 'op'?). Gültig: " + ", ".join(sorted(g["_OPS"]))
        if not g["_run"]["scenes"] and any(o["op"] in ("create", "delete", "terrain", "character") for o in ops):
            try:
                g["backup_scenes"](proj)
            except Exception:
                pass
        res = g["send"](proj, ops)
        g["state_save"](proj, goal=self.goal, mode="profi", finished=False)
        self.log(f"Aktionen: {len(ops)} ({', '.join(sorted({o['op'] for o in ops}))})")
        time.sleep(1.2)
        msg = res if res is not None else "Keine Antwort von Unity (Timeout)."
        if dropped:
            msg += f"\n({dropped} Aktion(en) ignoriert: unbekannter op oder kein Objekt)"
        return _clip(msg, 1800)

    def t_inspect(self, a):
        g, proj = self.g, self.p
        if not g["alive"](proj):
            return "Unity antwortet nicht (Bridge)."
        f = os.path.join(g["bdir"](proj), "snap.txt")
        try:
            os.remove(f)
        except OSError:
            pass
        res = g["send"](proj, [{"op": "t_snapshot", "text": str(a.get("names") or "")}])
        for _ in range(10):
            if os.path.exists(f):
                break
            time.sleep(0.3)
        snap = g["_read"](f)
        if not snap:
            return "Kein Ergebnis. " + (res or "")
        return _clip(snap, 3500)

    def t_compile(self, a):
        t0 = time.time()
        return self.compile_wait(t0 - 0.5)

    def t_console(self, a):
        t = self.g["errors_text"](self.p)
        return _clip(t, 3000) if t.strip() else "Konsole sauber (keine Fehler)."

    def _play(self, steps, secs=6):
        g, proj = self.g, self.p
        if not g["alive"](proj):
            return {"fehler": "Unity antwortet nicht (Bridge)."}
        if g["compile_errors"](proj):
            return {"fehler": "Erst Compilerfehler beheben (compile)."}
        bd = g["bdir"](proj)
        for fn in ("probe.txt", "snap.txt"):
            try:
                os.remove(os.path.join(bd, fn))
            except OSError:
                pass
        g["send"](proj, [{"op": "clear_log"}])
        g["send"](proj, [{"op": "play"}])
        t0 = time.time()
        while time.time() - t0 < 30:
            self.check()
            if "PLAY-MODUS" in g["scene_text"](proj):
                break
            time.sleep(1)
        else:
            g["send"](proj, [{"op": "stop"}])
            return {"fehler": "Play-Modus startete nicht (Compiler/Domain-Reload?). Prüfe console."}
        out, snaps, raw = [], [], []
        try:
            g["send"](proj, [{"op": "probe_start"}])
            time.sleep(1.0)
            ran = 0
            has_wait = False
            for st in steps[:14]:
                self.check()
                if not isinstance(st, dict):
                    continue
                do = str(st.get("do", "")).lower()
                ran += 1
                if do == "wait":
                    has_wait = True
                    try:
                        w = max(0.2, min(float(st.get("s", 1)), 20))
                    except (TypeError, ValueError):
                        w = 1
                    t1 = time.time()
                    while time.time() - t1 < w:
                        self.check()
                        time.sleep(0.25)
                elif do == "set":
                    op = {"op": "t_set", "name": str(st.get("name", "")), "text": str(st.get("value", ""))}
                    if st.get("component"):
                        op["component"] = str(st["component"])
                    op["field"] = str(st.get("field", ""))
                    r = g["send"](proj, [op])
                    out.append(f"set {op['name']}.{op['field']}={op['text']}: " + self._short(r))
                elif do == "invoke":
                    op = {"op": "t_invoke", "name": str(st.get("name", "")), "component": str(st.get("component", "")),
                          "field": str(st.get("method") or st.get("field", "")), "text": str(st.get("value", ""))}
                    r = g["send"](proj, [op])
                    out.append(f"invoke {op['name']}.{op['field']}({op['text']}): " + self._short(r))
                elif do == "inspect":
                    sf = os.path.join(bd, "snap.txt")
                    try:
                        os.remove(sf)
                    except OSError:
                        pass
                    g["send"](proj, [{"op": "t_snapshot", "text": str(st.get("names", ""))}])
                    time.sleep(0.6)
                    txt = g["_read"](sf)
                    raw.append(txt)
                    snaps.append(f"[Schritt {ran}] " + _clip(txt, 1500))
                time.sleep(0.4)
            if not has_wait:
                t1 = time.time()
                while time.time() - t1 < (secs if not steps else min(secs, 8)):
                    self.check()
                    time.sleep(0.5)
            g["send"](proj, [{"op": "probe_end"}])
            time.sleep(0.6)
        finally:
            probe = g["_read"](os.path.join(bd, "probe.txt"))
            errs = g["runtime_errors"](proj)
            log = self._runtime_log(proj)
            g["send"](proj, [{"op": "stop"}])
            time.sleep(1.5)
        mine = g["touched_classes"](proj) if "touched_classes" in g else set()
        pl = []
        for l in probe.splitlines():
            fm = re.search(r"Feld '(\w+)' von (\w+) an", l)
            if fm and mine and fm.group(2) not in mine:
                continue
            if l.startswith(("PROBLEM", "BEWEGT", "ANZAHL", "CC", "RB", "LOG", "LEER", "WARNUNG", "OBJEKTE", "NEU", "WEG")):
                pl.append(l[:200])
        self.tested = True
        return {"out": out, "snaps": snaps, "raw": raw, "log": log, "errs": errs, "probe": pl}

    @staticmethod
    def _fmt(r):
        parts = []
        if r["out"]:
            parts.append("SCHRITTE:\n" + "\n".join(r["out"]))
        if r["snaps"]:
            parts.append("INSPECT:\n" + "\n".join(r["snaps"]))
        parts.append("LOG (Debug.Log):\n" + (r["log"] or "(keine Debug.Log-Zeilen)"))
        parts.append("LAUFZEITFEHLER:\n" + (r["errs"] or "keine"))
        parts.append("PROBE:\n" + ("\n".join(r["probe"][:30]) or "(leer)"))
        return _clip("\n".join(parts), 6500)

    @staticmethod
    def _steps(x):
        st = _json_any(x) or []
        if isinstance(st, dict):
            st = st.get("steps", [st])
        return st if isinstance(st, list) else []

    def t_play_test(self, a):
        try:
            secs = max(2, min(int(a.get("seconds") or 6), 40))
        except (TypeError, ValueError):
            secs = 6
        r = self._play(self._steps(a.get("steps")), secs)
        return r["fehler"] if "fehler" in r else self._fmt(r)

    @staticmethod
    def _liste(x):
        if x in (None, ""):
            return []
        if isinstance(x, str):
            v = _json_any(x)
            x = v if isinstance(v, (list, dict)) else [p for p in re.split(r"[,;]", x) if p.strip()]
        if isinstance(x, dict):
            return [str(k) for k in x]
        return [str(i).strip() for i in x if str(i).strip()]

    def add_test_obj(self, a):
        name = str(a.get("name") or "").strip()[:60]
        if not name:
            return "name fehlt"
        ec = a.get("expect_count") or {}
        if isinstance(ec, str):
            ec = _json_any(ec) or {}
        t = {"name": name, "steps": self._steps(a.get("steps")), "seconds": a.get("seconds") or 6,
             "expect_log": self._liste(a.get("expect_log")), "expect_count": ec if isinstance(ec, dict) else {},
             "expect_moved": self._liste(a.get("expect_moved")), "expect_snap": self._liste(a.get("expect_snap"))}
        if not (t["expect_log"] or t["expect_count"] or t["expect_moved"] or t["expect_snap"]):
            t["expect_log"] = []
        self.tests = [x for x in self.tests if x["name"].lower() != name.lower()][:7] + [t]
        self.tests_green = None
        return ""

    def t_add_test(self, a):
        err = self.add_test_obj(a)
        if err:
            return err
        t = self.tests[-1]
        return (f"Test '{t['name']}' gespeichert ({len(self.tests)} insgesamt). "
                "Jetzt bauen, danach run_tests. Hinweis: Skripte müssen die erwarteten Log-Zeilen mit Debug.Log ausgeben.")

    @staticmethod
    def _cond(cond, n):
        m = re.match(r"\s*(>=|<=|==|=|>|<)?\s*(\d+)", str(cond))
        if not m:
            return True
        op, v = m.group(1) or "==", int(m.group(2))
        return {">=": n >= v, "<=": n <= v, "==": n == v, "=": n == v, ">": n > v, "<": n < v}[op]

    def _eval(self, t, r):
        bad = []
        if r["errs"]:
            bad.append("Laufzeitfehler: " + r["errs"].splitlines()[0][:150])
        logl = (r["log"] or "").lower()
        for x in t["expect_log"]:
            if x.lower() not in logl:
                bad.append(f"Log enthält nicht '{x}'")
        raw = "\n".join(r["raw"])
        for name, cond in t["expect_count"].items():
            found = re.findall(r"ANZAHL " + re.escape(str(name)) + r"[^:\n]*:\s*(\d+)", raw, re.I)
            if not found:
                bad.append(f"Anzahl '{name}' nicht gemessen (inspect-Schritt mit names='{name}' fehlt?)")
            elif not self._cond(cond, int(found[-1])):
                bad.append(f"Anzahl '{name}' ist {found[-1]}, erwartet {cond}")
        bewegt = " ".join(l for l in r["probe"] if l.startswith("BEWEGT")).lower()
        for x in t["expect_moved"]:
            if x.lower() not in bewegt:
                bad.append(f"'{x}' hat sich nicht bewegt")
        for x in t["expect_snap"]:
            if x.lower() not in raw.lower():
                bad.append(f"Inspect enthält nicht '{x}'")
        return bad

    def t_run_tests(self, a):
        if not self.tests:
            return "Keine Tests definiert. Lege zuerst Tests mit add_test an."
        res, allok = [], True
        for t in self.tests:
            self.check()
            try:
                secs = max(2, min(int(t["seconds"]), 30))
            except (TypeError, ValueError):
                secs = 6
            r = self._play(t["steps"], secs)
            if "fehler" in r:
                return r["fehler"]
            bad = self._eval(t, r)
            if bad:
                allok = False
                res.append(f"FAIL {t['name']}: " + "; ".join(bad) + "\n   Log: " + (r["log"].splitlines()[-1][:120] if r["log"] else "(leer)"))
            else:
                res.append(f"PASS {t['name']}")
        self.tests_green = allok
        self.tested = True
        return "\n".join(res) + ("\nALLE TESTS GRÜN." if allok else "\nTests fehlgeschlagen: Ursache suchen, beheben, run_tests wiederholen.")

    @staticmethod
    def _short(r):
        r = (r or "keine Antwort").strip()
        return "ok" if re.match(r"Aktionen:\s*(\d+)/\1\b", r) else _clip(r.replace("\n", " | "), 220)

    def _runtime_log(self, proj):
        lines = self.g["_read"](os.path.join(self.g["bdir"](proj), "runtime_log.txt")).splitlines()
        keep = [l[:170] for l in lines if l.strip() and not l.startswith("   ")][-25:]
        return "\n".join(keep)

    def t_finish(self, a):
        self.summary = (a.get("summary") or "Fertig.").strip()
        return "ok"


def _post(path, body, timeout=600):
    req = urllib.request.Request(OLLAMA_URL + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _chat_tools(model, messages, ctx):
    body = {"model": model, "stream": False, "keep_alive": "20m", "messages": messages, "tools": TOOLS,
            "options": {"temperature": 0.2, "num_ctx": ctx, "num_predict": 4096}}
    if model.lower().startswith("gpt-oss"):
        body["think"] = "low"
    for _ in range(2):
        try:
            return _post("/api/chat", body).get("message", {}) or {}
        except urllib.error.HTTPError as e:
            txt = ""
            try:
                txt = e.read().decode("utf-8", "replace")
            except Exception:
                pass
            if "tools" in txt.lower() and "support" in txt.lower():
                raise KeineTools(txt)
            if "think" in body and ("think" in txt.lower() or e.code == 400):
                body.pop("think")
                continue
            raise
    return {}


def _calls(msg):
    out = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            args = _json_any(args) or {}
        out.append((fn.get("name", ""), args if isinstance(args, dict) else {}))
    if not out:
        content = msg.get("content") or ""
        m = re.search(r'\{\s*"name"\s*:\s*"(\w+)"\s*,\s*"arguments"\s*:\s*(\{.*\})\s*\}', content, re.S)
        if m:
            args = _json_any(m.group(2))
            if isinstance(args, dict):
                out.append((m.group(1), args))
    return out


def _compress(messages):
    total = sum(len(m.get("content") or "") for m in messages)
    if total < VERLAUF_ZEICHEN:
        return
    for m in messages[2:-6]:
        c = m.get("content") or ""
        if m.get("role") == "tool" and len(c) > 400:
            m["content"] = c[:300] + "\n... [alt, gekürzt]"
        elif m.get("role") == "assistant" and len(c) > 800:
            m["content"] = c[:600] + "..."
        for tc in m.get("tool_calls") or []:
            a = (tc.get("function") or {}).get("arguments")
            if isinstance(a, dict) and len(json.dumps(a)) > 900:
                for k, v in list(a.items()):
                    if isinstance(v, str) and len(v) > 300:
                        a[k] = v[:200] + "...[gekürzt]"


def _agent_loop(jarvis, proj, g, goal, model, ctx, run):
    ops_ref = g["SCENE_SYSTEM"].split("Each op is an object", 1)[-1]
    ops_ref = "Each op is an object" + ops_ref + "\n" + g.get("AGENT_OPS", "")
    ops_ref += ("\nTest/inspect ops are NOT for the ops tool (play_test/inspect use them). Extra ops: "
                '{"op":"remove_component","name":"Obj","component":"Rigidbody"}, {"op":"active","name":"Obj","text":"false"}.')
    system = SYSTEM.format(facts=run.facts(), ops_ref=_clip(ops_ref, 7000))
    messages = [{"role": "system", "content": system}, {"role": "user", "content": "Task: " + goal}]
    nudges = 0
    letzte = []
    for schritt in range(MAX_SCHRITTE):
        run.check()
        _compress(messages)
        msg = _chat_tools(model, messages, ctx)
        calls = _calls(msg)
        keep = {"role": "assistant", "content": msg.get("content") or ""}
        if msg.get("tool_calls"):
            keep["tool_calls"] = msg["tool_calls"]
        messages.append(keep)
        if not calls:
            nudges += 1
            if nudges > 2:
                run.summary = run.summary or _clip((msg.get("content") or "").strip(), 400) or "Ich konnte nichts mehr tun."
                run.limit = True
                return
            messages.append({"role": "user", "content": "Continue with tool calls, or call finish(summary) if done. "
                             + ("You have not run any test yet." if run.wrote and not run.tested else "")})
            continue
        for name, args in calls[:3]:
            run.check()
            sig = name + json.dumps(args, sort_keys=True, default=str)[:300]
            letzte.append(sig)
            fn = getattr(run, "t_" + name, None)
            if fn is None:
                res = "Unbekanntes Werkzeug '" + name + "'. Verfügbar: " + ", ".join(t["function"]["name"] for t in TOOLS)
            elif letzte[-6:].count(sig) >= 3 and name not in ("play_test", "inspect", "console", "run_tests"):
                res = ("Dieser Aufruf wurde schon dreimal mit gleichen Argumenten gemacht. Ändere den Ansatz "
                       "(anderes Werkzeug, andere Argumente) oder rufe finish auf.")
            elif name == "finish" and run.tests and run.tests_green is not True and run.finish_refusals < 2:
                run.finish_refusals += 1
                res = ("Die Tests sind nicht grün (oder noch nicht gelaufen). Rufe run_tests auf und behebe Fehlschläge. "
                       "Ist ein Test selbst falsch, ersetze ihn mit add_test. Danach finish.")
            elif name == "finish" and run.wrote and not run.tested and not run.untested_refused:
                run.untested_refused = True
                res = ("Du hast Code geändert, aber noch nichts im Play-Modus getestet. Rufe run_tests oder play_test auf "
                       "(oder finish nochmal, wenn ein Test unmöglich ist, und sage warum).")
            else:
                try:
                    res = fn(args)
                except KeineTools:
                    raise
                except Exception as e:
                    if e.__class__.__name__ == "Abbruch":
                        raise
                    res = f"Werkzeug-Fehler: {e.__class__.__name__}: {e}"
            run.log(f"{name}: " + (res.splitlines()[0][:110] if res else ""))
            messages.append({"role": "tool", "tool_name": name, "content": _clip(str(res), 7000)})
        if run.summary:
            if run.tests and run.tests_green is not True:
                run.limit = True
            return
    run.summary = run.summary or "Schritt-Limit erreicht, Stand gespeichert."
    run.limit = True


def _prepare(jarvis, proj, g):
    if g["_agent"]["running"]:
        g["say"](jarvis, "Der Agent arbeitet noch.")
        return None
    if not g["need_alive"](jarvis, proj):
        return None
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        g["say"](jarvis, "Ollama läuft nicht.")
        return None
    return g["MODELL"] or jarvis._ollama_model()


def _abschluss_fehler(jarvis, proj, g, goal, e, mode):
    if e.__class__.__name__ == "Abbruch":
        g["agent_log"](jarvis, proj, "abgebrochen")
        g["state_save"](proj, goal=goal, mode=mode, finished=False)
        g["say"](jarvis, "Abgebrochen. Mit 'rückgängig' nehme ich alles zurück"
                 + (", mit 'mach weiter' mache ich beim Projekt weiter." if mode == "projekt" else "."))
    else:
        jarvis.log(f"Unity-Profi Fehler: {e.__class__.__name__}: {e}")
        g["say"](jarvis, "Beim Arbeiten ist ein Fehler aufgetreten. Details stehen im Protokoll.")


def profi_run(jarvis, proj, g, goal):
    model = _prepare(jarvis, proj, g)
    if not model:
        return
    g["_agent"].update(running=True, cancel=False, probe="")
    g["_run"].update(created=[], modified=[], scenes=[])
    run = Lauf(jarvis, proj, g, goal)
    jarvis.busy = True
    fallback = False
    try:
        run.log("PROFI-MODUS Ziel: " + goal + f"  (Modell {model})")
        g["say"](jarvis, "Okay, ich arbeite daran. Du kannst jederzeit abbrechen sagen.")
        try:
            g["backup_scenes"](proj)
        except Exception:
            pass
        _agent_loop(jarvis, proj, g, goal, model, int(_load().get("ctx") or CODE_CTX), run)
        try:
            g["send"](proj, [{"op": "save"}])
        except Exception:
            pass
        g["state_save"](proj, goal=goal, mode="profi", finished=True)
        run.log("FERTIG: " + (run.summary or ""))
        say = run.summary or "Fertig."
        g["say"](jarvis, say if len(say) < 320 else say[:300].rsplit(" ", 1)[0] + " ...")
    except KeineTools:
        fallback = True
    except Exception as e:
        _abschluss_fehler(jarvis, proj, g, goal, e, "profi")
    finally:
        jarvis.busy = False
        g["_agent"]["running"] = False
    if fallback:
        jarvis.log(f"Unity-Profi: Modell {model} kann keine Werkzeuge. Nutze den klassischen Agenten. "
                   f"Tipp: 'Unity ollama modell gpt-oss:20b'.")
        g["say"](jarvis, "Dieses Modell kann keine Werkzeuge. Ich nehme den klassischen Agenten.")
        g["_orig_agent_start"](jarvis, proj, goal)


PLAN_FILE = "projekt.json"
PROJEKT_SYSTEM = """You are the lead engineer of a Unity project. Split the user's big goal into 3-8 SMALL tasks.
Each task must be doable in one focused session (1-3 scripts plus some scene changes) and testable in play mode.
Order them so each builds on the previous ones. Use only what exists (see scene and classes) plus what earlier tasks create.
Reply ONLY with JSON:
{"title":"short German title",
 "spec":"shared design in <=900 chars: object names, class names, public fields, how the parts talk to each other",
 "tasks":[{"title":"short German title","what":"precise English instruction incl. class and object names",
           "tests":[{"name":"...","steps":[{"do":"wait","s":3},{"do":"inspect","names":"Enemy"}],
                     "expect_log":["Enemy spawned"],"expect_count":{"Enemy":">=1"},"expect_moved":[]}]}]}
Tests are optional but good (expect_log texts must be Debug.Log lines the scripts will print, in English)."""


def _plan_path(g, proj):
    return os.path.join(g["bdir"](proj), PLAN_FILE)


def _plan_load(g, proj):
    try:
        with open(_plan_path(g, proj), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("tasks") else None
    except (OSError, ValueError):
        return None


def _plan_save(g, proj, plan):
    try:
        os.makedirs(g["bdir"](proj), exist_ok=True)
        with open(_plan_path(g, proj), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        md = [f"# {plan.get('title', 'Projekt')}", "", plan.get("goal", ""), "", "## Spezifikation", plan.get("spec", ""), "",
              "## Aufgaben"]
        for i, t in enumerate(plan["tasks"], 1):
            box = "x" if t.get("status") == "fertig" else " "
            md.append(f"- [{box}] {i}. {t['title']}" + (f" - {t.get('summary', '')}" if t.get("summary") else ""))
        with open(os.path.join(g["bdir"](proj), "PROJEKT.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")
    except OSError:
        pass


def _plan_make(jarvis, proj, g, goal, run):
    user = (f"Goal: {goal}\n\nProject facts: {run.facts()}\n\nScene:\n{_clip(g['scene_text'](proj), 3500)}\n\n"
            f"Existing classes:\n{_clip(g['project_classes'](proj, 2000), 2000)}")
    for _ in range(2):
        ans = g["ai"](jarvis, PROJEKT_SYSTEM, user)
        d = _json_any(ans)
        if isinstance(d, dict) and isinstance(d.get("tasks"), list):
            tasks = []
            for t in d["tasks"][:8]:
                if isinstance(t, dict) and str(t.get("what") or "").strip():
                    tasks.append({"title": str(t.get("title") or t["what"])[:60], "what": str(t["what"])[:700],
                                  "tests": t.get("tests") if isinstance(t.get("tests"), list) else [],
                                  "status": "offen", "summary": ""})
            if tasks:
                return {"goal": goal, "title": str(d.get("title") or goal)[:60], "spec": str(d.get("spec") or "")[:1200],
                        "tasks": tasks}
    return None


def projekt_run(jarvis, proj, g, goal=None, resume=False):
    model = _prepare(jarvis, proj, g)
    if not model:
        return
    g["_agent"].update(running=True, cancel=False, probe="")
    jarvis.busy = True
    plan = None
    try:
        run0 = Lauf(jarvis, proj, g, goal or "")
        if resume:
            plan = _plan_load(g, proj)
            if not plan:
                g["say"](jarvis, "Es gibt kein offenes Projekt zum Weitermachen.")
                return
            old = (g["state_load"](proj).get("run") or {}) if "state_load" in g else {}
            g["_run"].update(created=list(old.get("created", [])), modified=list(old.get("modified", [])),
                             scenes=list(old.get("scenes", [])))
            goal = plan["goal"]
            g["say"](jarvis, "Okay, ich mache beim Projekt weiter.")
        else:
            g["_run"].update(created=[], modified=[], scenes=[])
            g["say"](jarvis, "Das ist eine große Aufgabe. Ich plane erst die Teilaufgaben.")
            try:
                g["backup_scenes"](proj)
            except Exception:
                pass
            plan = _plan_make(jarvis, proj, g, goal, run0)
            if not plan:
                g["agent_log"](jarvis, proj, "Planung fehlgeschlagen, ich arbeite als eine Aufgabe weiter.")
                g["_agent"]["running"] = False
                jarvis.busy = False
                profi_run(jarvis, proj, g, goal)
                return
            _plan_save(g, proj, plan)
        n = len(plan["tasks"])
        g["agent_log"](jarvis, proj, f"PROJEKT '{plan['title']}': {n} Teilaufgaben (Modell {model})")
        for i, t in enumerate(plan["tasks"], 1):
            g["agent_log"](jarvis, proj, f"  {i}. {t['title']} [{t.get('status')}]")
        fails = 0
        ctx = int(_load().get("ctx") or CODE_CTX)
        for i, t in enumerate(plan["tasks"], 1):
            if t.get("status") == "fertig":
                continue
            g["agent_check"]()
            done = "\n".join(f"- {x['title']}: {x.get('summary', '')[:200]}" for x in plan["tasks"] if x.get("status") == "fertig")
            tgoal = (f"OVERALL GOAL: {plan['goal']}\nSHARED SPEC: {plan.get('spec', '')}\n"
                     f"ALREADY DONE (reuse it, do not rebuild):\n{done or '(nothing yet)'}\n"
                     f"YOUR TASK NOW (part {i} of {n}, only this part): {t['what']}")
            run = Lauf(jarvis, proj, g, plan["goal"])
            for tt in t.get("tests") or []:
                if isinstance(tt, dict):
                    run.add_test_obj(tt)
            g["agent_log"](jarvis, proj, f"=== Teil {i}/{n}: {t['title']}")
            g["state_save"](proj, goal=plan["goal"], mode="projekt", finished=False)
            _agent_loop(jarvis, proj, g, tgoal, model, ctx, run)
            t["summary"] = (run.summary or "")[:300]
            t["status"] = "offen" if run.limit else "fertig"
            _plan_save(g, proj, plan)
            try:
                g["send"](proj, [{"op": "save"}])
            except Exception:
                pass
            if run.limit:
                fails += 1
                g["say"](jarvis, f"Teil {i} ist noch nicht sauber.")
                if fails >= 2:
                    break
            else:
                fails = 0
                g["say"](jarvis, f"Teil {i} von {n} ist fertig: {t['title']}.")
        rest = [x for x in plan["tasks"] if x.get("status") != "fertig"]
        g["state_save"](proj, goal=plan["goal"], mode="projekt", finished=not rest)
        if rest:
            g["agent_log"](jarvis, proj, f"PROJEKT unfertig: {len(rest)} Teil(e) offen")
            g["say"](jarvis, f"{len(rest)} Teil(e) sind noch offen. Sag 'mach weiter', um es nochmal zu versuchen, "
                     "oder 'rückgängig'.")
        else:
            g["agent_log"](jarvis, proj, "PROJEKT FERTIG")
            g["say"](jarvis, "Das ganze Projekt ist fertig. " + (plan["tasks"][-1].get("summary") or "")[:200])
    except KeineTools:
        g["say"](jarvis, "Dieses Modell kann keine Werkzeuge. Sag 'Unity modus klassisch'.")
    except Exception as e:
        _abschluss_fehler(jarvis, proj, g, goal or "", e, "projekt")
    finally:
        jarvis.busy = False
        g["_agent"]["running"] = False


MODELFILE = """FROM {base}
PARAMETER num_ctx {ctx}
PARAMETER temperature 0.2
PARAMETER top_p 0.9
PARAMETER repeat_penalty 1.05
PARAMETER num_predict 4096
"""


def ollama_optimieren(jarvis, g, base=None):
    base = base or (g["MODELL"] if g["MODELL"] and g["MODELL"] != MODELL_NAME else jarvis._ollama_model())
    base = re.sub(r":latest$", "", base) if base == MODELL_NAME else base
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        g["say"](jarvis, "Ollama läuft nicht.")
        return
    ctx = int(_load().get("ctx") or CODE_CTX)
    mf = os.path.join(os.path.expanduser("~"), "Jarvis_Unity.Modelfile")
    with open(mf, "w", encoding="utf-8") as f:
        f.write(MODELFILE.format(base=base, ctx=ctx))
    jarvis.log(f"Unity-Profi: erstelle Ollama-Modell '{MODELL_NAME}' aus {base} (Kontext {ctx}) ...")
    g["say"](jarvis, "Ich richte das Unity-Modell ein, das dauert einen Moment.")
    try:
        r = subprocess.run(["ollama", "create", MODELL_NAME, "-f", mf], capture_output=True, text=True, timeout=600)
        ok = r.returncode == 0
        info = (r.stdout + r.stderr).strip()[-300:]
    except (OSError, subprocess.SubprocessError) as e:
        ok, info = False, str(e)
    if not ok:
        jarvis.log("Unity-Profi: ollama create fehlgeschlagen: " + info)
        g["say"](jarvis, "Das hat nicht geklappt. Details stehen im Protokoll.")
        return
    g["MODELL"] = MODELL_NAME
    _save(model=MODELL_NAME, base=base)
    jarvis.log(f"Unity-Profi: Modell '{MODELL_NAME}' ist bereit und wird für Unity benutzt.")
    g["say"](jarvis, "Fertig. Für Unity benutze ich jetzt das optimierte Modell.")


def register(jarvis):
    u = getattr(jarvis, "unity", None)
    if u is None:
        jarvis.log("Unity-Profi: unity.py wurde nicht geladen (Dateiname muss alphabetisch danach kommen).")
        return
    g = u.say.__globals__
    need = ["agent_log", "agent_check", "need_alive", "need_project", "backup_file", "backup_scenes", "class_map",
            "project_classes", "clean_ops", "compile_errors", "wait_compile2", "runtime_errors", "state_save", "_run",
            "_agent", "SCENE_SYSTEM", "_OPS", "bdir", "send", "scene_text", "project_info", "errors_text", "refresh",
            "SKIP_DIRS", "_read", "alive", "say", "agent_start", "UN", "state_load", "unity_cmd", "ai"]
    miss = [n for n in need if n not in g]
    if miss:
        jarvis.log("Unity-Profi: unity.py ist zu alt, es fehlt: " + ", ".join(miss[:6]))
        return
    g["_OPS"].update({"t_snapshot", "t_set", "t_invoke", "remove_component", "active", "snap", "character", "terrain"})
    set_ = _load()
    if set_.get("model") and not g["MODELL"]:
        g["MODELL"] = set_["model"]
    g["_orig_agent_start"] = g["agent_start"]

    def profi_start(jarvis_, proj, goal):
        threading.Thread(target=profi_run, args=(jarvis_, proj, g, goal), daemon=True).start()

    def projekt_start(jarvis_, proj, goal, resume=False):
        threading.Thread(target=projekt_run, args=(jarvis_, proj, g, goal, resume), daemon=True).start()

    def routed_start(jarvis_, proj, goal):
        if _load().get("mode", "klassisch") == "profi":
            (projekt_start if len(goal.split()) >= 25 else profi_start)(jarvis_, proj, goal)
        else:
            g["_orig_agent_start"](jarvis_, proj, goal)

    g["agent_start"] = routed_start
    u.agent = routed_start
    UN = g["UN"]

    def front(pattern, fn):
        jarvis.commands.insert(0, (re.compile(pattern, re.IGNORECASE), fn))

    def h_profi(j, m, text):
        proj = g["need_project"](j)
        if proj:
            profi_start(j, proj, m.group("cmd").strip())

    def h_modus(j, m, text):
        mode = "profi" if m.group("mode").lower().startswith(("pro", "claude")) else "klassisch"
        _save(mode=mode)
        g["say"](j, "Profi-Modus an. Große Aufgaben bekommen jetzt Werkzeuge und Tests." if mode == "profi"
                 else "Klassischer Plan-Agent ist wieder aktiv.")

    def h_ollama(j, m, text):
        arg = (m.group("arg") or "").strip()
        am = re.match(r"(?:modell|model)\s+(\S+)", arg, re.I)
        km = re.match(r"(?:kontext|ctx)\s+(\d{4,6})", arg, re.I)
        if am:
            g["MODELL"] = am.group(1)
            _save(model=am.group(1))
            g["say"](j, "Okay, für Unity nehme ich jetzt " + am.group(1) + ".")
        elif km:
            _save(ctx=int(km.group(1)))
            g["say"](j, f"Kontext für den Profi-Modus ist jetzt {km.group(1)}. Zum Anlegen des Modells sag 'optimieren'.")
        elif re.match(r"(?:zurück|standard|reset)", arg, re.I):
            g["MODELL"] = ""
            _save(model="")
            g["say"](j, "Unity benutzt wieder das normale Jarvis-Modell.")
        else:
            threading.Thread(target=ollama_optimieren, args=(j, g), daemon=True).start()

    def h_projekt(j, m, text):
        proj = g["need_project"](j)
        if not proj:
            return
        cmd = m.group("cmd").strip()
        if re.match(r"(?:weiter\w*|fortsetz\w*)\W*$", cmd, re.I):
            projekt_start(j, proj, None, True)
        elif re.match(r"status\W*$", cmd, re.I):
            plan = _plan_load(g, proj)
            if not plan:
                g["say"](j, "Es gibt noch kein Projekt.")
                return
            done = sum(1 for t in plan["tasks"] if t.get("status") == "fertig")
            for i, t in enumerate(plan["tasks"], 1):
                j.log(f"Projekt {i}. [{t.get('status')}] {t['title']} {t.get('summary', '')[:80]}")
            g["say"](j, f"{done} von {len(plan['tasks'])} Teilaufgaben sind fertig.")
        else:
            projekt_start(j, proj, cmd)

    def h_weiter(j, m, text):
        proj = g["need_project"](j)
        if not proj:
            return
        plan = _plan_load(g, proj)
        if plan and g["state_load"](proj).get("mode") == "projekt" and any(t.get("status") != "fertig" for t in plan["tasks"]):
            projekt_start(j, proj, None, True)
        else:
            g["unity_cmd"](j, m, text)

    front(rf"^(?:in\s+)?{UN}\b[ ,:]*(?P<cmd>(?:mach\w*\s+weiter|weiter\s*machen|weitermachen|fortsetzen)\W*)$", h_weiter)
    front(rf"^(?:in\s+)?{UN}\b[ ,:]*projekt\s+(?!(?:aufräum|ordne|erklär|beschreib|öffne|info|analys)\w*)(?P<cmd>.+)$", h_projekt)
    front(rf"^(?:in\s+)?{UN}\b[ ,:]*(?:profi|pro|claude)(?:[- ]?modus)?\s*[:,]?\s+(?!modus\b)(?P<cmd>.+)$", h_profi)
    front(rf"^(?:in\s+)?{UN}\b[ ,:]*modus\s+(?P<mode>profi\w*|pro|claude|klassisch\w*|normal|standard|alt)\W*$", h_modus)
    front(rf"^(?:in\s+)?{UN}\b[ ,:]*ollama\s*(?P<arg>(?:optimier\w*|einricht\w*|tun\w*|modell\s+\S+|model\s+\S+|"
          rf"kontext\s+\d+|ctx\s+\d+|zurück\w*|standard|reset)?.*)$", h_ollama)
    jarvis.log('Unity-Profi bereit: "Jarvis Unity profi <Aufgabe>", "Unity projekt <großes Ziel>", "Unity modus profi", "Unity ollama optimieren"')

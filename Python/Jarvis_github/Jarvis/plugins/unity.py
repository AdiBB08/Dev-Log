import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import types
import urllib.request

import pyautogui
import pyperclip

try:
    import pygetwindow as gw
except Exception:
    gw = None

UNITY_PROJEKT = ""
WARTE_ERGEBNIS = 40
MAX_FIX_RUNDEN = 2
VSCODE_AUTO_ERSETZEN = True

NUM_CTX = 12288
MODELL = ""
BLENDER_PATH = ""
MODELL_ORDNER = os.path.join(os.path.expanduser("~"), "Documents", "Jarvis3D")

HOME_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_unity.txt")
UN = r"(?:unity|uniti|juniti|junity|yuniti|unite|united|unitä)"
_state = {"script": None}

SCENE_SYSTEM = """You control the Unity Editor by emitting JSON actions.
Reply with ONLY one JSON object: {"ops":[ ... ]} - no text around it, no markdown.
Each op is an object with these keys:
- "op": "create" | "set" | "delete" | "add_component"
- "type" (create only): Cube, Sphere, Capsule, Cylinder, Plane, Quad, Empty, PointLight, SpotLight, DirectionalLight, Camera
- "name": create = new descriptive name; set/delete/add_component = name of an EXISTING object exactly as in the scene list
- "parent": optional name of a parent object (e.g. an Empty group created earlier in the same list)
- "pos": [x,y,z] WORLD position in meters (Unity: Y is up, the ground is y=0)
- "rot": [x,y,z] euler degrees (world)
- "scale": [x,y,z]  (primitives are 1 m big: a Cube with scale [2,1,2] is 2 m x 1 m x 2 m)
- "color": "#RRGGBB" or a plain English color name
- "physics": true  (adds a Rigidbody so the object falls and collides)
- "component": for add_component / set_props: Unity component name (e.g. "Rigidbody", "BoxCollider", or a script class)
- "props": object with public fields of a SCRIPT component (only add_component / set_props), e.g. {"speed": 8}
- "texture": checker | stripes | grid | bricks | noise | gradient | dots  (a texture is generated, uses "color" and
  "color2" as its two colors; works in create and set, or as its own op {"op":"texture","name":...})
- "tag": e.g. "Player"; "trigger": true (collider becomes a trigger, objects pass through); "kinematic": true
- op "animate": "name" = existing object, "anim": spin | bob | move | pulse | swing, "axis": x|y|z,
  "amount" (bob/move = meters, swing = degrees, pulse = fraction like 0.3), "duration" = seconds per cycle.
  It loops forever (e.g. rotating coin, hovering item, moving platform, swinging door).
- op "set_props": change fields of an existing script on an existing object.
Rules:
- Limbs: to animate a figure, build arms/legs as separate children and "swing" them; real walk cycles
  need a rigged character, which you cannot make.
- Primitives are centered on their pivot: a Cube of height h standing on the ground has pos y = h/2.
- Build figures from several primitives (tree = brown Cylinder trunk + green Sphere crown; snowman = three white
  Spheres; house = Cube + roof; car, robot, ...). Group the parts under an Empty parent with a clear name and
  give every part its WORLD position around the group position.
- Put new things next to existing content, not inside it. Look at the scene list for free spots.
- "this object / the selected object / das Objekt" = the object listed under "Ausgewaehlt".
- Use "set" to move, rotate, scale or recolor existing objects (only give the keys that change).
- Max 40 ops. No explanations."""


def project():
    cands = [UNITY_PROJEKT]
    try:
        with open(HOME_FILE, encoding="utf-8") as f:
            cands.append(f.read().strip())
    except OSError:
        pass
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "Assets")):
            return c
    return None


def bdir(proj):
    return os.path.join(proj, "JarvisBridge")


def alive(proj):
    try:
        with open(os.path.join(bdir(proj), "alive.txt"), encoding="utf-8") as f:
            return time.time() - float(f.read().strip()) < 45
    except (OSError, ValueError):
        return False


def _read(path, limit=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            s = f.read()
        return s[:limit] if limit else s
    except OSError:
        return ""


def scene_text(proj):
    return _read(os.path.join(bdir(proj), "scene.txt"), 6000)


def compile_files(proj):
    return sorted(glob.glob(os.path.join(bdir(proj), "compile_*.txt")))


def compile_state(proj):
    out = {}
    for f in compile_files(proj):
        try:
            out[f] = os.path.getmtime(f)
        except OSError:
            pass
    return out


def errors_text(proj):
    lines = []
    for f in compile_files(proj):
        lines += [l for l in _read(f).splitlines() if l.strip()]
    rt = _read(os.path.join(bdir(proj), "runtime_log.txt")).splitlines()
    lines += [l for l in rt if "error CS" not in l][-30:]
    seen, out = set(), []
    for l in lines:
        if l not in seen:
            seen.add(l)
            out.append(l)
    return "\n".join(out[:40])


def _major(ver):
    try:
        return int(ver.split(".")[0])
    except ValueError:
        return 0


def project_info(proj):
    ver, inp = "", "both"
    m = re.search(r"m_EditorVersion:\s*(\S+)",
                  _read(os.path.join(proj, "ProjectSettings", "ProjectVersion.txt")))
    if m:
        ver = m.group(1)
    m = re.search(r"activeInputHandler:\s*(\d)",
                  _read(os.path.join(proj, "ProjectSettings", "ProjectSettings.asset")))
    if m:
        inp = {"0": "legacy", "1": "new", "2": "both"}.get(m.group(1), "both")
    return ver, inp


def say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def need_project(jarvis):
    proj = project()
    if not proj:
        msg = ("Unity-Bridge nicht gefunden. JarvisBridge.cs nach Assets/Editor im Unity-Projekt "
               "kopieren und Unity einmal öffnen.")
        jarvis.log("Unity: " + msg)
        say(jarvis, "Die Unity Bridge fehlt noch.")
    return proj


def need_alive(jarvis, proj):
    if alive(proj):
        return True
    jarvis.log("Unity: keine Antwort von der Bridge. Ist Unity offen? Einmal ins Unity-Fenster "
               "klicken (Editor kompiliert gerade?) und nochmal versuchen.")
    say(jarvis, "Unity antwortet nicht.")
    return False


def _chat(jarvis, system, user):
    model = MODELL or jarvis._ollama_model()
    prof = getattr(jarvis, "profile", None) or {}
    body = {"model": model, "stream": False, "keep_alive": prof.get("keep_alive", "3m"),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.2, "num_ctx": min(NUM_CTX, max(int(prof.get("num_ctx", NUM_CTX)), 8192)),
                        "num_predict": 6144}}
    body["think"] = "low" if model.lower().startswith("gpt-oss") else False
    text = ""
    for _ in range(2):
        req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode("utf-8"),
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                text = json.loads(r.read()).get("message", {}).get("content") or ""
            break
        except urllib.error.HTTPError:
            if "think" not in body:
                raise
            body.pop("think")
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)


def ai(jarvis, system, user):
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        return ""
    jarvis.busy = True
    try:
        return _chat(jarvis, system, user).strip()
    except Exception as e:
        jarvis.log(f"Ollama-Fehler: {e}")
        return ""
    finally:
        jarvis.busy = False


def refresh(proj):
    if alive(proj):
        send(proj, [{"op": "refresh"}])


SKIP_DIRS = {"TextMesh Pro", "Plugins", "ThirdParty", "Samples", "Packages", "Library", "Temp"}


def code_context(proj, request="", budget=9000):
    files = []
    for root, dirs, fs in os.walk(os.path.join(proj, "Assets")):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in fs:
            if f.endswith(".cs") and not f.startswith("JarvisBridge"):
                p = os.path.join(root, f)
                try:
                    files.append((p, os.path.getmtime(p), os.path.getsize(p)))
                except OSError:
                    pass
    if not files:
        return "(das Projekt hat noch keine Skripte)"
    low = request.lower()
    files.sort(key=lambda x: (os.path.splitext(os.path.basename(x[0]))[0].lower() not in low, -x[1]))
    out = [f"Skripte im Projekt ({len(files)}): " + ", ".join(
        os.path.splitext(os.path.basename(p))[0] for p, _, _ in files[:60])]
    for p, _, size in files:
        if budget < 400:
            break
        txt = _read(p, min(3500, budget))
        budget -= len(txt)
        rel = os.path.relpath(p, proj).replace("\\", "/")
        out.append(f"--- {rel}{' (gekürzt)' if size > len(txt) else ''} ---\n{txt}")
    return "\n".join(out)


def code_block(ans):
    m = re.search(r"```[\w+#-]*[ \t]*\n(.*?)```", ans, re.S)
    if not m:
        m = re.search(r"```[\w+#-]*[ \t]*\n(.*)$", ans, re.S)
    return m.group(1).strip("\n") if m else ""


_ALIAS = {"position": "pos", "rotation": "rot", "size": "scale", "colour": "color",
          "action": "op", "kind": "type", "object": "name", "target": "name"}
_OPS = {"create", "set", "delete", "add_component", "play", "stop", "save",
        "texture", "animate", "set_props", "refresh", "instantiate", "new_scene", "open_scene",
        "save_scene_as", "prefab", "link", "probe_start", "probe_end", "check", "t_snapshot", "t_set", "t_invoke", "organize_assets", "group", "rename", "anim_clip", "anim_controller", "layer", "select", "delete_asset", "clear_log", "screenshot"}
_STR_KEYS = ("type", "name", "parent", "color", "component", "color2", "texture", "tag", "anim", "axis", "asset",
             "path", "field", "target", "text")


def parse_ops(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    for a, b in (("{", "}"), ("[", "]")):
        i, j = text.find(a), text.rfind(b)
        if 0 <= i < j:
            try:
                data = json.loads(text[i:j + 1])
            except ValueError:
                continue
            if isinstance(data, dict):
                if isinstance(data.get("ops"), list) and data["ops"]:
                    return data["ops"]
                if "op" in data:
                    return [data]
            elif isinstance(data, list):
                return data
    return []


def clean_ops(raw):
    ops = []
    for o in raw[:60]:
        if not isinstance(o, dict):
            continue
        d = {_ALIAS.get(k, k): v for k, v in o.items()}
        op = str(d.get("op", "")).lower()
        if op not in _OPS:
            continue
        c = {"op": op}
        for k in _STR_KEYS:
            if d.get(k) not in (None, ""):
                c[k] = str(d[k])
        for k in ("amount", "duration"):
            try:
                if d.get(k) not in (None, ""):
                    c[k] = float(d[k])
            except (TypeError, ValueError):
                pass
        for k in ("trigger", "kinematic"):
            if d.get(k) in (True, "true", "True", 1):
                c[k] = True
        if isinstance(d.get("props"), dict):
            c["props"] = json.dumps(d["props"])
        elif isinstance(d.get("props"), str) and d["props"].strip().startswith("{"):
            c["props"] = d["props"]
        for k in ("pos", "rot", "scale"):
            v = d.get(k)
            if isinstance(v, (list, tuple)) and len(v) == 3:
                try:
                    c[k] = [float(x) for x in v]
                except (TypeError, ValueError):
                    pass
            elif k == "scale" and isinstance(v, (int, float)):
                c[k] = [float(v)] * 3
        if d.get("physics") in (True, "true", "True", 1):
            c["physics"] = True
        ops.append(c)
    return ops


def send(proj, ops):
    b = bdir(proj)
    os.makedirs(b, exist_ok=True)
    res = os.path.join(b, "result.txt")
    try:
        os.remove(res)
    except OSError:
        pass
    tmp = os.path.join(b, "command.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ops": ops}, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(b, "command.json"))
    t0 = time.time()
    while time.time() - t0 < WARTE_ERGEBNIS:
        if os.path.exists(res):
            time.sleep(0.15)
            return _read(res).strip()
        time.sleep(0.3)
    return None


def watch_late(jarvis, proj):
    late = os.path.join(bdir(proj), "result_late.txt")
    try:
        os.remove(late)
    except OSError:
        pass
    for _ in range(90):
        time.sleep(1)
        if os.path.exists(late):
            time.sleep(0.2)
            jarvis.log("Unity: " + _read(late).strip())
            say(jarvis, "Das Skript ist angehängt.")
            return
    jarvis.log("Unity: Das Skript wurde nicht angehängt (Kompilierfehler? Sag 'Jarvis Unity fix die Fehler').")


def report(jarvis, res, done_msg="Fertig."):
    if res is None:
        jarvis.log("Unity: keine Antwort. Unity-Fenster einmal anklicken und nochmal versuchen.")
        say(jarvis, "Unity antwortet nicht.")
        return
    jarvis.log("Unity: " + res.replace("\n", " | "))
    m = re.match(r"Aktionen:\s*(\d+)/(\d+)", res)
    if m and m.group(1) != m.group(2):
        say(jarvis, "Nicht alles hat geklappt. Details stehen im Log.")
    elif res.startswith("FEHLER"):
        say(jarvis, "Da ist ein Fehler aufgetreten.")
    else:
        say(jarvis, done_msg)


def scene_edit(jarvis, proj, request):
    if not need_alive(jarvis, proj):
        return
    user = f"Szene (aktuell in Unity):\n{scene_text(proj) or '(leer)'}\n\nWunsch: {request}"
    ops = []
    for attempt in range(2):
        jarvis.log("Unity: Ollama plant die Änderung ...")
        ans = ai(jarvis, SCENE_SYSTEM, user if attempt == 0
                 else user + "\n\nReply with the JSON object only.")
        ops = clean_ops(parse_ops(ans))
        if ops:
            break
    if not ops:
        jarvis.log("Unity: Ollama hat keine brauchbaren Aktionen geliefert.")
        return False
    jarvis.log("Unity: " + ", ".join(f"{o['op']} {o.get('type', '')} {o.get('name', '')}".replace("  ", " ")
                                      for o in ops[:12]) + (" ..." if len(ops) > 12 else ""))
    report(jarvis, send(proj, ops))


def simple_op(jarvis, proj, op, msg):
    if need_alive(jarvis, proj):
        report(jarvis, send(proj, [{"op": op}]), msg)


def describe(jarvis, proj):
    if not need_alive(jarvis, proj):
        return
    scene = scene_text(proj)
    errs = errors_text(proj)
    system = ("You see the current state of a Unity scene (hierarchy with positions and components, "
              "selected object) and recent console errors. Describe in German in 2-4 short sentences "
              "what is in the scene and, if there are errors, what is probably wrong. "
              "No lists, no markdown.")
    ans = ai(jarvis, system, f"Szene:\n{scene}\n\nKonsole:\n{errs or '(keine Fehler)'}")
    if ans:
        jarvis.log("Unity: " + ans)
        say(jarvis, ans)


def code_system(proj, modify=False):
    ver, inp = project_info(proj)
    s = "You write Unity C# scripts (MonoBehaviour). "
    if ver:
        s += f"Unity version {ver}. "
    if _major(ver) >= 6000:
        s += "Use Rigidbody.linearVelocity (velocity is obsolete) and Object.FindFirstObjectByType. "
    if inp == "new":
        s += ("The project uses ONLY the new Input System: use UnityEngine.InputSystem "
              "(Keyboard.current.spaceKey.wasPressedThisFrame, Mouse.current ...), the classic "
              "UnityEngine.Input class throws errors. ")
    else:
        s += "Use the classic UnityEngine.Input (Input.GetKey, Input.GetAxis). "
    s += ("The script must work without manual Inspector setup: public fields with sensible defaults, "
          "use GetComponent/transform and create what it needs in code. No namespaces besides "
          "UnityEngine/System. ")
    s += ("Movement scripts: move ONLY while the key is held (check every frame in Update), relative to "
          "the object's own direction (transform.forward), scaled by Time.deltaTime. Look at the scene "
          "list: if the object has a CharacterController use controller.Move, if it has a Rigidbody move "
          "it in FixedUpdate via the Rigidbody, otherwise use transform.Translate. Log a warning once if "
          "a needed component is missing. ")
    s += ("Animations: look for an Animator with GetComponentInChildren<Animator>(). Set its parameters "
          "every frame: moving = the object really changed position since the last frame (compare "
          "positions, not just the key). Do not assume parameter names: loop over animator.parameters and "
          "set the first Bool/Float parameter whose name contains 'walk', 'move', 'run' or 'speed' "
          "(Bool = moving, Float = current speed) so it works with any controller. ")
    if modify:
        s += ("Return the COMPLETE updated script in ONE ```csharp code block, keep the class name, "
              "change only what was asked. After the block one short German sentence about the change.")
    else:
        s += ("Reply format: first line `// ATTACH: <exact name of the scene object that should get "
              "this script, or none>`, then ONE ```csharp code block with the complete script, nothing "
              "else. The public class name is a unique PascalCase name that describes the behaviour.")
    return s


def find_script(proj, name):
    low = name.lower() + ".cs"
    for root, _, files in os.walk(os.path.join(proj, "Assets")):
        for f in files:
            if f.lower() == low:
                return os.path.join(root, f)
    return None


def class_map(proj):
    out = {}
    for root, dirs, fs in os.walk(os.path.join(proj, "Assets")):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in fs:
            if f.endswith(".cs") and not f.startswith("JarvisBridge"):
                p = os.path.join(root, f)
                for m in re.finditer(r"\b(?:class|struct|enum|interface)\s+([A-Za-z_]\w*)", _read(p, 40000)):
                    out.setdefault(m.group(1), p)
    return out


def project_classes(proj, limit=3500):
    lines = []
    for name, path in class_map(proj).items():
        txt = _read(path, 40000)
        mem = re.findall(r"public\s+(?:static\s+)?[\w<>\[\],\.]+\s+(\w+)\s*(?:\(|;|=|\{)", txt)
        mem = [m for m in dict.fromkeys(mem) if m != name][:10]
        lines.append(f"- {name} ({os.path.basename(path)})" + (": " + ", ".join(mem) if mem else ""))
    return "\n".join(lines)[:limit] or "(none)"


def backup_file(proj, path):
    d = os.path.join(bdir(proj), "backup")
    os.makedirs(d, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_")
    dest = os.path.join(d, stamp + os.path.basename(path))
    shutil.copy2(path, dest)
    return dest


def save_script(proj, code):
    m = (re.search(r"class\s+(\w+)\s*:\s*(?:\w+\.)*MonoBehaviour", code)
         or re.search(r"class\s+(\w+)", code))
    if not m:
        return None, None
    name = final = m.group(1)
    i = 2
    known = class_map(proj)
    while find_script(proj, final) or final in known:
        final = f"{name}{i}"
        i += 1
    if final != name:
        code = re.sub(rf"\b{re.escape(name)}\b", final, code)
    folder = os.path.join(proj, "Assets", "Scripts")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, final + ".cs")
    with open(path, "w", encoding="utf-8") as f:
        f.write(code.rstrip() + "\n")
    return final, path


def unity_script(jarvis, proj, request):
    is_up = alive(proj)
    scene = scene_text(proj) if is_up else ""
    jarvis.log("Unity: Ollama schreibt das Skript ...")
    ans = ai(jarvis, code_system(proj),
             f"Szene:\n{scene or '(unbekannt)'}\n\nVorhandener Code im Projekt (an den Stil halten, "
             f"keinen vorhandenen Klassennamen noch einmal verwenden):\n{code_context(proj, request, 6000)}"
             f"\n\nWunsch: {request}")
    code = code_block(ans)
    if not code or "class" not in code:
        jarvis.log("Unity: Ollama hat kein Skript geliefert.")
        say(jarvis, "Ich habe kein Skript bekommen.")
        return
    am = re.search(r"//\s*ATTACH:\s*(.+)", ans)
    target = am.group(1).strip() if am else ""
    if target.lower() in ("", "none", "keins", "keine", "-", "n/a"):
        target = ""
    name, path = save_script(proj, code)
    if not name:
        jarvis.log("Unity: Klassenname im Skript nicht gefunden.")
        return
    _state["script"] = name
    jarvis.log(f"Unity: Skript gespeichert: {path}")
    if target and is_up:
        res = send(proj, [{"op": "refresh"}, {"op": "add_component", "name": target, "component": name}])
        jarvis.log(f"Unity: {name} wird an '{target}' gehängt (nach dem Kompilieren) ...")
        if res is not None and "FEHLER" not in res:
            threading.Thread(target=watch_late, args=(jarvis, proj), daemon=True).start()
    elif is_up:
        refresh(proj)
    say(jarvis, "Das Skript ist fertig. Unity kompiliert jetzt.")


def unity_modify(jarvis, proj, text):
    m = re.match(r"^\S+\s+(?:das\s+|dein\s+|mein\s+|dieses\s+)?(?:skript|script|code)\s*"
                 r"(?P<name>[A-Za-zÄÖÜäöüß0-9_]+)?[ :,]*(?P<what>.*)$", text, re.I | re.S)
    name = (m.group("name") or "") if m else ""
    what = (m.group("what") or "").strip() if m else text
    path = find_script(proj, name) if name else None
    if not path:
        if name:
            what = (name + " " + what).strip()
        if _state["script"]:
            path = find_script(proj, _state["script"])
    if not path:
        jarvis.log("Unity: Welches Skript? Sag z.B. 'Unity ändere das Skript PlayerMover: ...'")
        say(jarvis, "Welches Skript meinst du?")
        return
    old = _read(path)
    jarvis.log(f"Unity: Ollama überarbeitet {os.path.basename(path)} ...")
    ans = ai(jarvis, code_system(proj, modify=True),
             f"Current script:\n```csharp\n{old}\n```\nChange request: {what}")
    code = code_block(ans)
    if not code or "class" not in code:
        jarvis.log("Unity: Ollama hat kein Skript geliefert.")
        return
    backup_file(proj, path)
    with open(path, "w", encoding="utf-8") as f:
        f.write(code.rstrip() + "\n")
    _state["script"] = os.path.splitext(os.path.basename(path))[0]
    refresh(proj)
    jarvis.log(f"Unity: {os.path.basename(path)} geändert (Sicherung in JarvisBridge/backup).")
    say(jarvis, "Das Skript ist geändert. Unity kompiliert jetzt.")


def wait_compile(proj, before, timeout=60):
    if not before:
        return
    t0 = time.time()
    time.sleep(3)
    while time.time() - t0 < timeout:
        if compile_state(proj) != before:
            time.sleep(1.5)
            return
        time.sleep(1)


def fix_unity(jarvis, proj):
    fixed_total = 0
    for runde in range(1, MAX_FIX_RUNDEN + 1):
        errs = errors_text(proj)
        if not errs.strip():
            jarvis.log("Unity: keine Fehler in der Konsole." if runde == 1
                       else "Unity: keine Fehler mehr.")
            say(jarvis, "Keine Fehler gefunden." if runde == 1 else "Jetzt sind keine Fehler mehr da.")
            return
        files = {}
        for line in errs.splitlines():
            for fm in re.finditer(r"(Assets[/\\][^\s:()]+\.cs)", line):
                rel = fm.group(1).replace("\\", "/")
                lst = files.setdefault(rel, [])
                if line.strip() not in lst:
                    lst.append(line.strip())
        if not files:
            jarvis.log("Unity: Fehler gefunden, aber keiner lässt sich einer Datei zuordnen:\n" + errs[:500])
            say(jarvis, "Ich finde Fehler, kann sie aber keiner Datei zuordnen.")
            return

        before = compile_state(proj)
        fixed = 0
        for rel, msgs in list(files.items())[:3]:
            path = os.path.join(proj, *rel.split("/"))
            if not os.path.exists(path):
                continue
            code = _read(path)
            jarvis.log(f"Unity: repariere {rel} (Runde {runde}) ...")
            system = (code_system(proj, modify=True).split("Return the COMPLETE")[0]
                      + "Fix the listed Unity console errors. Return the COMPLETE corrected file in ONE "
                        "```csharp code block, change as little as possible. After the block one or two "
                        "short German sentences about what you fixed.")
            ans = ai(jarvis, system,
                     "Errors:\n" + "\n".join(msgs) + f"\n\nFile {rel}:\n```csharp\n{code}\n```")
            new = code_block(ans)
            if not new or "class" not in new or new.strip() == code.strip():
                jarvis.log(f"Unity: keine brauchbare Korrektur für {rel}.")
                continue
            backup_file(proj, path)
            with open(path, "w", encoding="utf-8") as f:
                f.write(new.rstrip() + "\n")
            expl = re.sub(r"```.*?```", "", ans, flags=re.S).strip()
            if expl:
                jarvis.log("Unity: " + expl[:300])
            fixed += 1
        if not fixed:
            say(jarvis, "Ich konnte die Fehler nicht reparieren.")
            return
        fixed_total += fixed
        refresh(proj)
        jarvis.log("Unity: Unity kompiliert neu ...")
        wait_compile(proj, before)
        if not compile_files(proj):
            break
    if compile_files(proj):
        jarvis.log("Unity: Es sind noch Compilerfehler da. Sag nochmal 'Jarvis Unity fix die Fehler'.")
        say(jarvis, f"Ich habe {fixed_total} Dateien repariert, aber es sind noch Fehler übrig.")
    else:
        say(jarvis, f"Ich habe {fixed_total} Dateien repariert. Es kompiliert wieder.")


AGENT_MAX_SCHRITTE = 8
AGENT_FIX_RUNDEN = 3
AGENT_TEST_SEKUNDEN = 24
AGENT_PLAY_SEKUNDEN = 6
AGENT_NACHBESSERN = 2
_agent = {"running": False, "cancel": False}
_run = {"created": [], "modified": [], "scenes": []}
STATE_FILE = "agent_state.json"


def state_save(proj, **kw):
    d = state_load(proj)
    d.update(kw)
    d["run"] = _run
    try:
        os.makedirs(bdir(proj), exist_ok=True)
        with open(os.path.join(bdir(proj), STATE_FILE), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def state_load(proj):
    try:
        with open(os.path.join(bdir(proj), STATE_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


class Abbruch(Exception):
    pass


AGENT_OPS = """
More ops you may use (same JSON format, same list):
- {"op":"new_scene","path":"Scenes/Level1"}   new scene with camera + light, saved as Assets/Scenes/Level1.unity
  (only when the task really needs a separate scene; otherwise keep working in the open scene)
- {"op":"open_scene","path":"Scenes/Level1"}  /  {"op":"save_scene_as","path":"Scenes/Level1"}
- {"op":"prefab","name":"Coin","path":"Prefabs/Coin"}  saves an existing scene object as prefab
- {"op":"link","name":"Player","component":"PlayerController","field":"target","target":"Goal"}
  sets an object-reference field of a script (target = scene object name or Assets/... path)
- {"op":"layer","name":"Wall","text":"Default"}, {"op":"select","name":"Player"}
- "tag" works in create/set (new tags are created automatically).
- Tidy up: {"op":"group","name":"Environment","text":"Ground,Wall1,Wall2"} puts existing objects under an empty parent
  (created if missing); {"op":"rename","name":"Cube (3)","text":"Wall3"}.
- Real animations (keyframes), two steps:
  1) {"op":"anim_clip","name":"Player","text":"Walk","props":{"tracks":[{"child":"LegL","kind":"rot","keys":[
     {"t":0,"x":0,"y":0,"z":0},{"t":0.4,"x":40,"y":0,"z":0},{"t":0.8,"x":0,"y":0,"z":0}]}, ...more tracks]}}
     "child" = name of a child object ("" = the object itself), kind = pos | rot (degrees) | scale (factor, 1 = unchanged);
     pos/rot are OFFSETS from the current value. "once":true = no loop (jump, attack). Make a clip per motion.
  2) {"op":"anim_controller","name":"Player","text":"Idle","props":{"states":[{"clip":"Walk","param":"Walking","kind":"bool"},
     {"clip":"Attack","param":"Attack","kind":"trigger"}]}}  builds the Animator (start clip "Idle" must exist as clip,
     e.g. a tiny breathing pos/scale motion). A script then calls animator.SetBool("Walking", moving) / SetTrigger("Attack").
  Build limbs as separate child objects first so they can be animated.
Scripts are written in separate steps; here you only attach them with add_component (class name = script name)
and fill public fields with set_props/props.
"""

PLAN_SYSTEM = """You are the planner of an autonomous agent that builds things inside the Unity Editor.
The agent can: create/modify scene objects from primitives (colors, generated textures, lights, camera,
simple animations, physics), write C# MonoBehaviour scripts and attach them, compile, test in Play mode,
read console errors and fix them.
It can NOT: use external art, rigged characters, sounds or music, or install packages.
Split the user's goal into at most {max} concrete steps. Reply with ONLY this JSON, no other text:
{{"title":"<short German title>",
 "names":["<exact names of the important scene objects and script classes the steps share>"],
 "steps":[{{"kind":"scene"|"script","title":"<3-6 German words>","what":"<self-contained English instruction>","target":"<only for script steps that CHANGE an existing script: its exact class name>"}}]}}
Rules:
- You get the list of existing project classes. If the goal builds on something that already exists (an enemy, a
  player, a spawner ...), CHANGE that script with a "script" step that has "target" = its class name (the step
  must describe the complete change). NEVER write a new class whose job an existing class already does, and never
  reuse an existing class name.
- Animations (walking, attacking, doors, idle motion): one scene step builds the limbs/parts, one scene step makes the
  clips (anim_clip) and the Animator (anim_controller), one script step drives the Animator parameters from gameplay.
- UI (health bars, score, messages) is done in a script with OnGUI. Never plan Canvas/Slider/Text/Image objects.
- Order: first the scene steps (ground, level geometry, player object, enemies, items, lights), then the script
  steps, and last ONE scene step that attaches the scripts (add_component) and sets their fields if needed.
- Each "script" step = exactly one script that does ONE job (player movement, camera follow, enemy AI, score UI ...).
  Say in "what" which object it will be attached to and which other objects it needs (use the exact names from "names").
- A "scene" step creates at most ~30 objects. Big worlds = several scene steps.
- Use the same names in all steps. The player object is called Player, the camera Main Camera.
- Keep it small and robust: a working simple version beats a big broken one."""

REVIEW_SYSTEM = """You check whether an autonomous Unity agent reached the user's goal.
You get the goal, the final scene list and the result of a test run (console errors).
Reply with ONLY this JSON: {{"done":true|false,"missing":"<English description of what is still missing or broken>",
"steps":[{{"kind":"scene"|"script","title":"<3-6 German words>","what":"<self-contained English instruction>"}}]}}
Use "done":true unless something essential is clearly missing or broken. At most {max} steps, only for what is missing.
Lines starting with LEER in the probe report are empty Inspector fields and often optional: ignore them unless the goal
clearly needs that reference. If a reference really is needed, make it a "scene" step (create the prefab/object, then
link it) and never a "script" step. Never plan steps for Unity/package warnings."""


def agent_check():
    if _agent["cancel"]:
        raise Abbruch()


def agent_log(jarvis, proj, msg):
    jarvis.log("Agent: " + msg)
    try:
        os.makedirs(bdir(proj), exist_ok=True)
        with open(os.path.join(bdir(proj), "agent_log.txt"), "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _json_obj(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    i, j = text.find("{"), text.rfind("}")
    if 0 <= i < j:
        try:
            d = json.loads(text[i:j + 1])
            return d if isinstance(d, dict) else None
        except ValueError:
            return None
    return None


def _clean_steps(raw, limit):
    steps = []
    for s in (raw or [])[:limit]:
        if not isinstance(s, dict):
            continue
        what = str(s.get("what", "")).strip()
        if not what:
            continue
        kind = "script" if str(s.get("kind", "")).lower().startswith("script") else "scene"
        st = {"kind": kind, "title": str(s.get("title", "")).strip()[:60] or kind, "what": what}
        tg = str(s.get("target", "") or "").strip()
        if kind == "script" and re.fullmatch(r"[A-Za-z_]\w*", tg) and tg.lower() not in ("none", "null", "new"):
            st["target"] = tg
        steps.append(st)
    return steps


def agent_plan(jarvis, proj, goal):
    scene = scene_text(proj)
    user = (f"Goal: {goal}\n\nCurrent scene in Unity:\n{scene or '(empty)'}\n\n"
            f"Existing project classes (with public members):\n{project_classes(proj, 2500)}")
    for attempt in range(2):
        ans = ai(jarvis, PLAN_SYSTEM.format(max=AGENT_MAX_SCHRITTE),
                 user if attempt == 0 else user + "\n\nReply with the JSON object only.")
        d = _json_obj(ans)
        steps = _clean_steps(d.get("steps") if d else None, AGENT_MAX_SCHRITTE)
        if steps:
            names = [str(n) for n in (d.get("names") or []) if isinstance(n, (str, int))][:30]
            return str(d.get("title") or goal)[:80], names, steps
    return goal[:80], [], [{"kind": "script" if SCRIPT_RX.search(goal.lower()) else "scene",
                            "title": "Aufgabe", "what": goal}]


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def wait_compile2(proj, t0, timeout=120):
    start_f = os.path.join(bdir(proj), "sig_compile_start.txt")
    done_f = os.path.join(bdir(proj), "sig_compile_done.txt")
    t_begin = time.time()
    started = False
    while time.time() - t_begin < timeout:
        agent_check()
        if _mtime(start_f) >= t0 - 0.5:
            started = True
        if started and _mtime(done_f) >= _mtime(start_f) - 0.01 and _mtime(done_f) >= t0 - 0.5:
            break
        if not started and time.time() - t_begin > 12:
            return
        time.sleep(1)
    t1 = time.time()
    alive_f = os.path.join(bdir(proj), "alive.txt")
    while time.time() - t1 < 60:
        agent_check()
        if _mtime(alive_f) > max(_mtime(done_f), t0) and alive(proj):
            return
        time.sleep(1)


def compile_errors(proj):
    lines = []
    for f in compile_files(proj):
        lines += [l.strip() for l in _read(f).splitlines() if l.strip()]
    return "\n".join(dict.fromkeys(lines))


def runtime_errors(proj):
    rt = _read(os.path.join(bdir(proj), "runtime_log.txt"))
    entries, cur = [], []
    for l in rt.splitlines():
        if re.match(r"\d\d:\d\d:\d\d \[", l):
            if cur:
                entries.append(cur)
            cur = [l]
        elif cur:
            cur.append(l)
    if cur:
        entries.append(cur)
    keep = []
    for e in entries:
        head, text = e[0], "\n".join(e)
        mine = "Assets/" in text or "Assets\\" in text
        if not mine and re.search(r"Packages/|shader|Shader|pipeline|HDRP|URP|Raytracing|Library/", head):
            continue
        if mine or re.search(r"Exception|NullReference|Missing|Index|Argument|Cast", head):
            keep.append(text)
    return "\n".join(keep)[-2500:]


def _fix_prompt(proj):
    return (code_system(proj, modify=True).split("Return the COMPLETE")[0]
            + "Fix the listed Unity errors. Return the COMPLETE corrected file in ONE ```csharp code block, "
              "change as little as possible. If a referenced class/type does not exist (CS0103/CS0246), do NOT invent it "
              "from another file: remove that dependency or define the small type inside this file. UnityEngine.UI "
              "(Slider, Text, Image, Canvas) is not available: draw UI with OnGUI. After the block one short German "
              "sentence about what you fixed.")


def agent_fix_round(jarvis, proj, errs, kind):
    files = {}
    for line in errs.splitlines():
        for fm in re.finditer(r"(Assets[/\\][^\s:()]+\.cs)", line):
            rel = fm.group(1).replace("\\", "/")
            lst = files.setdefault(rel, [])
            if line.strip() not in lst:
                lst.append(line.strip())
    changed = 0
    for rel, msgs in list(files.items())[:3]:
        agent_check()
        path = os.path.join(proj, *rel.split("/"))
        if not os.path.exists(path) or os.path.basename(path).startswith("JarvisBridge"):
            continue
        code = _read(path)
        agent_log(jarvis, proj, f"repariere {rel} ({kind}fehler)")
        ans = ai(jarvis, _fix_prompt(proj),
                 "Errors:\n" + "\n".join(msgs[:8]) + f"\n\nFile {rel}:\n```csharp\n{code}\n```")
        new = code_block(ans)
        if not new or "class" not in new or new.strip() == code.strip():
            continue
        b = backup_file(proj, path)
        _run["modified"].append([path, b])
        with open(path, "w", encoding="utf-8") as f:
            f.write(new.rstrip() + "\n")
        changed += 1
    if changed:
        return True
    if kind == "laufzeit":
        ok, _ = agent_scene_step(jarvis, proj,
                                 {"title": "Laufzeitfehler", "what":
                                  "Fix the scene so these console errors disappear (missing components, missing "
                                  "references, objects without collider/rigidbody, wrong names ...). Only emit ops "
                                  "that fix the cause (if a reported empty field is clearly optional, emit nothing for it):\n" + errs[:1500]}, "", fix=True)
        return ok
    return False


def agent_compile_ok(jarvis, proj):
    for runde in range(AGENT_FIX_RUNDEN + 1):
        errs = compile_errors(proj)
        if not errs:
            return True
        if runde == AGENT_FIX_RUNDEN:
            break
        agent_log(jarvis, proj, f"Compilerfehler, Reparatur Runde {runde + 1}: " + errs.splitlines()[0][:150])
        t0 = time.time()
        if not agent_fix_round(jarvis, proj, errs, "compiler"):
            break
        refresh(proj)
        wait_compile2(proj, t0)
    return not compile_errors(proj)


def _failed_lines(res):
    if not res:
        return ""
    m = re.match(r"Aktionen:\s*(\d+)/(\d+)", res)
    if m and m.group(1) == m.group(2):
        return ""
    lines = res.splitlines()[1:] if m else res.splitlines()
    lines = [l for l in lines if not l.strip().upper().startswith("WARTET")]
    return "\n".join(lines)


def agent_scene_step(jarvis, proj, step, ctx, fix=False):
    if not alive(proj):
        return False, "Unity antwortet nicht"
    base = (f"{ctx}\n\nCurrent scene in Unity:\n{scene_text(proj) or '(empty)'}\n\n"
            f"Existing project classes:\n{project_classes(proj, 1800)}\n\nTask: {step['what']}")
    user, last, all_ok = base, "", True
    NOUI = ("\n\nIMPORTANT: UnityEngine.UI is NOT available. Never add Canvas, Slider, Text, Image, Button or "
            "other UI components; HUD elements are drawn by scripts with OnGUI. Only add scripts that already exist "
            "(see 'Existing scripts'/'Project classes'), the Unity-built-in components, or scripts the plan "
            "will write in a later step (those are queued until compiled).")
    for attempt in range(2):
        agent_check()
        ans = ai(jarvis, SCENE_SYSTEM + AGENT_OPS + NOUI, user)
        ops = clean_ops(parse_ops(ans))
        if not ops and attempt == 0:
            ans = ai(jarvis, SCENE_SYSTEM + AGENT_OPS + NOUI, user + "\n\nReply with the JSON object only.")
            ops = clean_ops(parse_ops(ans))
        if not ops:
            return False, "keine brauchbaren Aktionen"
        res = send(proj, ops)
        if res is None:
            return False, "Unity antwortet nicht"
        last = res
        bad = _failed_lines(res)
        if not bad:
            return True, res.splitlines()[0]
        all_ok = False
        agent_log(jarvis, proj, "Teil der Aktionen fehlgeschlagen: " + bad.replace("\n", " | ")[:200])
        names = ", ".join(dict.fromkeys(re.findall(r"^\s*(\S.*?)\s+pos=\(", scene_text(proj), re.M)))[:900]
        user = (base + "\n\nA previous attempt ran, these actions FAILED:\n" + bad[:800]
                + "\nValid object names in the scene (use EXACTLY these as \"name\"; a script class name is NOT an "
                  "object name, scripts go in \"component\"): " + names
                + "\nEmit ONLY the corrected versions of the failed actions (the rest already worked).")
    return all_ok, last.splitlines()[0] if last else ""


def agent_script_step(jarvis, proj, step, ctx):
    extra = (" Other objects: find them in code by their exact name (GameObject.Find) or tag instead of Inspector "
             "references. UI/score/messages: use OnGUI with GUI.Label/GUI.Box (no Canvas, no UnityEngine.UI, no extra "
             "packages). Create things you need at runtime (bullets, pickups, enemies) with GameObject.CreatePrimitive. "
             "No editor-only code. Keep the script short and robust (null checks). Use ONLY classes listed under "
             "'Project classes' (and their listed public members) from other scripts; never invent other classes. "
             "If you need a helper type, define it in the same file under a name that is NOT in that list.")
    classes = project_classes(proj, 3000)
    tgt = step.get("target")
    tpath = class_map(proj).get(tgt) if tgt else None
    if tpath and os.path.exists(tpath):
        old = _read(tpath)
        system = code_system(proj, modify=True) + extra
        user = (f"{ctx}\n\nScene:\n{scene_text(proj) or '(unknown)'}\n\nProject classes:\n{classes}\n\n"
                f"Script to change ({os.path.basename(tpath)}), keep class name {tgt} and everything that already "
                f"works:\n```csharp\n{old}\n```\n\nChange: {step['what']}")
        ans = ai(jarvis, system, user)
        code = code_block(ans)
        if not code or "class" not in code or tgt not in code:
            ans = ai(jarvis, system, user + "\n\nReturn the COMPLETE file in one csharp code block.")
            code = code_block(ans)
        if not code or "class" not in code or tgt not in code:
            return False, f"{tgt}: keine Änderung erhalten", None
        b = backup_file(proj, tpath)
        _run["modified"].append([tpath, b])
        with open(tpath, "w", encoding="utf-8") as f:
            f.write(code.rstrip() + "\n")
        t0 = time.time()
        refresh(proj)
        wait_compile2(proj, t0)
        if not agent_compile_ok(jarvis, proj):
            return False, f"{tgt}: Compilerfehler bleiben", tgt
        return True, f"Script {tgt} changed", tgt

    system = code_system(proj) + extra
    user = (f"{ctx}\n\nScene:\n{scene_text(proj) or '(unknown)'}\n\nProject classes:\n{classes}\n\n"
            f"Existing code (keep style, do not reuse an existing class name):\n"
            f"{code_context(proj, step['what'], 4000)}\n\nTask: {step['what']}")
    ans = ai(jarvis, system, user)
    code = code_block(ans)
    if not code or "class" not in code:
        ans = ai(jarvis, system, user + "\n\nReply in the required format with the code block.")
        code = code_block(ans)
    if not code or "class" not in code:
        return False, "kein Skript erhalten", None
    am = re.search(r"//\s*ATTACH:\s*(.+)", ans)
    target = am.group(1).strip() if am else ""
    if target.lower() in ("", "none", "keins", "keine", "-", "n/a"):
        target = ""
    name, path = save_script(proj, code)
    if not name:
        return False, "Klassenname fehlt", None
    _state["script"] = name
    _run["created"].append(path)
    t0 = time.time()
    refresh(proj)
    wait_compile2(proj, t0)
    if not agent_compile_ok(jarvis, proj):
        return False, f"{name}: Compilerfehler bleiben", name
    note = f"Script {name} written"
    if target and alive(proj):
        res = send(proj, [{"op": "add_component", "name": target, "component": name}])
        bad = _failed_lines(res)
        note += f", attached to {target}" if not bad else f" (attaching to {target} failed: {bad[:80]})"
    return True, note, name


def agent_playtest(jarvis, proj):
    if not alive(proj) or compile_errors(proj):
        return None
    send(proj, [{"op": "play"}])
    t0 = time.time()
    while time.time() - t0 < 25:
        agent_check()
        if "PLAY-MODUS" in scene_text(proj):
            break
        time.sleep(1)
    else:
        send(proj, [{"op": "stop"}])
        return None
    try:
        os.remove(os.path.join(bdir(proj), "probe.txt"))
    except OSError:
        pass
    send(proj, [{"op": "probe_start"}])
    for _ in range(int(AGENT_PLAY_SEKUNDEN)):
        agent_check()
        time.sleep(1)
    send(proj, [{"op": "probe_end"}])
    time.sleep(0.5)
    probe = _read(os.path.join(bdir(proj), "probe.txt"))
    _agent["probe"] = probe
    errs = runtime_errors(proj)
    problems = "\n".join(l for l in probe.splitlines() if l.startswith("PROBLEM"))
    if "NullReference" in errs:
        problems = "\n".join(x for x in (problems, "\n".join(l for l in probe.splitlines() if l.startswith("LEER"))) if x)
    send(proj, [{"op": "stop"}])
    time.sleep(2)
    return "\n".join(x for x in (errs, problems) if x)


TEST_PLAN_SYSTEM = """You design a short, targeted test of a Unity game feature that is run in Play mode.
You get the goal, what was built, the scene list and the project classes (with public members).
Reply with ONLY this JSON:
{"watch":["<exact scene object names or name prefixes whose state matters, max 8>"],
 "actions":[{"do":"wait","s":2} | {"do":"set","name":"Player","component":"PlayerHealth","field":"health","value":"0"} |
            {"do":"invoke","name":"Player","component":"PlayerHealth","method":"TakeDamage","arg":"10"} |
            {"do":"set","name":"Player","field":"position","value":"0,1,5"} | {"do":"snapshot","label":"after damage"}],
 "expect":["<one observable, checkable statement per line, e.g. 'Enemy objects appear after the time of day is set to night'>"]}
Rules: max 8 actions, total waiting at most 15 seconds. Test what the GOAL promised (spawning, damage, pickups, movement,
health/score changing, doors opening ...), not generic things. Use ONLY public fields/methods that exist in the project
classes list. You cannot press keys: trigger behaviour by calling a public method or setting a public field, or by
waiting (things that happen on their own, e.g. spawners, patrols, timers). Add a snapshot after each important action.
Also expect that every object has a believable size and stands on the ground."""

TEST_JUDGE_SYSTEM = """You judge the result of a targeted Play-mode test of a Unity game.
You get the goal, the expectations, the log of test actions, snapshots of watched objects (position, real size in meters
'groesse', 'bodenabstand' = gap between the object's bottom and the ground below: + floats, - sinks, script fields) and
console errors. Reply with ONLY this JSON:
{"results":[{"check":"<expectation>","pass":true|false,"why":"<short German reason with the observed values>"}],
 "size_fixes":[{"name":"<exact object name>","factor":<uniform scale factor>,"dy":<meters to move up (+) or down (-)>}],
 "fix_steps":[{"kind":"scene"|"script","title":"<3-6 German words>","what":"<self-contained English instruction>","target":"<class name when changing an existing script>"}]}
Judge only from the snapshots, do not assume. Real-world sizes: a person/player/enemy 1.6-2.2 m tall, door ~2.1 m, house
walls 2.5-3 m high, tree 4-10 m, car 1.4-2 m high, coin/pickup 0.2-0.6 m, ground planes large. An object clearly out of
proportion (e.g. enemy 10 m tall, door smaller than the player, coin as big as a house) gets a size_fix with
factor = target size / current size (only for objects that are wrong; skip huge intended things like ground, sky, walls
of a level). bodenabstand above 0.3 or below -0.3 for things that should stand on the ground gets a dy fix.
fix_steps only for behaviour that FAILED (max 2), as small concrete changes. If everything passes, use empty lists."""


def _snap_file(proj):
    return os.path.join(bdir(proj), "snap.txt")


def _snapshot(proj, names, label):
    try:
        os.remove(_snap_file(proj))
    except OSError:
        pass
    send(proj, [{"op": "t_snapshot", "text": ",".join(names)}])
    for _ in range(12):
        if os.path.exists(_snap_file(proj)):
            break
        time.sleep(0.3)
    return f"== {label} ==\n" + _read(_snap_file(proj), 2500)


def _scene_obj(scene, name):
    m = re.search(r"^(\s*)" + re.escape(name) + r" pos=\(([^)]*)\) scale=\(([^)]*)\)", scene, re.M)
    if not m:
        return None
    try:
        pos = [float(x) for x in m.group(2).split(",")]
        sc = [float(x) for x in m.group(3).split(",")]
    except ValueError:
        return None
    return pos, sc, not m.group(1)


def _size_ops(fixes, scene):
    ops = []
    for f in (fixes or [])[:10]:
        if not isinstance(f, dict):
            continue
        info = _scene_obj(scene, str(f.get("name", "")))
        if not info:
            continue
        pos, sc, top = info
        op = {"op": "set", "name": str(f["name"])}
        try:
            fac = float(f.get("factor", 1) or 1)
            dy = float(f.get("dy", 0) or 0)
        except (TypeError, ValueError):
            continue
        if fac != 1 and 0.05 <= fac <= 20:
            new = [round(x * fac, 3) for x in sc]
            if all(0.01 <= x <= 500 for x in new):
                op["scale"] = new
        if dy and top and abs(dy) <= 20:
            op["pos"] = [pos[0], round(pos[1] + dy, 3), pos[2]]
        if len(op) > 2:
            ops.append(op)
    return ops


def agent_targeted_test(jarvis, proj, goal, done=None):
    if not alive(proj) or compile_errors(proj):
        return None
    scene = scene_text(proj)
    plan = _json_obj(ai(jarvis, TEST_PLAN_SYSTEM,
                        f"Goal: {goal}\nBuilt:\n" + "\n".join((done or [])[-10:])
                        + f"\n\nScene:\n{scene[:3500]}\n\nProject classes:\n{project_classes(proj, 2500)}")) or {}
    all_names = list(dict.fromkeys(re.findall(r"^\s*(\S.*?) pos=\(", scene, re.M)))
    watch = [str(x).strip() for x in (plan.get("watch") or []) if str(x).strip()][:8] or all_names[:8]
    actions = plan.get("actions") if isinstance(plan.get("actions"), list) else []
    expect = [str(x) for x in (plan.get("expect") or [])][:8]
    if not expect:
        expect = ["The feature from the goal works and everything has believable size and position"]

    send(proj, [{"op": "clear_log"}])
    send(proj, [{"op": "play"}])
    t0 = time.time()
    while time.time() - t0 < 25:
        agent_check()
        if "PLAY-MODUS" in scene_text(proj):
            break
        time.sleep(1)
    else:
        send(proj, [{"op": "stop"}])
        return None

    snaps, log, waited = [], [], 0.0
    try:
        time.sleep(1.5)
        snaps.append(_snapshot(proj, watch, "Start"))
        for a in actions[:8]:
            agent_check()
            if not isinstance(a, dict):
                continue
            kind = str(a.get("do", "")).lower()
            op = None
            if kind == "wait":
                try:
                    s = min(max(float(a.get("s", 1)), 0.2), 6)
                except (TypeError, ValueError):
                    s = 1
                s = min(s, max(0.0, AGENT_TEST_SEKUNDEN - waited))
                end = time.time() + s
                while time.time() < end:
                    agent_check()
                    time.sleep(0.25)
                waited += s
                log.append(f"waited {s:.1f}s")
            elif kind == "set":
                op = {"op": "t_set", "name": str(a.get("name", "")), "field": str(a.get("field", "")),
                      "text": str(a.get("value", ""))}
                if a.get("component"):
                    op["component"] = str(a["component"])
            elif kind == "invoke":
                op = {"op": "t_invoke", "name": str(a.get("name", "")), "component": str(a.get("component", "")),
                      "field": str(a.get("method", ""))}
                if a.get("arg") not in (None, ""):
                    op["text"] = str(a["arg"])
            elif kind == "snapshot":
                snaps.append(_snapshot(proj, watch, str(a.get("label", "Zwischenstand"))[:40]))
            if op:
                res = send(proj, [op])
                bad = _failed_lines(res)
                desc = f"{kind} {op.get('name')}.{op.get('component', '')}.{op.get('field')}={op.get('text', '')}"
                log.append(desc + (" FAILED: " + bad.replace("\n", " ")[:150] if bad else " ok"))
                time.sleep(0.4)
        snaps.append(_snapshot(proj, watch, "Ende"))
        errs = runtime_errors(proj)
    finally:
        send(proj, [{"op": "stop"}])
        time.sleep(2)

    judged = _json_obj(ai(jarvis, TEST_JUDGE_SYSTEM,
                          f"Goal: {goal}\n\nExpectations:\n- " + "\n- ".join(expect)
                          + "\n\nTest actions:\n" + "\n".join(log or ["(only waited)"])
                          + "\n\nSnapshots:\n" + "\n".join(snaps)[:6000]
                          + f"\n\nConsole errors: {errs or 'none'}")) or {}
    results = [r for r in (judged.get("results") or []) if isinstance(r, dict)]
    lines = [("OK: " if r.get("pass") else "FEHLER: ") + str(r.get("check", ""))[:90] + " - " + str(r.get("why", ""))[:160]
             for r in results]
    ops = _size_ops(judged.get("size_fixes"), scene)
    if ops and alive(proj):
        send(proj, ops)
        send(proj, [{"op": "save"}])
        lines.append("KORRIGIERT: " + ", ".join(
            o["name"] + (" Größe" if "scale" in o else "") + (" Höhe" if "pos" in o else "") for o in ops))
    failed = [r for r in results if not r.get("pass")]
    return {"report": "\n".join(lines), "failed": failed, "fix_steps": _clean_steps(judged.get("fix_steps"), 2),
            "corrected": len(ops), "passed": len(results) - len(failed), "errors": errs}


def unity_test(jarvis, proj, cmd):
    if not need_alive(jarvis, proj):
        return
    if _agent["running"]:
        say(jarvis, "Der Agent arbeitet noch. Sag erst 'abbrechen'.")
        return
    st = state_load(proj)
    what = re.sub(r"^(?:teste\w*|prüf\w*|überprüf\w*|kontrollier\w*|check\w*)\s*(?:mir\s+)?(?:bitte\s+)?(?:mal\s+)?", "",
                  cmd.strip(), flags=re.I).strip(" .,!?")
    if what and re.fullmatch(r"(?:das\s+|dein\s+|mein\s+)?(?:spiel|game|alles|projekt|szene|ganze\w*)", what, re.I):
        what = ""
    goal = what or st.get("goal") or "the game in the open scene works as intended"
    fix_now = bool(re.search(r"\b(?:fix\w*|repar\w*|beheb\w*|korrigier\w*|verbesser\w*|bessere\w*)\b", cmd, re.I))
    start_goal = None
    _agent.update(running=True, cancel=False)
    try:
        say(jarvis, "Ich teste gezielt, ob das so funktioniert, wie es soll.")
        r = agent_targeted_test(jarvis, proj, goal, st.get("done") or [])
        if r is None:
            say(jarvis, "Ich konnte den Test nicht starten. Gibt es Compilerfehler?")
            return
        for l in r["report"].splitlines():
            jarvis.log("Test: " + l)
        if not r["failed"] and not r["corrected"]:
            say(jarvis, f"Alles in Ordnung, {r['passed']} Prüfungen bestanden.")
        else:
            msg = f"{r['passed']} Prüfungen bestanden, {len(r['failed'])} durchgefallen."
            if r["corrected"]:
                msg += f" {r['corrected']} Objekte habe ich in Größe oder Höhe korrigiert."
            say(jarvis, msg)
        if r["fix_steps"]:
            fix_goal = ("Fix these problems found by a test of: " + goal + ". "
                        + " ".join(s["what"] for s in r["fix_steps"]))[:400]
            state_save(proj, vorschlag=fix_goal)
            if fix_now:
                start_goal = fix_goal
            else:
                say(jarvis, "Sag 'mach den Vorschlag', dann repariere ich das.")
    except Abbruch:
        send(proj, [{"op": "stop"}])
        say(jarvis, "Test abgebrochen.")
    finally:
        _agent["running"] = False
    if start_goal:
        agent_start(jarvis, proj, start_goal)



def backup_scenes(proj):
    d = os.path.join(bdir(proj), "backup")
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_")
    n = 0
    for p in glob.glob(os.path.join(proj, "Assets", "**", "*.unity"), recursive=True)[:20]:
        try:
            os.makedirs(d, exist_ok=True)
            dest = os.path.join(d, stamp + os.path.basename(p))
            shutil.copy2(p, dest)
            _run["scenes"].append([p, dest])
            n += 1
        except OSError:
            pass
    return n


def agent_ctx(goal, title, names, steps, done):
    s = f"Overall goal: {goal}\nPlan: " + " | ".join(f"{i + 1}. {st['title']}" for i, st in enumerate(steps))
    if names:
        s += "\nShared names: " + ", ".join(names)
    if done:
        s += "\nAlready done:\n" + "\n".join("- " + d for d in done[-12:])
    return s[:3000]


def agent_run(jarvis, proj, goal, resume=None):
    if _agent["running"]:
        say(jarvis, "Der Agent arbeitet noch.")
        return
    if not need_alive(jarvis, proj):
        return
    _agent.update(running=True, cancel=False, probe="")
    fails, clean_run = [], None
    try:
        agent_log(jarvis, proj, ("Weiter mit: " if resume else "Ziel: ") + goal)
        if resume:
            title, names = resume.get("title", goal[:60]), resume.get("names", [])
            queue, i, done = list(resume["steps"]), int(resume.get("index", 0)), list(resume.get("done", []))
            _run.update(resume.get("run") or {"created": [], "modified": [], "scenes": []})
            say(jarvis, f"Ich mache bei Schritt {i + 1} weiter.")
        else:
            _run.update(created=[], modified=[], scenes=[])
            say(jarvis, "Ich plane die Aufgabe.")
            title, names, queue = agent_plan(jarvis, proj, goal)
            agent_log(jarvis, proj, f"Plan '{title}': " + " | ".join(
                f"{k + 1}. [{s['kind']}] {s['title']}" for k, s in enumerate(queue)))
            n = backup_scenes(proj)
            if n:
                agent_log(jarvis, proj, f"{n} Szene(n) gesichert (JarvisBridge/backup). "
                                        "Alles rückgängig: 'Jarvis Unity mach alles rückgängig'.")
            say(jarvis, f"{title}. Ich habe {len(queue)} Schritte geplant und fange an.")
            i, done = 0, []
        review_left = AGENT_NACHBESSERN

        def save_progress(finished=False):
            state_save(proj, goal=goal, title=title, names=names, steps=queue, index=i, done=done,
                       finished=finished)

        while True:
            while i < len(queue):
                agent_check()
                st = queue[i]
                i += 1
                agent_log(jarvis, proj, f"Schritt {i}/{len(queue)} [{st['kind']}] {st['title']}")
                say(jarvis, f"Schritt {i}: {st['title']}.")
                ctx = agent_ctx(goal, title, names, queue, done)
                if st["kind"] == "script":
                    ok, note, _ = agent_script_step(jarvis, proj, st, ctx)
                else:
                    ok, note = agent_scene_step(jarvis, proj, st, ctx)
                done.append(f"{st['title']}: {note}" + ("" if ok else " (PROBLEM)"))
                if not ok:
                    fails.append(f"{st['title']}: {note}")
                    agent_log(jarvis, proj, f"Schritt hat nicht ganz geklappt: {note}")
                save_progress()

            agent_check()
            clean_run = None
            if compile_errors(proj):
                agent_compile_ok(jarvis, proj)
            for runde in range(AGENT_FIX_RUNDEN + 1):
                if compile_errors(proj):
                    break
                if runde == 0:
                    say(jarvis, "Ich teste das im Play-Modus.")
                errs = agent_playtest(jarvis, proj)
                if errs is None:
                    break
                if not errs:
                    clean_run = True
                    agent_log(jarvis, proj, "Probelauf ohne Fehler und ohne Probleme.")
                    break
                clean_run = False
                agent_log(jarvis, proj, "Probelauf: " + errs.splitlines()[0][:160])
                if runde == AGENT_FIX_RUNDEN:
                    break
                t0 = time.time()
                if not agent_fix_round(jarvis, proj, errs, "laufzeit"):
                    break
                refresh(proj)
                wait_compile2(proj, t0)
                if not agent_compile_ok(jarvis, proj):
                    break
            if _agent.get("probe"):
                agent_log(jarvis, proj, "Selbsttest: " + _agent["probe"].replace("\n", " | ")[:400])

            _agent["testrep"] = ""
            if not compile_errors(proj) and alive(proj):
                agent_check()
                say(jarvis, "Ich prüfe gezielt, ob es das tut, was es soll.")
                tr = agent_targeted_test(jarvis, proj, goal, done)
                if tr:
                    _agent["testrep"] = tr["report"]
                    agent_log(jarvis, proj, "Gezielter Test: " + tr["report"].replace("\n", " | ")[:500])
                    if tr["fix_steps"] and review_left > 0:
                        review_left -= 1
                        queue += tr["fix_steps"]
                        say(jarvis, "Der Test ist teilweise durchgefallen, ich bessere nach.")
                        continue

            if review_left <= 0:
                break
            review_left -= 1
            agent_check()
            rv = ai(jarvis, REVIEW_SYSTEM.format(max=3),
                    f"Goal: {goal}\n\nSteps done:\n" + "\n".join(done[-12:])
                    + f"\n\nScene:\n{scene_text(proj)}\n\nTest run: "
                    + (runtime_errors(proj) or compile_errors(proj) or "no errors")
                    + f"\nProbe report:\n{_agent.get('probe') or '(none)'}"
                    + f"\nTargeted test report:\n{_agent.get('testrep') or '(none)'}")
            d = _json_obj(rv) or {}
            extra = _clean_steps(d.get("steps"), 3)
            if d.get("done") is False and extra:
                agent_log(jarvis, proj, "Es fehlt noch etwas: " + str(d.get("missing", ""))[:200])
                say(jarvis, "Es fehlt noch etwas, ich bessere nach.")
                queue += extra
                continue
            break

        if alive(proj):
            send(proj, [{"op": "save"}])
        errs_left = compile_errors(proj) or (runtime_errors(proj) if clean_run is False else "")
        summary = ai(jarvis, "Summarize in German in at most 3 short spoken sentences what was built in Unity. "
                             "No lists, no markdown. If problems remain, mention them honestly.",
                     f"Goal: {goal}\nSteps:\n" + "\n".join(done)
                     + (f"\nRemaining problems: {errs_left[:300]}" if errs_left else "")) \
            or f"Fertig. {len(done)} Schritte erledigt."
        agent_log(jarvis, proj, "Fertig: " + summary)
        if errs_left or fails:
            summary += " Ein paar Probleme sind noch offen, Details stehen im Log."
        say(jarvis, summary)

        idea = _json_obj(ai(jarvis, 'Suggest the single most valuable next improvement for this Unity project. '
                                    'Reply ONLY with JSON {"de":"<one short German sentence>","en":"<self-contained '
                                    'English instruction for the agent>"}.',
                            f"Goal: {goal}\nDone:\n" + "\n".join(done[-10:])
                            + f"\nScene:\n{scene_text(proj)[:1500]}")) or {}
        save_progress(finished=True)
        if idea.get("de") and idea.get("en"):
            state_save(proj, vorschlag=str(idea["en"])[:400])
            agent_log(jarvis, proj, "Vorschlag: " + str(idea["de"]))
            say(jarvis, "Mein Vorschlag: " + str(idea["de"]) + " Sag 'mach den Vorschlag', wenn ich das bauen soll.")
    except Abbruch:
        agent_log(jarvis, proj, "Abgebrochen.")
        try:
            send(proj, [{"op": "stop"}])
        except Exception:
            pass
        state_save(proj, goal=goal, finished=False)
        say(jarvis, "Ich habe abgebrochen. 'Mach weiter' setzt fort, 'mach alles rückgängig' nimmt alles zurück.")
    except Exception as e:
        agent_log(jarvis, proj, f"Fehler im Agenten: {e}")
        say(jarvis, "Beim Arbeiten ist ein Fehler aufgetreten. 'Mach weiter' versucht es nochmal.")
    finally:
        _agent["running"] = False


def agent_resume(jarvis, proj):
    d = state_load(proj)
    if not d.get("steps") or d.get("finished") or int(d.get("index", 0)) >= len(d["steps"]):
        say(jarvis, "Es gibt nichts, was ich fortsetzen kann.")
        return
    threading.Thread(target=agent_run, args=(jarvis, proj, d.get("goal", ""), d), daemon=True).start()


def agent_vorschlag(jarvis, proj):
    v = state_load(proj).get("vorschlag")
    if not v:
        say(jarvis, "Ich habe gerade keinen Vorschlag.")
        return
    agent_start(jarvis, proj, v)


def agent_undo(jarvis, proj):
    if _agent["running"]:
        say(jarvis, "Der Agent arbeitet noch. Sag erst 'abbrechen'.")
        return
    run = state_load(proj).get("run") or {}
    if not (run.get("created") or run.get("modified") or run.get("scenes")):
        say(jarvis, "Es gibt nichts zurückzunehmen.")
        return
    trash = os.path.join(bdir(proj), "backup", "rueckgaengig_" + datetime.datetime.now().strftime("%H%M%S"))
    os.makedirs(trash, exist_ok=True)
    n = 0
    for path in run.get("created", []):
        if os.path.exists(path):
            shutil.move(path, os.path.join(trash, os.path.basename(path)))
            try:
                os.remove(path + ".meta")
            except OSError:
                pass
            n += 1
    created = set(run.get("created", []))
    for path, bak in reversed(run.get("modified", [])):
        if path not in created and os.path.exists(bak):
            shutil.copy2(bak, path)
            n += 1
    reopen = None
    for orig, bak in run.get("scenes", []):
        if os.path.exists(bak):
            shutil.copy2(bak, orig)
            reopen = reopen or os.path.relpath(orig, proj).replace("\\", "/")
            n += 1
    if alive(proj):
        send(proj, [{"op": "stop"}])
        t0 = time.time()
        refresh(proj)
        try:
            wait_compile2(proj, t0)
        except Abbruch:
            pass
        if reopen:
            send(proj, [{"op": "open_scene", "path": reopen}])
    state_save(proj, run={"created": [], "modified": [], "scenes": []}, finished=True)
    _run.update(created=[], modified=[], scenes=[])
    jarvis.log(f"Agent: {n} Änderungen zurückgenommen (neue Skripte liegen in {trash}).")
    say(jarvis, "Ich habe alles vom letzten Agentenlauf zurückgenommen.")


ORGANIZE_SYSTEM = """You tidy the hierarchy of a Unity scene. You get the scene list (indented = children).
Reply with ONLY this JSON: {"groups":[{"name":"Environment","objects":["Ground","Wall1"]}],
"renames":[{"from":"Cube (3)","to":"Wall3"}]}
Rules: only list TOP-LEVEL objects (no indentation) in groups, with their exact names. Typical groups: Environment,
Lights, Enemies, Items, Props, Managers, Characters. Create a group only if it holds at least 2 objects. Keep the Main
Camera and the Player at top level. Rename only meaningless names (Cube, Sphere (2), GameObject, New Game Object ...)
to short descriptive English names that say what the object is. Max 30 renames, no explanations."""

SIZE_RX = re.compile(r"sieht?\s+(?:\w+\s+)?falsch\s+aus|passt\s+nicht|proportion\w*|zu\s+(?:groß|klein|riesig|winzig)|richtige\s+größe|"
                     r"skalier\w*\s+(?:alles|es|das|die\s+\w+)?\s*(?:richtig|passend|neu)|schwebt|steckt\s+im\s+boden", re.I)
TEST_RX = re.compile(r"^(?:teste\w*|prüf\w*|überprüf\w*|kontrollier\w*|check\w*)\b", re.I)
ORGANIZE_RX = re.compile(r"\b(?:organisier\w*|ordne\w*|sortier\w*|aufräum\w*|räum\w*\s+.*\bauf|ordnung|strukturier\w*)\b", re.I)
ANIM_AGENT_RX = re.compile(r"\b(?:animier\w*|animation\w*)\b.*\b(?:lauf\w*|geh\w*|spring\w*|angriff\w*|schlag\w*|idle|"
                           r"figur\w*|spieler\w*|gegner\w*|charakter\w*|arm\w*|bein\w*|tür\w*)\b", re.I)


def organize_project(jarvis, proj, cmd):
    if not need_alive(jarvis, proj):
        return
    if _agent["running"]:
        say(jarvis, "Der Agent arbeitet noch. Sag erst 'abbrechen'.")
        return
    t = cmd.lower()
    do_assets = not re.search(r"\b(?:szene|hierarchie|objekte)\b", t) or re.search(r"\b(?:projekt|ordner|dateien|assets)\b", t)
    do_scene = not re.search(r"\b(?:ordner|dateien|assets)\b", t) or re.search(r"\b(?:szene|hierarchie|objekte|projekt)\b", t)
    allmode = bool(re.search(r"\b(?:alles|komplett\w*|ganze\w*)\b", t))
    say(jarvis, "Ich räume auf.")
    _agent["cancel"] = False
    n_assets = n_groups = n_ren = 0
    try:
        if do_assets:
            try:
                os.remove(os.path.join(bdir(proj), "organize.txt"))
            except OSError:
                pass
            t0 = time.time()
            res = send(proj, [{"op": "organize_assets", "text": "all" if allmode else "root"}])
            rep = _read(os.path.join(bdir(proj), "organize.txt"))
            m = re.match(r"BEWEGT:\s*(\d+)", rep)
            n_assets = int(m.group(1)) if m else 0
            for l in rep.splitlines()[1:12]:
                jarvis.log("Aufräumen: " + l)
            if n_assets:
                refresh(proj)
                try:
                    wait_compile2(proj, t0)
                except Abbruch:
                    pass
        if do_scene and alive(proj):
            scene = scene_text(proj)
            tops = re.findall(r"^(\S.*?) pos=\(", scene, re.M)
            if len(tops) >= 4:
                d = _json_obj(ai(jarvis, ORGANIZE_SYSTEM, "Scene:\n" + scene)) or {}
                ops = []
                code = ""
                for root, dirs, fs in os.walk(os.path.join(proj, "Assets")):
                    dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
                    for f in fs:
                        if f.endswith(".cs"):
                            code += _read(os.path.join(root, f), 40000)
                for g in (d.get("groups") or [])[:8]:
                    objs = [str(x) for x in (g.get("objects") or []) if str(x) in tops and "," not in str(x)]
                    nm = str(g.get("name", "")).strip()
                    if nm and len(objs) >= 2 and "," not in nm:
                        ops.append({"op": "group", "name": nm, "text": ",".join(objs)})
                        n_groups += 1
                for r in (d.get("renames") or [])[:30]:
                    a, b = str(r.get("from", "")).strip(), str(r.get("to", "")).strip()
                    if a and b and a != b and a in scene and ('"' + a + '"') not in code:
                        ops.append({"op": "rename", "name": a, "text": b})
                        n_ren += 1
                if ops:
                    send(proj, ops)
                    send(proj, [{"op": "save"}])
    except Exception as e:
        jarvis.log(f"Aufräumen: Fehler {e}")
        say(jarvis, "Beim Aufräumen ist ein Fehler aufgetreten.")
        return
    parts = []
    if n_assets:
        parts.append(f"{n_assets} Dateien in Ordner sortiert")
    if n_groups:
        parts.append(f"{n_groups} Gruppen in der Szene angelegt")
    if n_ren:
        parts.append(f"{n_ren} Objekte umbenannt")
    msg = ("Fertig: " + ", ".join(parts) + ".") if parts else "Es war schon alles ordentlich."
    jarvis.log("Aufräumen: " + msg + " Strg+Z in Unity nimmt Szenen-Änderungen zurück.")
    say(jarvis, msg)



def agent_start(jarvis, proj, goal):
    threading.Thread(target=agent_run, args=(jarvis, proj, goal), daemon=True).start()


AGENT_RX = re.compile(r"\b(?:agent\w*|komplett\w*|ganze[sn]?|vollständig\w*|selbstständig\w*|selbständig\w*|"
                      r"automatisch\w*|von\s+a\s+bis\s+z|übernimm\w*|kümmer\w*)\b", re.I)
AGENT_STOP_RX = re.compile(r"^(?:(?:stopp?\w*|brich\w*|beende\w*)\s+(?:den\s+|die\s+)?(?:agent\w*|aufgabe|arbeit)|"
                           r"abbrech\w*|abbruch|agent\w*\s+(?:stopp?\w*|abbrech\w*))", re.I)


UNDO_RX = re.compile(r"\b(?:rückgängig|zurücksetzen|zurücknehmen|undo)\b.*\b(?:alles|agent\w*|aufgabe|letzte\w*)\b"
                     r"|\b(?:alles|agent\w*|aufgabe|letzte\w*)\b.*\b(?:rückgängig|zurücksetzen|zurücknehmen|undo)\b", re.I)
RESUME_RX = re.compile(r"^(?:mach\w*\s+weiter|weiter\s*machen|weitermachen|fortsetzen|setz\w*\s+fort)\b", re.I)
VORSCHLAG_RX = re.compile(r"^(?:mach\w*|bau\w*|setz\w*|führ\w*)\s+(?:den\s+|deinen\s+)?vorschlag\b", re.I)


def agent_wanted(t):
    if AGENT_RX.search(t):
        return True
    words = len(t.split())
    parts = len(re.findall(r"\b(?:und|dann|danach|außerdem|ausserdem|sowie|mit)\b|,", t))
    big = re.search(r"\b(?:spiel|game|level|welt|szene|map|arena|dorf|stadt|labyrinth|parkour|shooter|rennen)\b", t)
    return words >= 22 or (big and words >= 9 and parts >= 2)


LANGS = {".cs": "C#", ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".java": "Java",
         ".cpp": "C++", ".c": "C", ".html": "HTML", ".css": "CSS", ".json": "JSON", ".gd": "GDScript",
         ".lua": "Lua", ".rs": "Rust", ".go": "Go"}


def _title():
    if gw is None:
        return ""
    try:
        w = gw.getActiveWindow()
        return w.title if w else ""
    except Exception:
        return ""


def _norm(s):
    return s.replace("\r\n", "\n").strip()


def vscode_work(jarvis, mode):
    jarvis.focus_window("visual studio code")
    time.sleep(0.7)
    title = _title()
    if gw is not None and "visual studio code" not in title.lower():
        jarvis.log("VS Code: Fenster nicht in den Vordergrund gekommen. Ist VS Code offen?")
        say(jarvis, "Ich komme nicht an VS Code ran.")
        return
    fname = title.split(" - ")[0].strip("● ").strip() or "Datei"
    lang = LANGS.get(os.path.splitext(fname)[1].lower(), "code")

    old_clip = pyperclip.paste()
    pyperclip.copy("")
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.15)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.3)
    code = pyperclip.paste()
    if not code.strip():
        pyperclip.copy(old_clip)
        jarvis.log("VS Code: nichts kopiert. Cursor in den Editor setzen und nochmal versuchen.")
        say(jarvis, "Ich konnte den Code nicht lesen.")
        return
    if len(code) > 30000:
        pyperclip.copy(old_clip)
        jarvis.log("VS Code: Datei zu lang für das lokale Modell (über 30.000 Zeichen).")
        say(jarvis, "Die Datei ist zu lang.")
        return

    ctx = ""
    proj = project()
    if proj and alive(proj):
        e = errors_text(proj)
        if e.strip():
            ctx = "\nUnity console errors right now:\n" + e + "\n"

    if mode == "review":
        pyautogui.press("left")
        pyperclip.copy(old_clip)
        ans = ai(jarvis,
                 "You are a code reviewer. Reply in German, max 4 short sentences, no markdown, no code: "
                 "what does the code do and which bugs or problems do you see (most important first).",
                 f"File: {fname} ({lang}){ctx}\n```\n{code}\n```")
        if ans:
            jarvis.log("VS Code: " + ans)
            say(jarvis, ans)
        return

    jarvis.log(f"VS Code: Ollama prüft {fname} ...")
    ans = ai(jarvis,
             "You fix bugs. Return the COMPLETE corrected file in ONE code block, change as little as "
             "possible, keep style and comments. After the block write one or two short German sentences "
             "about what you fixed. If you find no bug, return the file unchanged and say so.",
             f"File: {fname} ({lang}){ctx}\n```\n{code}\n```")
    new = code_block(ans)
    expl = re.sub(r"```.*?```", "", ans, flags=re.S).strip()
    if not new:
        pyperclip.copy(old_clip)
        jarvis.log("VS Code: Ollama hat keinen Code geliefert.")
        say(jarvis, "Ich habe keinen Code bekommen.")
        return
    if _norm(new) == _norm(code):
        pyautogui.press("left")
        pyperclip.copy(old_clip)
        jarvis.log("VS Code: " + (expl or "Keine Änderung nötig."))
        say(jarvis, expl or "Ich sehe keinen Fehler.")
        return

    if not VSCODE_AUTO_ERSETZEN:
        pyperclip.copy(new)
        jarvis.log("VS Code: Fix liegt in der Zwischenablage. Mit 'Jarvis einfügen' ersetzen.")
        say(jarvis, "Der Fix ist in der Zwischenablage.")
        return

    if gw is not None and "visual studio code" not in _title().lower():
        pyperclip.copy(new)
        jarvis.log("VS Code: Fenster wurde gewechselt, Fix liegt in der Zwischenablage.")
        say(jarvis, "Der Fix ist in der Zwischenablage.")
        return
    pyperclip.copy("")
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.15)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.3)
    if _norm(pyperclip.paste()) != _norm(code):
        pyperclip.copy(new)
        jarvis.log("VS Code: Die Datei wurde währenddessen geändert, deshalb nicht ersetzt. "
                   "Der Fix liegt in der Zwischenablage.")
        say(jarvis, "Du hast den Code währenddessen geändert. Der Fix ist in der Zwischenablage.")
        return
    pyperclip.copy(new.rstrip() + "\n")
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.3)
    pyperclip.copy(old_clip)
    jarvis.log("VS Code: Code ersetzt (Strg+Z macht es rückgängig). " + expl[:300])
    say(jarvis, expl or "Ich habe den Code repariert.")


def explain_project(jarvis, proj, request):
    scene = scene_text(proj) if alive(proj) else ""
    ans = ai(jarvis,
             "You read a Unity project: script list, script contents, scene hierarchy and console errors. "
             "Answer the user's question in German, max 6 short sentences, no markdown, no code. "
             "Use script and object names exactly as they appear.",
             f"Szene:\n{scene or '(Unity nicht verbunden)'}\n\nKonsole:\n{errors_text(proj) or '(keine Fehler)'}"
             f"\n\nCode:\n{code_context(proj, request, 8000)}\n\nFrage: {request}")
    if ans:
        jarvis.log("Unity: " + ans)
        say(jarvis, ans)


def find_blender():
    if BLENDER_PATH and os.path.exists(BLENDER_PATH):
        return BLENDER_PATH
    found = shutil.which("blender")
    if found:
        return found
    for pat in (r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\Blender Foundation\Blender *\blender.exe"),
                r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe"):
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return hits[0]
    return None


def newest_blend():
    files = [f for f in glob.glob(os.path.join(MODELL_ORDNER, "*.blend")) if not f.endswith("_neu.blend")]
    return max(files, key=os.path.getmtime) if files else None


def import_model(jarvis, proj, newer_than=0.0):
    if not need_alive(jarvis, proj):
        return False
    blend = newest_blend()
    if not blend or os.path.getmtime(blend) <= newer_than:
        jarvis.log(f"Unity: Kein (neues) Blender-Modell in {MODELL_ORDNER}. Erst 'Jarvis modelliere ...' sagen.")
        say(jarvis, "Ich finde kein Modell.")
        return False
    blender = find_blender()
    if not blender:
        jarvis.log("Unity: Blender nicht gefunden (BLENDER_PATH oben in unity.py eintragen).")
        return False
    base = re.sub(r"^\d{8}_\d{6}_", "", os.path.splitext(os.path.basename(blend))[0]) or "modell"
    name = re.sub(r"[^A-Za-z0-9_]+", "_", base)[:30].strip("_") or "modell"
    folder = os.path.join(proj, "Assets", "Models")
    os.makedirs(folder, exist_ok=True)
    fbx = os.path.join(folder, name + ".fbx")
    expr = ("import bpy\nbpy.ops.export_scene.fbx(filepath=%r, use_selection=False, "
            "apply_scale_options='FBX_SCALE_ALL', bake_space_transform=True, object_types={'MESH'})\n" % fbx)
    jarvis.log(f"Unity: exportiere {os.path.basename(blend)} als FBX ...")
    try:
        subprocess.run([blender, "--background", "--factory-startup", blend, "--python-exit-code", "1",
                        "--python-expr", expr], capture_output=True, timeout=180,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        jarvis.log(f"Unity: Blender-Export fehlgeschlagen: {e}")
        return False
    if not os.path.exists(fbx):
        jarvis.log("Unity: Der FBX-Export hat nichts erzeugt.")
        return False
    res = send(proj, [{"op": "refresh"},
                      {"op": "instantiate", "asset": f"Assets/Models/{name}.fbx", "name": name,
                       "pos": [0.0, 0.0, 0.0]}])
    report(jarvis, res, "Das Modell ist in der Szene.")
    return True


def blender_model(jarvis, proj, request):
    what = request.lower()
    what = re.sub(r"\s+(?:und|dann)\s+(?:importier|füg|setz|hol|lad)\w*.*$", "", what)
    what = re.sub(r"\b(?:in|mit|per)\s+blender\b|\bblender\b|\b(?:in|für)\s+unity\b", " ", what)
    what = re.sub(r"^(?:modellier\w*|erstell\w*|bau\w*|mach\w*|generier\w*)\s+(?:mir\s+)?(?:ein\w*\s+)?"
                  r"(?:(?:detailliert\w*\s+)?(?:3\s?d[- ]?)?modell\s+(?:von\s+|vom\s+)?(?:ein\w*\s+)?)?",
                  "", what.strip()).strip(" ,.")
    if not what:
        jarvis.log("Unity: Was soll ich modellieren? z.B. 'Unity modelliere ein Schwert'")
        return
    before = os.path.getmtime(newest_blend()) if newest_blend() else 0.0
    jarvis.log(f"Unity: Blender-Modell '{what}' wird gebaut (das dauert etwas) ...")
    jarvis.handle("modelliere " + what, True)
    import_model(jarvis, proj, before)


FIX_RX = re.compile(r"^(?:fix\w*|repar\w*|beheb\w*|korrigier\w*|(?:den\s+|die\s+|alle\s+)?fehler\b"
                    r"|lös\w*\s+(?:den\s+|die\s+)?fehler)", re.I)
DESCRIBE_RX = re.compile(r"^(?:schau\w*|guck\w*|sieh\w*|was\s+(?:ist|siehst|passiert|gibt)|status|beschreib\w*"
                         r"|überblick|erklär\w*\s+(?:mir\s+)?(?:die\s+)?szene|wie\s+sieht)", re.I)
PLAY_RX = re.compile(r"^(?:play|(?:starte?|start)\s+(?:das\s+)?(?:spiel|game|play\s?modus)|spiel\s+starten)\W*$", re.I)
STOP_RX = re.compile(r"^(?:stopp?e?\s+(?:das\s+)?(?:spiel|game|play\s?modus)|beende\s+(?:das\s+)?(?:spiel|game)"
                     r"|stop\w*)\W*$", re.I)
SAVE_RX = re.compile(r"^(?:speicher\w*|save)\b", re.I)
MODIFY_RX = re.compile(r"^(?:änder\w*|erweiter\w*|bearbeit\w*|verbesser\w*|aktualisier\w*|überarbeit\w*)\s+"
                       r"(?:das\s+|dein\s+|mein\s+|dieses\s+)?(?:skript|script|code)\b", re.I)
SCRIPT_RX = re.compile(r"\b(?:skript|script|code|programmier\w*|steuerung|mechanik|verhalten|logik)\b"
                       r"|\b(?:lass\w*|soll\w*)\b.*\b(?:springen|springt|rotier\w*|dreh\w*|bewegt?|bewegen|"
                       r"fliegen|fliegt|laufen|läuft|verfolg\w*|folgen|folgt|schieß\w*|steuer\w*|hin\s+und\s+her)"
                       r"|\b(?:taste|tasten|gedrückt|drück\w*|läuft|springt|springen|laufen|steuer\w*|bewegt|"
                       r"bewegung|bewegen|anim\w*|walking|wenn|sobald|solange|nur\s+dann|jedes\s+mal|still\s+steht)\b",
                       re.I)
SCENE_RX = re.compile(r"\b(?:erstell\w*|bau\w*|füg\w*|hinzu\w*|platzier\w*|setz\w*|stell\w*|lösch\w*|entfern\w*|"
                      r"färb\w*|farbe|rot|blau|grün|gelb|schwarz|weiß|orange|lila|grau|braun|rosa|größer|kleiner|"
                      r"breiter|schmaler|höher|flacher|dicker|dünner|verschieb\w*|vergrößer\w*|verkleiner\w*|"
                      r"duplizier\w*|kopier\w*|dreh\w*|neig\w*|licht|lampe)\b", re.I)


SCREEN_RX = re.compile(r"\b(?:bildschirm|screenshot|screen)\b", re.I)
IMPORT_RX = re.compile(r"\b(?:importier\w*|übernimm\w*|hol\w*|lad\w*)\b.*\b(?:modell\w*|blender)\b", re.I)
BLENDER_RX = re.compile(r"^modellier\w*|\b(?:erstell\w*|bau\w*|mach\w*|generier\w*)\b.*\b(?:blender|3\s?d[- ]?modell)\b",
                        re.I)
PLAT_RX = re.compile(r"(?=.*\b(?:spiel|game|level|welt)\b)(?=.*\b(?:platt?form\w*|jump\s?and\s?run|hüpf\w*)\b)"
                     r"(?=.*\b(?:erstell\w*|bau\w*|mach\w*|generier\w*|schreib\w*|entwickl\w*|programmier\w*|"
                     r"erzeug\w*|bastel\w*))", re.I)
EXPLAIN_RX = re.compile(r"^(?:erklär\w*|lies\w*|les\w*|schau\w*|guck\w*|zeig\w*|analysier\w*|prüf\w*|check\w*|"
                        r"was\s+(?:macht|steht|tut)|wie\s+funktioniert)\b.*\b(?:projekt|skripte|skripten|scripts|"
                        r"code|programm|klasse)\b", re.I)


def _cmd_of(m, text):
    try:
        return text[m.start("cmd"):].strip()
    except Exception:
        return m.group("cmd")


def unity_cmd(jarvis, m, text):
    cmd = _cmd_of(m, text)
    t = cmd.lower()
    proj = need_project(jarvis)
    if not proj:
        return
    if AGENT_STOP_RX.match(t):
        if _agent["running"]:
            _agent["cancel"] = True
            jarvis.log("Agent: Abbruch angefordert ...")
            say(jarvis, "Okay, ich breche ab.")
        else:
            say(jarvis, "Es läuft gerade keine Aufgabe.")
        return
    if UNDO_RX.search(t):
        agent_undo(jarvis, proj)
        return
    if RESUME_RX.match(t):
        agent_resume(jarvis, proj)
        return
    if VORSCHLAG_RX.match(t):
        agent_vorschlag(jarvis, proj)
        return
    if SIZE_RX.search(t):
        threading.Thread(target=unity_test, args=(jarvis, proj,
                         "teste Größe und Höhe aller Objekte, sind sie realistisch und stehen sie auf dem Boden? fixe es"),
                         daemon=True).start()
        return
    if TEST_RX.match(t):
        threading.Thread(target=unity_test, args=(jarvis, proj, cmd), daemon=True).start()
        return
    if ORGANIZE_RX.search(t) and not AGENT_RX.search(t):
        threading.Thread(target=organize_project, args=(jarvis, proj, cmd), daemon=True).start()
        return
    if ANIM_AGENT_RX.search(t):
        agent_start(jarvis, proj, cmd)
        return
    if SCREEN_RX.search(t) and getattr(jarvis, "look_at_screen", None):
        jarvis.look_at_screen(cmd)
    elif FIX_RX.match(t):
        fix_unity(jarvis, proj)
    elif IMPORT_RX.search(t):
        import_model(jarvis, proj)
    elif BLENDER_RX.search(t):
        blender_model(jarvis, proj, cmd)
    elif PLAT_RX.match(t):
        builder = getattr(jarvis, "build_platformer", None)
        if builder:
            builder(proj, cmd)
        else:
            jarvis.log("Unity: platformer.py fehlt im Ordner plugins.")
    elif EXPLAIN_RX.match(t):
        explain_project(jarvis, proj, cmd)
    elif DESCRIBE_RX.match(t):
        describe(jarvis, proj)
    elif PLAY_RX.match(t):
        simple_op(jarvis, proj, "play", "Das Spiel läuft.")
    elif STOP_RX.match(t):
        simple_op(jarvis, proj, "stop", "Das Spiel ist gestoppt.")
    elif SAVE_RX.match(t):
        simple_op(jarvis, proj, "save", "Die Szene ist gespeichert.")
    elif MODIFY_RX.match(t):
        unity_modify(jarvis, proj, cmd)
    elif agent_wanted(t):
        agent_start(jarvis, proj, cmd)
    elif SCRIPT_RX.search(t) or not SCENE_RX.search(t):
        unity_script(jarvis, proj, cmd)
    else:
        if scene_edit(jarvis, proj, cmd) is False:
            jarvis.log("Unity: Das war wohl eher Verhalten, ich versuche es als Skript ...")
            unity_script(jarvis, proj, cmd)


def unity_ping(jarvis, m, text):
    proj = project()
    if not proj:
        need_project(jarvis)
    elif alive(proj):
        name = os.path.basename(proj.rstrip("\\/"))
        jarvis.log(f"Unity: verbunden mit Projekt '{name}'.")
        say(jarvis, "Unity ist verbunden.")
    else:
        need_alive(jarvis, proj)


def register(jarvis):
    def front(pattern, fn):
        jarvis.commands.insert(0, (re.compile(pattern, re.IGNORECASE), fn))

    front(rf"^(?!(?:öffne|öffnen|starte|start|wechsle|wechsel|gehe|fokussiere|suche|google|mach auf)\b)"
          rf"(?!.*\b(?:bildschirm|screenshot|screen)\b)(?=.*\b{UN}\b)(?P<cmd>.+)$", unity_cmd)
    jarvis.unity = types.SimpleNamespace(
        project=project, alive=alive, send=send, scene_text=scene_text, errors_text=errors_text,
        code_context=code_context, watch_late=watch_late, say=say, refresh=refresh, project_info=project_info,
        agent=agent_start)
    front(rf"^(?:in\s+)?{UN}\b[ ,:]*(?P<cmd>.+)$", unity_cmd)
    front(rf"^(?:in\s+)?{UN}\W*$", unity_ping)
    front(r"^(?:fix\w*|repar\w*|beheb\w*|korrigier\w*|verbesser\w*)\s+(?:mir\s+)?(?:den\s+|das\s+|diesen\s+)?"
          r"(?:code|skript|script|fehler)\b.*$", lambda j, m, t: vscode_work(j, "fix"))
    front(r"^(?:(?:den|das|diesen)\s+)?(?:code|skript|script)\s+(?:fixen|reparieren|korrigieren|verbessern)\b.*$",
          lambda j, m, t: vscode_work(j, "fix"))
    front(r"^(?:erklär\w*|schau\w*|guck\w*|prüf\w*|check\w*|analysier\w*)\s+(?:dir\s+)?(?:den|das|diesen|meinen)\s+"
          r"(?:code|skript|script)\b.*$", lambda j, m, t: vscode_work(j, "review"))
    front(r"^(?:(?:den|das|diesen)\s+)?(?:code|skript|script)\s+(?:prüfen|erklären|analysieren|checken)\b.*$",
          lambda j, m, t: vscode_work(j, "review"))
    jarvis.log('Unity-Plugin bereit: "Jarvis Unity erstelle einen Baum", "Jarvis Unity fix die Fehler", '
               '"Jarvis fixe den Code"')
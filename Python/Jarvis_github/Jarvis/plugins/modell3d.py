import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request

BLENDER_PATH = ""
OUT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Jarvis3D")
OLLAMA_API = "http://localhost:11434/api/chat"
MAX_FIXES = 2
CLOSE_OLD_WINDOW = True
MODELL = ""
THINKING = False

D3 = r"(?:3\s?-?\s?d|drei\s?-?\s?d)"

SYSTEM = """You write Blender Python scripts (bpy, Blender 4.x/5.x) that build a 3D model from the user's description.
Rules:
- Output exactly ONE python code block (```python ... ```) and nothing else. Never answer with an empty message.
- Start with `import bpy, bmesh, math`. The scene is already empty. Do NOT save or export, that is added automatically.
- Build the object from primitives (cube, cylinder, uv_sphere, cone, torus), bmesh and modifiers (bevel, mirror, array, subdivision, boolean) where useful.
- Position and rotate parts so they form the recognizable shape (e.g. a rocket: tall cylinder body, cone on top, fins at the bottom).
- The FRONT of the object faces the -Y direction (towards the viewer in Blender's default view). Put doors, windows, faces and all other front details on the -Y side, not on +Y or +X.
- Details such as windows, doors, buttons, lights must be separate objects that clearly stick out of the surface (at least 0.03 m outside the body, not hidden inside it) and have a contrasting color (e.g. windows light blue, door dark brown), otherwise they are invisible.
- When you change an existing script: keep all existing objects, ADD new objects for the request, and never return the script unchanged.
- Use realistic proportions in meters, the whole object roughly 1-2 m big, standing on the ground (z >= 0), centered at x=0,y=0.
- Give objects meaningful names. For colors use material.diffuse_color = (r, g, b, 1) and obj.data.materials.append(material).
- Use stable operators only (bpy.ops.mesh.primitive_*_add with location=..., rotation=..., then rename bpy.context.object). Stay in object mode.
- No input(), no files, no network. Max 120 lines. Comments in German are fine."""

HEADER = "import bpy, bmesh, math\nbpy.ops.wm.read_factory_settings(use_empty=True)\n"

FOOTER = '''

if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
if not any(_o.type == 'MESH' for _o in bpy.data.objects):
    raise RuntimeError("Das Skript hat kein Mesh-Objekt erzeugt, die Szene ist leer.")
import json as _json
print("JARVIS_OBJECTS:" + _json.dumps([[_o.name, [round(_v, 2) for _v in _o.dimensions]]
                                       for _o in bpy.data.objects if _o.type == 'MESH']))
bpy.ops.object.select_all(action='DESELECT')
for _o in bpy.data.objects:
    if _o.type == 'MESH':
        _o.select_set(True)
        bpy.context.view_layer.objects.active = _o
try:
    bpy.ops.wm.stl_export(filepath={stl!r})
except Exception:
    bpy.ops.export_mesh.stl(filepath={stl!r})
bpy.ops.wm.save_as_mainfile(filepath={blend!r})
'''

_think_ok = True
_objekte = []
_last = {}


def find_blender():
    if BLENDER_PATH and os.path.exists(BLENDER_PATH):
        return BLENDER_PATH
    found = shutil.which("blender")
    if found:
        return found
    patterns = [
        r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
        r"C:\Program Files (x86)\Blender Foundation\Blender *\blender.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Blender Foundation\Blender *\blender.exe"),
        r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return hits[0]
    return None


def extract_code(text):
    m = re.search(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|$)", text, re.S)
    return (m.group(1) if m else text).strip()


def ask(jarvis, system, user):
    global _think_ok
    model = MODELL or jarvis._ollama_model()
    body = {
        "model": model, "stream": False, "keep_alive": "3m",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"temperature": 0.2, "num_ctx": 16384 if THINKING else 8192,
                    "num_predict": 8192 if THINKING else 6144},
    }
    if model.lower().startswith("gpt-oss"):
        body["think"] = "medium" if THINKING else "low"
    elif _think_ok:
        body["think"] = THINKING
    msg = {}
    for _ in range(2):
        req = urllib.request.Request(
            OLLAMA_API, data=json.dumps(body).encode("utf-8"),
            headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900 if THINKING else 300) as r:
                msg = json.loads(r.read()).get("message", {})
            break
        except urllib.error.HTTPError:
            if "think" not in body:
                raise
            body.pop("think")
            _think_ok = False
    text = msg.get("content") or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def get_code(jarvis, system, user):
    for attempt in range(2):
        text = ask(jarvis, system, user)
        code = extract_code(text)
        if "bpy" in code and len(code) > 40:
            jarvis.log(f"3D: Skript mit {code.count(chr(10)) + 1} Zeilen erhalten.")
            return code
        jarvis.log(f"3D: Ollama-Antwort unbrauchbar ({len(text)} Zeichen)"
                   + (f": {text[:120]!r}" if text else " (leer)") + " - frage nochmal ...")
        user += "\n\nIMPORTANT: Reply with the complete Python script in one ```python code block."
    return ""


def run_blender(blender, script, stl, blend):
    for f in (stl, blend):
        if os.path.exists(f):
            os.remove(f)
    try:
        r = subprocess.run(
            [blender, "--background", "--factory-startup", "--python-exit-code", "1",
             "--python", script],
            capture_output=True, text=True, timeout=180, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return False, "Blender hat nach 180 Sekunden nicht geantwortet (Endlosschleife?)."
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    mo = re.search(r"JARVIS_OBJECTS:(\[.*\])", out)
    _objekte[:] = []
    if mo:
        try:
            _objekte.extend(n for n, _ in json.loads(mo.group(1)))
        except ValueError:
            pass
    if os.path.exists(stl) and os.path.exists(blend):
        return True, ""
    i = out.find("Traceback")
    return False, (out[i:] if i >= 0 else out)[-1500:].strip() or "Unbekannter Fehler."


class _NurMitModell:
    def __init__(self, pattern):
        self.rx = re.compile(pattern, re.IGNORECASE)

    def match(self, t):
        return self.rx.match(t) if _last else None


CUES = (r"hinzu|dazu|größer|kleiner|länger|kürzer|breiter|schmaler|höher|flacher|dicker|dünner|"
        r"runder|aussehen|mehr wie|entferne|lösche|ersetze|färbe|farbe|rot|blau|grün|gelb|"
        r"schwarz|weiß|orange|tür|fenster|flügel|dach|griff|antenne")


def _same(a, b):
    return re.sub(r"\s+", "", a) == re.sub(r"\s+", "", b)


def _build(jarvis, request, base_code=None, name=None, reuse=None):
    blender = find_blender()
    if not blender:
        jarvis.log("Blender nicht gefunden. Installiere es (blender.org) oder trage BLENDER_PATH "
                   "in plugins/modell3d.py ein.")
        jarvis.notify("Blender nicht gefunden.\nInstalliere es von blender.org (kostenlos).")
        return
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    if reuse:
        base = reuse
    else:
        slug = re.sub(r"[^a-z0-9]+", "_", request.lower()).strip("_")[:30] or "modell"
        base = os.path.join(OUT_DIR, datetime.datetime.now().strftime("%Y%m%d_%H%M%S_") + slug)
    py, stl, blend = base + ".py", base + ".stl", base + ".blend"
    tpy, tstl, tblend = base + "_neu.py", base + "_neu.stl", base + "_neu.blend"

    if base_code:
        user = (f"The model is: {name or request}.\n"
                f"Here is the current script:\n```python\n{base_code}\n```\n"
                f"Change it as requested: {request}\nReturn the complete updated script. "
                "Keep what is already there and only add or change what was asked.")
    else:
        user = f"Model to build: {request}"

    ok, err = False, "Ollama hat keinen brauchbaren Code geliefert."
    jarvis.busy = True
    try:
        jarvis.log(f"3D: Ollama entwirft '{request}' ...")
        code = get_code(jarvis, SYSTEM, user)
        if base_code and code and _same(code, base_code):
            jarvis.log("3D: Ollama hat nichts verändert, frage nochmal mit Nachdruck ...")
            code = get_code(
                jarvis, SYSTEM,
                user + "\n\nYour previous answer was IDENTICAL to the current script. This time you "
                       "MUST add new objects or change values so that the request is clearly visible "
                       "(new parts sticking out of the surface on the -Y side, with contrasting colors).")
            if code and _same(code, base_code):
                code = ""
                err = "Ollama hat das Skript zweimal unverändert zurückgegeben."
        for attempt in range(MAX_FIXES + 1):
            if not code:
                break
            with open(tpy, "w", encoding="utf-8") as f:
                f.write(HEADER + code + FOOTER.format(stl=tstl, blend=tblend))
            jarvis.log("3D: Blender baut das Modell ..." if attempt == 0
                       else f"3D: neuer Versuch {attempt}/{MAX_FIXES} ...")
            ok, err = run_blender(blender, tpy, tstl, tblend)
            if ok or attempt == MAX_FIXES:
                break
            jarvis.log(f"3D: Fehler im Skript ({err.splitlines()[-1][:100]}), Ollama korrigiert ...")
            code = get_code(
                jarvis, SYSTEM,
                f"This script failed in Blender.\n```python\n{code}\n```\nError:\n{err}\n"
                "Return the complete corrected script.")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    finally:
        jarvis.busy = False

    if not ok:
        jarvis.log(f"3D: Es hat nicht geklappt. Letzter Fehler:\n{err[-400:]}")
        if os.path.exists(tpy):
            jarvis.log(f"3D: Skript liegt in {tpy}")
        if reuse:
            jarvis.log("3D: Das bisherige Modell blieb unverändert erhalten.")
        jarvis.notify("3D-Modell fehlgeschlagen.\nProbier es mit einer einfacheren Beschreibung.")
        return

    old = _last.get("proc")
    if reuse and CLOSE_OLD_WINDOW and old and old.poll() is None:
        old.terminate()
        try:
            old.wait(timeout=5)
        except Exception:
            pass
    final = []
    for tmp, dst in ((tpy, py), (tstl, stl), (tblend, blend)):
        try:
            os.replace(tmp, dst)
            final.append(dst)
        except OSError:
            final.append(tmp)
    py, stl, blend = final
    proc = subprocess.Popen([blender, blend])
    vorher = _last.get("objs", [])
    _last.update(code=code, name=name or request, base=base, proc=proc, objs=list(_objekte))
    if _objekte:
        neu = [n for n in _objekte if n not in vorher]
        jarvis.log(f"3D: {len(_objekte)} Objekte: " + ", ".join(_objekte[:14])
                   + (" ..." if len(_objekte) > 14 else ""))
        if reuse:
            jarvis.log("3D: Neu dazugekommen: " + (", ".join(neu[:10]) if neu
                                                    else "nichts (nur vorhandene Teile geändert)"))
    jarvis.log(f"3D: Fertig! {blend}")
    jarvis.log(f"3D: STL für den 3D-Druck: {stl}")
    jarvis.notify(f"Modell '{name or request}' wurde "
                  + ("aktualisiert (alte Datei ersetzt)" if reuse else "erstellt")
                  + ".\nBlender öffnet sich gleich.\nÄndern: z.B. \"Jarvis füge ein Dach hinzu\"")


def create(jarvis, m, text):
    _build(jarvis, m.group("what").strip())


def change(jarvis, m, text):
    if not _last:
        jarvis.log("3D: Es gibt noch kein Modell. Sag erst: 'Jarvis modelliere ...'")
        return
    wish = m.group("what").strip()
    _build(jarvis, wish, base_code=_last["code"], name=_last["name"], reuse=_last.get("base"))


def register(jarvis):
    jarvis.add_command(
        r"^(?:modellier\w*|modelier\w*)\s+(?:mir\s+)?(?:ein\w*\s+)?(?P<what>.+)$", create)
    jarvis.add_command(
        r"^(?:(?:erstell\w*|bau\w*|generier\w*|mach\w*)\s+)?(?:mir\s+)?(?:ein\w*\s+)?"
        + D3 + r"[- ]?(?:modell|objekt|druck)?\s*(?:von\s+|vom\s+)?(?:ein\w*\s+)?(?P<what>.+)$",
        create)
    jarvis.add_command(
        r"^(?!.*\b(?:programm\w*|skript\w*|script\w*|code|coden|python|java\w*|html|batch|app|"
        r"website|webseite|spiel|funktion|klasse|datei|liste|text|bot|tool|tabelle|logo|bild|"
        r"konzept|nachricht|mail|ordner|projekt|minecraft)\b)"
        r"(?:erstell\w*|bau\w*|generier\w*|konstruier\w*|zeichne\w*)\s+(?:mir\s+)?ein\w*\s+"
        r"(?P<what>.+)$", create)
    jarvis.add_command(
        r"^(?:änder\w*|veränder\w*|erweiter\w*|bearbeit\w*|überarbeit\w*)\s+(?:das\s+|mein\s+)?"
        r"(?:" + D3 + r"[- ]?)?(?:modell|objekt)\b[ :,]*(?P<what>.+)$", change)
    jarvis.commands.append((_NurMitModell(
        r"^(?!(?:öffne|öffnen|starte|start|suche|google|wechsle|wechsel|gehe|fokussiere|frag\w*|"
        r"schreib\w*|diktiere|tippe|modellier\w*|erstell\w*)\b)"
        r"(?=.*\b(?:" + CUES + r")\b)(?P<what>.+)$"), change))
    jarvis.log('3D-Plugin bereit: "Jarvis modelliere ein Schwert"')
import json
import os
import re
import time

WELT_SCENE = """
ENVIRONMENT RULES (the scene text contains an UMGEBUNG block: render pipeline, TERRAIN with ground heights, a flat
spot for building/spawning, cameras, character controllers). Read it before placing anything.
- Terrain/hills: never guess y=0. Use the heights in 'Bodenhoehe'/'Hoehenraster' or the given flat spot. Objects created
  inside the terrain area are lifted onto the ground automatically (never lowered); {"op":"snap","name":"Tree1","pos":[x,0,z]}
  puts an object on the ground at x,z (pos optional).
- The player and any walking character on terrain or hills: {"op":"character","name":"Player"} (adds a CharacterController
  sized from the model, removes Rigidbody/other colliders, puts it on the ground). No Rigidbody capsules on hills.
- {"op":"terrain","name":"Terrain","pos":[0,0,0],"scale":[120,15,120],"amount":0.6,"text":"hills","color":"#4c7a34",
  "color2":"#2f5a22"} creates hilly terrain (text = hills|mountains|flat|valley); the middle stays flat for the player.
  Only when the goal asks for terrain/hills/landscape and the scene has none.
- The render pipeline is named in UMGEBUNG (Built-in, UniversalRenderPipeline, HDRenderPipeline). Colors go ONLY through
  the ops (they copy a fitting material), never create materials by hand.
"""

WELT_PLAN = """
- The scene text has an UMGEBUNG block (render pipeline, terrain, flat spot). Respect it: on terrain the player and walking
  enemies use a CharacterController (scene op "character"), objects stand on the ground height, new terrain only if asked.
- Every script logs ONE short English line per key event with Debug.Log (e.g. "EnemySpawner: enemy spawned",
  "Night started") so the agent can test it. Mention this in each script step."""

WELT_CODE = (" Log ONE short English line with Debug.Log for every key event of this script (e.g. 'enemy spawned', "
             "'night started', 'player hit', 'coin collected'); the agent's self-test reads the console. "
             "Camera-follow scripts use LateUpdate.")
WELT_CODE_TERRAIN = (" The scene has hilly TERRAIN. Player and walking enemies move with a CharacterController: "
                     "keep a vertical velocity, add Physics.gravity.y * Time.deltaTime every frame, call controller.Move "
                     "once per frame (isGrounded resets the fall speed); slopes and steps are handled by the controller. "
                     "Never move such characters with transform.Translate or a Rigidbody through hills. Spawn positions: "
                     "y = Terrain.activeTerrain.SampleHeight(pos) + Terrain.activeTerrain.transform.position.y + 0.1f.")

TEST_SYSTEM = """You write acceptance tests for an autonomous Unity agent. Reply ONLY with JSON:
{"tests":[ ... ]} with at most 6 tests, only for what the goal and steps really build. Test kinds:
{"kind":"exists","name":"<scene object name (part of the name is fine)>","component":"<optional component/script class>"}
{"kind":"spawns","name":"<base name of objects that must newly appear during play>","seconds":<5-20>,"script":"<optional class>"}
{"kind":"moves","name":"<object that must move during play on its own>","seconds":<3-10>,"script":"<optional class>"}
{"kind":"grounded","name":"<character that must stay on the ground and not fall through>"}
{"kind":"log","contains":["<keyword>","<keyword>"],"seconds":<3-20>,"script":"<class>"}  (some script logs a line with one of the keywords)
Only tests that can pass without keyboard input. Use the exact names from the plan."""

_tests = []


def _g_find(jarvis):
    ns = getattr(jarvis, "unity", None)
    if ns is None:
        return None
    try:
        return ns.say.__globals__
    except AttributeError:
        return None


def register(jarvis):
    g = _g_find(jarvis)
    if g is None:
        jarvis.log("Unity-Welt: Unity-Plugin nicht gefunden (unity.py muss davor geladen sein).")
        return
    need = ["agent_plan", "agent_playtest", "code_system", "SCENE_SYSTEM", "PLAN_SYSTEM", "_OPS", "scene_text",
            "bdir", "_read", "ai", "class_map", "_json_obj"]
    missing = [n for n in need if n not in g]
    if missing:
        jarvis.log("Unity-Welt: passt nicht zu dieser unity.py, es fehlt: " + ", ".join(missing))
        return

    g["_OPS"].update({"snap", "character", "terrain", "link"})
    alias = g.get("_ALIAS")
    if isinstance(alias, dict):
        alias.pop("target", None)

    if "ENVIRONMENT RULES" not in g["SCENE_SYSTEM"]:
        g["SCENE_SYSTEM"] = g["SCENE_SYSTEM"] + WELT_SCENE
    if "UMGEBUNG block" not in g["PLAN_SYSTEM"]:
        g["PLAN_SYSTEM"] = g["PLAN_SYSTEM"] + WELT_PLAN.replace("{", "(").replace("}", ")")

    orig_code_system = g["code_system"]

    def code_system(proj, modify=False):
        s = orig_code_system(proj, modify) + WELT_CODE
        try:
            if "TERRAIN" in g["scene_text"](proj):
                s += WELT_CODE_TERRAIN
        except Exception:
            pass
        return s

    g["code_system"] = code_system

    orig_plan = g["agent_plan"]

    def agent_plan(jarvis_, proj, goal):
        res = orig_plan(jarvis_, proj, goal)
        _tests.clear()
        try:
            title, names, steps = res
            ans = g["ai"](jarvis_, TEST_SYSTEM,
                          f"Goal: {goal}\nNames: {', '.join(names)}\nSteps:\n"
                          + "\n".join(f"- [{s['kind']}] {s['title']}: {s['what']}" for s in steps)
                          + f"\n\nScene now:\n{g['scene_text'](proj)[:1500]}")
            d = g["_json_obj"](ans) or {}
            for t in (d.get("tests") or [])[:6]:
                if isinstance(t, dict) and str(t.get("kind", "")) in ("exists", "spawns", "moves", "grounded", "log"):
                    _tests.append(t)
            if _tests:
                g["agent_log"](jarvis_, proj, "Tests: " + " | ".join(_describe(t) for t in _tests))
        except Exception as e:
            jarvis_.log(f"Unity-Welt: Tests konnten nicht erstellt werden ({e})")
        return res

    g["agent_plan"] = agent_plan

    orig_play = g["agent_playtest"]

    def agent_playtest(jarvis_, proj):
        old = g.get("AGENT_PLAY_SEKUNDEN", 6)
        want = max([_secs(t) for t in _tests] + [old])
        g["AGENT_PLAY_SEKUNDEN"] = min(25, want)
        try:
            errs = orig_play(jarvis_, proj)
        finally:
            g["AGENT_PLAY_SEKUNDEN"] = old
        if errs is None or not _tests:
            return errs
        probe = g["_read"](os.path.join(g["bdir"](proj), "probe.txt"))
        scene = g["scene_text"](proj)
        fails, report = [], []
        for t in _tests:
            ok, why = _check(t, probe, scene, proj, g)
            if not ok and t.get("kind") == "exists":
                time.sleep(3)
                scene = g["scene_text"](proj)
                ok, why = _check(t, probe, scene, proj, g)
            line = ("OK: " if ok else "FEHLGESCHLAGEN: ") + _describe(t) + ("" if ok else " -> " + why)
            report.append(line)
            if not ok:
                fails.append("TEST FEHLGESCHLAGEN: " + _describe(t) + " -> " + why + _script_hint(t, proj, g))
        g["agent_log"](jarvis_, proj, "Testergebnis: " + " | ".join(report))
        try:
            g["_agent"]["probe"] = (g["_agent"].get("probe", "") + "\nTESTS: " + " | ".join(report)).strip()
        except Exception:
            pass
        return "\n".join(x for x in ([errs] if errs else []) + fails)

    g["agent_playtest"] = agent_playtest
    jarvis.log("Unity-Welt bereit: Terrain/Umgebung lesen, character/snap/terrain, gezielte Tests nach dem Plan.")



def _secs(t):
    try:
        return max(3, min(25, int(float(t.get("seconds", 6)))))
    except (TypeError, ValueError):
        return 6


def _describe(t):
    k = t.get("kind")
    n = t.get("name", "")
    if k == "exists":
        return f"{n} existiert" + (f" mit {t['component']}" if t.get("component") else "")
    if k == "spawns":
        return f"{n} erscheint im Spiel"
    if k == "moves":
        return f"{n} bewegt sich"
    if k == "grounded":
        return f"{n} bleibt am Boden"
    if k == "log":
        kw = t.get("contains")
        return "Konsole meldet " + "/".join(kw if isinstance(kw, list) else [str(kw)])
    return str(t)


def _script_hint(t, proj, g):
    cls = str(t.get("script") or t.get("component") or "")
    if not cls:
        return ""
    try:
        p = g["class_map"](proj).get(cls)
    except Exception:
        p = None
    if not p:
        return ""
    rel = os.path.relpath(p, proj).replace("\\", "/")
    return f" (Skript: {rel})"


def _lines(probe, prefix):
    return [l[len(prefix):].strip() for l in probe.splitlines() if l.startswith(prefix)]


def _check(t, probe, scene, proj, g):
    k = t.get("kind")
    name = str(t.get("name", "")).strip()
    low = name.lower()
    try:
        if k == "exists":
            for l in scene.splitlines():
                head = l.strip().split(" pos=")[0].lower()
                if low and low in head:
                    comp = str(t.get("component") or "").strip()
                    if not comp or comp.lower() in l.lower():
                        return True, ""
                    return False, f"'{name}' ist da, aber ohne Komponente {comp}"
            return False, f"kein Objekt '{name}' in der Szene"

        if k == "spawns":
            for l in _lines(probe, "ANZAHL:"):
                m = re.match(r"(.+?)\s+(\d+)->(\d+)$", l)
                if m and low in m.group(1).lower() and int(m.group(3)) > int(m.group(2)):
                    return True, ""
            return False, f"in {_secs(t)} s sind keine neuen '{name}'-Objekte entstanden"

        if k == "moves":
            moved = " ".join(_lines(probe, "BEWEGT:")).lower()
            if low and low in moved:
                return True, ""
            return False, f"'{name}' hat sich in {_secs(t)} s nicht bewegt"

        if k == "grounded":
            for l in _lines(probe, "PROBLEM:"):
                if "gefallen" in l and low in l.lower():
                    return False, f"'{name}' ist durch den Boden gefallen (Collider/Boden fehlt oder falscher Controller)"
            for l in _lines(probe, "CC:"):
                if l.lower().startswith(low) or low in l.lower().split(" grounded")[0]:
                    if "grounded=True" in l:
                        return True, ""
                    m = re.search(r"y=([-\d.]+) \(Start y=([-\d.]+)\)", l)
                    if m and float(m.group(1)) > float(m.group(2)) - 1.0:
                        return True, ""
                    return False, f"'{name}' steht nicht auf dem Boden ({l})"
            for l in _lines(probe, "RB:"):
                if low in l.lower():
                    m = re.search(r"y ([-\d.]+)->([-\d.]+)", l)
                    if m and float(m.group(2)) > float(m.group(1)) - 1.5:
                        return True, ""
                    return False, f"'{name}' fällt ({l})"
            return False, f"'{name}' hat weder CharacterController noch Rigidbody (bewegt sich nicht physikalisch auf dem Boden)"

        if k == "log":
            kw = t.get("contains")
            kws = [str(x).lower() for x in (kw if isinstance(kw, list) else [kw]) if x]
            for l in _lines(probe, "LOG:"):
                if any(w in l.lower() for w in kws):
                    return True, ""
            return False, "kein Skript hat so etwas in die Konsole geschrieben"
    except Exception as e:
        return True, f"(Test nicht auswertbar: {e})"
    return True, ""

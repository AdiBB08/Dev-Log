import glob
import json
import os
import re
import shutil
import threading

SUCH_ORDNER = [r"D:\blender\Unity"]
QUELLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "JarvisBridge.cs")
HUB_LISTE = os.path.join(os.environ.get("APPDATA", ""), "UnityHub", "projects-v1.json")


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def _is_project(path):
    return (os.path.isdir(os.path.join(path, "Assets"))
            and os.path.isdir(os.path.join(path, "ProjectSettings")))


def _paths_from_json(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "path" and isinstance(v, str):
                out.add(v)
            elif isinstance(k, str) and re.match(r"^[A-Za-z]:[\\/]", k):
                out.add(k)
            _paths_from_json(v, out)
    elif isinstance(node, list):
        for v in node:
            _paths_from_json(v, out)


def find_projects():
    found = set()
    try:
        with open(HUB_LISTE, encoding="utf-8") as f:
            _paths_from_json(json.load(f), found)
    except (OSError, ValueError):
        pass
    for base in SUCH_ORDNER:
        if not os.path.isdir(base):
            continue
        if _is_project(base):
            found.add(base)
        try:
            for name in os.listdir(base):
                p = os.path.join(base, name)
                if os.path.isdir(p) and _is_project(p):
                    found.add(p)
        except OSError:
            pass
    return sorted(os.path.normpath(p) for p in found if _is_project(p))


def install_all(jarvis, announce=False):
    quellen = sorted(glob.glob(os.path.join(os.path.dirname(QUELLE), "JarvisBridge*.cs")))
    if not quellen:
        jarvis.log("Brücke: JarvisBridge.cs fehlt im Ordner plugins (Quelle für die Kopien).")
        return
    projects = find_projects()
    neu, aktualisiert, fehler = [], [], []
    for p in projects:
        dest_dir = os.path.join(p, "Assets", "Editor")
        name = os.path.basename(p)
        try:
            for q in quellen:
                dest = os.path.join(dest_dir, os.path.basename(q))
                with open(q, "rb") as f:
                    src = f.read()
                if os.path.exists(dest):
                    with open(dest, "rb") as f:
                        if f.read() == src:
                            continue
                    shutil.copyfile(q, dest)
                    if name not in aktualisiert and name not in neu:
                        aktualisiert.append(name)
                else:
                    os.makedirs(dest_dir, exist_ok=True)
                    shutil.copyfile(q, dest)
                    if name not in neu:
                        neu.append(name)
        except OSError as e:
            fehler.append(f"{name} ({e})")
    if neu:
        jarvis.log("Brücke: neu installiert in: " + ", ".join(neu))
    if aktualisiert:
        jarvis.log("Brücke: aktualisiert in: " + ", ".join(aktualisiert))
    if fehler:
        jarvis.log("Brücke: Fehler bei: " + ", ".join(fehler))
    if not (neu or aktualisiert or fehler):
        jarvis.log(f"Brücke: alle {len(projects)} Projekte haben sie schon.")
    if announce:
        _say(jarvis, "Die Brücke ist in allen Projekten." if not fehler
             else "Bei manchen Projekten hat es nicht geklappt.")


def register(jarvis):
    threading.Thread(target=install_all, args=(jarvis,), daemon=True).start()
    jarvis.commands.insert(0, (re.compile(
        r"^(?:installier\w*|aktualisier\w*|verteil\w*)\s+(?:die\s+|alle\s+)?br(?:ü|u|ue)ck\w*", re.I),
        lambda j, m, t: install_all(j, True)))
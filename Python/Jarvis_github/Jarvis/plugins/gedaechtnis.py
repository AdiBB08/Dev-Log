import json
import os
import re
import time

MEMORY_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_memory.json")
MAX_AUTO = 5
_st = {"pending": None, "pending_t": 0.0, "last": None}
JA = re.compile(r"^(?:ja|jap|jo|jawohl|genau|klar|okay|ok|yes|bitte|mach|lösch\w*)\b", re.I)
STOP = {"dass", "das", "die", "der", "den", "dem", "ich", "mir", "mich", "mein", "meine", "meinen", "über", "aus", "dem",
        "gedächtnis", "ein", "eine", "und", "von", "es", "was", "bitte", "mal", "wieder", "noch", "auch"}


def load():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("praeferenzen", [])
    d.setdefault("projekte", {})
    return d


def save(d):
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def words(text):
    return [w[:6] for w in re.findall(r"\w+", text.lower()) if len(w) > 2 and w not in STOP]


def matches(entry, ws):
    low = entry.lower()
    return bool(ws) and all(w in low for w in ws)


def entries(d):
    for i, p in enumerate(d["praeferenzen"]):
        yield ("pref", None, i, p)
    for name, v in d["projekte"].items():
        for i, n in enumerate(v.get("notizen", [])):
            yield ("note", name, i, n)


def forget(d, hits):
    removed = {"pref": [], "note": []}
    for kind, name, i, text in hits:
        removed["pref" if kind == "pref" else "note"].append((name, text))
    d["praeferenzen"] = [p for p in d["praeferenzen"] if p not in [t for _, t in removed["pref"]]]
    for name, v in d["projekte"].items():
        gone = [t for n, t in removed["note"] if n == name]
        if gone:
            v["notizen"] = [x for x in v.get("notizen", []) if x not in gone]
    _st["last"] = removed
    save(d)


def say(jarvis, text):
    jarvis.log(text)
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def do_forget(jarvis, what):
    what = what.strip(" .!?,")
    d = load()
    if re.fullmatch(r"(?:alles|alle(?:s)?\s+(?:einträge|notizen)|das\s+ganze\s+gedächtnis|gedächtnis)", what, re.I):
        total = len(d["praeferenzen"]) + sum(len(v.get("notizen", [])) for v in d["projekte"].values())
        if not total and not d["projekte"]:
            say(jarvis, "Das Gedächtnis ist schon leer.")
            return
        _st["pending"], _st["pending_t"] = ("all", None), time.time()
        say(jarvis, f"Ich würde {total} Einträge und alle Projekte löschen. Sag ja zur Bestätigung.")
        return
    pm = re.match(r"(?:alles\s+)?(?:über|zu|von)\s+(?:dem\s+)?(?:projekt\s+)?(?P<n>.+)$", what, re.I)
    if pm:
        q = pm.group("n").strip().lower()
        names = [n for n in d["projekte"] if q in n.lower() or n.lower() in q]
        if names:
            removed = {n: d["projekte"].pop(n) for n in names}
            _st["last"] = {"projekte": removed, "pref": [], "note": []}
            save(d)
            say(jarvis, f"Okay, ich habe alles über {', '.join(names)} vergessen.")
            return
        what = pm.group("n")
    ws = words(what)
    hits = [e for e in entries(d) if matches(e[3], ws)]
    if not hits:
        say(jarvis, "Dazu habe ich nichts gespeichert.")
        return
    if len(hits) > MAX_AUTO:
        _st["pending"], _st["pending_t"] = ("hits", [h for h in hits]), time.time()
        say(jarvis, f"Das passt auf {len(hits)} Einträge. Soll ich alle löschen? Sag ja.")
        return
    forget(d, hits)
    for h in hits:
        jarvis.log("Vergessen: " + h[3])
    say(jarvis, f"Okay, {len(hits)} Eintrag vergessen." if len(hits) == 1 else f"Okay, {len(hits)} Einträge vergessen.")


def confirm(jarvis):
    kind, data = _st["pending"]
    _st["pending"] = None
    d = load()
    if kind == "all":
        _st["last"] = {"alles": json.loads(json.dumps(d))}
        save({"praeferenzen": [], "projekte": {}})
        say(jarvis, "Alles vergessen.")
    else:
        forget(d, data)
        say(jarvis, f"{len(data)} Einträge vergessen.")


def undo(jarvis):
    last = _st["last"]
    if not last:
        say(jarvis, "Es gibt nichts zurückzuholen.")
        return
    d = load()
    if "alles" in last:
        save(last["alles"])
    else:
        for n, t in last.get("pref", []):
            d["praeferenzen"].append(t)
        for n, t in last.get("note", []):
            d["projekte"].setdefault(n, {}).setdefault("notizen", []).append(t)
        for n, v in (last.get("projekte") or {}).items():
            d["projekte"][n] = v
        save(d)
    _st["last"] = None
    say(jarvis, "Ich habe das Vergessene wiederhergestellt.")


def show(jarvis):
    d = load()
    n = 0
    for kind, name, i, text in entries(d):
        jarvis.log(("Vorliebe: " if kind == "pref" else f"Projekt {name}: ") + text)
        n += 1
    say(jarvis, f"Ich habe {n} Einträge gespeichert. Sie stehen im Log." if n else "Ich habe noch nichts über dich gespeichert.")


def register(jarvis):
    orig = jarvis.handle

    def handle(text, force=False):
        low = re.sub(r"^(?:jarvis|travis|jarwis)[ ,]+", "", text.strip(), flags=re.I).strip(" ,.!?").lower()
        if _st["pending"] and time.time() - _st["pending_t"] < 25 and low:
            if JA.match(low):
                confirm(jarvis)
                return
            _st["pending"] = None
            if re.match(r"(?:nein|nee|nö|nicht|stopp?|abbrechen)", low):
                say(jarvis, "Okay, ich lasse alles, wie es ist.")
                return
        return orig(text, force)
    jarvis.handle = handle

    ins = lambda pat, fn: jarvis.commands.insert(0, (re.compile(pat, re.I), fn))
    ins(r"^(?:vergiss|vergisst|vergess\w*)\s+(?:bitte\s+)?(?P<w>.+)$", lambda j, m, t: do_forget(j, m.group("w")))
    ins(r"^(?:lösch\w*|entfern\w*)\s+(?P<w>.+?)\s+aus\s+(?:dem\s+)?(?:deinem\s+)?gedächtnis\W*$",
        lambda j, m, t: do_forget(j, m.group("w")))
    ins(r"^(?:was\s+weißt\s+du\s+(?:alles\s+)?(?:über\s+mich|von\s+mir)|zeig\w*\s+(?:mir\s+)?(?:dein\s+)?gedächtnis|"
        r"gedächtnis\s+(?:anzeigen|zeigen))\W*$", lambda j, m, t: show(j))
    ins(r"^(?:das\s+)?(?:vergessen|gelöschte\w*)\s+rückgängig(?:\s+machen)?\W*$|^hol\s+(?:das\s+)?vergessene\w*\s+zurück\W*$",
        lambda j, m, t: undo(j))
    jarvis.log('Gedächtnis-Plugin bereit: "vergiss ...", "vergiss alles über <Projekt>", "was weißt du über mich".')

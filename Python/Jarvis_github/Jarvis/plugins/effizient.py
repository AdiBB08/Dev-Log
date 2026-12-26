import ctypes
import json
import os
import re
import sys
import threading
import time
import urllib.request

OLLAMA = "http://localhost:11434"
PROFILES = {
    "voll": {"num_ctx": 16384, "keep_alive": "5m", "ram_anteil": 0.8},
    "normal": {"num_ctx": 12288, "keep_alive": "3m", "ram_anteil": 0.7},
    "sparsam": {"num_ctx": 4096, "keep_alive": "45s", "ram_anteil": 0.55},
}
_st = {"name": "normal", "forced": None}


def ram():
    try:
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MS()
        ms.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        return int(ms.ullTotalPhys), int(ms.ullAvailPhys)
    except Exception:
        pass
    try:
        d = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                d[k] = int(v.split()[0]) * 1024
        return d["MemTotal"], d.get("MemAvailable", d["MemTotal"] // 2)
    except Exception:
        return 8 << 30, 4 << 30


def models():
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=3) as r:
            return [(m["name"], int(m.get("size", 0))) for m in json.loads(r.read()).get("models", [])
                    if "embed" not in m["name"].lower()]
    except Exception:
        return []


def choose_profile(total):
    if _st["forced"]:
        return _st["forced"]
    if os.environ.get("JARVIS_PORTABLE"):
        return "sparsam"
    gb = total / (1 << 30)
    return "voll" if gb >= 24 else ("normal" if gb >= 12 else "sparsam")


def pick_model(total, prof):
    ms = [m for m in models() if m[1] > 0]
    if not ms:
        return ""
    limit = total * PROFILES[prof]["ram_anteil"]
    fit = [m for m in ms if m[1] <= limit]
    return max(fit, key=lambda m: m[1])[0] if fit else min(ms, key=lambda m: m[1])[0]


def apply(jarvis, announce=True):
    total, free = ram()
    prof = choose_profile(total)
    cfg = dict(PROFILES[prof])
    cfg["name"] = prof
    cfg["ram_total"], cfg["ram_frei"] = total, free
    _st["name"] = prof
    if prof == "sparsam":
        m = pick_model(total, prof)
        if m:
            cfg["agent_model"] = m
            jarvis._ollama_model = lambda m=m: m
    elif hasattr(jarvis, "_ollama_model_orig"):
        jarvis._ollama_model = jarvis._ollama_model_orig
    jarvis.profile = cfg
    main = sys.modules.get("__main__")
    if main is not None and hasattr(main, "OLLAMA_KEEP_ALIVE"):
        main.OLLAMA_KEEP_ALIVE = cfg["keep_alive"]
    if announce:
        jarvis.log(f"Profil: {prof} ({total / (1 << 30):.1f} GB RAM, Kontext {cfg['num_ctx']}, Modell-Haltezeit "
                   f"{cfg['keep_alive']}" + (f", Modell {cfg['agent_model']}" if cfg.get("agent_model") else "") + ")")
    return cfg


def loaded_models():
    try:
        with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=2) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return []


def unload(jarvis=None, force=True):
    n = 0
    hold = getattr(jarvis, "hold_models", None) or {}
    for name in loaded_models():
        if not force and hold.get(name, 0) > time.time():
            continue
        try:
            req = urllib.request.Request(OLLAMA + "/api/generate", data=json.dumps({"model": name, "keep_alive": 0}).encode(),
                                         headers={"content-type": "application/json"})
            urllib.request.urlopen(req, timeout=10).close()
            n += 1
        except Exception:
            pass
    return n


def system_info(jarvis):
    total, free = ram()
    return {"ram_total": total, "ram_frei": free, "cpus": os.cpu_count() or 1, "profil": _st["name"],
            "num_ctx": getattr(jarvis, "profile", {}).get("num_ctx"), "geladen": loaded_models()}


def _watch(jarvis):
    while True:
        time.sleep(30)
        try:
            total, free = ram()
            if free < (1 << 30) and not getattr(jarvis, "busy", False) and loaded_models():
                if unload(jarvis, force=False):
                    jarvis.log("Profil: Arbeitsspeicher knapp, KI-Modell aus dem RAM entladen.")
        except Exception:
            pass


def cmd(jarvis, m, text):
    t = text.lower()
    if re.search(r"speicher\s+freigeben|modell\s+(?:entladen|rauswerfen)", t):
        n = unload(jarvis)
        jarvis.log("Profil: KI-Modell entladen." if n else "Profil: Es war kein Modell geladen.")
        return
    if re.search(r"spar\w*\s*modus\s+(?:an|ein|aktivier\w*)|spar\w*\s*modus$", t):
        _st["forced"] = "sparsam"
        apply(jarvis)
        return
    if re.search(r"spar\w*\s*modus\s+(?:aus|ab|deaktivier\w*)", t):
        _st["forced"] = None
        apply(jarvis)
        return
    info = system_info(jarvis)
    jarvis.log(f"Profil {info['profil']}: RAM {info['ram_frei'] / (1 << 30):.1f} von {info['ram_total'] / (1 << 30):.1f} GB frei, "
               f"{info['cpus']} Kerne, Kontext {info['num_ctx']}, geladene Modelle: {', '.join(info['geladen']) or 'keins'}")


def register(jarvis):
    if not hasattr(jarvis, "_ollama_model_orig"):
        jarvis._ollama_model_orig = jarvis._ollama_model
    apply(jarvis)
    jarvis.system_info = lambda: system_info(jarvis)
    jarvis.unload_model = lambda: unload(jarvis)
    jarvis.commands.insert(0, (re.compile(
        r"^(?:spar\w*\s*modus\b.*|profil\b.*|speicher\s+freigeben|modell\s+(?:entladen|rauswerfen))$", re.I), cmd))
    threading.Thread(target=_watch, args=(jarvis,), daemon=True).start()

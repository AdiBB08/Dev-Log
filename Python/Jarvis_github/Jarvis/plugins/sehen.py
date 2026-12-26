import base64
import io
import json
import re
import threading
import time
import urllib.request

import pyautogui

try:
    import pygetwindow as gw
except Exception:
    gw = None

VISION_MODEL = ""
MAX_PX = 1280
HIDE_JARVIS = True
NUM_CTX = 10240

VISION_RX = re.compile(r"llava|vision|vl\b|vl:|-vl|gemma3|minicpm-v|moondream", re.I)
PREFER = ("qwen", "llama3.2-vision", "gemma3", "llava", "minicpm", "moondream")

SYSTEM = ("You see a screenshot of the user's screen (often Unity, VS Code, a browser or a game). "
          "Answer in German, concrete and short (max 6 sentences), no markdown. Read visible error messages and "
          "code literally. If asked what is wrong or how to fix it, name the exact cause and change. "
          "If text or context from the project is given, trust it more than your reading of the picture. "
          "If you cannot tell, say so instead of guessing.")


def installed():
    with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as r:
        return [m["name"] for m in json.loads(r.read()).get("models", [])]


def pick_model():
    names = installed()
    if VISION_MODEL:
        for n in names:
            if n == VISION_MODEL or n.split(":")[0] == VISION_MODEL.split(":")[0]:
                return n
    cands = [n for n in names if VISION_RX.search(n) and not n.lower().startswith("gemma3:1b")
             and "embed" not in n.lower()]
    for p in PREFER:
        for n in cands:
            if p in n.lower():
                return n
    return cands[0] if cands else None


def capture(jarvis, window_only=False):
    hidden = False
    if HIDE_JARVIS:
        ev = threading.Event()

        def hide():
            try:
                jarvis.root.withdraw()
            finally:
                ev.set()
        jarvis.root.after(0, hide)
        ev.wait(2)
        time.sleep(0.5)
        hidden = True
    try:
        region = None
        if window_only and gw is not None:
            w = gw.getActiveWindow()
            if w is not None and w.width > 50 and w.height > 50:
                region = (max(w.left, 0), max(w.top, 0), w.width, w.height)
        img = pyautogui.screenshot(region=region) if region else pyautogui.screenshot()
    finally:
        if hidden:
            jarvis.root.after(0, jarvis.root.deiconify)
    img = img.convert("RGB")
    img.thumbnail((MAX_PX, MAX_PX))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    del img, buf
    return data


def project_text(jarvis, question):
    U = getattr(jarvis, "unity", None)
    if not U:
        return ""
    try:
        proj = U.project()
        if not proj or not U.alive(proj):
            return ""
        return ("\n\nText aus dem Unity-Projekt:\nSzene:\n" + U.scene_text(proj)[:3000]
                + "\nKonsole:\n" + (U.errors_text(proj) or "(keine Fehler)")
                + "\nCode:\n" + U.code_context(proj, question, 4000))
    except Exception:
        return ""


def look(jarvis, question, window_only=None):
    q = question.strip()
    if window_only is None:
        window_only = bool(re.search(r"\bfenster\b", q, re.I)) and not re.search(r"\b(?:bildschirm|screen)\b", q, re.I)
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        return
    try:
        model = pick_model()
    except Exception as e:
        jarvis.log(f"Bildschirm: Ollama-Fehler: {e}")
        return
    if not model:
        jarvis.log("Bildschirm: Kein Bild-Modell installiert (gpt-oss kann keine Bilder). In CMD z.B.: "
                   "ollama pull qwen2.5vl:7b   (oder kleiner: ollama pull gemma3:4b)")
        f = getattr(jarvis, "say", None)
        if f:
            f("Dafür brauche ich ein Bild Modell. Der Befehl steht im Log.")
        return
    jarvis.busy = True
    try:
        jarvis.log(f"Bildschirm: Screenshot ({'Fenster' if window_only else 'ganzer Bildschirm'}), "
                   f"nur im Speicher. Modell: {model} ...")
        b64 = capture(jarvis, window_only)
        body = {"model": model, "stream": False, "keep_alive": "2m",
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": (q or "Was siehst du?") + project_text(jarvis, q),
                              "images": [b64]}],
                "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": 1500}}
        del b64
        req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode("utf-8"),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            ans = json.loads(r.read()).get("message", {}).get("content") or ""
        del body
        ans = re.sub(r"<think>.*?</think>", "", ans, flags=re.S).strip()
    except Exception as e:
        jarvis.log(f"Bildschirm-Fehler: {e}")
        return
    finally:
        jarvis.busy = False
    if not ans:
        jarvis.log("Bildschirm: Das Modell hat nichts geantwortet.")
        return
    jarvis.log("Bildschirm: " + ans)
    f = getattr(jarvis, "say", None)
    if f:
        f(ans)


def register(jarvis):
    jarvis.look_at_screen = lambda q: look(jarvis, q)
    jarvis.commands.insert(0, (re.compile(
        r"^(?!(?:öffne|öffnen|starte|start|wechsle|wechsel|gehe|fokussiere|suche|google)\b)"
        r"(?=.*\b(?:bildschirm|screenshot|screen)\b)(?P<q>.+)$", re.I), lambda j, m, t: look(j, t)))
    jarvis.commands.insert(0, (re.compile(
        r"^(?:schau|guck|sieh|seh)\w*\s+(?:dir\s+)?(?:mal\s+)?(?:das|dieses|mein|das\s+aktuelle)\s+fenster\b.*$",
        re.I), lambda j, m, t: look(j, t, True)))
    jarvis.commands.insert(0, (re.compile(r"^was\s+siehst\s+du\b.*$", re.I), lambda j, m, t: look(j, t)))
    jarvis.log('Bildschirm-Plugin bereit: "Jarvis schau auf den Bildschirm ..." (braucht ein Ollama-Bildmodell)')

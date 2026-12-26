import base64
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request

VISION_MODEL = ""
MAX_SEITE = 1568
OLLAMA = "http://localhost:11434"
VISION_KEEP_ALIVE = "1m"

VISION_SYSTEM = ("You are the eyes of a programming assistant that cannot see. Describe the screenshot "
                 "precisely for it: which applications/windows are open and which one is in front, then copy "
                 "ALL visible code, error messages, console output and important UI text WORD FOR WORD "
                 "(keep indentation and line breaks, include line numbers if shown). Do not interpret, do not "
                 "give advice, do not summarize code. Plain text, no markdown headings.")

AKTIV = True
_st = {"on": AKTIV, "btn": None}
_cache = {"model": None, "tried": False}
_think_ok = {"v": True}


def _get(path, body=None, timeout=10):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(OLLAMA + path, data=data,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def vision_model():
    names = [m["name"] for m in _get("/api/tags").get("models", [])]
    names = [n for n in names if "embed" not in n.lower()]
    if VISION_MODEL:
        for n in names:
            if n == VISION_MODEL or n.split(":")[0] == VISION_MODEL.split(":")[0]:
                return n
    pref = sorted(names, key=lambda n: (0 if "vl" in n.lower() else 1, n))
    for n in pref:
        try:
            caps = _get("/api/show", {"model": n}).get("capabilities") or []
        except Exception:
            continue
        if "vision" in caps:
            return n
    return None


def grab_screen(jarvis):
    from PIL import ImageGrab
    done = threading.Event()
    box = {}

    def _hide():
        try:
            jarvis.root.withdraw()
        finally:
            done.set()
    jarvis.root.after(0, _hide)
    done.wait(3)
    time.sleep(0.5)
    try:
        img = ImageGrab.grab()
    finally:
        jarvis.root.after(0, jarvis.root.deiconify)
    img = img.convert("RGB")
    if max(img.size) > MAX_SEITE:
        k = MAX_SEITE / max(img.size)
        img = img.resize((int(img.width * k), int(img.height * k)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    box["b"] = buf.getvalue()
    return box["b"]


def describe_image(model, jpeg, extra=""):
    body = {
        "model": model, "stream": False, "keep_alive": VISION_KEEP_ALIVE,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM},
            {"role": "user", "content": "Describe this screen." + (" Focus on: " + extra if extra else ""),
             "images": [base64.b64encode(jpeg).decode("ascii")]}],
        "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 3000},
    }
    if _think_ok["v"]:
        body["think"] = False
    try:
        msg = _get("/api/chat", body, timeout=300).get("message", {})
    except urllib.error.HTTPError:
        if "think" not in body:
            raise
        _think_ok["v"] = False
        body.pop("think")
        msg = _get("/api/chat", body, timeout=300).get("message", {})
    text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()
    return text


def screen_text(jarvis, extra=""):
    if not _st["on"]:
        jarvis.log('Dual-KI ist aus. Einschalten: Knopf "DUAL-KI" oder "Jarvis dual KI an".')
        _say(jarvis, "Die Dual KI ist aus.")
        return ""
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        return ""
    try:
        model = vision_model()
    except Exception as e:
        jarvis.log(f"Bildschirm: Modellliste nicht lesbar: {e}")
        return ""
    if not model:
        jarvis.log("Bildschirm: kein Modell mit Bild-Fähigkeit installiert. In CMD: ollama pull qwen3-vl:8b")
        _say(jarvis, "Mir fehlt ein Modell, das Bilder versteht.")
        return ""
    try:
        jpeg = grab_screen(jarvis)
    except ImportError:
        jarvis.log("Bildschirm: Pillow fehlt. In CMD: pip install pillow")
        return ""
    except Exception as e:
        jarvis.log(f"Bildschirm: Screenshot fehlgeschlagen: {e}")
        return ""
    jarvis.log(f"Bildschirm: {model} liest den Bildschirm ...")
    try:
        text = describe_image(model, jpeg, extra)
    except Exception as e:
        jarvis.log(f"Bildschirm: Vision-Fehler: {e}")
        return ""
    finally:
        jpeg = None
    if not text:
        jarvis.log("Bildschirm: das Vision-Modell hat nichts geliefert.")
    return text


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def _antwort(jarvis, text, schreibe_code):
    desc = screen_text(jarvis, "code and error messages" if schreibe_code else "")
    if not desc:
        return
    jarvis.log("Bildschirm gelesen (" + str(len(desc)) + " Zeichen). Haupt-Modell denkt nach ...")
    system = ("You are a programming assistant. You cannot see the screen yourself; a vision model "
              "transcribed it for you (it may contain small OCR mistakes). Answer the user's request "
              "based on that. Answer in German, short and concrete. If you write code, give ONE complete "
              "code block.")
    user = f"Screen transcription:\n{desc[:7000]}\n\nUser request (spoken, may have typos): {text}"
    jarvis.busy = True
    try:
        ans = jarvis._ollama(system, user).strip()
    except Exception as e:
        jarvis.log(f"Ollama-Fehler: {e}")
        return
    finally:
        jarvis.busy = False
    if not ans:
        jarvis.log("Bildschirm: keine Antwort vom Haupt-Modell.")
        return
    jarvis.log(ans[:700] + (" ..." if len(ans) > 700 else ""))
    m = re.search(r"```[\w+#-]*[ \t]*\n(.*?)```", ans, re.S)
    if m:
        try:
            import pyperclip
            pyperclip.copy(m.group(1))
            jarvis.log("-> Code ist in der Zwischenablage ('Jarvis einfügen').")
        except Exception:
            pass
        _say(jarvis, re.sub(r"```.*?```", " ", ans, flags=re.S) + " Der Code ist in der Zwischenablage.")
    else:
        _say(jarvis, ans)


def _set_on(jarvis, on):
    _st["on"] = on
    btn = _st["btn"]
    if btn is not None:
        jarvis.root.after(0, lambda: btn.configure(text="DUAL-KI: AN" if on else "DUAL-KI: AUS"))
    jarvis.log("Dual-KI " + ("an (Bildschirm wird mit Vision-Modell gelesen)." if on else "aus."))
    _say(jarvis, "Dual KI ist " + ("an." if on else "aus."))


def _add_button(jarvis):
    from tkinter import ttk
    btn = ttk.Button(jarvis.btn.master, text="DUAL-KI: AN" if _st["on"] else "DUAL-KI: AUS",
                     command=lambda: _set_on(jarvis, not _st["on"]))
    btn.pack(side="right")
    _st["btn"] = btn


CODE_RX = re.compile(r"\b(?:code|skript|script|fehler|error|exception|fix\w*|repar\w*|lies|les\w*)\b", re.I)


def _cmd(jarvis, m, text):
    threading.Thread(target=_antwort, args=(jarvis, text, bool(CODE_RX.search(text))), daemon=True).start()


def register(jarvis):
    try:
        _add_button(jarvis)
    except Exception as e:
        jarvis.log(f"Dual-KI: Knopf konnte nicht angelegt werden ({e})")
    jarvis.commands.insert(0, (re.compile(
        r"^(?:schalte?\s+)?(?:die\s+)?dual\s?-?\s?(?:ki|k\.i\.|ai)\s+(?P<s>an|aus|ein)\b", re.I),
        lambda j, m, t: _set_on(j, m.group("s") in ("an", "ein"))))
    jarvis.dual_ki_on = lambda: _st["on"]
    jarvis.screen_text = lambda extra="": screen_text(jarvis, extra)
    jarvis.commands.insert(0, (re.compile(
        r"^(?!(?:öffne|öffnen|starte|start|wechsle|wechsel|gehe|fokussiere|suche|google|mach auf)\b)"
        r"(?!.*\b(?:unity|uniti|junity)\b)"
        r"(?=.*\b(?:bildschirm|screen\w*|screenshot|monitor)\b).+$", re.I), _cmd))
    jarvis.log('Bildschirm-Plugin bereit: "Jarvis was siehst du auf dem Bildschirm" '
               "(braucht: ollama pull qwen3-vl:8b)")
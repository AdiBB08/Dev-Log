import datetime
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

import pyautogui
import pyperclip

try:
    import pygetwindow as gw
except Exception:
    gw = None

AUTO_ERSETZEN = True
MAX_ZEICHEN = 45000
BACKUP_DIR = os.path.join(os.path.expanduser("~"), "Documents", "JarvisBackup")
OLLAMA_API = "http://localhost:11434/api/chat"
EDITOREN = ["visual studio code", "visual studio", "notepad++", "pycharm", "intellij", "sublime",
            "rider", "cursor", "windsurf", "atom", "thonny", "idle", "spyder", "android studio",
            "eclipse", "vim", "geany", "editor"]
LANGS = {".cs": "C#", ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".java": "Java",
         ".cpp": "C++", ".c": "C", ".h": "C/C++ header", ".html": "HTML", ".css": "CSS", ".json": "JSON",
         ".gd": "GDScript", ".lua": "Lua", ".rs": "Rust", ".go": "Go", ".php": "PHP", ".kt": "Kotlin"}
PLATZHALTER = re.compile(
    r"(?:\.\.\.|…)\s*(?:rest|restlich|der rest|übrig|unverändert|bleibt|wie gehabt|existing|unchanged)"
    r"|(?:rest|remaining|existing|unchanged|previous)\s+(?:of\s+)?(?:the\s+)?(?:code|methods?|class|file)"
    r"|(?://|#)\s*(?:\.\.\.|…)\s*$|(?://|#)\s*(?:unchanged|existing code|rest of)", re.I | re.M)

SYSTEM = ("You are an expert programmer editing the user's open source file. You receive the COMPLETE file "
          "and a change request (spoken, may contain typos). Apply the request. Rules: return the COMPLETE "
          "updated file in ONE code block, from the first to the last line - never shortened, never with "
          "placeholders like '... rest unchanged'. Keep everything that was not asked to change: names, "
          "style, comments, structure. Do not rename things without being asked. After the code block write "
          "one or two short German sentences about what you changed.")

_lock = threading.Lock()


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def finde_editor():
    if gw is None:
        return None
    try:
        for w in gw.getAllWindows():
            t = (w.title or "").lower()
            if t and any(e in t for e in EDITOREN):
                return w
    except Exception:
        pass
    return None


def fokus(jarvis, w):
    try:
        if w.isMinimized:
            w.restore()
        w.activate()
    except Exception:
        pyautogui.press("alt")
        try:
            w.activate()
        except Exception as e:
            jarvis.log(f"Code: Fenster konnte nicht nach vorn geholt werden: {e}")
            return False
    time.sleep(0.8)
    return True


def alles_kopieren():
    pyperclip.copy("")
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.15)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.4)
    return pyperclip.paste()


def _norm(s):
    return s.replace("\r\n", "\n").strip()


def code_block(ans):
    m = re.search(r"```[\w+#.-]*[ \t]*\n(.*?)```", ans, re.S)
    if not m:
        m = re.search(r"```[\w+#.-]*[ \t]*\n(.*)$", ans, re.S)
    return m.group(1).strip("\n") if m else ""


def frage_modell(jarvis, user, laenge):
    model = jarvis._ollama_model()
    ctx = min(32768, max(8192, int(laenge / 2.5) * 2 + 4096))
    body = {"model": model, "stream": False, "keep_alive": "3m",
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "options": {"temperature": 0.1, "num_ctx": ctx,
                        "num_predict": min(16384, max(4096, int(laenge / 2.5) + 2048))}}
    if model.lower().startswith("gpt-oss"):
        body["think"] = "low"
    else:
        body["think"] = False
    for _ in range(2):
        req = urllib.request.Request(OLLAMA_API, data=json.dumps(body).encode("utf-8"),
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.loads(r.read())
            break
        except urllib.error.HTTPError:
            if "think" not in body or model.lower().startswith("gpt-oss"):
                raise
            body.pop("think")
    text = re.sub(r"<think>.*?</think>", "", d.get("message", {}).get("content") or "", flags=re.S)
    return text.strip(), d.get("done_reason") == "length"


def sichern(fname, code):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "_", fname) or "datei"
    path = os.path.join(BACKUP_DIR, datetime.datetime.now().strftime("%Y%m%d_%H%M%S_") + safe)
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    return path


def bearbeiten(jarvis, wunsch):
    if not _lock.acquire(blocking=False):
        jarvis.log("Code: es läuft schon eine Bearbeitung.")
        return
    old_clip = ""
    try:
        w = finde_editor()
        if w is None:
            jarvis.log("Code: kein offenes Code-Fenster gefunden (VS Code, Visual Studio, Notepad++ ...).")
            _say(jarvis, "Ich sehe kein offenes Code Fenster.")
            return
        title = w.title
        if not (jarvis._ollama_up() or jarvis.start_ollama()):
            return
        old_clip = pyperclip.paste()
        jarvis.log(f"Code: lese die ganze Datei aus '{title[:60]}' ...")
        if not fokus(jarvis, w):
            return
        code = alles_kopieren()
        if not code.strip():
            pyperclip.copy(old_clip)
            jarvis.log("Code: nichts kopiert. Cursor in den Text-Editor setzen und nochmal versuchen.")
            _say(jarvis, "Ich konnte den Code nicht lesen.")
            return
        if len(code) > MAX_ZEICHEN:
            pyautogui.press("left")
            pyperclip.copy(old_clip)
            jarvis.log(f"Code: Datei zu lang für das lokale Modell ({len(code)} Zeichen, max. {MAX_ZEICHEN}).")
            _say(jarvis, "Die Datei ist zu lang.")
            return
        pyautogui.press("left")

        fname = title.split(" - ")[0].strip("● *").strip() or "Datei"
        lang = LANGS.get(os.path.splitext(fname)[1].lower(), "")
        zeilen = code.count("\n") + 1
        jarvis.log(f"Code: {zeilen} Zeilen gelesen. Haupt-Modell bearbeitet ...")
        jarvis.busy = True
        try:
            ans, abgeschnitten = frage_modell(
                jarvis, f"File: {fname}" + (f" ({lang})" if lang else "") + f"\n```\n{code}\n```\n\n"
                        f"Change request: {wunsch}", len(code))
        except Exception as e:
            pyperclip.copy(old_clip)
            jarvis.log(f"Code: Ollama-Fehler: {e}")
            return
        finally:
            jarvis.busy = False

        neu = code_block(ans)
        erkl = re.sub(r"```.*?```", "", ans, flags=re.S).strip()
        if not neu:
            pyperclip.copy(old_clip)
            jarvis.log("Code: das Modell hat keinen Code geliefert.")
            _say(jarvis, "Ich habe keinen Code bekommen.")
            return
        if _norm(neu) == _norm(code):
            pyperclip.copy(old_clip)
            jarvis.log("Code: " + (erkl or "Keine Änderung nötig."))
            _say(jarvis, erkl or "Ich habe nichts geändert.")
            return

        grund = ""
        if abgeschnitten:
            grund = "Die Antwort wurde abgeschnitten (Datei zu groß für ein Mal)."
        elif PLATZHALTER.search(neu) and not PLATZHALTER.search(code):
            grund = "Der neue Code enthält Platzhalter statt der ganzen Datei."
        elif len(neu) < len(code) * 0.5 and not re.search(r"\b(kürz\w*|entfern\w*|lösch\w*|reduzier\w*)", wunsch, re.I):
            grund = "Der neue Code ist viel kürzer als das Original."
        if grund or not AUTO_ERSETZEN:
            pyperclip.copy(neu.rstrip() + "\n")
            jarvis.log("Code: " + (grund + " " if grund else "") + "Nicht ersetzt. Der neue Code liegt in der "
                       "Zwischenablage ('Jarvis einfügen' ersetzt, vorher Strg+A im Editor). " + erkl[:300])
            _say(jarvis, (grund + " " if grund else "") + "Der neue Code ist in der Zwischenablage.")
            return

        if gw is not None:
            try:
                aktiv = gw.getActiveWindow()
                if aktiv is None or aktiv.title != title:
                    fokus(jarvis, w)
            except Exception:
                pass
        if _norm(alles_kopieren()) != _norm(code):
            pyautogui.press("left")
            pyperclip.copy(neu.rstrip() + "\n")
            jarvis.log("Code: Die Datei wurde währenddessen geändert, deshalb nicht ersetzt. "
                       "Der neue Code liegt in der Zwischenablage.")
            _say(jarvis, "Du hast den Code währenddessen geändert. Der neue Code ist in der Zwischenablage.")
            return
        try:
            sicher = sichern(fname, code)
        except OSError as e:
            sicher = None
            jarvis.log(f"Code: Sicherung fehlgeschlagen ({e}), ersetze trotzdem (Strg+Z geht).")
        pyperclip.copy(neu.rstrip() + "\n")
        time.sleep(0.1)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.4)
        pyperclip.copy(old_clip)
        jarvis.log(f"Code: {fname} bearbeitet (Strg+Z im Editor macht es rückgängig"
                   + (f"; Sicherung: {sicher}" if sicher else "") + "). " + erkl[:300])
        jarvis.notify("Dein Programm wurde bearbeitet.\nStrg+Z im Editor macht es rückgängig.")
        _say(jarvis, erkl or "Ich habe das Programm bearbeitet.")
    except Exception as e:
        jarvis.log(f"Code-Fehler: {e}")
    finally:
        _lock.release()


def _cmd(jarvis, m, text):
    threading.Thread(target=bearbeiten, args=(jarvis, text), daemon=True).start()


def register(jarvis):
    nomen = r"(?:programm\w*|projekt\w*|code\w*|quellcode|datei\w*|skript\w*|script\w*)"
    jarvis.commands.insert(0, (re.compile(
        r"^(?!.*\b(?:unity|uniti|junity|modell\w*|3\s?d)\b)"
        r"(?:bearbeit\w*|änder\w*|veränder\w*|erweiter\w*|verbesser\w*|überarbeit\w*|aktualisier\w*|"
        r"optimier\w*|ergänz\w*|füg\w*|bau\w*|pass\w*|refactor\w*|kommentier\w*)\b"
        r".*?\b(?:mein\w*|das|dieses|diesen|den|dem|im|am|offene\w*|aktuelle\w*|geöffnete\w*)\s+"
        r"(?:offene\w*\s+|aktuelle\w*\s+|geöffnete\w*\s+)?" + nomen + r"\b.*$", re.I), _cmd))
    jarvis.log('Code-Plugin bereit: "Jarvis bearbeite mein Programm: ..." (liest die ganze Datei aus dem Editor)')

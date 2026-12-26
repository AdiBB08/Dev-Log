import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from tkinter import messagebox

SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
API = "http://localhost:11434"
MODELL = ""
STUFEN = [(24, "gpt-oss:20b", 14), (12, "qwen3:8b", 5.5), (0, "qwen3:4b", 2.6)]
AUTO_FRAGEN = True

_lock = threading.Lock()


def ram_gb():
    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                    ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                    ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong),
                    ("ev", ctypes.c_ulonglong)]
    try:
        s = MS()
        s.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return s.total / 1024 ** 3
    except Exception:
        return 16.0


def wahl():
    if MODELL:
        return MODELL, 10
    r = ram_gb()
    for need, name, gb in STUFEN:
        if r >= need:
            return name, gb
    return STUFEN[-1][1], STUFEN[-1][2]


def app_exe():
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama app.exe")


def installiert():
    return os.path.exists(app_exe()) or shutil.which("ollama") is not None or server_up()


def server_up():
    try:
        urllib.request.urlopen(API + "/api/tags", timeout=1).close()
        return True
    except Exception:
        return False


def modelle():
    with urllib.request.urlopen(API + "/api/tags", timeout=5) as r:
        names = [m["name"] for m in json.loads(r.read()).get("models", [])]
    return [n for n in names if "embed" not in n.lower()]


def ja_nein(jarvis, titel, text):
    ans = {}
    ev = threading.Event()

    def _ask():
        try:
            jarvis.root.attributes("-topmost", False)
            ans["v"] = messagebox.askyesno(titel, text, parent=jarvis.root)
            jarvis.root.attributes("-topmost", True)
        finally:
            ev.set()
    jarvis.root.after(0, _ask)
    ev.wait()
    return ans.get("v", False)


def sag(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def lade_datei(jarvis, url, ziel):
    req = urllib.request.Request(url, headers={"User-Agent": "Jarvis"})
    with urllib.request.urlopen(req, timeout=60) as r, open(ziel, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, -10
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total:
                p = got * 100 // total
                if p >= last + 10:
                    last = p
                    jarvis.log(f"Ollama-Setup: Download {p}% ...")


def installiere_ollama(jarvis):
    ziel = os.path.join(tempfile.gettempdir(), "OllamaSetup.exe")
    jarvis.log("Ollama-Setup: lade OllamaSetup.exe (ca. 1 GB) ...")
    try:
        lade_datei(jarvis, SETUP_URL, ziel)
    except Exception as e:
        jarvis.log(f"Ollama-Setup: Download fehlgeschlagen: {e}")
        return False
    jarvis.log("Ollama-Setup: installiere (still, dauert 1-2 Minuten) ...")
    try:
        subprocess.run([ziel, "/SILENT", "/NORESTART"], timeout=900)
    except Exception as e:
        jarvis.log(f"Ollama-Setup: Installation fehlgeschlagen: {e}")
        return False
    finally:
        try:
            os.remove(ziel)
        except OSError:
            pass
    if not os.path.exists(app_exe()) and not shutil.which("ollama"):
        jarvis.log("Ollama-Setup: Nach der Installation wurde Ollama nicht gefunden. "
                   "Bitte von ollama.com manuell installieren.")
        return False
    jarvis.log("Ollama-Setup: Ollama ist installiert.")
    return True


def lade_modell(jarvis, name):
    jarvis.log(f"Ollama-Setup: lade Modell {name} ...")
    last, fehler = -5, ""
    for versuch in range(3):
        try:
            req = urllib.request.Request(
                API + "/api/pull", data=json.dumps({"model": name, "stream": True}).encode("utf-8"),
                headers={"content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                for line in r:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    if d.get("total") and d.get("completed") is not None:
                        p = d["completed"] * 100 // d["total"]
                        if p >= last + 5:
                            last = p
                            jarvis.log(f"Ollama-Setup: {name} {p}% "
                                       f"({d['completed'] / 1024 ** 3:.1f} von {d['total'] / 1024 ** 3:.1f} GB)")
                    if d.get("status") == "success":
                        jarvis.log(f"Ollama-Setup: Modell {name} ist bereit.")
                        return True
        except Exception as e:
            fehler = str(e)
            jarvis.log(f"Ollama-Setup: Unterbrochen ({fehler[:80]}), versuche fortzusetzen ...")
            time.sleep(5)
    jarvis.log(f"Ollama-Setup: Modell konnte nicht geladen werden. Manuell: ollama pull {name}")
    return False


def einrichten(jarvis, ausfuehrlich=False):
    if not _lock.acquire(blocking=False):
        jarvis.log("Ollama-Setup läuft bereits.")
        return
    try:
        name, gb = wahl()
        frei = shutil.disk_usage(os.path.expanduser("~")).free / 1024 ** 3

        if not installiert():
            if not ja_nein(jarvis, "Jarvis – Ollama fehlt",
                           "Jarvis braucht Ollama (kostenlose lokale KI), es ist aber nicht installiert.\n\n"
                           "Soll Jarvis es jetzt herunterladen (ca. 1 GB) und installieren?\n"
                           "Danach wird noch ein Sprachmodell geladen."):
                jarvis.log('Ollama-Setup: abgebrochen. Später: "Jarvis richte Ollama ein".')
                return
            if not installiere_ollama(jarvis):
                return

        if not server_up():
            if not jarvis.start_ollama():
                return

        try:
            vorhanden = modelle()
        except Exception as e:
            jarvis.log(f"Ollama-Setup: Modellliste nicht lesbar: {e}")
            return
        if vorhanden:
            if ausfuehrlich:
                jarvis.log("Ollama-Setup: alles da. Modelle: " + ", ".join(vorhanden))
                sag(jarvis, "Ollama ist eingerichtet.")
            return

        if frei < gb + 2:
            jarvis.log(f"Ollama-Setup: zu wenig Speicherplatz ({frei:.0f} GB frei, nötig ca. {gb + 2:.0f} GB).")
            sag(jarvis, "Für das Sprachmodell ist zu wenig Speicherplatz frei.")
            return
        if not ja_nein(jarvis, "Jarvis – Sprachmodell laden",
                       f"Es ist noch kein Sprachmodell installiert.\n\n"
                       f"Passend zu deinem PC ({ram_gb():.0f} GB RAM): {name} (ca. {gb} GB Download).\n"
                       f"Das kann je nach Internet eine Weile dauern, Jarvis läuft währenddessen weiter.\n\n"
                       f"Jetzt laden?"):
            jarvis.log('Ollama-Setup: Modell nicht geladen. Später: "Jarvis richte Ollama ein".')
            return
        if lade_modell(jarvis, name):
            sag(jarvis, "Die lokale KI ist jetzt eingerichtet.")
            jarvis.notify(f"Ollama und das Modell {name} sind bereit.")
    except Exception as e:
        jarvis.log(f"Ollama-Setup Fehler: {e}")
    finally:
        _lock.release()


def start(jarvis, ausfuehrlich=False):
    threading.Thread(target=einrichten, args=(jarvis, ausfuehrlich), daemon=True).start()


def register(jarvis):
    jarvis.add_command(
        r"^(?:richte?|installier\w*|setz\w*)\s+(?:\w+\s+)?(?:ollama|olama|ollamma|die\s+ki)\b.*$",
        lambda j, m, t: start(j, True))
    if AUTO_FRAGEN:
        jarvis.root.after(2500, lambda: start(jarvis))
    jarvis.log('Ollama-Setup-Plugin bereit (prüft beim Start, ob Ollama und ein Modell da sind).')

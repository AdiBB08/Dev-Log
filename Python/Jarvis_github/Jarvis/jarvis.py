
import os
import sys
import re
import json
import math
import difflib
import urllib.request
import queue
import subprocess
import threading
import time
import webbrowser
from urllib.parse import quote_plus
import tkinter as tk
from tkinter import ttk

import numpy as np
import sounddevice as sd
import speech_recognition as sr
import pyautogui
import pyperclip

try:
    import pygetwindow as gw
except Exception:
    gw = None

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    import asyncio, base64, io, socket, struct, ctypes, datetime, glob, shutil, tempfile, uuid, urllib.error
    import tkinter.messagebox
    import PIL.ImageGrab, PIL.Image
    import edge_tts


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


SAMPLE_RATE = 16000
BLOCK = 1600
SILENCE_BLOCKS = 18
MAX_BLOCKS = 150
LANG = "de-DE"
WAKE_WORD = "jarvis"
MODEL = "claude-haiku-5-5"
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_MODEL = "qwen3-coder:30b"
OLLAMA_KEEP_ALIVE = "2m"
OLLAMA_ALIASES = {"ollama", "olama", "ollamma", "lokal", "lokale", "olaf", "olaman"}
OPEN_ALIASES = {"model": "modrinth", "models": "modrinth", "modrin": "modrinth",
                "mod rinth": "modrinth", "modrinz": "modrinth", "modernes": "modrinth",
                "modrinth app": "modrinth", "mod wings": "modrinth", "mod wing": "modrinth",
                "modwings": "modrinth", "mod rings": "modrinth", "mod ringes": "modrinth",
                "model wings": "modrinth", "mod rinz": "modrinth", "motrip": "modrinth",
                "modell": "modrinth", "modells": "modrinth", "modelle": "modrinth",
                "modelles": "modrinth", "modrith": "modrinth", "modrint": "modrinth",
                "modrinz": "modrinth", "mod rin": "modrinth", "moderns": "modrinth"}
CLAUDE_ALIASES = {"claude", "klaus", "lord", "claud", "klaut", "clod", "cloud",
                  "clown", "glaube", "claudia", "clau", "plot", "clot"}
AI_SYSTEM = """Du bist der Befehls-Interpreter eines Sprachassistenten auf einem Windows-PC.
Du bekommst ein oft fehlerhaftes Spracherkennungs-Transkript (Deutsch, mit englischen Wörtern,
die schlecht erkannt werden). Erschließe die Absicht und antworte NUR mit einem JSON-Objekt:
{"action": "...", "arg": "..."}
Erlaubte actions:
- open_app: arg = Programmname (z.B. "Chrome", "Visual Studio Code")
- open_website: arg = Domain oder URL
- ask_claude: arg = sauber formulierte Frage/Aufgabe an Claude (korrigiere Hörfehler, schreibe
  Fachbegriffe wie Python, Tetris, JavaScript richtig, formuliere als klare Anweisung)
- type_text: arg = Text, der ins aktive Fenster getippt werden soll
- focus_window: arg = Fenstername
- key: arg = einer von: enter, einfügen, kopieren, alles markieren, speichern, rückgängig,
  neuer tab, tab schließen, fenster schließen, desktop, ausführen
- search: arg = Suchbegriff
- none: arg = "" (wenn der Wunsch unklar ist)
Kein Text außerhalb des JSON."""
WAKE_ALIASES = {"jarvis", "service", "jarvi", "tarvis", "dschawis", "charvis",
                "jarwis", "harvis", "davis", "javis", "jervis", "jarfis"}
FIXES = [
    (r"\b(lord|lort|claud|klaut|clod|claut|klaud)\b", "Claude"),
    (r"\b(peißen|peisen|paiten|payton|peißon|pythen|paison)\b", "Python"),
    (r"\b(visual studio kot|vis kot)\b", "visual studio code"),
]

pyautogui.PAUSE = 0.05

BG = "#030d14"
PANEL = "#071a26"
CYAN = "#00e5ff"
CYAN_DIM = "#0e6a7d"
AMBER = "#ffb300"
TEXT = "#bff6ff"
FONT = "Consolas"


def _blend(a, b, t):
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(ca, cb))

APPS = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "editor": "notepad",
    "notepad": "notepad",
    "rechner": "calc",
    "taschenrechner": "calc",
    "explorer": "explorer",
    "datei explorer": "explorer",
    "einstellungen": "ms-settings:",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "terminal": "wt",
    "cmd": "cmd",
    "powershell": "powershell",
    "visual studio code": "code",
    "vs code": "code",
    "vscode": "code",
    "visual studio": "devenv",
    "spotify": "spotify",
    "discord": "discord",
    "steam": "steam",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "outlook": "outlook",
}

WEBSITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai/new",
}

KEYS = {
    "enter": ["enter"],
    "bestätigen": ["enter"],
    "einfügen": ["ctrl", "v"],
    "füge ein": ["ctrl", "v"],
    "kopieren": ["ctrl", "c"],
    "kopiere": ["ctrl", "c"],
    "alles markieren": ["ctrl", "a"],
    "speichern": ["ctrl", "s"],
    "rückgängig": ["ctrl", "z"],
    "neuer tab": ["ctrl", "t"],
    "tab schließen": ["ctrl", "w"],
    "fenster schließen": ["alt", "f4"],
    "desktop": ["win", "d"],
    "ausführen": ["f5"],
    "starten": ["f5"],
}


class Jarvis:
    def __init__(self, root):
        self.root = root
        root.title("J.A.R.V.I.S.")
        root.geometry("560x720")
        root.minsize(460, 600)
        root.configure(bg=BG)
        root.attributes("-topmost", True)

        self.audio_q = queue.Queue()
        self.stream = None
        self.running = False
        self.commands = []
        self.busy = False
        self._lvl = 0.0
        self._level = 0.0
        self._angle = 0.0
        self.recognizer = sr.Recognizer()
        self.devices = self._list_inputs()
        self._style()

        frm = ttk.Frame(root, padding=12)
        frm.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(frm, height=230, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="x", pady=(0, 6))
        self.root.after(100, self._animate)

        ttk.Label(frm, text="MIKROFON").pack(anchor="w")
        self.mic_var = tk.StringVar()
        self.combo = ttk.Combobox(
            frm, textvariable=self.mic_var, state="readonly",
            values=[d[1] for d in self.devices],
        )
        self.combo.pack(fill="x", pady=(0, 8))
        if self.devices:
            default_in = sd.default.device[0]
            idx = 0
            for i, (dev_id, _) in enumerate(self.devices):
                if dev_id == default_in:
                    idx = i
            self.combo.current(idx)

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(0, 8))
        self.btn = ttk.Button(row, text="START", command=self.toggle)
        self.btn.pack(side="left")
        self.wake_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row, text=f'Nur auf "{WAKE_WORD}" reagieren', variable=self.wake_var
        ).pack(side="left", padx=10)
        self.ai_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="KI-Hilfe", variable=self.ai_var).pack(side="left")
        self._warned_key = False

        self.log_box = tk.Text(
            frm, height=10, state="disabled", wrap="word", bg=PANEL, fg=TEXT,
            font=(FONT, 10), relief="flat", padx=8, pady=6, insertbackground=CYAN,
            highlightthickness=1, highlightbackground=CYAN_DIM, highlightcolor=CYAN,
            selectbackground=CYAN_DIM,
        )
        self.log_box.pack(fill="both", expand=True)

        self.entry = ttk.Entry(frm)
        self.entry.pack(fill="x", pady=(8, 0), ipady=3)
        self.entry.bind("<Return>", self._text_command)
        ttk.Label(frm, text="Befehl auch tippbar + Enter", foreground=CYAN_DIM).pack(anchor="w")

        self.log("Bereit. Mikrofon wählen und auf Start drücken.")
        self.log('Beispiele: "Jarvis öffne Chrome", "Jarvis frag Ollama schreibe '
                 'ein Python Skript", "Jarvis wechsle zu Visual Studio", "Jarvis einfügen"')
        load_plugins(self)

    def _style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=(FONT, 10),
                    bordercolor=CYAN_DIM, lightcolor=BG, darkcolor=BG, focuscolor=BG)
        s.configure("TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=CYAN, font=(FONT, 9, "bold"))
        s.configure("TButton", background=PANEL, foreground=CYAN, bordercolor=CYAN,
                    font=(FONT, 10, "bold"), padding=(14, 6))
        s.map("TButton", background=[("active", "#0b3a4a")], foreground=[("active", "white")])
        s.configure("TCheckbutton", background=BG, foreground=TEXT)
        s.map("TCheckbutton", background=[("active", BG)],
              indicatorcolor=[("selected", CYAN), ("!selected", PANEL)],
              foreground=[("active", "white")])
        s.configure("TEntry", fieldbackground=PANEL, foreground=TEXT, insertcolor=CYAN,
                    bordercolor=CYAN_DIM)
        s.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT,
                    arrowcolor=CYAN, bordercolor=CYAN_DIM)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL)],
              foreground=[("readonly", TEXT)], background=[("active", PANEL)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", CYAN_DIM)
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))

    def _state(self):
        if self.busy:
            return "thinking"
        return "listening" if self.running else "idle"

    def _animate(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        st = self._state()
        if w < 60:
            self.root.after(150, self._animate)
            return
        speed = {"idle": 0.8, "listening": 2.0, "thinking": 7.0}[st]
        color = {"idle": CYAN_DIM, "listening": CYAN, "thinking": AMBER}[st]
        label = {"idle": "STANDBY", "listening": "ICH HÖRE ZU", "thinking": "DENKE NACH"}[st]
        self._angle = (self._angle + speed) % 360
        self._level = self._level * 0.8 + self._lvl * 0.2

        cx, cy = w // 2, h // 2
        r = 70 + self._level * 16
        c.delete("all")

        for i in range(5):
            rr = r + (5 - i) * 3
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr,
                          outline=_blend(BG, color, (i + 1) / 12), width=3)
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=2)

        r2 = r - 14
        for k in range(3):
            c.create_arc(cx - r2, cy - r2, cx + r2, cy + r2, start=self._angle + k * 120,
                         extent=70, style="arc", outline=color, width=5)
        r3 = r - 30
        for k in range(2):
            c.create_arc(cx - r3, cy - r3, cx + r3, cy + r3, start=-self._angle * 1.5 + k * 180,
                         extent=100, style="arc", outline=_blend(BG, color, 0.7), width=2)
        r4 = r - 44
        c.create_oval(cx - r4, cy - r4, cx + r4, cy + r4,
                      outline=_blend(BG, color, 0.5), dash=(3, 5))

        for k in range(36):
            a = math.radians(k * 10 + self._angle * 0.3)
            r_in, r_out = r + 9, r + (17 if k % 3 == 0 else 12)
            c.create_line(cx + r_in * math.cos(a), cy + r_in * math.sin(a),
                          cx + r_out * math.cos(a), cy + r_out * math.sin(a),
                          fill=_blend(BG, color, 0.6))

        c.create_text(cx, cy - 6, text="J.A.R.V.I.S.", fill=color, font=(FONT, 14, "bold"))
        c.create_text(cx, cy + 14, text=label, fill=_blend(BG, color, 0.8), font=(FONT, 8))

        self.root.after(40 if st != "idle" else 70, self._animate)

    def add_command(self, pattern, fn):
        self.commands.append((re.compile(pattern, re.IGNORECASE), fn))

    def log(self, msg):
        def _do():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", msg + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.root.after(0, _do)

    def _list_inputs(self):
        out = []
        try:
            apis = sd.query_hostapis()
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0:
                    api = apis[d["hostapi"]]["name"]
                    out.append((i, f"{d['name']}  [{api}]"))
        except Exception as e:
            print("Audio-Fehler:", e)
        return out

    def toggle(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        if not self.devices:
            self.log("Kein Mikrofon gefunden.")
            return
        dev_id = self.devices[self.combo.current()][0]
        try:
            self.stream = sd.InputStream(
                device=dev_id, channels=1, samplerate=SAMPLE_RATE,
                blocksize=BLOCK, dtype="int16", callback=self._on_audio,
            )
            self.stream.start()
        except Exception as e:
            self.log(f"Mikrofon konnte nicht gestartet werden: {e}")
            return
        self.running = True
        self.btn.configure(text="STOPP")
        self.combo.configure(state="disabled")
        threading.Thread(target=self._listen_loop, daemon=True).start()
        self.log("Höre zu ...")

    def stop(self):
        self.running = False
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        self.btn.configure(text="START")
        self._lvl = 0.0
        self.combo.configure(state="readonly")
        self.log("Gestoppt.")

    def _on_audio(self, indata, frames, t, status):
        if self.running:
            self.audio_q.put(indata.copy())

    def _rms(self, block):
        return float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))

    def _listen_loop(self):
        ambient = []
        for _ in range(5):
            try:
                ambient.append(self._rms(self.audio_q.get(timeout=1)))
            except queue.Empty:
                pass
        base = np.mean(ambient) if ambient else 100
        threshold = max(base * 3, 300)

        preroll, chunks = [], []
        speaking, silence = False, 0

        while self.running:
            try:
                block = self.audio_q.get(timeout=0.5)
            except queue.Empty:
                continue
            rms = self._rms(block)
            self._lvl = min(1.0, rms / 4000.0)
            loud = rms > threshold
            if not speaking:
                preroll.append(block)
                preroll = preroll[-3:]
                if loud:
                    speaking = True
                    chunks = list(preroll)
                    silence = 0
            else:
                chunks.append(block)
                silence = 0 if loud else silence + 1
                if silence >= SILENCE_BLOCKS or len(chunks) >= MAX_BLOCKS:
                    audio = np.concatenate(chunks).tobytes()
                    speaking, chunks, preroll = False, [], []
                    threading.Thread(
                        target=self._recognize, args=(audio,), daemon=True
                    ).start()

    def _recognize(self, raw):
        try:
            data = sr.AudioData(raw, SAMPLE_RATE, 2)
            res = self.recognizer.recognize_google(data, language=LANG, show_all=True)
            alts = [a["transcript"] for a in res.get("alternative", [])] if res else []
            if not alts:
                return
            text = alts[0]
            for a in alts:
                if any(self._is_wake(tok) for tok in a.split()[:3]):
                    text = a
                    break
        except sr.UnknownValueError:
            return
        except Exception as e:
            self.log(f"Erkennungsfehler: {e}")
            return
        self.log(f"> {text}")
        self.handle(text)

    def _text_command(self, _evt):
        text = self.entry.get().strip()
        self.entry.delete(0, "end")
        if text:
            self.log(f"> {text}")
            threading.Thread(target=self.handle, args=(text, True), daemon=True).start()

    def handle(self, text, force=False):
        clean = text.strip()
        for pattern, repl in FIXES:
            clean = re.sub(pattern, repl, clean, flags=re.IGNORECASE)

        tokens = clean.split()
        idx = None
        for i, tok in enumerate(tokens[:3]):
            if self._is_wake(tok):
                idx = i
                break
        if idx is not None:
            clean = " ".join(tokens[idx + 1:])
        elif self.wake_var.get() and not force:
            return
        clean = clean.strip(" ,.!?:;")
        t = clean.lower()
        if not t:
            self.log("Ja?")
            return

        orig = clean
        filler = (r"^(?:(?:kannst|könntest|könnt|würdest) du|ich (?:will|möchte|brauche|hätte gern)"
                  r"|ich meine|ähm|äh|also|ja|vielleicht|einfach"
                  r"|mach(?:e)?|bitte|mir|mal|doch|eben)\b[ ,]*")
        while re.match(filler, clean, flags=re.IGNORECASE):
            clean = re.sub(filler, "", clean, count=1, flags=re.IGNORECASE)
        clean = re.sub(r"[ ,]*\b(bitte|mal)$", "", clean, flags=re.IGNORECASE).strip(" ,.!?:;")
        t = clean.lower()
        if not t:
            self.log("Ja?")
            return

        try:
            for rx, fn in self.commands:
                pm = rx.match(t)
                if pm:
                    fn(self, pm, clean)
                    return

            m = re.match(r"^(frag|fragt|frage|fragen|sag|sage|ask)\s+(\w+)\b[ ,:]*", t)
            if m and (m.group(2) in OLLAMA_ALIASES or m.group(2) in CLAUDE_ALIASES):
                self.ask_local(clean[m.end():].strip())
                return

            for prefix in ("schreibe", "schreib", "diktiere", "tippe"):
                if t.startswith(prefix + " ") and not t.startswith(prefix + " mir"):
                    content = clean[clean.lower().find(prefix) + len(prefix):].strip()
                    self.paste(content)
                    return

            for prefix in ("wechsle zu", "wechsel zu", "gehe zu", "fokussiere"):
                if t.startswith(prefix):
                    self.focus_window(t[len(prefix):].strip())
                    return

            for prefix in ("suche nach", "google", "suche"):
                if t.startswith(prefix + " "):
                    q = clean[clean.lower().find(prefix) + len(prefix):].strip()
                    webbrowser.open("https://www.google.com/search?q=" + quote_plus(q))
                    return

            for prefix in ("öffne", "öffnen", "starte", "start", "mach auf"):
                if t.startswith(prefix + " ") or t == prefix:
                    target = t[len(prefix):].strip()
                    self.open_target(target)
                    return

            m = re.match(r"^(.+?)\s+(?:öffnen|öffne|starten|starte|aufmachen|auf ?machen)$", t)
            if m:
                self.open_target(m.group(1).strip())
                return

            if re.search(r"\b(programmier\w*|coden|code|skript|script|schreib\w* mir)\b", t):
                self.ask_local(orig.strip())
                return

            for phrase, keys in KEYS.items():
                if t == phrase or t.startswith(phrase):
                    pyautogui.hotkey(*keys)
                    self.log(f"Taste: {'+'.join(keys)}")
                    return

            if t in ("beenden", "tschüss", "exit"):
                self.root.after(0, self.root.destroy)
                return

            if self.ai_ready():
                self.log("Frage die KI, was gemeint ist ...")
                self.busy = True
                try:
                    act = self.ai_interpret(clean)
                finally:
                    self.busy = False
                self.execute(act)
            else:
                self.log("Befehl nicht verstanden.")
        except Exception as e:
            self.log(f"Fehler: {e}")

    def _is_wake(self, tok):
        tok = tok.lower().strip(",.!?:;")
        if tok in WAKE_ALIASES:
            return True
        return len(tok) >= 4 and difflib.SequenceMatcher(None, tok, WAKE_WORD).ratio() >= 0.6

    def _api_key(self):
        key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            path = os.path.join(app_dir(), "jarvis_key.txt")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    key = f.read().strip()
        return key

    def ai_ready(self):
        if not self.ai_var.get():
            return False
        if self._api_key() or self._ollama_up() or self.start_ollama():
            return True
        if not self._warned_key:
            self._warned_key = True
            self.log("KI-Hilfe aus: weder Ollama (läuft es?) noch API-Key gefunden.")
        return False

    def _ollama_up(self):
        try:
            urllib.request.urlopen("http://localhost:11434/api/tags", timeout=1).close()
            return True
        except Exception:
            return False

    def start_ollama(self):
        if self._ollama_up():
            return True
        self.log("Starte Ollama ...")
        try:
            app = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                               "Programs", "Ollama", "ollama app.exe")
            if os.path.exists(app):
                subprocess.Popen([app])
            else:
                subprocess.Popen(
                    ["ollama", "serve"],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
        except Exception as e:
            self.log(f"Ollama nicht gefunden (installiert? im PATH?): {e}")
            return False
        for _ in range(20):
            time.sleep(0.5)
            if self._ollama_up():
                self.log("Ollama läuft.")
                return True
        self.log("Ollama konnte nicht gestartet werden.")
        return False

    def _ollama_model(self):
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as r:
            names = [m["name"] for m in json.loads(r.read()).get("models", [])]
        names = [n for n in names if "embed" not in n.lower()]
        if not names:
            raise RuntimeError(f"Kein Ollama-Modell installiert. In CMD: ollama pull {OLLAMA_MODEL}")
        for n in names:
            if n == OLLAMA_MODEL or n.split(":")[0] == OLLAMA_MODEL.split(":")[0]:
                return n
        return names[0]

    def notify(self, msg, title="Jarvis", ms=8000):
        def _show():
            try:
                import winsound
                winsound.MessageBeep()
            except Exception:
                pass
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            frame = tk.Frame(win, bg=PANEL, padx=16, pady=12,
                             highlightbackground=CYAN, highlightthickness=1)
            frame.pack()
            tk.Label(frame, text=title, bg=PANEL, fg=CYAN,
                     font=("Segoe UI", 9, "bold")).pack(anchor="w")
            tk.Label(frame, text=msg, bg=PANEL, fg=TEXT, font=("Segoe UI", 11),
                     justify="left", wraplength=330).pack(anchor="w")
            win.update_idletasks()
            w, h = win.winfo_width(), win.winfo_height()
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            win.geometry(f"+{sw - w - 20}+{sh - h - 70}")
            for widget in (frame, *frame.winfo_children()):
                widget.bind("<Button-1>", lambda e: win.destroy())
            win.after(ms, win.destroy)
        self.root.after(0, _show)

    def ask_local(self, prompt):
        if not prompt:
            self.log("Was soll ich Ollama fragen?")
            return
        if not (self._ollama_up() or self.start_ollama()):
            return
        self.log("Ollama denkt nach ...")
        self.busy = True
        try:
            answer = self._ollama(
                "Du bist ein hilfreicher Programmier-Assistent. Antworte kurz auf Deutsch. "
                "Code immer in einem einzigen vollständigen Codeblock.", prompt).strip()
        except Exception as e:
            self.log(f"Ollama-Fehler: {e}")
            return
        finally:
            self.busy = False
        if not answer:
            self.log("Ollama hat keine Antwort geliefert. Bitte nochmal versuchen.")
            return
        m = re.search(r"```[\w+-]*\n(.*?)```", answer, re.S)
        pyperclip.copy(m.group(1) if m else answer)
        self.log(answer[:500] + (" ..." if len(answer) > 500 else ""))
        self.log("-> In der Zwischenablage. Zielfenster fokussieren und 'Jarvis einfügen' sagen.")
        self.notify(("Der Code" if m else "Die Antwort")
                    + " ist fertig und kopiert.\nWähle jetzt das Zielfenster aus und "
                      "sage \"Jarvis einfügen\".")

    def _ollama(self, system, user, json_mode=False):
        model = self._ollama_model()
        body = {
            "model": model, "stream": False, "keep_alive": OLLAMA_KEEP_ALIVE,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "options": {"temperature": 0.1},
        }
        if model.lower().startswith("gpt-oss"):
            body["think"] = "low"
            body["options"]["num_predict"] = 4096
        elif json_mode:
            body["format"] = "json"
        req = urllib.request.Request(
            OLLAMA_URL, data=json.dumps(body).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read())["message"]["content"]

    def _api(self, system, user, max_tokens=300, json_mode=False):
        if not self._api_key():
            return self._ollama(system, user, json_mode)
        body = json.dumps({
            "model": MODEL, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=body,
            headers={"x-api-key": self._api_key(), "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())["content"][0]["text"]

    def ai_rewrite(self, prompt):
        try:
            return self._api(
                "Das ist ein per Spracherkennung diktierter Prompt für einen KI-Assistenten, "
                "evtl. mit Hörfehlern. Korrigiere ihn und formuliere ihn als klare, vollständige "
                "Anweisung auf Deutsch. Antworte NUR mit dem fertigen Prompt.",
                prompt,
            ).strip()
        except Exception as e:
            self.log(f"KI-Fehler: {e}")
            return None

    def ai_interpret(self, text):
        try:
            raw = self._api(AI_SYSTEM, text, json_mode=True)
            return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except Exception as e:
            self.log(f"KI-Fehler: {e}")
            return {"action": "none", "arg": ""}

    def ask_claude(self, prompt):
        webbrowser.open("https://claude.ai/new?q=" + quote_plus(prompt))
        self.log(f"Claude geöffnet mit: {prompt}")

    def execute(self, act):
        a, arg = act.get("action", "none"), str(act.get("arg", "")).strip()
        self.log(f"KI: {a} -> {arg}")
        if a == "open_app":
            self.open_target(arg.lower())
        elif a == "open_website":
            webbrowser.open(arg if arg.startswith("http") else "https://" + arg)
        elif a == "ask_claude":
            self.ask_local(arg)
        elif a == "type_text":
            self.paste(arg)
        elif a == "focus_window":
            self.focus_window(arg.lower())
        elif a == "key" and arg in KEYS:
            pyautogui.hotkey(*KEYS[arg])
        elif a == "search":
            webbrowser.open("https://www.google.com/search?q=" + quote_plus(arg))
        else:
            self.log("Befehl nicht verstanden.")

    def open_target(self, name):
        if name in ("ollama", "olama", "ollamma", "o lama", "olaman"):
            self.start_ollama()
            return
        name = re.sub(r"^(?:den|die|das|dem|mal)\s+", "", name.strip())
        name = re.sub(r"\s+(?:app|programm|anwendung)$", "", name)
        name = OPEN_ALIASES.get(name, name)
        if name.startswith("mod") and name not in APPS and name != "modrinth":
            self.log(f"'{name}' -> Modrinth")
            name = "modrinth"
        if name in WEBSITES:
            webbrowser.open(WEBSITES[name])
            self.log(f"Geöffnet: {name}")
            return
        known = list(APPS) + list(WEBSITES) + ["modrinth", "minecraft"]
        if name not in known:
            close = difflib.get_close_matches(name, known, n=1, cutoff=0.8)
            if close:
                self.log(f"Meinst du '{close[0]}'?")
                name = close[0]
                if name in WEBSITES:
                    webbrowser.open(WEBSITES[name])
                    return
        if name.startswith("website ") or name.startswith("seite "):
            site = name.split(" ", 1)[1].replace(" punkt ", ".").replace(" ", "")
            webbrowser.open(site if site.startswith("http") else "https://" + site)
            return
        cmd = APPS.get(name)
        if cmd:
            try:
                subprocess.Popen(f'start "" {cmd}', shell=True)
                self.log(f"Gestartet: {name}")
                return
            except Exception:
                pass
        self.log(f"Suche '{name}' über das Startmenü ...")
        pyautogui.press("win")
        time.sleep(0.6)
        pyautogui.write(name, interval=0.03)
        time.sleep(0.8)
        pyautogui.press("enter")

    def paste(self, content):
        old = pyperclip.paste()
        pyperclip.copy(content)
        time.sleep(0.1)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        pyperclip.copy(old)
        self.log("Text eingefügt.")

    def focus_window(self, name):
        alias = {"visual studio code": "Visual Studio Code", "vs code": "Visual Studio Code",
                 "vscode": "Visual Studio Code", "visual studio": "Visual Studio",
                 "chrome": "Chrome", "claude": "Claude"}
        title = alias.get(name, name)
        if gw is None:
            self.log("pygetwindow fehlt.")
            return
        wins = [w for w in gw.getAllWindows() if title.lower() in w.title.lower() and w.title]
        if not wins:
            self.log(f"Kein Fenster '{title}' gefunden.")
            return
        w = wins[0]
        try:
            if w.isMinimized:
                w.restore()
            w.activate()
        except Exception:
            pyautogui.press("alt")
            try:
                w.activate()
            except Exception as e:
                self.log(f"Fokus fehlgeschlagen: {e}")
                return
        self.log(f"Fenster: {w.title}")


def load_plugins(app):
    import glob
    import importlib.util
    folder = os.path.join(app_dir(), "plugins")
    os.makedirs(folder, exist_ok=True)
    app.plugin_dir = folder
    settings_file = os.path.join(os.path.expanduser("~"), ".jarvis_plugin_settings.json")
    try:
        with open(settings_file, encoding="utf-8") as fh:
            settings = json.load(fh)
            disabled = set(settings.get("disabled", [])) if isinstance(settings, dict) else set()
    except (OSError, ValueError, TypeError):
        disabled = set()
    for path in sorted(glob.glob(os.path.join(folder, "*.py"))):
        name = os.path.basename(path)[:-3]
        if name.startswith("_"):
            continue
        if name in disabled:
            app.log(f"Plugin deaktiviert: {name}")
            continue
        try:
            spec = importlib.util.spec_from_file_location("jarvis_plugin_" + name, path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.register(app)
            app.log(f"Plugin geladen: {name}")
        except Exception as e:
            app.log(f"Plugin '{name}' Fehler: {e}")


if __name__ == "__main__":
    root = tk.Tk()
    Jarvis(root)
    root.mainloop()

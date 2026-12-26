import collections
import ast
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

BG, PANEL, CYAN, DIM, AMBER, TEXT = "#030d14", "#071a26", "#00e5ff", "#0e6a7d", "#ffb300", "#bff6ff"
RED, GREEN = "#ff5c6c", "#5cffa0"
FONT = "Consolas"
MEMORY_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_memory.json")
PLUGIN_SETTINGS = os.path.join(os.path.expanduser("~"), ".jarvis_plugin_settings.json")
RECHERCHE_DIR = os.path.join(os.path.expanduser("~"), "Documents", "JarvisRecherche")
AUTO_OEFFNEN = False

_buf = {"agent": collections.deque(maxlen=800), "log": collections.deque(maxlen=1500), "research": [], "todo": [],
        "status": {"running": False, "task": "", "proj": ""}}
_cnt = {"agent": 0, "log": 0}
_ui = {"win": None, "app": None}


def on_agent_event(kind, data):
    if kind == "log":
        _buf["agent"].append(str(data))
        _cnt["agent"] += 1
    elif kind == "todo":
        _buf["todo"] = list(data)
    elif kind == "status":
        _buf["status"] = dict(data)
    elif kind == "research":
        _buf["research"].append(data)
    z = _ui["app"]
    if z:
        z.after_ui(lambda: z.mark(kind))


def hud_button(parent, text, cmd, accent=False):
    b = tk.Button(parent, text=text, command=cmd, bg=PANEL, fg=CYAN if not accent else BG, activebackground=CYAN,
                  activeforeground=BG, relief="flat", font=(FONT, 9, "bold"), padx=10, pady=4, bd=0,
                  highlightthickness=1, highlightbackground=DIM, cursor="hand2")
    if accent:
        b.configure(bg=CYAN)
    b.bind("<Enter>", lambda e: b.configure(bg=DIM if not accent else "#6af3ff"))
    b.bind("<Leave>", lambda e: b.configure(bg=PANEL if not accent else CYAN))
    return b


def text_box(parent, height=10):
    t = tk.Text(parent, height=height, wrap="word", bg=PANEL, fg=TEXT, font=(FONT, 10), relief="flat", padx=8, pady=6,
                insertbackground=CYAN, highlightthickness=1, highlightbackground=DIM, highlightcolor=CYAN,
                selectbackground=DIM, state="disabled")
    t.tag_configure("tool", foreground=CYAN)
    t.tag_configure("err", foreground=RED)
    t.tag_configure("ok", foreground=GREEN)
    t.tag_configure("dim", foreground=DIM)
    t.tag_configure("amber", foreground=AMBER)
    t.tag_configure("h", foreground=CYAN, font=(FONT, 10, "bold"))
    return t


def put(t, text, tag=None, clear=False):
    t.configure(state="normal")
    if clear:
        t.delete("1.0", "end")
    t.insert("end", text, tag or ())
    t.see("end")
    t.configure(state="disabled")


def tag_for(line):
    if re.search(r"fehler|FEHLER|Exit-Code [1-9]|nicht geklappt|blockiert|abgelehnt", line):
        return "err"
    if re.search(r"fertig|erfolgreich|Exit-Code 0|gespeichert|Commit", line, re.I):
        return "ok"
    if re.match(r"^\s*(?:Agent|Recherche) \[\d+\]", line):
        return "tool"
    if line.startswith("   ->"):
        return "dim"
    return None


class Zentrale:
    def __init__(self, jarvis):
        self.j = jarvis
        self.root = jarvis.root
        self.win = tk.Toplevel(self.root)
        self.win.title("J.A.R.V.I.S. – Zentrale")
        self.win.geometry("900x640")
        self.win.minsize(720, 520)
        self.win.configure(bg=BG)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._dirty, self._timer = set(), None
        self._shown = {"agent": 0, "log": 0, "agent_ok": False, "log_ok": False}
        self._sys = {"info": None, "busy": False}
        self.proj = _buf["status"].get("proj") or (getattr(jarvis, "agent_get_project", lambda: None)() or "")
        self._style()
        self._header()
        self.nb = ttk.Notebook(self.win, style="Hud.TNotebook")
        self.nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.tabs = {}
        for name, builder in (("CLAUDE CODE", self.t_claude_code), ("AGENT", self.t_agent), ("PLAN", self.t_plan),
                              ("RECHERCHE", self.t_research),
                              ("GEDÄCHTNIS", self.t_memory), ("PROJEKT", self.t_project), ("UNITY", self.t_unity),
                              ("MARKTPLATZ", self.t_marketplace), ("LOG", self.t_log), ("SYSTEM", self.t_system)):
            f = tk.Frame(self.nb, bg=BG)
            self.nb.add(f, text=f"  {name}  ")
            self.tabs[name] = f
            builder(f)
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_all())
        self.win.after(300, self._pulse)
        self.win.after(100, self.refresh_all)

    def _style(self):
        st = ttk.Style(self.win)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Hud.TNotebook", background=BG, borderwidth=1, bordercolor=DIM, lightcolor=BG, darkcolor=BG,
                     tabmargins=(0, 4, 0, 0))
        st.configure("Hud.TNotebook.Tab", background=PANEL, foreground=DIM, padding=(10, 6), font=(FONT, 10, "bold"),
                     borderwidth=1, bordercolor=DIM, lightcolor=PANEL, darkcolor=PANEL)
        st.map("Hud.TNotebook.Tab", background=[("selected", BG), ("active", "#0b2a3b")],
               lightcolor=[("selected", BG)], darkcolor=[("selected", BG)],
               foreground=[("selected", CYAN), ("active", TEXT)])
        st.configure("Hud.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, borderwidth=0, bordercolor=DIM,
                     lightcolor=PANEL, darkcolor=PANEL,
                     font=(FONT, 10), rowheight=22)
        st.map("Hud.Treeview", background=[("selected", DIM)], foreground=[("selected", "#ffffff")])
        st.configure("Hud.Treeview.Heading", background=PANEL, foreground=CYAN, font=(FONT, 9, "bold"), relief="flat",
                     bordercolor=DIM)
        st.map("Hud.Treeview.Heading", background=[("active", DIM)])
        st.configure("Hud.Horizontal.TProgressbar", background=CYAN, troughcolor=PANEL, borderwidth=0, thickness=14)
        st.configure("Hud.TEntry", fieldbackground=PANEL, foreground=TEXT, insertcolor=CYAN, bordercolor=DIM,
                     lightcolor=DIM, darkcolor=DIM, borderwidth=1)
        st.map("Hud.TEntry", bordercolor=[("focus", CYAN)], lightcolor=[("focus", CYAN)])

    def _header(self):
        self.cv = tk.Canvas(self.win, height=64, bg=BG, highlightthickness=0)
        self.cv.pack(fill="x", padx=10, pady=(8, 2))
        self.cv.bind("<Configure>", lambda e: self._draw_static())
        self._t = 0
        self._last_run = None

    def _draw_static(self):
        c = self.cv
        c.delete("static")
        w = max(c.winfo_width(), 300)
        run = bool(_buf["status"].get("running"))
        self._last_run = run
        col = AMBER if run else CYAN
        c.create_text(14, 22, anchor="w", text="J.A.R.V.I.S.", fill=col, font=(FONT, 20, "bold"), tags="static")
        c.create_text(14, 48, anchor="w", fill=DIM, font=(FONT, 9), tags="static",
                      text=("ARBEITET: " + (_buf["status"].get("task") or "")[:70]) if run else "BEREIT")
        c.create_line(0, 62, w, 62, fill=DIM, tags="static")
        self._draw_anim()

    def _draw_anim(self):
        c = self.cv
        c.delete("anim")
        w = max(c.winfo_width(), 300)
        run = bool(_buf["status"].get("running"))
        col = AMBER if run else CYAN
        t = self._t
        x = int((t * 14) % (w + 120)) - 120
        for i in range(12):
            c.create_line(max(0, x + i * 8), 58, max(0, x + i * 8 + 6), 58, fill=col if i > 6 else DIM, width=2, tags="anim")
        for k in range(8):
            h = 6 + 12 * abs(((t / 3.0 + k * 0.7) % 2) - 1) * (1 if run else 0.25)
            c.create_rectangle(w - 120 + k * 14, 52 - h, w - 112 + k * 14, 52, fill=col, outline="", tags="anim")

    def _pulse(self):
        try:
            if not self.win.winfo_exists():
                return
            run = bool(_buf["status"].get("running"))
            delay = 1000
            if self.win.state() != "iconic" and self.win.winfo_viewable():
                if run != self._last_run:
                    self._draw_static()
                self._t += 1
                self._draw_anim()
                delay = 200 if run else 1000
            self.win.after(delay, self._pulse)
        except tk.TclError:
            pass

    def mark(self, kind):
        self._dirty.add(kind)
        if self._timer is None:
            self._timer = self.win.after(250, self._flush)

    def _flush(self):
        self._timer = None
        dirty, self._dirty = self._dirty, set()
        for k in dirty:
            self.refresh(k)

    def after_ui(self, fn):
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def close(self):
        _ui["win"] = _ui["app"] = None
        try:
            self.win.destroy()
        except Exception:
            pass

    def send(self, text):
        self.j.log("> " + text)
        threading.Thread(target=self.j.handle, args=("jarvis " + text, True), daemon=True).start()

    def entry_row(self, parent, label, fn):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(6, 0))
        e = ttk.Entry(row, style="Hud.TEntry", font=(FONT, 10))
        e.pack(side="left", fill="x", expand=True, ipady=4)
        def go(_=None):
            v = e.get().strip()
            if v:
                e.delete(0, "end")
                fn(v)
        e.bind("<Return>", go)
        hud_button(row, label, go, accent=True).pack(side="left", padx=(6, 0))
        return e

    def t_claude_code(self, f):
        tk.Label(f, text="CLAUDE CODE", bg=BG, fg=CYAN, font=(FONT, 11, "bold")).pack(anchor="w", pady=(10, 2))
        tk.Label(f, text="Sitzungen starten und den Zugang zwischen NVIDIA, lokalem Ollama und AUTO umstellen.",
                 bg=BG, fg=DIM, font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, 10))
        self.claude_status = tk.Label(f, text="Lade Status ...", bg=PANEL, fg=TEXT, font=(FONT, 10),
                                      justify="left", anchor="w", padx=12, pady=10)
        self.claude_status.pack(fill="x", pady=(0, 12))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=3)
        for label, action in (("STARTEN", "starte"), ("FORTSETZEN", "mach weiter"),
                              ("AUTO", "benutze automatisch"), ("NVIDIA", "benutze Nvidia"),
                              ("OLLAMA", "benutze Ollama")):
            hud_button(row, label, lambda action=action: self.send_claude(action), accent=(label == "STARTEN")).pack(
                side="left", padx=(0, 5))
        row2 = tk.Frame(f, bg=BG)
        row2.pack(fill="x", pady=(3, 10))
        hud_button(row2, "EINSTELLUNGEN", lambda: self.send_claude("Einstellungen")).pack(side="left", padx=(0, 5))
        hud_button(row2, "NVIDIA-SCHLÜSSEL", lambda: self.send_claude("NVIDIA Schlüssel")).pack(side="left", padx=5)
        tk.Label(f, text="FRAGE AN CLAUDE CODE (nur lesend)", bg=BG, fg=DIM, font=(FONT, 9, "bold")).pack(
            anchor="w", pady=(6, 2))
        self.entry_row(f, "FRAGEN", lambda text: self.send_claude("frage " + text))
        tk.Label(f, text=("NVIDIA braucht einen eingerichteten API-Schlüssel. AUTO nutzt NVIDIA, wenn der Proxy verfügbar ist,\n"
                          "sonst Ollama. Änderungen am Zugangsmodus werden sofort gespeichert."),
                 bg=BG, fg=DIM, font=(FONT, 8), justify="left", anchor="w", wraplength=820).pack(fill="x", pady=10)
        self.refresh_claude()

    def send_claude(self, action):
        self.send("claude code " + action)
        self.win.after(700, self.refresh_claude)

    def refresh_claude(self):
        if not hasattr(self, "claude_status"):
            return
        status_fn = getattr(self.j, "claudecode_status", None)
        if status_fn:
            try:
                data = status_fn()
                backend = str(data.get("backend", "unbekannt")).upper()
                effective = str(data.get("effective", "unbekannt")).upper()
                model = data.get("model", "unbekannt")
                cli = "gefunden" if data.get("claude_cli") else "fehlt"
                proxy = "gefunden" if data.get("fcc_cli") else "fehlt"
                cooldown = int(data.get("cooldown_seconds", 0))
                wait = f"NVIDIA-Pause: noch {cooldown // 60 + 1} Min.\n" if cooldown else ""
                self.claude_status.configure(
                    text=f"Modus: {backend}    Aktiver Zugang: {effective}\n"
                         f"Claude-Code-Befehl: {cli}    NVIDIA-Proxy: {proxy}\n"
                         f"Lokales Modell: {model}\n{wait}Projektordner: {self.proj or '(wird beim Start gewählt)'}",
                    fg=GREEN if data.get("fcc_cli") and data.get("claude_cli") else AMBER)
                return
            except Exception as e:
                self.claude_status.configure(text=f"Claude-Code-Status nicht verfügbar: {e}", fg=AMBER)
                return
        self.claude_status.configure(text="Claude-Code-Plugin ist nicht geladen.", fg=RED)

    def t_agent(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", pady=(8, 4))
        self.lbl_proj = tk.Label(top, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        self.lbl_proj.pack(side="left", fill="x", expand=True)
        hud_button(top, "PROJEKT WÄHLEN", self.pick_project).pack(side="left", padx=4)
        hud_button(top, "STOPP", lambda: self.send("agent stopp")).pack(side="left")
        hud_button(top, "CLAUDE CODE", lambda: self.send("claude code starte")).pack(side="left", padx=4)
        self.agent_box = text_box(f, 18)
        self.agent_box.pack(fill="both", expand=True)
        self.entry_row(f, "AUFTRAG", lambda v: self.send("agent " + v))
        self.entry_row(f, "NEUES PROJEKT", lambda v: self.send(f"agent neues projekt {v.split(':')[0][:30]}: {v}")).insert(
            0, "")
        tk.Label(f, text='Oben: Auftrag an den Agenten im aktuellen Projekt. Unten: neues Projekt, z.B. "Tetris: baue Tetris in Python".',
                 bg=BG, fg=DIM, font=(FONT, 8), anchor="w").pack(fill="x")

    def t_plan(self, f):
        tk.Label(f, text="AUFGABENLISTE DES AGENTEN", bg=BG, fg=CYAN, font=(FONT, 10, "bold")).pack(anchor="w", pady=(8, 2))
        self.todo_box = text_box(f, 9)
        self.todo_box.pack(fill="x")
        tk.Label(f, text="PLAN.md IM PROJEKT", bg=BG, fg=CYAN, font=(FONT, 10, "bold")).pack(anchor="w", pady=(10, 2))
        self.plan_box = text_box(f, 12)
        self.plan_box.pack(fill="both", expand=True)

    def t_research(self, f):
        self.entry_row(f, "RECHERCHIEREN", lambda v: self.send("recherchiere " + v))
        self.res_box = text_box(f, 20)
        self.res_box.pack(fill="both", expand=True, pady=(8, 0))
        hud_button(f, "ORDNER MIT ANTWORTEN ÖFFNEN", lambda: self.open_path(RECHERCHE_DIR)).pack(anchor="e", pady=6)

    def t_memory(self, f):
        self.mem_tree = ttk.Treeview(f, style="Hud.Treeview", columns=("w",), show="tree headings", height=14)
        self.mem_tree.heading("#0", text="WAS JARVIS WEISS")
        self.mem_tree.heading("w", text="")
        self.mem_tree.column("w", width=0, stretch=False)
        self.mem_tree.pack(fill="both", expand=True, pady=(8, 0))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=6)
        hud_button(row, "AUSGEWÄHLTES VERGESSEN", self.mem_forget).pack(side="left")
        self.entry_row(f, "MERKEN (gilt immer)", self.mem_add)

    def t_project(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", pady=(8, 4))
        self.lbl_proj2 = tk.Label(top, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        self.lbl_proj2.pack(side="left", fill="x", expand=True)
        for t, fn in (("ORDNER WÄHLEN", self.pick_project), ("GIT STATUS", lambda: self.send("git status")),
                      ("COMMIT", lambda: self.send("committe das")), ("VS CODE", self.open_vscode)):
            hud_button(top, t, fn).pack(side="left", padx=2)
        pan = tk.PanedWindow(f, orient="horizontal", bg=BG, sashwidth=4, bd=0)
        pan.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(pan, style="Hud.Treeview", show="tree")
        pan.add(self.tree, width=300)
        self.prev = text_box(pan, 10)
        pan.add(self.prev)
        self.tree.bind("<<TreeviewSelect>>", self.preview)

    def t_unity(self, f):
        self.lbl_unity = tk.Label(f, text="", bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
        self.lbl_unity.pack(fill="x", pady=(8, 4))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")
        for t, c in (("TESTEN", "unity teste das spiel"), ("AUFRÄUMEN", "unity ordne das projekt"),
                     ("GRÖSSEN PRÜFEN", "unity das sieht falsch aus"), ("WEITER", "unity mach weiter"),
                     ("RÜCKGÄNGIG", "unity mach alles rückgängig"), ("VORSCHLAG", "unity mach den vorschlag"),
                     ("PLAY", "unity spiele"), ("STOP", "unity stoppe")):
            hud_button(row, t, lambda c=c: self.send(c)).pack(side="left", padx=2)
        self.unity_box = text_box(f, 18)
        self.unity_box.pack(fill="both", expand=True, pady=(8, 0))
        self.entry_row(f, "UNITY-AUFTRAG", lambda v: self.send("unity agent " + v))

    def t_log(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", pady=(8, 4))
        tk.Label(top, text="FILTER", bg=BG, fg=DIM, font=(FONT, 9)).pack(side="left")
        self.log_filter = tk.StringVar()
        e = ttk.Entry(top, style="Hud.TEntry", textvariable=self.log_filter, font=(FONT, 10))
        e.pack(side="left", fill="x", expand=True, padx=6)
        e.bind("<KeyRelease>", lambda ev: self.refresh("filter"))
        self.log_box2 = text_box(f, 20)
        self.log_box2.pack(fill="both", expand=True)
        self.entry_row(f, "BEFEHL", lambda v: self.send(v) if False else self._plain(v))

    def _plain(self, v):
        self.j.log("> " + v)
        threading.Thread(target=self.j.handle, args=(v, True), daemon=True).start()

    def t_system(self, f):
        self.sys_lbl = tk.Label(f, text="", bg=BG, fg=TEXT, font=(FONT, 10), justify="left", anchor="w")
        self.sys_lbl.pack(fill="x", pady=(12, 4))
        tk.Label(f, text="ARBEITSSPEICHER", bg=BG, fg=DIM, font=(FONT, 9)).pack(anchor="w")
        self.ram_bar = ttk.Progressbar(f, style="Hud.Horizontal.TProgressbar", maximum=100)
        self.ram_bar.pack(fill="x", pady=(0, 10))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")
        for t, c in (("SPARMODUS AN", "sparmodus an"), ("SPARMODUS AUS", "sparmodus aus"),
                     ("SPEICHER FREIGEBEN", "speicher freigeben"), ("PROFIL", "profil")):
            hud_button(row, t, lambda c=c: self.send(c)).pack(side="left", padx=2)
        tk.Label(f, text="Sparmodus: kleiner Kontext, kleineres Modell, Modell fliegt schnell aus dem RAM (gut für Schul-PCs).",
                 bg=BG, fg=DIM, font=(FONT, 8), anchor="w").pack(fill="x", pady=8)

    def t_marketplace(self, f):
        tk.Label(f, text="PLUGIN-MARKTPLATZ", bg=BG, fg=CYAN, font=(FONT, 11, "bold")).pack(anchor="w", pady=(10, 2))
        tk.Label(f, text="Installierte Plugins verwalten oder eine lokale .py-Datei hinzufügen.",
                 bg=BG, fg=DIM, font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, 8))
        self.plugin_tree = ttk.Treeview(f, style="Hud.Treeview", columns=("state", "summary"),
                                        show="tree headings", height=11, selectmode="browse")
        self.plugin_tree.heading("#0", text="PLUGIN")
        self.plugin_tree.heading("state", text="STATUS")
        self.plugin_tree.heading("summary", text="BESCHREIBUNG")
        self.plugin_tree.column("#0", width=170, minwidth=120)
        self.plugin_tree.column("state", width=105, minwidth=90, anchor="center", stretch=False)
        self.plugin_tree.column("summary", width=480, minwidth=180)
        self.plugin_tree.pack(fill="both", expand=True)
        self.plugin_tree.bind("<<TreeviewSelect>>", self._plugin_selected)
        self.plugin_detail = tk.Label(f, text="Plugin auswählen, um Details zu sehen.", bg=BG, fg=TEXT,
                                      font=(FONT, 9), anchor="w", justify="left", wraplength=820)
        self.plugin_detail.pack(fill="x", pady=(8, 4))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(4, 2))
        hud_button(row, "AKTIVIEREN / DEAKTIVIEREN", self.toggle_plugin, accent=True).pack(side="left")
        hud_button(row, "PLUGIN HINZUFÜGEN (.py)", self.install_plugin).pack(side="left", padx=6)
        hud_button(row, "PLUGIN-ORDNER", lambda: self.open_path(self.plugin_dir())).pack(side="left")
        self.plugin_status = tk.Label(f, text="Änderungen gelten nach einem Jarvis-Neustart.",
                                      bg=BG, fg=AMBER, font=(FONT, 8), anchor="w")
        self.plugin_status.pack(fill="x", pady=(4, 8))
        self.refresh_plugins()

    def plugin_dir(self):
        return getattr(self.j, "plugin_dir", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins"))

    def plugin_settings(self):
        try:
            with open(PLUGIN_SETTINGS, encoding="utf-8") as fh:
                data = json.load(fh)
            disabled = data.get("disabled", []) if isinstance(data, dict) else []
            return {"disabled": sorted(set(disabled))}
        except (OSError, ValueError, TypeError):
            return {"disabled": []}

    def _plugin_info(self, path, full=False):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                doc = ast.get_docstring(ast.parse(fh.read())) or ""
            if full:
                return doc or "Keine Beschreibung hinterlegt."
            lines = [line.strip() for line in doc.splitlines() if line.strip()]
            return lines[0] if lines else "Keine Beschreibung hinterlegt."
        except (OSError, SyntaxError, ValueError):
            return "Beschreibung nicht lesbar."

    def refresh_plugins(self):
        if not hasattr(self, "plugin_tree"):
            return
        tree = self.plugin_tree
        tree.delete(*tree.get_children())
        disabled = set(self.plugin_settings()["disabled"])
        try:
            paths = sorted(glob.glob(os.path.join(self.plugin_dir(), "*.py")))
        except OSError:
            paths = []
        count = 0
        for path in paths:
            name = os.path.basename(path)[:-3]
            if name.startswith("_"):
                continue
            summary = self._plugin_info(path)
            active = name not in disabled
            tree.insert("", "end", iid=name, text=name, values=("Aktiv" if active else "Aus", summary))
            count += 1
        self.plugin_status.configure(text=f"{count} Plugins gefunden. Änderungen gelten nach einem Jarvis-Neustart.")

    def _plugin_selected(self, _event=None):
        selected = self.plugin_tree.selection()
        if not selected:
            return
        name = selected[0]
        path = os.path.join(self.plugin_dir(), name + ".py")
        doc = self._plugin_info(path, full=True)
        self.plugin_detail.configure(text=f"{name}\n{doc[:1200]}")

    def toggle_plugin(self):
        selected = self.plugin_tree.selection()
        if not selected:
            self.plugin_status.configure(text="Wähle zuerst ein Plugin aus.")
            return
        name = selected[0]
        disabled = set(self.plugin_settings()["disabled"])
        if name in disabled:
            disabled.remove(name)
            action = "aktiviert"
        else:
            disabled.add(name)
            action = "deaktiviert"
        try:
            with open(PLUGIN_SETTINGS, "w", encoding="utf-8") as fh:
                json.dump({"disabled": sorted(disabled)}, fh, ensure_ascii=False, indent=2)
        except OSError as e:
            self.plugin_status.configure(text=f"Einstellung konnte nicht gespeichert werden: {e}")
            return
        self.refresh_plugins()
        self.plugin_tree.selection_set(name)
        self.plugin_status.configure(text=f"{name} {action}. Jarvis neu starten, damit die Änderung wirksam wird.")

    def install_plugin(self):
        source = filedialog.askopenfilename(title="Plugin-Datei auswählen", filetypes=[("Python-Plugin", "*.py")])
        if not source:
            return
        name = os.path.basename(source)
        target = os.path.join(self.plugin_dir(), name)
        if not name.lower().endswith(".py") or name.startswith("_"):
            self.plugin_status.configure(text="Bitte eine Plugin-Datei mit einem normalen Namen auswählen.")
            return
        try:
            with open(source, encoding="utf-8", errors="replace") as fh:
                tree = ast.parse(fh.read())
            if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "register"
                       for node in tree.body):
                self.plugin_status.configure(text="Die Datei sieht nicht wie ein Jarvis-Plugin aus (register-Funktion fehlt).")
                return
        except (OSError, SyntaxError) as e:
            self.plugin_status.configure(text=f"Plugin-Datei ist nicht lesbar oder syntaktisch ungültig: {e}")
            return
        if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(target)):
            self.plugin_status.configure(text="Dieses Plugin ist bereits im Plugin-Ordner.")
            return
        if os.path.exists(target):
            self.plugin_status.configure(text=f"{name} existiert bereits. Vorhandene Plugins werden nicht überschrieben.")
            return
        if not messagebox.askyesno("Plugin hinzufügen?",
                                   f"{name} wird beim nächsten Start als Programmcode ausgeführt.\n\nNur Plugins aus vertrauenswürdigen Quellen hinzufügen.",
                                   parent=self.win):
            return
        try:
            os.makedirs(self.plugin_dir(), exist_ok=True)
            shutil.copy2(source, target)
        except OSError as e:
            self.plugin_status.configure(text=f"Plugin konnte nicht hinzugefügt werden: {e}")
            return
        self.refresh_plugins()
        self.plugin_status.configure(text=f"{name} hinzugefügt. Jarvis neu starten, damit es geladen wird.")

    def open_path(self, p):
        try:
            os.makedirs(p, exist_ok=True)
            os.startfile(p)
        except Exception:
            try:
                subprocess.Popen(["xdg-open", p])
            except Exception:
                pass

    def open_vscode(self):
        if self.proj:
            try:
                subprocess.Popen(f'code "{self.proj}"', shell=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                pass

    def pick_project(self):
        p = filedialog.askdirectory(title="Projektordner wählen", initialdir=self.proj or os.path.expanduser("~"))
        if p:
            self.proj = p
            setter = getattr(self.j, "agent_set_project", None)
            if setter:
                setter(p)
            self.j.log("Zentrale: Projekt gewählt: " + p)
            self.refresh_all()

    def mem_data(self):
        try:
            with open(MEMORY_FILE, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            d = {}
        d.setdefault("praeferenzen", [])
        d.setdefault("projekte", {})
        return d

    def mem_add(self, text):
        d = self.mem_data()
        d["praeferenzen"].append(text[:300])
        self._mem_save(d)
        self.refresh("mem")

    def _mem_save(self, d):
        try:
            with open(MEMORY_FILE, "w", encoding="utf-8") as fh:
                json.dump(d, fh, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def mem_forget(self):
        sel = self.mem_tree.selection()
        if not sel:
            return
        d = self.mem_data()
        for iid in sel:
            kind, _, rest = iid.partition("|")
            if kind == "pref":
                i = int(rest)
                if 0 <= i < len(d["praeferenzen"]):
                    d["praeferenzen"][i] = None
            elif kind == "note":
                name, _, i = rest.rpartition("|")
                notes = d["projekte"].get(name, {}).get("notizen", [])
                if 0 <= int(i) < len(notes):
                    notes[int(i)] = None
        d["praeferenzen"] = [x for x in d["praeferenzen"] if x is not None]
        for v in d["projekte"].values():
            v["notizen"] = [x for x in v.get("notizen", []) if x is not None]
        self._mem_save(d)
        self.refresh("mem")

    def preview(self, _=None):
        sel = self.tree.selection()
        if not sel:
            return
        p = sel[0]
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    put(self.prev, fh.read(6000), clear=True)
            except OSError:
                pass

    def refresh_all(self):
        for k in ("agent", "todo", "research", "mem", "proj", "unity", "log", "system", "plugins", "claude"):
            self.refresh(k, force=True)

    def _tab(self):
        try:
            return self.nb.tab(self.nb.select(), "text").strip()
        except tk.TclError:
            return ""

    def _append(self, box, key, buf, flt=None):
        total = _cnt[key]
        new = total - self._shown[key]
        if not self._shown[key + "_ok"] or new < 0 or new > len(buf) or flt is not None:
            put(box, "", clear=True)
            lines = list(buf)[-300:]
            new = len(lines)
            self._shown[key + "_ok"] = True
        else:
            lines = list(buf)[len(buf) - new:] if new else []
        for line in lines:
            if flt and flt not in line.lower():
                continue
            put(box, line + "\n", tag_for(line))
        self._shown[key] = total
        n = int(box.index("end-1c").split(".")[0])
        if n > 1200:
            box.configure(state="normal")
            box.delete("1.0", f"{n - 1000}.0")
            box.configure(state="disabled")

    def refresh(self, kind, force=False):
        cur = self._tab()
        if kind in ("status",):
            self._draw_static()
        if kind in ("agent", "status") and cur == "AGENT":
            self.lbl_proj.configure(text=("Projekt: " + self.proj) if self.proj else "Projekt: (noch keins, wird beim Auftrag angelegt)")
            self._append(self.agent_box, "agent", _buf["agent"])
        st = _buf["status"]
        if st.get("proj") and kind in ("status", "agent"):
            self.proj = st["proj"]
        if cur == "PLAN" and kind in ("todo", "agent", "status") or (force and cur == "PLAN"):
            put(self.todo_box, "", clear=True)
            items = _buf["todo"] or list(getattr(self.j, "agent_todo", lambda: [])())
            for it in items:
                done = it.lower().startswith("x ")
                put(self.todo_box, ("☑ " if done else "☐ ") + (it[2:] if done else it) + "\n", "ok" if done else None)
            if not items:
                put(self.todo_box, "(noch keine Aufgabenliste)\n", "dim")
            pm = os.path.join(self.proj, "PLAN.md") if self.proj else ""
            put(self.plan_box, "", clear=True)
            if pm and os.path.isfile(pm):
                with open(pm, encoding="utf-8", errors="replace") as fh:
                    put(self.plan_box, fh.read(5000))
        if cur == "RECHERCHE" and (kind == "research" or force):
            put(self.res_box, "", clear=True)
            for r in reversed(_buf["research"][-12:]):
                put(self.res_box, "? " + r["q"] + "\n", "h")
                put(self.res_box, r["a"] + "\n\n")
            if not _buf["research"]:
                put(self.res_box, 'Noch nichts recherchiert. Beispiel: "wie funktioniert Instantiate in Unity"\n', "dim")
        if cur == "GEDÄCHTNIS" and (kind == "mem" or force):
            self._fill_mem()
        if cur == "PROJEKT" and (kind == "proj" or force):
            self._fill_tree()
        if cur == "UNITY" and (kind in ("unity", "status") or force):
            self._fill_unity()
        if cur == "LOG" and kind in ("log", "filter") or (force and cur == "LOG"):
            flt = self.log_filter.get().strip().lower()
            self._append(self.log_box2, "log", _buf["log"], flt=flt or None) if flt else self._append(
                self.log_box2, "log", _buf["log"])
        if cur == "SYSTEM" and (kind == "system" or force):
            self._fill_system()
        if cur == "MARKTPLATZ" and (kind == "plugins" or force):
            self.refresh_plugins()
        if cur == "CLAUDE CODE" and (kind == "claude" or force):
            self.refresh_claude()

    def _fill_mem(self):
        t = self.mem_tree
        t.delete(*t.get_children())
        d = self.mem_data()
        a = t.insert("", "end", text="Deine Vorlieben", open=True)
        for i, p in enumerate(d["praeferenzen"]):
            t.insert(a, "end", iid=f"pref|{i}", text=p)
        b = t.insert("", "end", text="Projekte", open=True)
        for name, v in d["projekte"].items():
            n = t.insert(b, "end", text=f"{name}  ({v.get('geändert', '')})", open=False)
            for i, note in enumerate(v.get("notizen", [])):
                t.insert(n, "end", iid=f"note|{name}|{i}", text=note)

    def _fill_tree(self):
        t = self.tree
        t.delete(*t.get_children())
        self.lbl_proj2.configure(text=self.proj or "(kein Projekt gewählt)")
        if not self.proj or not os.path.isdir(self.proj):
            return
        skip = {".git", "node_modules", "__pycache__", "venv", ".venv", ".jarvis_backup", "Library", "Temp", "bin", "obj"}
        count = [0]
        def add(parent, path, depth):
            if depth > 4 or count[0] > 400:
                return
            try:
                names = sorted(os.listdir(path), key=lambda n: (not os.path.isdir(os.path.join(path, n)), n.lower()))
            except OSError:
                return
            for n in names:
                if n in skip:
                    continue
                p = os.path.join(path, n)
                count[0] += 1
                isd = os.path.isdir(p)
                node = t.insert(parent, "end", iid=p, text=("▸ " if isd else "  ") + n, open=depth < 1)
                if isd:
                    add(node, p, depth + 1)
        add("", self.proj, 0)

    def _fill_unity(self):
        u = getattr(self.j, "unity", None)
        proj = u.project() if u else None
        if not proj:
            self.lbl_unity.configure(text="Unity-Plugin oder Brücke nicht gefunden.", fg=RED)
            return
        ok = u.alive(proj)
        self.lbl_unity.configure(text=("● VERBUNDEN  " if ok else "○ KEINE ANTWORT  ") + proj, fg=GREEN if ok else RED)
        p = os.path.join(proj, "JarvisBridge", "agent_log.txt")
        put(self.unity_box, "", clear=True)
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()[-80:]
        except OSError:
            lines = ["(noch kein Unity-Agent-Lauf)"]
        for line in lines:
            put(self.unity_box, line + "\n", tag_for(line))
        self.win.after(2500, lambda: self._tab() == "UNITY" and self._fill_unity())

    def _fill_system(self):
        if self._sys["info"]:
            self._show_sys(self._sys["info"])
        f = getattr(self.j, "system_info", None)
        if not f:
            self.sys_lbl.configure(text="Das Plugin effizient.py fehlt.")
            return
        if self._sys["busy"]:
            return
        self._sys["busy"] = True
        def work():
            try:
                info = f()
            except Exception:
                info = None
            self._sys["busy"] = False
            if info:
                self._sys["info"] = info
                self.after_ui(lambda: self._show_sys(info))
        threading.Thread(target=work, daemon=True).start()
        if self._tab() == "SYSTEM":
            self.win.after(4000, lambda: self._tab() == "SYSTEM" and self._fill_system())

    def _show_sys(self, info):
        try:
            tot, free = info["ram_total"] / (1 << 30), info["ram_frei"] / (1 << 30)
            self.ram_bar["value"] = 100 * (1 - free / max(tot, 0.1))
            self.sys_lbl.configure(text=(f"Profil:        {info['profil'].upper()}\nArbeitsspeicher: {free:.1f} GB frei von {tot:.1f} GB\n"
                                         f"Prozessorkerne:  {info['cpus']}\nKI-Kontext:     {info['num_ctx']}\n"
                                         f"Geladene Modelle: {', '.join(info['geladen']) or 'keins (spart RAM)'}"))
        except tk.TclError:
            pass


def mirror_log(jarvis):
    orig = jarvis.log
    def log(msg):
        orig(msg)
        for line in str(msg).splitlines() or [""]:
            _buf["log"].append(line)
            _cnt["log"] += 1
        z = _ui["app"]
        if z:
            z.after_ui(lambda: z.mark("log"))
    jarvis.log = log


def open_window(jarvis):
    def _do():
        if _ui["win"] is not None:
            try:
                _ui["win"].win.deiconify()
                _ui["win"].win.lift()
                return
            except tk.TclError:
                _ui["win"] = None
        z = Zentrale(jarvis)
        _ui["win"] = _ui["app"] = z
        z.win.lift()
    jarvis.root.after(0, _do)


def register(jarvis):
    jarvis.agent_hook = on_agent_event
    mirror_log(jarvis)
    jarvis.commands.insert(0, (re.compile(r"^(?:öffne\s+(?:die\s+)?zentrale|zentrale(?:\s+öffnen)?|zeig\w*\s+(?:mir\s+)?die\s+zentrale)\W*$",
                                          re.I), lambda j, m, t: open_window(j)))
    try:
        b = tk.Button(jarvis.root, text="ZENTRALE", command=lambda: open_window(jarvis), bg=PANEL, fg=CYAN,
                      activebackground=CYAN, activeforeground=BG, relief="flat", font=(FONT, 8, "bold"), bd=0,
                      highlightthickness=1, highlightbackground=DIM, cursor="hand2", padx=8, pady=2)
        b.place(relx=1.0, x=-10, y=8, anchor="ne")
        b.lift()
    except Exception as e:
        jarvis.log(f"Zentrale: Knopf nicht möglich: {e}")
    jarvis.open_zentrale = lambda: open_window(jarvis)
    jarvis.log('Zentrale bereit: Knopf "ZENTRALE" oben rechts oder "Jarvis Zentrale".')
    if AUTO_OEFFNEN:
        jarvis.root.after(1500, lambda: open_window(jarvis))

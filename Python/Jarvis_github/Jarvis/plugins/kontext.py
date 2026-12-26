import re
import threading
import time

try:
    import pygetwindow as gw
except Exception:
    gw = None

AKTIV = True
BILDSCHIRM_FALLBACK = True

KONTEXTE = [
    {"name": "minecraft", "titel": r"minecraft", "praefix": "minecraft", "direkt": True,
     "wort": r"\bminecraft\b|\bmine\s?craft\b",
     "vokabular": r"\b(?:komm\w*|folg\w*|sammel\w*|hol\w*|grab\w*|abbau\w*|fäll\w*|bau\w*|greif\w*|angreif\w*|"
                  r"attack\w*|kämpf\w*|töte\w*|gib\w*|wirf\w*|craft\w*|herstell\w*|inventar|rucksack|status|"
                  r"warte|zu\s+mir|wo\s+bist|geh\s+raus|verlass\w*|zombie\w*|skelett\w*|creeper|spinne\w*|"
                  r"holz|stein\w*|bruchstein\w*|erz\w*|kohle|eisen|gold|diamant\w*|erde|sand|haus|hütte|turm|"
                  r"mauer|unterschlupf|werkbank|schwert|spitzhacke|fackel\w*|bretter|stöcke)\b",
     "screen": r"minecraft|hotbar|crafting table|creeper|zombie|survival|creative mode"},
    {"name": "unity", "titel": r"\bunity\b", "praefix": "unity", "direkt": True,
     "wort": r"\bunity\b|\buniti\b|\bjunity\b",
     "vokabular": r"\b(?:erstell\w*|bau\w*|füg\w*|hinzu\w*|lösch\w*|entfern\w*|färb\w*|farbe|rot|blau|grün|gelb|"
                  r"schwarz|weiß|orange|größer|kleiner|breiter|schmaler|höher|verschieb\w*|dreh\w*|skript|script|"
                  r"animier\w*|textur\w*|licht|lampe|würfel|kugel|baum|szene|objekt\w*|fehler|spieler|plattform\w*|"
                  r"springen|springt|bewegt\w*|physik|kollision\w*)\b",
     "screen": r"unity|hierarchy|inspector|scene view|game view|project window"},
    {"name": "vscode", "titel": r"visual studio code|\bcursor\b|pycharm|notepad\+\+|sublime|visual studio\b",
     "praefix": "bearbeite mein Programm:", "direkt": False,
     "wort": r"\b(?:programm|code|skript|script|datei)\b",
     "vokabular": r"\b(?:füg\w*|änder\w*|ersetz\w*|erweiter\w*|entfern\w*|lösch\w*|benenn\w*|kommentier\w*|"
                  r"optimier\w*|verbesser\w*|funktion|variable|klasse|methode|schleife|schneller|langsamer|"
                  r"hinzu\w*|einbau\w*|umbau\w*)\b",
     "screen": r"visual studio code|vs code|def \w+\(|function \w+\(|public class|import \w+"},
]

GLOBAL = re.compile(
    r"^(?:öffne|öffnen|starte|start|wechsle|wechsel|gehe\s+zu|fokussiere|suche|google|mach\s+auf|frag\w*|"
    r"schreib\w*|diktiere|tippe|beend\w*|tschüss|exit|einfüg\w*|füge\s+ein|kopier\w*|speicher\w*|rückgängig|"
    r"agent\w*|coding|dual|kontext|stimme|sprachausgabe|vorlesen|sei\s+(?:still|ruhig)|ruhe|stopp?\W*$|"
    r"halt\s+die|teste|sprich|enter|bestätig\w*|alles\s+markieren|neuer\s+tab|tab\s+schließen|"
    r"fenster\s+schließen|desktop|ausführen|erkläre?\s+(?:den|das|mir)|richte?\s+\w*\s*ollama|"
    r"was\s+siehst\s+du|schau\w*\s+(?:dir\s+)?(?:den\s+)?bildschirm|installier\w*|deinstallier\w*|lad\w*\s+.*herunter|räum\w*|repar\w*)\b", re.I)

_st = {"on": AKTIV, "btn": None, "cache": (0.0, None), "last": None}


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def vordere_titel(limit=4):
    if gw is None:
        return []
    out = []
    try:
        act = gw.getActiveWindow()
        if act and act.title and "J.A.R.V.I.S" not in act.title:
            out.append(act.title)
        if not out:
            for w in gw.getAllWindows():
                t = (w.title or "").strip()
                if not t or "J.A.R.V.I.S" in t or t in ("Program Manager", "Settings", "Einstellungen"):
                    continue
                try:
                    if w.isMinimized:
                        continue
                except Exception:
                    pass
                out.append(t)
                if len(out) >= limit:
                    break
    except Exception:
        pass
    return out[:limit]


def kontext_aus_titel():
    now = time.time()
    if now - _st["cache"][0] < 1.0:
        return _st["cache"][1]
    ctx = None
    titles = vordere_titel(1)
    if titles:
        for k in KONTEXTE:
            if re.search(k["titel"], titles[0], re.I):
                ctx = k
                break
    _st["cache"] = (now, ctx)
    return ctx


def kontext_aus_bildschirm(jarvis):
    f = getattr(jarvis, "screen_text", None)
    on = getattr(jarvis, "dual_ki_on", None)
    if not (BILDSCHIRM_FALLBACK and f and on and on()):
        return None
    jarvis.log("Kontext: Ich verstehe den Satz nicht ohne Thema, schaue auf den Bildschirm ...")
    desc = f("which application is in front (game, editor, ...)")
    if not desc:
        return None
    for k in KONTEXTE:
        if re.search(k["screen"], desc, re.I):
            return k
    return None


def passt(k, t):
    return bool(re.search(k["vokabular"], t, re.I)) and not re.search(k["wort"], t, re.I)


def umleiten(jarvis, k, clean):
    _st["last"] = k["name"]
    jarvis.log(f"Kontext: {k['name']} ist aktiv -> verstehe es als: {k['praefix']} {clean}")
    jarvis.handle(f"{k['praefix']} {clean}", True)


class _Gate:
    def __init__(self, jarvis):
        self.j = jarvis
        self.k = None

    def match(self, t):
        if not _st["on"] or GLOBAL.match(t):
            return None
        k = kontext_aus_titel()
        if not k or not k["direkt"] or not passt(k, t):
            return None
        self.k = k
        return re.match(r"(?s).+", t)


def register(jarvis):
    gate = _Gate(jarvis)

    def gate_fn(j, m, clean):
        umleiten(j, gate.k, clean)

    jarvis.commands.insert(0, (gate, gate_fn))

    def nach_vorn():
        entry = (gate, gate_fn)
        try:
            jarvis.commands.remove(entry)
        except ValueError:
            pass
        jarvis.commands.insert(0, entry)
    jarvis.root.after(2500, nach_vorn)

    orig_interpret = jarvis.ai_interpret
    orig_execute = jarvis.execute

    def ai_interpret(text):
        if _st["on"] and not GLOBAL.match(text.strip().lower()):
            k = kontext_aus_titel()
            if k and not passt(k, text):
                k = None
            if not k and not kontext_aus_titel():
                cand = kontext_aus_bildschirm(jarvis)
                if cand and passt(cand, text):
                    k = cand
            if k:
                umleiten(jarvis, k, text)
                return {"action": "__umgeleitet__", "arg": ""}
        return orig_interpret(text)

    def execute(act):
        if isinstance(act, dict) and act.get("action") == "__umgeleitet__":
            return
        return orig_execute(act)
    jarvis.ai_interpret = ai_interpret
    jarvis.execute = execute

    def set_on(on):
        _st["on"] = on
        b = _st["btn"]
        if b is not None:
            jarvis.root.after(0, lambda: b.configure(text="KONTEXT: AN" if on else "KONTEXT: AUS"))
        jarvis.log("Kontext-Erkennung " + ("an." if on else "aus."))
        _say(jarvis, "Kontext ist " + ("an." if on else "aus."))

    try:
        from tkinter import ttk
        b = ttk.Button(jarvis.btn.master, text="KONTEXT: AN" if _st["on"] else "KONTEXT: AUS",
                       command=lambda: set_on(not _st["on"]))
        b.pack(side="right")
        _st["btn"] = b
    except Exception as e:
        jarvis.log(f"Kontext: Knopf konnte nicht angelegt werden ({e})")
    jarvis.commands.insert(0, (re.compile(
        r"^(?:schalte?\s+)?(?:die\s+)?kontext(?:\s?-?erkennung)?\s+(?P<s>an|aus|ein)\b", re.I),
        lambda j, m, t: set_on(m.group("s") in ("an", "ein"))))
    jarvis.log("Kontext-Plugin bereit: Jarvis merkt, ob Minecraft, Unity oder ein Editor vorne ist.")

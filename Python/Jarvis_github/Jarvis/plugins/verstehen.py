import collections
import difflib
import json
import re
import threading
import time

KATALOG = [
    "öffne <Programm>", "suche <Begriff>", "schreibe <Text>", "wechsle zu <Fenster>", "frag Ollama <Frage>", "einfügen",
    "Minecraft komm in meine Welt", "Minecraft hole <n> Holz", "Minecraft folge mir", "Minecraft komm her",
    "Minecraft baue ein Haus", "Minecraft hör auf", "Minecraft was hast du im Inventar", "Minecraft sei selbstständig",
    "Minecraft suche eine Höhle", "Minecraft beschütze mich",
    "Unity erstelle <Objekt>", "Unity mach <Änderung an der Szene>", "Unity Agent <Ziel für ein ganzes Spiel/Feature>",
    "Unity teste das Spiel", "Unity ordne das Projekt", "Unity fix die Fehler", "Unity spiele", "Unity stoppe",
    "Unity das sieht falsch aus", "Unity mach alles rückgängig", "Unity mach weiter",
    "Agent <Programmieraufgabe>", "recherchiere <Frage>", "git status", "committe das", "erkläre mir das Projekt",
    "installiere <Programm>", "mein Speicherplatz ist voll", "ich hatte einen Bluescreen", "repariere Windows",
    "Internet geht nicht", "mein PC ist langsam",
    "was siehst du auf dem Bildschirm", "schau auf den Bildschirm <Frage>", "modelliere <Objekt>",
    "Sparmodus an", "Sparmodus aus", "Speicher freigeben", "Profil", "Zentrale öffnen",
    "Ansicht klassisch", "sei still",
]
FEST = [k for k in KATALOG if "<" not in k]

HOERFEHLER = [
    (r"\b(?:mein\s?kraft|mine\s?kraft|mein\s?craft|mine\s?craft|minecraft?t?)\b", "Minecraft"),
    (r"\b(?:juni?ti|ju\s?niti|unitie|junity|uniti|juniti)\b", "Unity"),
    (r"\b(?:cord|kord|kot)\s?agent\b", "Agent"),
    (r"\b(?:rees?ers?chier\w*|recherschier\w*|recherchir\w*)\b", "recherchiere"),
    (r"\bgit\s?hub\b", "GitHub"),
    (r"\b(?:blue\s?screen|blau\s?bildschirm|blauen?\s?bildschirm)\b", "Bluescreen"),
    (r"\bspeicher\s?platz\b", "Speicherplatz"),
    (r"\bspar\s?modus\b", "Sparmodus"),
]
JA = re.compile(r"^(?:ja|jap|jo|jawohl|genau|richtig|stimmt|mach|mach\s+das|klar|gerne|okay|ok|yes|bitte|passt)\b", re.I)
NEIN = re.compile(r"^(?:nein|nee|nö|nicht|falsch|abbrechen|stopp?|vergiss\s+es|lass\s+(?:es|das))\b", re.I)
FRAGE = re.compile(r"^(?:wer|was|wie|wo|wann|warum|wieso|weshalb|welche[rsnm]?|wieviel\w*|gibt\s+es|kannst\s+du\s+mir\s+(?:sagen|erklären)|"
                   r"erklär\w*|sag\s+mir)\b|\?$", re.I)

_st = {"guard": False, "pending": None, "pending_t": 0.0, "hist": collections.deque(maxlen=4)}

SYSTEM = """You are the command router of a German voice assistant called Jarvis. The user's sentence may contain
speech-recognition errors, slang or be vague. Rewrite it into EXACTLY ONE of the known commands below (fill the <slots>
with the user's words, keep German), or decide it is a general question/chat, or that you cannot tell.
Known commands:
{katalog}
Context: front window = "{front}". Recent commands: {hist}
Reply ONLY with JSON: {{"command":"<one command, slots filled>"|"", "confidence":0.0-1.0, "question":true|false}}
- "command" empty and "question" true  -> the user asks something / chats (answer is generated elsewhere).
- Use the front window and recent commands to resolve "das", "nochmal", "weiter", "hier".
- Unity or Minecraft commands only if it makes sense for the sentence or the front window.
- If two commands are plausible, pick the likelier one and lower the confidence (0.5-0.7)."""


def fix_hoerfehler(t):
    for rx, rep in HOERFEHLER:
        t = re.sub(rx, rep, t, flags=re.I)
    return t


def front_title():
    try:
        import pygetwindow as gw
        return (gw.getActiveWindowTitle() or "")[:80]
    except Exception:
        return ""


def nahe_feste_wendung(t, schwelle=0.82):
    t = t.lower().strip(" ,.!?")
    best, score = None, 0.0
    for k in FEST:
        r = difflib.SequenceMatcher(None, t, k.lower()).ratio()
        if r > score:
            best, score = k, r
    return (best, score) if score >= schwelle else (None, score)


def route(jarvis, text, llm=None):
    k, sc = nahe_feste_wendung(text)
    if k:
        return "run", k
    user = text.strip()
    prompt = SYSTEM.format(katalog="\n".join("- " + c for c in KATALOG), front=front_title() or "unknown",
                           hist=" | ".join(_st["hist"]) or "none")
    raw = (llm or (lambda s, u: jarvis._ollama(s, u, json_mode=True)))(prompt, user)
    try:
        d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except ValueError:
        return "none", ""
    cmd = str(d.get("command") or "").strip()
    try:
        conf = float(d.get("confidence", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    if cmd and "<" not in cmd:
        return ("run" if conf >= 0.75 else ("ask" if conf >= 0.45 else "none")), cmd
    if d.get("question") or FRAGE.search(user):
        return "chat", user
    return "none", ""


def smart_interpret(jarvis, orig_interpret, text):
    if _st["guard"]:
        return orig_interpret(text)
    try:
        kind, val = route(jarvis, text)
    except Exception as e:
        jarvis.log(f"Verstehen: KI-Fehler {e}")
        return orig_interpret(text)
    if kind == "run":
        jarvis.log(f"Verstanden als: {val}")
        _run(jarvis, val)
        return {"action": "none", "arg": ""}
    if kind == "ask":
        _st["pending"], _st["pending_t"] = val, time.time()
        jarvis.log(f'Meinst du: "{val}"?  (ja / nein)')
        say = getattr(jarvis, "say", None)
        if say:
            say(f"Meinst du {val}?")
        return {"action": "none", "arg": ""}
    if kind == "chat":
        jarvis.log("Verstanden als Frage, ich frage Ollama.")
        jarvis.ask_local(val)
        return {"action": "none", "arg": ""}
    return orig_interpret(text)


def _run(jarvis, cmd):
    _st["guard"] = True
    try:
        _st["orig_handle"]("jarvis " + cmd, True)
    finally:
        _st["guard"] = False


def register(jarvis):
    orig_handle = jarvis.handle
    orig_interpret = jarvis.ai_interpret
    _st["orig_handle"] = orig_handle

    def handle(text, force=False):
        t = fix_hoerfehler(" ".join(str(text).split()))
        low = re.sub(r"^(?:jarvis|travis|jarwis)[ ,]+", "", t.strip(), flags=re.I).strip(" ,.!?").lower()
        pend = _st["pending"] if time.time() - _st["pending_t"] < 25 else None
        if pend and low:
            if JA.match(low):
                _st["pending"] = None
                jarvis.log(f"Okay: {pend}")
                _st["hist"].append(pend)
                threading.Thread(target=_run, args=(jarvis, pend), daemon=True).start()
                return
            if NEIN.match(low):
                _st["pending"] = None
                jarvis.log("Okay, vergessen.")
                return
            _st["pending"] = None
        if low and not _st["guard"]:
            _st["hist"].append(low[:60])
        return orig_handle(t, force)

    jarvis.handle = handle
    jarvis.ai_interpret = lambda text: smart_interpret(jarvis, orig_interpret, text)
    jarvis.log('Verstehen-Plugin bereit: Hörfehler-Korrektur, sinngemäße Befehle, Rückfragen ("Meinst du ...?").')

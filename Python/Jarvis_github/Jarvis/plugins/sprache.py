import asyncio
import ctypes
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import uuid

VOICE = "de-DE-KatjaNeural"
RATE = "+15%"
AKTIV = True
MAX_ZEICHEN = 350

try:
    import edge_tts
except Exception:
    edge_tts = None

_q = queue.Queue()
_st = {"on": AKTIV, "speaking": False, "until": 0.0, "gen": 0,
       "alias": None, "proc": None, "edge_off": 0.0, "btn": None}


def _clean(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_#>|~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_ZEICHEN:
        cut = text[:MAX_ZEICHEN]
        i = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[:i + 1] if i > 80 else cut
    return text


def _enqueue(text):
    if not _st["on"] or not text:
        return
    _st["until"] = max(_st["until"], time.time() + 2)
    _q.put((text, _st["gen"]))


def say(text):
    _enqueue(_clean(text))


def shut_up():
    _st["gen"] += 1
    try:
        while True:
            _q.get_nowait()
    except queue.Empty:
        pass
    alias = _st["alias"]
    if alias:
        try:
            ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, None)
        except Exception:
            pass
    proc = _st["proc"]
    if proc and proc.poll() is None:
        proc.terminate()


def _play_mp3(path):
    mci = ctypes.windll.winmm.mciSendStringW
    alias = "jv" + uuid.uuid4().hex[:6]
    if mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, None) != 0:
        raise RuntimeError("MP3 konnte nicht abgespielt werden")
    _st["alias"] = alias
    try:
        mci(f"play {alias} wait", None, 0, None)
    finally:
        mci(f"close {alias}", None, 0, None)
        _st["alias"] = None


def _speak_edge(text):
    path = os.path.join(tempfile.gettempdir(), f"jarvis_tts_{uuid.uuid4().hex[:8]}.mp3")

    async def run():
        await edge_tts.Communicate(text, VOICE, rate=RATE).save(path)

    try:
        asyncio.run(run())
        _play_mp3(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _speak_windows(text):
    ps = ("Add-Type -AssemblyName System.Speech;"
          "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          "$v=$s.GetInstalledVoices()|Where-Object{$_.VoiceInfo.Culture.Name -like 'de*'}"
          "|Select-Object -First 1;"
          "if($v){$s.SelectVoice($v.VoiceInfo.Name)};"
          "$s.Speak($env:JARVIS_TTS)")
    p = subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", ps],
        env=dict(os.environ, JARVIS_TTS=text),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _st["proc"] = p
    try:
        p.wait()
    finally:
        _st["proc"] = None


def _worker(jarvis):
    while True:
        text, gen = _q.get()
        if gen != _st["gen"]:
            continue
        _st["speaking"] = True
        try:
            done = False
            if edge_tts is not None and time.time() >= _st["edge_off"]:
                try:
                    _speak_edge(text)
                    done = True
                except Exception as e:
                    _st["edge_off"] = time.time() + 600
                    jarvis.log(f"Sprachausgabe: edge-tts geht gerade nicht ({str(e)[:60]}). "
                               "10 Minuten lang Windows-Stimme. Meist hilft: pip install -U edge-tts")
            if not done and gen == _st["gen"]:
                _speak_windows(text)
        except Exception as e:
            jarvis.log(f"Sprachausgabe-Fehler: {e}")
        finally:
            _st["speaking"] = False
            _st["until"] = time.time() + 1.5


def _set_on(jarvis, on):
    _st["on"] = on
    btn = _st["btn"]
    if btn is not None:
        jarvis.root.after(0, lambda: btn.configure(text="STIMME: AN" if on else "STIMME: AUS"))
    jarvis.log("Sprachausgabe " + ("an." if on else "aus."))
    if on:
        say("Sprachausgabe ist an.")
    else:
        shut_up()


def _add_button(jarvis):
    from tkinter import ttk
    btn = ttk.Button(jarvis.btn.master, text="STIMME: AN" if _st["on"] else "STIMME: AUS",
                     command=lambda: _set_on(jarvis, not _st["on"]))
    btn.pack(side="right")
    _st["btn"] = btn


def _toggle(jarvis, m, text):
    _set_on(jarvis, m.group("s") in ("an", "ein"))


def _quiet(jarvis, m, text):
    shut_up()
    jarvis.log("Still.")


def _test(jarvis, m, text):
    _st["on"] = True
    say("Hallo, ich bin Jarvis. So klinge ich jetzt.")


def _gender(jarvis, m, text):
    global VOICE
    male = m.group("g").startswith(("männ", "mann"))
    VOICE = "de-DE-ConradNeural" if male else "de-DE-KatjaNeural"
    jarvis.log(f"Stimme: {VOICE}")
    say("So klinge ich jetzt.")


def register(jarvis):
    threading.Thread(target=_worker, args=(jarvis,), daemon=True).start()
    jarvis.say = say
    try:
        _add_button(jarvis)
    except Exception as e:
        jarvis.log(f"Sprachausgabe: Knopf konnte nicht angelegt werden ({e})")

    orig_handle = jarvis.handle

    def handle(text, force=False):
        if (_st["speaking"] or time.time() < _st["until"]) and not force:
            if not re.search(r"\b(still|ruhe|stopp?|aus)\b", text.lower()):
                return
        return orig_handle(text, force)
    jarvis.handle = handle

    orig_ollama = jarvis._ollama

    def _ollama(system, user, json_mode=False):
        ans = orig_ollama(system, user, json_mode)
        jarvis._tts_last = ans
        return ans
    jarvis._ollama = _ollama

    orig_ask = jarvis.ask_local

    def ask_local(prompt):
        jarvis._tts_last = None
        orig_ask(prompt)
        ans = getattr(jarvis, "_tts_last", None)
        if ans:
            spoken = _clean(ans)
            if "```" in ans:
                spoken = (spoken + " " if spoken else "") + "Der Code ist in der Zwischenablage."
            _enqueue(spoken)
    jarvis.ask_local = ask_local

    jarvis.commands.insert(0, (re.compile(
        r"^(?:schalte?\s+)?(?:die\s+)?(?:sprachausgabe|stimme|vorlesen)\s+(?P<s>an|aus|ein)\b",
        re.I), _toggle))
    jarvis.commands.insert(0, (re.compile(
        r"^(?:sei\s+(?:still|ruhig)|ruhe|halt\s+die\s+klappe|hör\s+auf(?:\s+zu\s+(?:sprechen|reden))?"
        r"|stopp?)\W*$", re.I), _quiet))
    jarvis.commands.insert(0, (re.compile(
        r"^(?:teste?\s+(?:die\s+)?(?:stimme|sprachausgabe)|sprich(?:\s+mit\s+mir)?)\W*$", re.I), _test))
    jarvis.commands.insert(0, (re.compile(
        r"^(?:stimme|sprich)\s+(?:wie\s+(?:ein\s+)?)?(?P<g>männlich\w*|weiblich\w*|mann|frau)\W*$",
        re.I), _gender))

    if edge_tts is None:
        jarvis.log("Sprachausgabe: für die bessere Stimme in CMD 'pip install edge-tts' ausführen "
                   "(bis dahin: Windows-Stimme).")
    else:
        jarvis.log('Sprachausgabe bereit (Stimme: ' + VOICE + '). "Jarvis sei still" bricht ab.')
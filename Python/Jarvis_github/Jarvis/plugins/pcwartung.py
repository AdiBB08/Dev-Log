import ctypes
import heapq
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_SUCHE_SEK = 45
GROSSE_DATEI_MB = 100

try:
    from tkinter import messagebox
except Exception:
    messagebox = None


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def ja_nein(jarvis, titel, text):
    ans = {}
    ev = threading.Event()

    def _ask():
        try:
            jarvis.root.attributes("-topmost", False)
            ans["v"] = messagebox.askyesno(titel, text, parent=jarvis.root)
            jarvis.root.attributes("-topmost", True)
        except Exception:
            ans["v"] = False
        finally:
            ev.set()
    jarvis.root.after(0, _ask)
    ev.wait()
    return ans.get("v", False)


def ps(script, timeout=120):
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=NO_WIN)
        return (r.stdout or "").strip(), r.returncode
    except Exception as e:
        return str(e), -1


def als_admin(jarvis, titel, kommandos, timeout=3600):
    safe = " & ".join(kommandos).replace("'", "''")
    cmd = f"/c title {titel} & {safe} & echo. & echo Fertig. Taste druecken zum Schliessen. & pause >nul"
    out, rc = ps(f"Start-Process cmd -ArgumentList '{cmd}' -Verb RunAs -Wait", timeout)
    if rc != 0:
        jarvis.log("Wartung: Ohne Admin-Bestätigung (Windows-Abfrage) geht das nicht.")
        _say(jarvis, "Ohne Admin Bestätigung kann ich das nicht machen.")
        return False
    return True


def gb(n):
    return f"{n / 1024 ** 3:.1f} GB"


def mb(n):
    return f"{n / 1024 ** 2:.0f} MB"


def dir_size(path, deadline=None):
    total = 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
        if deadline and time.time() > deadline:
            break
    return total


def clean_dir(path):
    if not os.path.isdir(path):
        return 0
    before = dir_size(path)
    try:
        entries = list(os.scandir(path))
    except OSError:
        return 0
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                shutil.rmtree(e.path, ignore_errors=True)
            else:
                os.remove(e.path)
        except OSError:
            pass
    return max(0, before - dir_size(path))


def erklaere(jarvis, fakten, aufgabe):
    try:
        if not (jarvis._ollama_up() or jarvis.start_ollama()):
            return ""
        system = ("Du bist ein ruhiger, präziser Windows-Techniker. Antworte auf Deutsch, maximal 120 Wörter, "
                  "in einfachen Sätzen, ohne Markdown. Erfinde nichts, stütze dich nur auf die Fakten. " + aufgabe)
        return re.sub(r"<think>.*?</think>", "", jarvis._ollama(system, fakten), flags=re.S).strip()
    except Exception as e:
        jarvis.log(f"Wartung: KI nicht erreichbar ({e})")
        return ""


def winget_ok():
    return shutil.which("winget") is not None


def winget_suche(name):
    out, rc = ps(f'winget search "{name}" --source winget --accept-source-agreements', 90)
    lines = [l for l in out.splitlines() if l.strip()]
    hi = next((i for i, l in enumerate(lines) if re.match(r"^-{5,}", l.strip())), None)
    if hi is None or hi < 1:
        return []
    head = lines[hi - 1]
    mid = re.search(r"\bId\b", head)
    ver = re.search(r"\b(?:Version|Versionsnummer)\b", head)
    if not mid:
        return []
    res = []
    for l in lines[hi + 1:]:
        n = l[:mid.start()].strip()
        i = (l[mid.start():ver.start()] if ver else l[mid.start():]).strip()
        if n and i and " " not in i:
            res.append((n, i))
    return res[:6]


def beste(name, treffer):
    q = re.sub(r"[^a-z0-9]", "", name.lower())
    for n, i in treffer:
        if re.sub(r"[^a-z0-9]", "", n.lower()) == q or i.lower().split(".")[-1] == q:
            return (n, i)
    return treffer[0] if treffer else None


def namen_aus(satz):
    s = re.sub(r"\b(?:bitte|mir|mal|das|den|die|programm|app|anwendung|software|auf\s+meinem\s+(?:pc|computer|rechner|laptop)|"
               r"auf\s+dem\s+(?:pc|computer))\b", " ", satz, flags=re.I)
    parts = re.split(r"\s*(?:,|\bund\b|\bsowie\b)\s*", s)
    return [p.strip(" .!?") for p in parts if p.strip(" .!?")][:5]


def installiere(jarvis, namen, entfernen=False):
    if not winget_ok():
        jarvis.log("Wartung: 'winget' fehlt. In Windows 10/11 über den Microsoft Store 'App-Installer' installieren/aktualisieren.")
        _say(jarvis, "Der Windows Paketmanager winget fehlt.")
        return
    for name in namen:
        jarvis.log(f"Wartung: suche '{name}' ...")
        treffer = winget_suche(name)
        pick = beste(name, treffer)
        if not pick:
            jarvis.log(f"Wartung: '{name}' nicht gefunden. Tipp: den englischen Namen sagen (z.B. 'Visual Studio Code').")
            _say(jarvis, f"Ich finde {name} nicht.")
            continue
        andere = [f"{n} ({i})" for n, i in treffer if (n, i) != pick][:3]
        frage = (f"Soll Jarvis {'DEINSTALLIEREN' if entfernen else 'installieren'}:\n\n  {pick[0]}\n  ({pick[1]})\n"
                 + ("\nAndere Treffer: " + ", ".join(andere) if andere else "")
                 + "\n\nQuelle: winget (Microsoft-Paketkatalog). Eventuell erscheint die Windows-Abfrage (Admin).")
        if not ja_nein(jarvis, "Jarvis – Programm", frage):
            jarvis.log(f"Wartung: {pick[0]} übersprungen.")
            continue
        jarvis.log(f"Wartung: {'entferne' if entfernen else 'installiere'} {pick[0]} ... (kann einige Minuten dauern)")
        if entfernen:
            args = f'winget uninstall --id {pick[1]} -e --silent --accept-source-agreements'
        else:
            args = (f'winget install --id {pick[1]} -e --source winget --silent '
                    f'--accept-package-agreements --accept-source-agreements')
        out, rc = ps(args, 1800)
        low = out.lower()
        if rc == 0:
            jarvis.log(f"Wartung: {pick[0]} ist {'entfernt' if entfernen else 'installiert'}.")
            _say(jarvis, f"{pick[0]} ist {'entfernt' if entfernen else 'installiert'}.")
        elif "already installed" in low or "bereits installiert" in low:
            jarvis.log(f"Wartung: {pick[0]} ist schon installiert.")
            _say(jarvis, f"{pick[0]} ist schon installiert.")
        else:
            jarvis.log("Wartung: Fehlgeschlagen:\n" + out[-500:])
            _say(jarvis, f"Das hat bei {pick[0]} nicht geklappt.")


def laufwerke():
    res = []
    for c in "CDEFGHIJ":
        p = f"{c}:\\"
        if os.path.exists(p):
            try:
                u = shutil.disk_usage(p)
                res.append((c, u.free, u.total))
            except OSError:
                pass
    return res


def aufraeum_ziele():
    local = os.environ.get("LOCALAPPDATA", "")
    win = os.environ.get("WINDIR", r"C:\Windows")
    prog = os.environ.get("PROGRAMDATA", "")
    z = [("Temp-Dateien", tempfile.gettempdir()),
         ("Windows-Temp", os.path.join(win, "Temp")),
         ("Windows-Update-Downloads", os.path.join(win, "SoftwareDistribution", "Download")),
         ("Internet-Zwischenspeicher", os.path.join(local, "Microsoft", "Windows", "INetCache")),
         ("Absturzberichte", os.path.join(local, "CrashDumps")),
         ("Fehlerberichte", os.path.join(prog, "Microsoft", "Windows", "WER")),
         ("pip-Cache", os.path.join(local, "pip", "Cache")),
         ("npm-Cache", os.path.join(local, "npm-cache"))]
    return [(n, p) for n, p in z if p and os.path.isdir(p)]


def grosse_ordner(roots, deadline, n=8):
    sizes = []
    for root in roots:
        try:
            kids = [e.path for e in os.scandir(root) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for k in kids:
            if time.time() > deadline:
                break
            sizes.append((dir_size(k, deadline), k))
    return heapq.nlargest(n, sizes)


def grosse_dateien(roots, deadline, n=8, min_mb=GROSSE_DATEI_MB):
    heap = []
    for root in roots:
        for d, dirs, files in os.walk(root, onerror=lambda e: None):
            dirs[:] = [x for x in dirs if x.lower() not in ("appdata", "node_modules", ".git")]
            for f in files:
                try:
                    s = os.lstat(os.path.join(d, f)).st_size
                except OSError:
                    continue
                if s >= min_mb * 1024 ** 2:
                    heapq.heappush(heap, (s, os.path.join(d, f)))
                    if len(heap) > n:
                        heapq.heappop(heap)
            if time.time() > deadline:
                break
    return sorted(heap, reverse=True)


def speicher(jarvis):
    jarvis.log("Wartung: analysiere den Speicherplatz (das dauert bis zu einer Minute) ...")
    home = os.path.expanduser("~")
    drives = laufwerke()
    for c, free, total in drives:
        jarvis.log(f"  Laufwerk {c}: {gb(free)} frei von {gb(total)}")
    deadline = time.time() + MAX_SUCHE_SEK
    ziele = [(n, p, dir_size(p, deadline)) for n, p in aufraeum_ziele()]
    ziele = [z for z in ziele if z[2] > 5 * 1024 ** 2]
    summe = sum(z[2] for z in ziele)
    jarvis.log("Wartung: sicher aufräumbar:" + ("" if ziele else " (nichts Nennenswertes)"))
    for n, p, s in sorted(ziele, key=lambda z: -z[2]):
        jarvis.log(f"  {mb(s):>9}  {n}")
    local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
    ordner = grosse_ordner([home, local], deadline)
    if ordner:
        jarvis.log("Wartung: größte Ordner (hier liegt dein Platz):")
        for s, p in ordner:
            jarvis.log(f"  {gb(s):>9}  {p}")
    dateien = grosse_dateien([os.path.join(home, d) for d in ("Downloads", "Desktop", "Videos", "Documents")], deadline)
    if dateien:
        jarvis.log(f"Wartung: größte Dateien (über {GROSSE_DATEI_MB} MB, nur Anzeige - die löschst du selbst):")
        for s, p in dateien:
            jarvis.log(f"  {gb(s):>9}  {p}")
    c = next((d for d in drives if d[0] == "C"), drives[0] if drives else None)
    if c:
        _say(jarvis, f"Auf {c[0]} sind noch {c[1] / 1024 ** 3:.0f} Gigabyte frei.")
    jarvis.log("Wartung: Tipp: 'Einstellungen > System > Speicher' und 'Datenträgerbereinigung' (cleanmgr) zeigen auch "
               "Windows.old und alte Updates.")
    if not ziele and not drives:
        return
    text = ("Jarvis kann diese sicheren Dinge löschen (keine eigenen Dateien):\n\n"
            + "\n".join(f"  {mb(s):>8}  {n}" for n, p, s in sorted(ziele, key=lambda z: -z[2]))
            + "\n  + Papierkorb leeren\n\nZusammen ca. " + gb(summe) + " (plus Papierkorb). Jetzt aufräumen?")
    if not ja_nein(jarvis, "Jarvis – Aufräumen", text):
        jarvis.log("Wartung: nichts gelöscht.")
        return
    vorher = c[1] if c else 0
    frei = 0
    for n, p, s in ziele:
        frei += clean_dir(p)
    ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue", 120)
    nachher = laufwerke()
    nc = next((d for d in nachher if d[0] == "C"), None)
    real = (nc[1] - vorher) if nc else frei
    jarvis.log(f"Wartung: aufgeräumt, jetzt {gb(nc[1]) if nc else '?'} frei auf C (gewonnen: {gb(max(real, frei))}).")
    _say(jarvis, f"Fertig. Ich habe etwa {max(real, frei) / 1024 ** 3:.1f} Gigabyte frei gemacht.")


BUGCHECKS = {
    0x0A: ("IRQL_NOT_LESS_OR_EQUAL", "Treiber oder Hardware greift falsch auf Speicher zu. Meist ein kürzlich installierter Treiber oder defekter RAM."),
    0x1A: ("MEMORY_MANAGEMENT", "Speicherproblem: oft defekter Arbeitsspeicher oder falsche RAM-Einstellungen (XMP)."),
    0x1E: ("KMODE_EXCEPTION_NOT_HANDLED", "Ein Treiber ist abgestürzt. Oft Grafik-, Netzwerk- oder Antivirus-Treiber."),
    0x24: ("NTFS_FILE_SYSTEM", "Dateisystemfehler: Festplatte/SSD prüfen (chkdsk), Kabel/Anschluss, Laufwerk-Gesundheit."),
    0x3B: ("SYSTEM_SERVICE_EXCEPTION", "Treiberfehler, häufig Grafikkarte oder Sicherheitssoftware."),
    0x4E: ("PFN_LIST_CORRUPT", "Speicherverwaltung beschädigt: Treiber oder RAM."),
    0x50: ("PAGE_FAULT_IN_NONPAGED_AREA", "Ungültiger Speicherzugriff: defekter RAM, fehlerhafter Treiber oder beschädigtes Dateisystem."),
    0x7A: ("KERNEL_DATA_INPAGE_ERROR", "Daten konnten nicht von der Platte geladen werden: Festplatte/SSD, Kabel oder Controller."),
    0x7B: ("INACCESSIBLE_BOOT_DEVICE", "Windows kommt nicht an die Startplatte: Speichertreiber, BIOS-Modus (AHCI/RAID) oder Platte."),
    0x7E: ("SYSTEM_THREAD_EXCEPTION_NOT_HANDLED", "Ein Systemtreiber ist abgestürzt (der Name steht oft im Blue-Screen)."),
    0x9F: ("DRIVER_POWER_STATE_FAILURE", "Treiber reagiert beim Energiesparen/Aufwachen nicht: Treiber aktualisieren, Schnellstart deaktivieren."),
    0xA0: ("INTERNAL_POWER_ERROR", "Fehler in der Energieverwaltung: Treiber/BIOS aktualisieren."),
    0xC2: ("BAD_POOL_CALLER", "Treiber fordert Speicher falsch an: zuletzt installierte Treiber/Programme prüfen."),
    0xC4: ("DRIVER_VERIFIER_DETECTED_VIOLATION", "Treiberprüfung hat einen Fehler gefunden."),
    0xD1: ("DRIVER_IRQL_NOT_LESS_OR_EQUAL", "Fehlerhafter Treiber, sehr oft Netzwerk (WLAN/LAN) oder Grafik."),
    0xEF: ("CRITICAL_PROCESS_DIED", "Ein wichtiger Windows-Prozess ist beendet worden: Systemdateien reparieren, Platte prüfen."),
    0xF4: ("CRITICAL_OBJECT_TERMINATION", "Wichtiger Systemprozess endete: oft Festplatte/SSD-Problem."),
    0x101: ("CLOCK_WATCHDOG_TIMEOUT", "CPU reagiert nicht: BIOS-Update, Übertaktung zurücknehmen, Überhitzung prüfen."),
    0x109: ("CRITICAL_STRUCTURE_CORRUPTION", "Kernspeicher verändert: Treiber/Malware oder defekter RAM."),
    0x116: ("VIDEO_TDR_FAILURE", "Grafiktreiber reagiert nicht: Grafiktreiber sauber neu installieren, Temperatur prüfen."),
    0x119: ("VIDEO_SCHEDULER_INTERNAL_ERROR", "Grafikkarte/Treiber: Treiber neu installieren."),
    0x124: ("WHEA_UNCORRECTABLE_ERROR", "Hardwarefehler (CPU, RAM, Platte, Netzteil) oder Übertaktung/Überhitzung."),
    0x133: ("DPC_WATCHDOG_VIOLATION", "Ein Treiber blockiert zu lange: SSD-Firmware/Treiber (oft Storage) aktualisieren."),
    0x139: ("KERNEL_SECURITY_CHECK_FAILURE", "Beschädigte Daten im Kernel: Treiber, RAM oder Systemdateien."),
    0x13A: ("KERNEL_MODE_HEAP_CORRUPTION", "Treiber beschädigt den Speicher."),
    0x154: ("UNEXPECTED_STORE_EXCEPTION", "Speicherproblem, oft SSD/Festplatte."),
    0x1CA: ("SYNTHETIC_WATCHDOG_TIMEOUT", "Zeitüberschreitung, oft virtuelle Maschine oder Treiber."),
    0xC000021A: ("STATUS_SYSTEM_PROCESS_TERMINATED", "Wichtiger Windows-Prozess abgestürzt: Systemdateien reparieren."),
}
RAM_CODES = {0x1A, 0x4E, 0x50, 0x139, 0x13A, 0x124, 0x109, 0xA, 0xC2}
DISK_CODES = {0x24, 0x7A, 0x7B, 0xF4, 0xEF, 0x154}


def bsod_ereignisse():
    script = (
        "$r=@(); "
        "Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-WER-SystemErrorReporting';Id=1001} "
        "-MaxEvents 5 -ErrorAction SilentlyContinue | ForEach-Object { "
        "if($_.Message -match '0x[0-9a-fA-F]{8}'){ $r += ('{0}|{1}' -f $_.TimeCreated.ToString('s'), $Matches[0]) } }; "
        "Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-Power';Id=41} "
        "-MaxEvents 5 -ErrorAction SilentlyContinue | ForEach-Object { "
        "$c=[int]$_.Properties[0].Value; if($c -ne 0){ $r += ('{0}|0x{1:x8}' -f $_.TimeCreated.ToString('s'), $c) } }; "
        "$r | Sort-Object -Descending | Select-Object -Unique")
    out, rc = ps(script, 60)
    res = []
    for l in out.splitlines():
        m = re.match(r"^(\S+)\|0x([0-9a-fA-F]+)$", l.strip())
        if m:
            res.append((m.group(1), int(m.group(2), 16)))
    return res


def bluescreen(jarvis):
    jarvis.log("Wartung: lese das Ereignisprotokoll nach Bluescreens ...")
    ev = bsod_ereignisse()
    dumps, _ = ps("Get-ChildItem C:\\Windows\\Minidump -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending "
                  "| Select-Object -First 3 | ForEach-Object { '{0}  {1}' -f $_.LastWriteTime.ToString('s'), $_.Name }", 30)
    updates, _ = ps("Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 4 | ForEach-Object "
                    "{ '{0}  {1}' -f $_.InstalledOn.ToString('yyyy-MM-dd'), $_.HotFixID }", 30)
    if not ev:
        jarvis.log("Wartung: Keine Bluescreen-Einträge gefunden (Ereignisse wurden vielleicht gelöscht, oder es war "
                   "ein Stromausfall/Hängenbleiben). Minidumps: " + (dumps or "keine"))
        _say(jarvis, "Ich finde keinen Bluescreen im Protokoll.")
        return
    zeit, code = ev[0]
    name, ursache = BUGCHECKS.get(code, ("unbekannt", "Dieser Stop-Code ist mir nicht bekannt."))
    jarvis.log(f"Wartung: letzter Bluescreen {zeit.replace('T', ' ')}: 0x{code:08X} {name}")
    if len(ev) > 1:
        jarvis.log("  Weitere: " + ", ".join(f"{z[:16].replace('T', ' ')} 0x{c:X}" for z, c in ev[1:4]))
    jarvis.log("  Ursache (allgemein): " + ursache)
    if dumps:
        jarvis.log("  Absturzdateien:\n    " + dumps.replace("\n", "\n    "))
    if updates:
        jarvis.log("  Zuletzt installierte Windows-Updates:\n    " + updates.replace("\n", "\n    "))
    fakten = (f"Bluescreen Stop-Code 0x{code:08X} ({name}) am {zeit}. Bekannte Ursache: {ursache} "
              f"Weitere Abstürze: {len(ev) - 1}. Letzte Updates: {updates or 'unbekannt'}.")
    antwort = erklaere(jarvis, fakten, "Erkläre dem Nutzer, was wahrscheinlich los ist und welche 3 Schritte er der Reihe nach "
                                       "versuchen soll. Sage ehrlich, dass es eine Vermutung ist.")
    if antwort:
        jarvis.log("Wartung: " + antwort)
        _say(jarvis, antwort)
    else:
        _say(jarvis, f"Der letzte Bluescreen hatte den Code {name.replace('_', ' ').lower()}. {ursache}")
    if ja_nein(jarvis, "Jarvis – Windows reparieren",
               f"Bluescreen {name} (0x{code:X}).\n\nSoll Jarvis die Windows-Systemdateien prüfen und reparieren "
               "(sfc + DISM)?\nDauert 10-30 Minuten, Admin-Abfrage erscheint. Der PC bleibt benutzbar."):
        repariere(jarvis, ohne_frage=True)
    if code in DISK_CODES and ja_nein(jarvis, "Jarvis – Festplatte prüfen",
                                      "Der Stop-Code deutet auch auf die Festplatte/SSD hin.\n\nJetzt einen Dateisystem-Scan "
                                      "(chkdsk /scan) starten?"):
        festplatte(jarvis, ohne_frage=True)
    if code in RAM_CODES and ja_nein(jarvis, "Jarvis – Arbeitsspeicher testen",
                                     "Der Stop-Code kann von defektem Arbeitsspeicher kommen.\n\nSoll der Windows-"
                                     "Speichertest beim nächsten Neustart laufen? (Der PC startet dann neu und testet ca. 10-20 Minuten.)"):
        ps("Start-Process mdsched.exe", 30)
        jarvis.log("Wartung: Windows-Speicherdiagnose geöffnet. 'Jetzt neu starten' wählen.")


def repariere(jarvis, ohne_frage=False):
    if not ohne_frage and not ja_nein(jarvis, "Jarvis – Windows reparieren",
                                      "Soll Jarvis Windows-Systemdateien prüfen und reparieren (sfc + DISM)?\n"
                                      "Dauert 10-30 Minuten, die Admin-Abfrage erscheint."):
        return
    jarvis.log("Wartung: starte sfc und DISM (sichtbares Fenster, bitte nicht schließen) ...")
    if als_admin(jarvis, "Jarvis Windows-Reparatur", ["sfc /scannow", "DISM /Online /Cleanup-Image /RestoreHealth", "sfc /scannow"]):
        jarvis.log("Wartung: Reparatur durchgelaufen. Ergebnis stand im Fenster. Bei Änderungen PC neu starten.")
        _say(jarvis, "Die Reparatur ist durchgelaufen. Starte den PC bei Gelegenheit neu.")


def festplatte(jarvis, ohne_frage=False):
    if not ohne_frage and not ja_nein(jarvis, "Jarvis – Festplatte prüfen",
                                      "Jarvis prüft jetzt Laufwerk C: auf Dateisystemfehler (chkdsk /scan, "
                                      "online, ohne Neustart). Admin-Abfrage erscheint. Starten?"):
        return
    if als_admin(jarvis, "Jarvis Festplattenpruefung", ["chkdsk C: /scan"]):
        smart, _ = ps("Get-PhysicalDisk | ForEach-Object { '{0}: {1}' -f $_.FriendlyName, $_.HealthStatus }", 30)
        jarvis.log("Wartung: Gesundheit der Laufwerke: " + (smart or "unbekannt"))
        _say(jarvis, "Die Prüfung ist fertig. Das Ergebnis steht im Fenster und im Log.")


def netzwerk(jarvis):
    jarvis.log("Wartung: teste die Verbindung ...")
    out, _ = ps("$g=(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Select-Object -First 1).NextHop; "
                "'Gateway: ' + $g; "
                "'Router erreichbar: ' + (Test-Connection $g -Count 1 -Quiet -ErrorAction SilentlyContinue); "
                "'Internet (IP): ' + (Test-Connection 1.1.1.1 -Count 1 -Quiet -ErrorAction SilentlyContinue); "
                "'DNS: ' + [bool](Resolve-DnsName example.com -ErrorAction SilentlyContinue)", 40)
    jarvis.log("Wartung: " + out.replace("\n", " | "))
    if "Router erreichbar: False" in out:
        txt = "Dein PC erreicht nicht mal den Router: WLAN neu verbinden, Router aus- und einstecken, Flugmodus prüfen."
        jarvis.log("Wartung: " + txt)
        _say(jarvis, txt)
    elif "Internet (IP): False" in out:
        jarvis.log("Wartung: Router ok, aber kein Internet: Router neu starten oder Provider-Störung.")
        _say(jarvis, "Der Router geht, aber das Internet nicht. Starte den Router neu oder prüfe eine Störung.")
    elif "DNS: False" in out:
        jarvis.log("Wartung: Verbindung ok, aber Namensauflösung (DNS) fehlt.")
    if ja_nein(jarvis, "Jarvis – Netzwerk reparieren",
               out + "\n\nSoll Jarvis den DNS-Cache leeren, die IP erneuern und (mit Admin-Abfrage) Winsock und TCP/IP "
                     "zurücksetzen? Danach ist ein Neustart nötig."):
        ps("ipconfig /flushdns; ipconfig /release; ipconfig /renew", 60)
        if als_admin(jarvis, "Jarvis Netzwerk-Reset", ["netsh winsock reset", "netsh int ip reset"]):
            jarvis.log("Wartung: Netzwerk zurückgesetzt. Bitte den PC neu starten.")
            _say(jarvis, "Das Netzwerk ist zurückgesetzt. Bitte starte den PC neu.")


def langsam(jarvis):
    jarvis.log("Wartung: prüfe, warum der PC langsam ist ...")
    out, _ = ps(
        "$os=Get-CimInstance Win32_OperatingSystem; "
        "'RAM: {0:N1} von {1:N1} GB belegt' -f (($os.TotalVisibleMemorySize-$os.FreePhysicalMemory)/1MB), ($os.TotalVisibleMemorySize/1MB); "
        "'Laufzeit seit Neustart: {0} Tage' -f [int]((Get-Date)-$os.LastBootUpTime).TotalDays; "
        "'Autostart-Programme: ' + (Get-CimInstance Win32_StartupCommand).Count; "
        "'Top nach RAM:'; Get-Process | Sort-Object WS -Descending | Select-Object -First 5 | ForEach-Object "
        "{ '  {0}  {1:N0} MB' -f $_.ProcessName, ($_.WS/1MB) }; "
        "'Top nach CPU-Zeit:'; Get-Process | Sort-Object CPU -Descending | Select-Object -First 3 | ForEach-Object "
        "{ '  {0}  {1:N0} s' -f $_.ProcessName, $_.CPU }", 60)
    drives = ", ".join(f"{c}: {gb(f)} frei" for c, f, t in laufwerke())
    jarvis.log("Wartung:\n" + out + f"\nLaufwerke: {drives}")
    antwort = erklaere(jarvis, out + "\nLaufwerke: " + drives,
                       "Nenne die wahrscheinlichsten Gründe für einen langsamen PC und 3 konkrete Schritte. "
                       "Beende selbst nichts, schlage nur vor.")
    if antwort:
        jarvis.log("Wartung: " + antwort)
        _say(jarvis, antwort)


def explorer_neu(jarvis):
    if ja_nein(jarvis, "Jarvis – Explorer", "Windows-Explorer (Taskleiste, Desktop) neu starten? Die Leiste verschwindet kurz."):
        ps("Stop-Process -Name explorer -Force; Start-Sleep 1; if(-not (Get-Process explorer -ErrorAction SilentlyContinue)){Start-Process explorer}", 20)
        jarvis.log("Wartung: Explorer neu gestartet.")


SKIP = re.compile(r"^(?:öffne|öffnen|starte(?!\s+(?:den\s+)?explorer)|start\b|wechsle|suche|google|frag\w*|schreib\w*|diktiere|"
                  r"tippe|agent\w*|coding|erkläre?\s)", re.I)

RULES = [
    ("deinstall", re.compile(r"^(?:bitte\s+)?(?:deinstallier\w*|entfern\w*\s+(?:das\s+)?programm|lösch\w*\s+(?:das\s+)?programm)\s+(?P<n>.+)$", re.I)),
    ("install", re.compile(r"^(?:bitte\s+)?(?:installier\w*|lad\w*\s+(?:mir\s+)?(?:bitte\s+)?(?P<n2>.+?)\s+(?:herunter|runter)"
                           r"(?:\s+und\s+installier\w*)?)(?:\s+(?:mir\s+)?(?P<n>.+))?$", re.I)),
    ("bsod", re.compile(r"blue\s?-?screen|blauen?\s+bildschirm|\bbsod\b|stop\s?-?code|bugcheck|pc\s+(?:ist\s+)?abgestürzt|"
                        r"computer\s+(?:ist\s+)?abgestürzt|ständig\s+neu\s+gestartet", re.I)),
    ("netz", re.compile(r"(?:internet|wlan|w-lan|wifi|netzwerk|lan)\w*\s+(?:geht|funktioniert|läuft)\s+nicht|kein\s+(?:internet|wlan)|"
                        r"(?:internet|wlan|netzwerk)\w*\s+(?:problem|spinnt|ist\s+weg)|repar\w*\s+(?:das\s+|mein\s+)?(?:internet|netzwerk|wlan)", re.I)),
    ("platte", re.compile(r"(?:prüf|check|scann?)\w*\s+(?:mal\s+)?(?:meine\w*\s+)?(?:festplatte|ssd|laufwerk|platte)|chkdsk", re.I)),
    ("platz", re.compile(r"(?:speicherplatz|festplatte|platte|laufwerk|ssd|c:)\W.*\b(?:voll|knapp|eng|platz)\b|"
                         r"(?:speicherplatz|festplatte|platte|laufwerk|ssd)\s+(?:ist\s+)?(?:voll|knapp)|"
                         r"\b(?:wenig|kein|zu\s+wenig)\s+(?:speicher\w*|platz)|speicherplatz|"
                         r"\bräum\w*\s+(?:mal\s+)?(?:meinen?\s+)?(?:pc|computer|rechner|laptop|festplatte|laufwerk|speicher\w*)?\s*auf|"
                         r"mach\w*\s+(?:mal\s+)?platz|platz\s+schaffen", re.I)),
    ("repair", re.compile(r"repar\w*\s+(?:mal\s+)?(?:mein\w*\s+)?(?:windows|system|pc|computer|rechner|laptop)|systemdateien|\bsfc\b|"
                          r"windows\s+(?:ist\s+)?(?:kaputt|beschädigt)", re.I)),
    ("langsam", re.compile(r"(?:pc|computer|rechner|laptop|windows|system)\s+(?:ist\s+)?(?:so\s+|sehr\s+|total\s+)?"
                           r"(?:langsam|lahm|laggt|hängt|ruckelt)|\blaggt\b|arbeitsspeicher\s+(?:ist\s+)?voll|ram\s+(?:ist\s+)?voll", re.I)),
    ("explorer", re.compile(r"explorer\s+(?:neu\s?start\w*|hängt)|(?:starte|restart)\s+(?:den\s+)?explorer\s+neu", re.I)),
]


def klassifiziere(t):
    t = t.strip()
    if SKIP.match(t):
        return None
    for art, rx in RULES:
        m = rx.search(t) if art in ("bsod", "netz", "platte", "platz", "repair", "langsam", "explorer") else rx.match(t)
        if m:
            return art, m
    return None


class _Match:
    def __init__(self):
        self.last = None

    def match(self, t):
        k = klassifiziere(t)
        if not k:
            return None
        self.last = k
        return re.match(r"(?s).+", t)


def _arbeit(jarvis, art, m, text):
    jarvis.busy = True
    try:
        if art in ("install", "deinstall"):
            name = (m.groupdict().get("n2") or "") + " " + (m.groupdict().get("n") or "")
            namen = namen_aus(name.strip())
            if not namen:
                jarvis.log("Wartung: Was soll ich installieren? z.B. 'Jarvis installiere VLC'.")
                _say(jarvis, "Was soll ich installieren?")
                return
            installiere(jarvis, namen, entfernen=(art == "deinstall"))
        elif art == "platz":
            speicher(jarvis)
        elif art == "bsod":
            bluescreen(jarvis)
        elif art == "repair":
            repariere(jarvis)
        elif art == "platte":
            festplatte(jarvis)
        elif art == "netz":
            netzwerk(jarvis)
        elif art == "langsam":
            langsam(jarvis)
        elif art == "explorer":
            explorer_neu(jarvis)
    except Exception as e:
        jarvis.log(f"Wartung: Fehler: {e}")
    finally:
        jarvis.busy = False


def register(jarvis):
    gate = _Match()

    def fn(j, m, t):
        art, mm = gate.last
        threading.Thread(target=_arbeit, args=(j, art, mm, t), daemon=True).start()
    jarvis.commands.insert(0, (gate, fn))
    jarvis.log('PC-Wartung bereit: "installiere VLC", "mein Speicherplatz ist voll", "ich hatte einen Bluescreen", '
               '"repariere Windows", "Internet geht nicht", "mein PC ist langsam".')

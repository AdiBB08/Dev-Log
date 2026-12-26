import math
import re

BG = "#030d14"
CYAN = "#00e5ff"
CYAN_DIM = "#0e6a7d"
AMBER = "#ffb300"
FONT = "Consolas"
AN = {"v": True}
D = 3.6
TILT = math.radians(22)


def blend(a, b, t):
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(ca, cb))


def _circle(fn, n=48):
    return [fn(2 * math.pi * i / n) for i in range(n + 1)]


LAT = [_circle(lambda t, p=math.radians(d): (math.cos(p) * math.cos(t), math.sin(p), math.cos(p) * math.sin(t)))
       for d in (-60, -30, 0, 30, 60)]
MER = [_circle(lambda t, l=math.radians(d): (math.cos(t) * math.cos(l), math.sin(t), math.cos(t) * math.sin(l)))
       for d in (0, 45, 90, 135)]
RING1 = _circle(lambda t: (1.38 * math.cos(t), 0.0, 1.38 * math.sin(t)))
RING2 = _circle(lambda t: (1.22 * math.cos(t), 0.0, 1.22 * math.sin(t)))
NODES = [(math.cos(math.radians(p)) * math.cos(math.radians(l)), math.sin(math.radians(p)),
          math.cos(math.radians(p)) * math.sin(math.radians(l)))
         for p in (-30, 0, 30) for l in range(0, 360, 45)]


def _rx(p, a):
    x, y, z = p
    return x, y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)


def _ry(p, a):
    x, y, z = p
    return x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a)


def _rz(p, a):
    x, y, z = p
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a), z


def _xf(p, spin, pre):
    if pre:
        p = pre[0](p, pre[1])
    p = _ry(p, spin)
    return _rx(p, TILT)


def _proj(p, R, cx, cy):
    x, y, z = p
    f = D / (D - z)
    return cx + R * x * f, cy - R * y * f, z


def _poly(c, pts, spin, pre, color, R, cx, cy, dim=1.0):
    pr = [_proj(_xf(p, spin, pre), R, cx, cy) for p in pts]
    step = 6
    for i in range(0, len(pr) - 1, step):
        seg = pr[i:i + step + 1]
        zm = sum(q[2] for q in seg) / len(seg)
        t = (0.16 + 0.84 * (zm + 1.4) / 2.8) * dim
        coords = [v for q in seg for v in (q[0], q[1])]
        c.create_line(*coords, fill=blend(BG, color, max(0.0, min(1.0, t))), width=2 if zm > 0.35 else 1)


def register(jarvis):
    orig = jarvis._animate
    st = {"a": 0.0}

    def animate():
        if not AN["v"]:
            return orig()
        c = jarvis.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w < 60:
            jarvis.root.after(150, jarvis._animate)
            return
        state = jarvis._state()
        speed = {"idle": 0.7, "listening": 1.8, "thinking": 6.0}[state]
        color = {"idle": CYAN_DIM, "listening": CYAN, "thinking": AMBER}[state]
        label = {"idle": "STANDBY", "listening": "ICH HÖRE ZU", "thinking": "DENKE NACH"}[state]
        st["a"] = (st["a"] + speed) % 360
        jarvis._level = jarvis._level * 0.8 + jarvis._lvl * 0.2
        a = math.radians(st["a"])

        cx, cy = w // 2, h // 2 - 8
        R = 66 + jarvis._level * 14
        c.delete("all")

        for pts in LAT:
            _poly(c, pts, a, None, color, R, cx, cy)
        for pts in MER:
            _poly(c, pts, a, None, color, R, cx, cy)
        _poly(c, RING1, -a * 1.6, (_rx, math.radians(72)), color, R, cx, cy, 0.9)
        _poly(c, RING2, a * 2.1, (_rz, math.radians(64)), color, R, cx, cy, 0.7)

        for p in NODES:
            x, y, z = _proj(_xf(p, a, None), R, cx, cy)
            if z > 0.15:
                c.create_oval(x - 2, y - 2, x + 2, y + 2, fill=blend(BG, color, 0.55 + 0.45 * z), outline="")

        for ring, spin, pre, k in ((RING1, -a * 1.6, (_rx, math.radians(72)), 3.0),
                                   (RING2, a * 2.1, (_rz, math.radians(64)), -2.3)):
            t = a * k
            base = (ring[0][0] * math.cos(t) - 0, 0.0, ring[0][0] * math.sin(t))
            x, y, z = _proj(_xf(base, spin, pre), R, cx, cy)
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=blend(BG, color, 0.5 + 0.5 * max(0, (z + 1.4) / 2.8)),
                          outline="")

        r0 = 5 + jarvis._level * 5
        c.create_oval(cx - r0 - 4, cy - r0 - 4, cx + r0 + 4, cy + r0 + 4, outline=blend(BG, color, 0.35))
        c.create_oval(cx - r0, cy - r0, cx + r0, cy + r0, fill=color, outline="")

        c.create_text(cx, h - 12, text="J.A.R.V.I.S.  ·  " + label, fill=blend(BG, color, 0.9),
                      font=(FONT, 9, "bold"))
        jarvis.root.after(40 if state != "idle" else 70, jarvis._animate)

    jarvis._animate = animate

    def umschalten(j, m, t):
        AN["v"] = not m.group("m").lower().startswith(("klass", "flach", "2"))
        j.log("Ansicht: " + ("3D." if AN["v"] else "klassisch."))

    jarvis.commands.insert(0, (re.compile(
        r"^(?:ansicht|hud|anzeige|darstellung)\s+(?P<m>3\s?d|drei\s?d|klassisch\w*|flach\w*|2\s?d)\W*$",
        re.I), umschalten))
    jarvis.log('3D-Ansicht aktiv. "Jarvis Ansicht klassisch" schaltet zurück.')

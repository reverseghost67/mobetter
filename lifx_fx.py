"""LIFX scenes and moving effects (color), for the bulbs listed in config "lifx". Local only (LAN, UDP 56700).

Scenes are still looks (one fade, then nothing more is sent). Effects run in a background thread on this PC and keep
sending gentle changes (never more than ~5 messages per second per bulb; LIFX allows 20). Only one effect runs at a
time; starting a scene, another effect, a preset or Music stops the running effect. Bulbs are used in label order
(Base-01, Base-02, ...), which is what "moving" effects travel along.

Everything is audited ("LIFX SCENE", "LIFX EFFECT", "LIFX EFFECT STOP").
"""
import math, random, re, socket, struct, threading, time

SET_COLOR, SET_POWER = 102, 117


def _frame(msg_type, payload, mac):
    proto = 1024 | (1 << 12)
    tgt = bytes.fromhex(mac.replace(":", "")) + b"\0\0"
    return (struct.pack("<HHI", 36 + len(payload), proto, 78) + tgt + b"\0" * 6 + struct.pack("<BB", 0, 0)
            + struct.pack("<QHH", 0, msg_type, 0) + payload)


def C(hue_deg, sat, bright_pct, kelvin=3500):
    """A color: hue in degrees, saturation 0-1, brightness 0-100%."""
    return (int((hue_deg % 360) / 360 * 65535), int(max(0, min(1, sat)) * 65535), int(max(0, min(100, bright_pct)) * 655.35), kelvin)


def W(kelvin, bright_pct):
    """A white."""
    return (0, 0, int(max(0, min(100, bright_pct)) * 655.35), kelvin)


# ---------- still scenes: a list of looks, spread across the bulbs in turn (None = that bulb off) ----------
SCENES = {
    # {"rows": [...]} = one look per row, front (by the TV) to back; without rows in config, the first look is used
    "Movie night": {"rows": [None, W(2200, 3), W(2200, 6), W(2200, 9)]},
    "Cinema blue": {"rows": [None, C(225, 0.9, 3), C(225, 0.9, 5), C(225, 0.9, 7)]},
    "Cozy": [W(2400, 35)],
    "Reading": [W(4000, 85)],
    "Daylight": [W(5500, 100)],
    "Sunset": [C(22, 1, 55), C(340, 0.85, 45), C(280, 0.8, 40), C(38, 1, 55)],
    "Ocean": [C(215, 1, 45), C(185, 0.9, 40), C(198, 0.8, 50)],
    "Forest": [C(120, 0.9, 40), C(85, 0.85, 40), C(155, 0.8, 35)],
    "Neon": [C(300, 1, 60), C(185, 1, 60)],
    "Spa": [C(270, 0.35, 22), C(200, 0.25, 22)],
    "Holiday": [C(0, 1, 50), C(120, 1, 45)],
    "Galaxy": [C(265, 1, 30), C(230, 1, 25), C(300, 0.9, 30), C(250, 0.6, 15)],
}

EFFECTS = {
    "Breathe": "Warm, slow breathing light (about 5 breaths a minute). For meditation.",
    "Fireplace": "Flickering firelight.",
    "Candlelight": "Soft, low candle flicker.",
    "Aurora": "Northern lights: greens, teals and violets drifting.",
    "Ocean waves": "Blue light rolling across the room.",
    "Thunderstorm": "Dark blue with lightning now and then.",
    "Rainbow": "Slow rainbow moving around the room.",
    "Party": "Bright colors jumping every second (no mic needed).",
    "Sunrise": "20 minutes from dark red to full daylight.",
    "Wind down": "30 minutes from warm light to off.",
}


def order_key(label, prefixes):
    """Room order for moving effects: config "lifx_order" lists name prefixes in walking order, e.g. ["LF", "LM", "Back"]
    (front by the TV, middle by the couch, back). Within a prefix, natural number order (01, 02, ...)."""
    label = str(label)
    rank = next((i for i, p in enumerate(prefixes or []) if label.lower().startswith(str(p).lower())), len(prefixes or []))
    nums = [int(n) for n in re.findall(r"\d+", label)]
    return (rank, re.sub(r"\d+", "", label).lower(), nums)


class LifxFx:
    def __init__(self, lifx, audit, on_take=None, order=None, rows=None):
        self.lifx, self.audit, self.order = lifx, audit, list(order or [])
        # rows: [["LF-01","LF-02"], ["LM-01","LM-02"], ...] front to back; bulbs in a row move together in waves
        self.rows = [[str(x).lower() for x in r] for r in (rows or []) if r]
        self.row_of = {}
        self.on_take = on_take  # called before we take the bulbs (e.g. stop Music)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.running, self.stop_ev, self.thread = None, threading.Event(), None
        self.scene, self.lock = None, threading.Lock()

    def _targets(self):
        st = {b["mac"]: b for b in self.lifx.status()}
        order = sorted(self.lifx.macs, key=lambda m: order_key(st.get(m, {}).get("label", m), self.order))
        tg = [(m, self.lifx.ip[m]) for m in order if st.get(m, {}).get("online") and self.lifx.ip.get(m)]
        # row number per bulb (front = 0); without "lifx_rows" every bulb is its own row
        self.row_of, self.nrows = {}, 0
        for i, (m, _) in enumerate(tg):
            lab = str(st.get(m, {}).get("label", "")).lower()
            r = next((k for k, row in enumerate(self.rows) if lab in row), None)
            self.row_of[m] = r if r is not None else (len(self.rows) + i if self.rows else i)
        ranks = sorted(set(self.row_of.values()))
        self.row_of = {m: ranks.index(r) for m, r in self.row_of.items()}
        self.nrows = max(1, len(ranks))
        return tg

    def _send(self, mac, ip, t, payload):
        try:
            self.sock.sendto(_frame(t, payload, mac), (ip, 56700))
        except OSError:
            pass

    def color(self, mac, ip, hsbk, ms):
        h, s, b, k = hsbk
        self._send(mac, ip, SET_COLOR, struct.pack("<BHHHHI", 0, h, s, b, k, int(ms)))

    def power(self, mac, ip, on, ms=0):
        self._send(mac, ip, SET_POWER, struct.pack("<HI", 65535 if on else 0, int(ms)))

    def info(self):
        return {"scenes": list(SCENES), "effects": [{"name": n, "about": a} for n, a in EFFECTS.items()],
                "running": self.running, "scene": self.scene}

    # ---------- scenes ----------
    def apply_scene(self, name, who=""):
        looks = SCENES[name]
        self.stop(quiet=True)
        if self.on_take:
            self.on_take()
        tg = self._targets()
        for i, (mac, ip) in enumerate(tg):
            if isinstance(looks, dict):
                rows = looks["rows"]
                look = rows[min(self.row_of.get(mac, 0), len(rows) - 1)] if self.rows else next(x for x in rows if x)
            else:
                look = looks[i % len(looks)]
            if look is None:
                self.power(mac, ip, False, 1500)
            else:
                self.color(mac, ip, look, 1500)
                self.power(mac, ip, True, 1500)
        self.scene = name
        self.audit(f"{who}  LIFX SCENE {name} on {len(tg)} bulb(s)")
        return self.info()

    # ---------- effects ----------
    def start_effect(self, name, who=""):
        if name not in EFFECTS:
            raise ValueError("unknown effect")
        self.stop(quiet=True)
        if self.on_take:
            self.on_take()
        tg = self._targets()
        if not tg:
            raise RuntimeError("no LIFX bulbs answering")
        self.stop_ev = threading.Event()
        self.running, self.scene = name, None
        fn = getattr(self, "_fx_" + name.lower().replace(" ", "_"))
        self.thread = threading.Thread(target=self._run, args=(fn, tg, self.stop_ev), daemon=True, name="lifx-fx")
        self.thread.start()
        self.audit(f"{who}  LIFX EFFECT {name} on {len(tg)} bulb(s)")
        return self.info()

    def stop(self, quiet=False, who=""):
        if self.running:
            name = self.running
            self.stop_ev.set()
            if self.thread:
                self.thread.join(timeout=2)
            if not quiet:
                self.audit(f"{who}  LIFX EFFECT STOP {name} (lights stay as they are)")
            self.running = None
        return self.info()

    def _run(self, fn, tg, ev):
        try:
            for mac, ip in tg:
                self.power(mac, ip, True, 800)
            fn(tg, ev)
        except Exception as e:  # noqa: BLE001
            self.audit(f"LIFX EFFECT error: {type(e).__name__}: {e}")
        finally:
            if self.stop_ev is ev:
                self.running = None

    @staticmethod
    def _wait(ev, sec):
        return ev.wait(sec)  # True = asked to stop

    # each effect: fn(targets, stop_event)
    def _fx_breathe(self, tg, ev):
        up = True
        for mac, ip in tg:
            self.color(mac, ip, W(2400, 10), 1500)
        if self._wait(ev, 1.6):
            return
        while not ev.is_set():
            look = W(2400, 32 if up else 9)
            for mac, ip in tg:
                self.color(mac, ip, look, 5500)
            up = not up
            if self._wait(ev, 5.6):
                return

    def _flicker(self, tg, ev, lo, hi, kmin, kmax, tmin, tmax):
        nxt = {m: 0.0 for m, _ in tg}
        while not ev.is_set():
            now = time.time()
            for mac, ip in tg:
                if now >= nxt[mac]:
                    dt = random.uniform(tmin, tmax)
                    self.color(mac, ip, C(random.uniform(22, 34), random.uniform(0.75, 1.0), random.uniform(lo, hi),
                                          random.randint(kmin, kmax)), dt * 900)
                    nxt[mac] = now + dt
            if self._wait(ev, 0.05):
                return

    def _fx_fireplace(self, tg, ev):
        self._flicker(tg, ev, 22, 60, 1900, 2300, 0.15, 0.45)

    def _fx_candlelight(self, tg, ev):
        self._flicker(tg, ev, 6, 20, 1600, 2000, 0.25, 0.7)

    def _fx_aurora(self, tg, ev):
        nxt = {m: 0.0 for m, _ in tg}
        while not ev.is_set():
            now = time.time()
            for mac, ip in tg:
                if now >= nxt[mac]:
                    dt = random.uniform(3, 8)
                    hue = random.choice([random.uniform(115, 165), random.uniform(170, 195), random.uniform(265, 300)])
                    self.color(mac, ip, C(hue, random.uniform(0.7, 1), random.uniform(20, 55)), dt * 1000)
                    nxt[mac] = now + dt
            if self._wait(ev, 0.2):
                return

    def _fx_ocean_waves(self, tg, ev):
        t0, n = time.time(), len(tg)
        while not ev.is_set():
            t = time.time() - t0
            for mac, ip in tg:
                ph = 2 * math.pi * (t / 9 - self.row_of.get(mac, 0) / self.nrows)
                self.color(mac, ip, C(205 + 12 * math.sin(ph / 2), 0.9, 28 + 24 * math.sin(ph)), 650)
            if self._wait(ev, 0.6):
                return

    def _fx_thunderstorm(self, tg, ev):
        base = C(228, 0.85, 7)
        for mac, ip in tg:
            self.color(mac, ip, base, 1500)
        while not ev.is_set():
            if self._wait(ev, random.uniform(4, 14)):
                return
            hit = random.sample(tg, k=min(len(tg), random.randint(2, 4)))
            for _ in range(random.choice([1, 1, 2, 3])):
                for mac, ip in hit:
                    self.color(mac, ip, W(6500, 100), 0)
                time.sleep(random.uniform(0.05, 0.09))
                for mac, ip in hit:
                    self.color(mac, ip, base, random.randint(150, 400))
                time.sleep(random.uniform(0.08, 0.25))

    def _fx_rainbow(self, tg, ev):
        t0, n = time.time(), len(tg)
        while not ev.is_set():
            t = time.time() - t0
            for mac, ip in tg:
                self.color(mac, ip, C(t * 6 + self.row_of.get(mac, 0) * 360 / self.nrows, 1, 50), 1100)
            if self._wait(ev, 1.0):
                return

    def _fx_party(self, tg, ev):
        while not ev.is_set():
            hues = random.sample(range(0, 360, 30), k=min(len(tg), 12))
            for i, (mac, ip) in enumerate(tg):
                self.color(mac, ip, C(hues[i % len(hues)], 1, 80), 150)
            if self._wait(ev, 1.0):
                return

    def _ramp(self, tg, ev, steps):
        """steps: [(look, minutes)] each faded over its minutes, one after another."""
        for look, minutes in steps:
            ms = int(minutes * 60000)
            for mac, ip in tg:
                if look == "off":
                    self.power(mac, ip, False, ms)
                else:
                    self.color(mac, ip, look, ms)
            if self._wait(ev, minutes * 60):
                return

    def _fx_sunrise(self, tg, ev):
        for mac, ip in tg:
            self.color(mac, ip, C(5, 1, 1, 1500), 0)
        self._ramp(tg, ev, [(C(18, 1, 25, 2000), 7), (W(2700, 60), 7), (W(5000, 100), 6)])

    def _fx_wind_down(self, tg, ev):
        self._ramp(tg, ev, [(W(2200, 20), 20), ("off", 10)])

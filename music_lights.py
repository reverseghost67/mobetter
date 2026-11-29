"""Music mode for LIFX bulbs: the lights pulse on the beat, in the colors of a light scene. Local only (mic + LAN).

How it works:
- A USB mic (config "mic", a part of its Windows name, e.g. "Snowball") is read in small blocks (~12 ms).
- Each block's bass energy (40-160 Hz) is compared with the last second; a sudden rise above the adaptive threshold is a
  beat (at most one every 0.18 s). Quiet rooms produce no beats: the lights simply rest at the base brightness.
- On a beat every bulb jumps to a peak brightness (scaled by how strong the beat is) and fades back to the base over
  "decay_ms", using the bulb's own fade (one or two UDP messages per bulb per beat: well under LIFX's 20/s limit).
- Colors come from a light scene (config "light_scenes"): each bulb gets one of the scene's colors and the colors move
  one bulb along every "shift_every" beats. A white scene (kelvin only) pulses in that white.
- Starting saves each bulb's color and power; stopping puts them back (1 s fade). Nothing starts by itself.

config.json (all optional except the LIFX bulbs):
    "music": {"mic": "Snowball", "base": 30, "peak": 100, "decay_ms": 300, "sensitivity": 1.6, "shift_every": 8}
"""
import colorsys, socket, struct, threading, time
from collections import deque

SET_COLOR, SET_POWER, GET_COLOR, STATE = 102, 117, 101, 107


def _frame(msg_type, payload, mac, seq=0, res=False):
    proto = 1024 | (1 << 12)  # addressable, not tagged (one bulb)
    tgt = bytes.fromhex(mac.replace(":", "")) + b"\0\0"
    size = 36 + len(payload)
    return (struct.pack("<HHI", size, proto, 77) + tgt + b"\0" * 6 + struct.pack("<BB", 1 if res else 0, seq & 255)
            + struct.pack("<QHH", 0, msg_type, 0) + payload)


def hsbk_from_rgb(rgb, kelvin=3500):
    h, s, v = colorsys.rgb_to_hsv(*(max(0, min(255, c)) / 255 for c in rgb))
    return int(h * 65535), int(s * 65535), kelvin


class MusicLights:
    def __init__(self, lifx, cfg, scenes_getter, audit, order=None):
        self.lifx, self.audit, self.order = lifx, audit, list(order or [])
        self.scenes_getter = scenes_getter  # -> (scenes dict, active scene name or None)
        self.mic = str(cfg.get("mic", "Snowball"))
        self.base = max(1, min(100, int(cfg.get("base", 30))))
        self.peak = max(self.base, min(100, int(cfg.get("peak", 100))))
        self.decay = max(80, min(2000, int(cfg.get("decay_ms", 300))))
        self.sens = max(1.0, min(4.0, float(cfg.get("sensitivity", 1.6))))
        self.shift_every = max(1, int(cfg.get("shift_every", 8)))
        self.style = "Pulse"
        self.div = max(1, int(cfg.get("divide", 2)))  # flash on every Nth beat: 1 = every beat, 2 = half tempo, 4 = quarter
        self.row_of, self.nrows = {}, 1  # filled from the LIFX effects engine (rows front to back) when available
        self.lock = threading.Lock()
        self.on, self.stream, self.saved = False, None, {}
        self.palette_name, self.palette = None, []
        self.beats, self.beat_times, self.level, self.last = 0, deque(maxlen=16), -90.0, "off"
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.sock.settimeout(0.4)
        try:
            self.sock.ioctl(socket.SIO_UDP_CONNRESET, False)  # Windows: ignore "port unreachable" noise
        except (AttributeError, OSError, ValueError):
            pass
        self.q = deque(maxlen=4)
        self.wake = threading.Event()

    # ---------- bulbs ----------
    def _targets(self, fresh=False):
        """(mac, ip) of the answering bulbs. fresh=True asks every bulb (slow, ~0.5 s each worst case); otherwise the cached list."""
        if fresh or not getattr(self, "tg", None):
            from lifx_fx import order_key
            st = {b["mac"]: b for b in self.lifx.status()}
            macs = sorted(self.lifx.macs, key=lambda m: order_key(st.get(m, {}).get("label", m), self.order))
            self.tg = [(m, self.lifx.ip.get(m)) for m in macs if st.get(m, {}).get("online") and self.lifx.ip.get(m)]
            self.tg_time = time.time()
        return self.tg

    def _send(self, mac, ip, msg_type, payload):
        try:
            self.sock.sendto(_frame(msg_type, payload, mac), (ip, 56700))
        except OSError:
            pass

    def _color(self, mac, ip, hsbk_b, duration_ms):
        h, s, b, k = hsbk_b
        self._send(mac, ip, SET_COLOR, struct.pack("<BHHHHI", 0, h, s, b, k, duration_ms))

    def _read_state(self, mac, ip):
        for _ in range(3):
            self.sock.sendto(_frame(GET_COLOR, b"", mac, seq=9, res=True), (ip, 56700))
            end = time.time() + 0.5
            while time.time() < end:
                try:
                    d, a = self.sock.recvfrom(1024)
                except (socket.timeout, ConnectionResetError):
                    continue
                if a[0] == ip and len(d) >= 52 and struct.unpack("<H", d[32:34])[0] == STATE:
                    h, s, b, k = struct.unpack("<HHHH", d[36:44])
                    power = struct.unpack("<H", d[46:48])[0]
                    return (h, s, b, k), power
        return None

    # ---------- palette ----------
    def palettes(self):
        """Names usable as Music colors: Rainbow, the LIFX color scenes, then the basement light scenes."""
        import lifx_fx
        lifx_cols = [n for n, v in lifx_fx.SCENES.items() if isinstance(v, list) and any(x and x[1] > 0 for x in v)]
        scenes, _ = self.scenes_getter()
        return ["Rainbow"] + lifx_cols + [n for n in scenes if n not in lifx_cols]

    def set_palette(self, name=None):
        import lifx_fx
        if name == "Rainbow" or (name and name in lifx_fx.SCENES and isinstance(lifx_fx.SCENES[name], list)):
            if name == "Rainbow":
                pal = [(int(h / 360 * 65535), 65535, 3500) for h in range(0, 360, 45)]
            else:
                pal = [(x[0], x[1], x[3]) for x in lifx_fx.SCENES[name] if x and x[1] > 0]
            self.palette_name, self.palette = name, pal
            return name
        scenes, active = self.scenes_getter()
        if not name and (active not in scenes or not scenes[active].get("colors")):
            return self.set_palette("Rainbow")  # white or no scene: use color
        name = name if name in scenes else (active if active in scenes else next(iter(scenes), None))
        pal = []
        if name:
            sc = scenes[name]
            if sc.get("colors"):
                pal = [hsbk_from_rgb(c) for c in sc["colors"]]
            else:
                pal = [(0, 0, int(sc.get("kelvin") or 2700))]
        self.palette_name, self.palette = name, pal or [(0, 0, 3500)]
        return self.palette_name

    def _hsbk(self, i, bright_pct):
        h, s, k = self.palette[(i + self.beats // (self.shift_every * self.div)) % len(self.palette)]
        return h, s, int(bright_pct * 655.35), k

    # ---------- start / stop ----------
    def start(self, palette=None):
        import numpy as np, sounddevice as sd
        with self.lock:
            if self.on:
                if palette:
                    self.set_palette(palette)
                return self.info()
            mics = self._find_mics(sd)
            if not mics:
                raise RuntimeError(f"microphone {self.mic!r} not found")
            targets = self._targets(fresh=True)
            if not targets:
                raise RuntimeError("no LIFX bulbs answering")

            def cb(indata, frames, t, status):
                strength, level = self.det.feed(indata[:, 0])
                self.level = level
                if strength:
                    self.q.append(strength)
                    self.wake.set()

            stream, errors, info = None, [], None
            for dev, api in mics:  # open the mic first; nothing changes on the bulbs until it works
                try:
                    info = sd.query_devices(dev)
                    sr = int(info["default_samplerate"])
                    self.det = _Detector(np, sr, self.sens)
                    stream = sd.InputStream(device=dev, channels=1, samplerate=sr, blocksize=512, dtype="float32",
                                            latency="low", callback=cb)
                    stream.start()
                    self.api = api
                    break
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{api}: {str(e)[:80]}")
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    stream = None
            if stream is None:
                self.last = "mic would not open"
                raise RuntimeError("microphone would not open (" + "; ".join(errors) + ")")
            self.saved = {}
            for mac, ip in targets:
                st = self._read_state(mac, ip)
                if st:
                    self.saved[mac] = st
            self.set_palette(palette)
            self.beats, self.beat_times = 0, deque(maxlen=16)
            for i, (mac, ip) in enumerate(targets):
                self._color(mac, ip, self._hsbk(i, self.base), 600)
                self._send(mac, ip, SET_POWER, struct.pack("<HI", 65535, 600))
            self.stream = stream
            self.on, self.last = True, "listening"
            threading.Thread(target=self._sender, daemon=True, name="music-sender").start()
            self.audit(f"MUSIC ON ({self.palette_name} colors, {len(targets)} bulbs, mic {info['name']} via {self.api})")
            return self.info()

    def stop(self, why="tapped"):
        with self.lock:
            if not self.on:
                return self.info()
            self.on = False
            self.wake.set()
            try:
                self.stream.stop(); self.stream.close()
            except Exception:  # noqa: BLE001
                pass
            self.stream = None
            time.sleep(0.15)
            for mac, ip in self._targets(fresh=True):
                if mac in self.saved:
                    hsbk, power = self.saved[mac]
                    self._color(mac, ip, hsbk, 1000)
                    self._send(mac, ip, SET_POWER, struct.pack("<HI", 65535 if power else 0, 1000))
            self.last = f"off ({why}); lights put back"
            self.audit(f"MUSIC OFF ({why}), {len(self.saved)} bulb(s) restored")
            return self.info()

    def _find_mics(self, sd):
        """Every input matching the mic name, best Windows audio route first (WDM-KS last: it can fail to open)."""
        rank_of = {"Windows WASAPI": 0, "MME": 1, "Windows DirectSound": 2, "Windows WDM-KS": 3}
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and self.mic.lower() in d["name"].lower():
                api = sd.query_hostapis(d["hostapi"])["name"]
                out.append((rank_of.get(api, 2), i, api))
        return [(i, api) for _, i, api in sorted(out)]

    def _sender(self):
        while self.on:
            self.wake.wait(1.0)
            self.wake.clear()
            if time.time() - self.tg_time > 30 and not self.q:
                threading.Thread(target=self._targets, kwargs={"fresh": True}, daemon=True).start()
                self.tg_time = time.time()
            while self.q and self.on:
                strength = self.q.popleft()
                self.beats += 1
                now = time.time()
                self.beat_times.append(now)
                if (self.beats - 1) % self.div:
                    continue  # half / quarter tempo: skip the in-between beats
                peak = self.base + (self.peak - self.base) * min(1.0, 0.45 + 0.55 * strength)
                targets = self._targets()
                if self.style == "Wave" and self.nrows > 1:
                    # the flash ripples from the front row (by the TV) to the back, ~70 ms per row
                    for r in range(self.nrows):
                        row = [(i, m, ip) for i, (m, ip) in enumerate(targets) if self.row_of.get(m, i) == r]
                        for i, mac, ip in row:
                            self._color(mac, ip, self._hsbk(i + r, peak), 0)
                        time.sleep(0.02)
                        for i, mac, ip in row:
                            self._color(mac, ip, self._hsbk(i + r, self.base), self.decay)
                        time.sleep(0.05)
                else:
                    for i, (mac, ip) in enumerate(targets):
                        self._color(mac, ip, self._hsbk(i, peak), 0)
                    time.sleep(0.02)
                    for i, (mac, ip) in enumerate(targets):
                        self._color(mac, ip, self._hsbk(i, self.base), self.decay)

    def info(self):
        bpm = None
        if len(self.beat_times) >= 6 and time.time() - self.beat_times[-1] < 3:
            gaps = sorted(b - a for a, b in zip(list(self.beat_times)[:-1], list(self.beat_times)[1:]))
            mid = gaps[len(gaps) // 2]
            if mid > 0:
                bpm = round(60 / mid)
        return {"available": True, "on": self.on, "palette": self.palette_name, "style": self.style, "styles": ["Pulse", "Wave"], "divide": self.div,
                "palettes_all": self.palettes(), "beats": self.beats, "bpm": bpm,
                "level_db": round(self.level, 1), "last": self.last}


class _Detector:
    """Beat detector: rise in bass energy versus the last ~1 s (adaptive threshold), with a refractory gap."""
    def __init__(self, np, sr, sens):
        self.np, self.sr, self.sens = np, sr, sens
        self.buf = np.zeros(1024, dtype="float32")
        self.win = np.hanning(1024).astype("float32")
        f = np.fft.rfftfreq(1024, 1 / sr)
        self.band = (f >= 40) & (f <= 160)
        self.hist = deque(maxlen=int(1.0 * sr / 512))
        self.prev = 0.0
        self.last_beat = 0.0

    def feed(self, x):
        np = self.np
        n = len(x)
        self.buf = np.concatenate([self.buf[n:], x])
        level = float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9))
        spec = np.abs(np.fft.rfft(self.buf * self.win))
        e = float(np.log10(np.sum(spec[self.band] ** 2) + 1e-12))
        flux = max(0.0, e - self.prev)
        self.prev = e
        self.hist.append(flux)
        now = time.time()
        if len(self.hist) < 20 or level < -55:
            return 0.0, level
        h = np.array(self.hist)
        thr = h.mean() + self.sens * h.std()
        if flux > thr and flux > 0.05 and now - self.last_beat > 0.18:
            self.last_beat = now
            return min(1.0, (flux - thr) / (thr + 1e-6)), level
        return 0.0, level

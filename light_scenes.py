"""Light scenes that follow the receiver (optional; needs the AiDot lights panel).

Each scene is a look for one lights group: a white ("kelvin") or a set of colors spread across the bulbs in turn, at one
brightness. Scenes can be tapped on the lights card, and, when "auto" is on, the scene mapped to an input is applied by
itself when the receiver changes to that input.

Safety rules, on purpose:
- Nothing happens when MoBetter starts or restarts: the input it finds then counts as already handled.
- An input has to stay put for "settle_seconds" first, so a quick bounce (the HDMI watchdog's av4 -> av1 -> av4 fix) never
  changes the lights, and coming back to the input that was already handled does nothing.
- With "only_if_lights_on" (the default) it never switches the lights ON by itself: if every bulb is off, it leaves them off.
- When the receiver goes to standby nothing changes; the next power-on with a mapped input applies that input's scene.
- The auto switch is remembered in data/light-scenes-state.json. Every change is written to the audit log.

config.json:
    "light_scenes": {"group": "Basement", "settle_seconds": 8, "only_if_lights_on": true,
        "scenes": {"Concert": {"colors": [[40, 0, 255], [0, 50, 255]], "brightness": 25},
                   "Movie": {"kelvin": 2700, "brightness": 8}},
        "by_input": {"audio1": "Concert", "av2": "Movie"}}
"""
import json, os, threading, time


class LightScenes:
    def __init__(self, cfg, aidot, receiver_call, audit, root):
        self.aidot, self.call, self.audit = aidot, receiver_call, audit
        gname = str(cfg.get("group") or "").strip()
        groups = [g for g in aidot.groups if not gname or g["name"] == gname]
        if not groups:
            raise ValueError(f"lights group {gname!r} not found")
        self.group = groups[0]
        self.settle = max(3, int(cfg.get("settle_seconds", 8)))
        self.only_if_on = bool(cfg.get("only_if_lights_on", True))
        self.scenes = {}
        for name, s in (cfg.get("scenes") or {}).items():
            name = str(name).strip()[:30]
            colors = [[max(0, min(255, int(x))) for x in c][:3] for c in s.get("colors") or [] if len(c) == 3]
            kelvin = s.get("kelvin")
            if name and (colors or kelvin):
                self.scenes[name] = {"colors": colors, "kelvin": None if colors else int(kelvin),
                                     "brightness": max(1, min(100, int(s.get("brightness", 30))))}
        self.by_input = {str(k).lower(): v for k, v in (cfg.get("by_input") or {}).items() if v in self.scenes}
        self.state_path = os.path.join(root, "data", "light-scenes-state.json")
        self.auto = True
        try:
            self.auto = bool(json.load(open(self.state_path, encoding="utf8")).get("auto", True))
        except (OSError, ValueError):
            pass
        self.lock = threading.Lock()
        self.handled = None   # the input whose scene was last handled (or found at start)
        self.last = "starting"
        self.active = None    # the scene last applied

    def set_auto(self, on):
        self.auto = bool(on)
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            json.dump({"auto": self.auto}, open(self.state_path, "w", encoding="utf8"))
        except OSError:
            pass

    def info(self):
        return {"configured": True, "group": self.group["name"], "auto": self.auto, "scenes": list(self.scenes),
                "by_input": self.by_input, "active": self.active, "last": self.last}

    def apply(self, name, why):
        """Set every answering bulb in the group to the scene. Returns the bulbs that did not answer."""
        s = self.scenes[name]
        with self.lock:
            macs = [b["mac"] for g in self.aidot.status() if g["name"] == self.group["name"] for b in g["bulbs"] if b["online"]]
            if not macs:
                self.last = f"{name}: no bulbs answering"
                return self.group["macs"]
            bad = []
            if s["colors"]:
                for i, rgb in enumerate(s["colors"]):
                    part = macs[i::len(s["colors"])]
                    if part:
                        bad += self.aidot.set(part, power=True, brightness=s["brightness"], rgb=rgb)
            else:
                bad = self.aidot.set(macs, power=True, brightness=s["brightness"], kelvin=s["kelvin"])
            self.active = name
            self.last = f"{name} ({why})" + (f", {len(bad)} bulb(s) did not answer" if bad else "")
            self.audit(f"LIGHT SCENE {name} ({why}) on {len(macs)} bulb(s)" + (f" NO ANSWER {[m[-5:] for m in bad]}" if bad else ""))
            return bad

    def _status(self):
        st, body, _ = self.call("GET", "/YamahaExtendedControl/v1/main/getStatus", timeout=5)
        return json.loads(body.decode("utf8")) if st == 200 else {}

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="light-scenes").start()

    def _loop(self):
        seen, since = None, 0.0
        first = True
        while True:
            try:
                s = self._status()
                power, inp = s.get("power"), str(s.get("input", "")).lower()
                now = time.time()
                if power != "on" or not inp:
                    seen, self.handled = None, None   # standby: the next power-on counts as a change
                    if s:
                        self.last = "receiver in standby"
                elif first:
                    self.handled = inp                # never act on start or restart
                    self.last = f"watching (on {inp} at start, lights left as they were)"
                elif inp != seen:
                    seen, since = inp, now
                elif inp != self.handled and now - since >= self.settle:
                    self.handled = inp
                    name = self.by_input.get(inp)
                    if not name:
                        self.last = f"input {inp}: no scene mapped"
                    elif not self.auto:
                        self.last = f"input {inp}: auto is off ({name} not applied)"
                    elif self.only_if_on and not any(b["on"] for g in self.aidot.status() if g["name"] == self.group["name"] for b in g["bulbs"]):
                        self.last = f"input {inp}: lights are off, left off ({name} not applied)"
                    else:
                        self.apply(name, f"input {inp}")
                if s:
                    first = False
            except Exception as e:  # noqa: BLE001  (keep watching; one bad poll must not end the thread)
                self.last = f"check failed: {type(e).__name__}"
            time.sleep(3)

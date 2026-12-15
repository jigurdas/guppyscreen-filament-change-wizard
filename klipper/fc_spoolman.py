# Spoolman spool picker for the Filament Change wizard.
#
# FC_SPOOL_PROMPT asks Moonraker's Spoolman proxy for the spools and shows
# them as an "action:prompt" dialog. Each button runs the SELECT macro with
# ID=<spool id> (ID=0 means "skip"). The HTTP request runs in a thread so
# the Klipper reactor never blocks on the network.
#
# Optional COLOR=<hex> (from the slicer's colour change) puts the spool whose
# Spoolman colour is closest to it first and shows the wanted colour. When the
# match is close enough (auto_pick_delta, CIE76 delta E; 0 disables) the spool
# is selected automatically and the dialog goes straight to the next step.
#
# Copyright (C) 2026  jigurdas
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, logging, threading
try:
    from urllib.request import Request, urlopen
except ImportError:
    from urllib2 import Request, urlopen

NAMED_COLORS = [
    ("Black", "000000"), ("White", "FFFFFF"), ("Grey", "808080"),
    ("Light grey", "C0C0C0"), ("Red", "E00000"), ("Orange", "FF8000"),
    ("Yellow", "FFD400"), ("Green", "00A000"), ("Blue", "0050E0"),
    ("Purple", "8000C0"), ("Pink", "FF80C0"), ("Brown", "6B3E1E"),
    ("Beige", "D8C0A0"), ("Gold", "D4AF37"), ("Khaki", "8A8A4A"),
]

def parse_hex(value):
    """'#FFD400' / 'ffd400' / '#fd0' -> (255, 212, 0), or None."""
    value = str(value or "").strip().lstrip("#")
    if len(value) in (3, 4):
        value = "".join(c * 2 for c in value[:3])
    if len(value) in (6, 8):
        value = value[:6]
    else:
        return None
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None

def rgb_to_lab(rgb):
    def lin(c):
        c /= 255.
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = [lin(c) for c in rgb]
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    def f(t):
        return t ** (1. / 3) if t > 0.008856 else 7.787 * t + 16. / 116
    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))

def delta_e(rgb1, rgb2):
    l1, l2 = rgb_to_lab(rgb1), rgb_to_lab(rgb2)
    return sum((a - b) ** 2 for a, b in zip(l1, l2)) ** 0.5

def color_name(rgb):
    return min(NAMED_COLORS, key=lambda n: delta_e(rgb, parse_hex(n[1])))[0]

def spool_rgb(spool):
    fil = spool.get("filament") or {}
    value = fil.get("color_hex")
    if not value and fil.get("multi_color_hexes"):
        value = str(fil["multi_color_hexes"]).split(",")[0]
    return parse_hex(value)

def rank_by_color(spools, wanted):
    """[(delta_e or None, spool)] sorted best match first; spools without a
    colour go last in their original order."""
    scored = []
    for i, s in enumerate(spools):
        rgb = spool_rgb(s)
        d = delta_e(rgb, wanted) if rgb else None
        scored.append((d if d is not None else 1e9, i, d, s))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [(d, s) for _, _, d, s in scored]

class FCSpoolman:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.url = config.get('moonraker_url',
                              'http://127.0.0.1:7125').rstrip('/')
        self.max_spools = config.getint('max_spools', 30, minval=1)
        # GuppyScreen puts prompt buttons in one non-wrapping row, so the
        # list is split into pages of a few buttons each
        self.per_page = config.getint('per_page', 3, minval=1)
        self.timeout = config.getfloat('timeout', 5., above=0.)
        # 0 = never pick a spool automatically
        self.auto_pick_delta = config.getfloat('auto_pick_delta', 12., minval=0.)
        self.gcode.register_command("FC_SPOOL_PROMPT", self.cmd_FC_SPOOL_PROMPT,
                                    desc="Show the Spoolman spool picker")
    def _request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.url + path, data=data, method=method,
                      headers={"Content-Type": "application/json"})
        resp = urlopen(req, timeout=self.timeout)
        return json.loads(resp.read().decode()).get("result")
    def _fetch(self):
        spools = self._request("POST", "/server/spoolman/proxy", {
            "request_method": "GET", "path": "/v1/spool"})
        try:
            active = self._request("GET", "/server/spoolman/spool_id")
            active = (active or {}).get("spool_id")
        except Exception:
            active = None
        spools = [s for s in spools or [] if not s.get("archived")]
        # Active spool first, then most recently used
        head = [s for s in spools if s.get("id") == active]
        rest = sorted([s for s in spools if s.get("id") != active],
                      key=lambda s: s.get("last_used") or "", reverse=True)
        return active, head + rest
    def _label(self, spool, active):
        fil = spool.get("filament") or {}
        parts = [fil.get("name", ""), fil.get("material", "")]
        label = " ".join(p for p in parts if p)
        weight = spool.get("remaining_weight")
        if weight is not None:
            label += " %dg" % (weight,)
        if spool.get("id") == active:
            label = "* " + label
        # "|" separates prompt button fields and quotes would end RESPOND
        return label.replace("|", "/").replace('"', "'").strip()
    def _show(self, eventtime, lines):
        for line in lines:
            self.gcode.respond_raw("// action:" + line)
    def _worker(self, select, cancel, page, color):
        # GuppyScreen only drops old buttons on prompt_end, so every dialog
        # starts by closing the previous one
        lines = ["prompt_end", "prompt_begin Select new spool"]
        more = None
        auto = None
        wanted = parse_hex(color)
        try:
            active, spools = self._fetch()
            deltas = {}
            if wanted:
                ranked = rank_by_color(spools, wanted)
                deltas = {s["id"]: d for d, s in ranked if d is not None}
                spools = [s for _, s in ranked]
                best = ranked[0] if ranked else None
                # Pick by itself only when one spool is clearly the closest;
                # two similar spools (e.g. two whites) are left to the user
                second = ranked[1][0] if len(ranked) > 1 else None
                if (best and best[0] is not None and self.auto_pick_delta
                        and best[0] <= self.auto_pick_delta and page == 0
                        and (second is None or second - best[0] >= 6)):
                    auto = best[1]
            spools = spools[:self.max_spools]
            pages = max(1, (len(spools) + self.per_page - 1) // self.per_page)
            page = page % pages
            if spools:
                text = "Choose the spool you are loading"
                if wanted:
                    text = "Need %s #%s. Closest first" % (
                        color_name(wanted), color.lstrip("#").upper()[:6])
                if pages > 1:
                    text += " (%d/%d)" % (page + 1, pages)
                lines.append("prompt_text %s:" % (text,))
                start = page * self.per_page
                for n, s in enumerate(spools[start:start + self.per_page]):
                    label = self._label(s, active)
                    d = deltas.get(s["id"])
                    if wanted and d is not None and d <= 25:
                        label = ">> " + label
                    style = "primary" if (n == 0 and page == 0
                                          and wanted) or not wanted \
                        else "secondary"
                    lines.append("prompt_button %s|%s ID=%d|%s" % (
                        label, select, s["id"], style))
                if pages > 1:
                    more = "FC_SPOOL_PROMPT SELECT=%s CANCEL=%s PAGE=%d%s" % (
                        select, cancel, (page + 1) % pages,
                        " COLOR=" + color if wanted else "")
            else:
                lines.append("prompt_text No spools found in Spoolman.")
        except Exception as e:
            logging.exception("fc_spoolman: can't load spools")
            lines.append("prompt_text Spoolman is not available (%s)."
                         % (str(e).replace('"', "'")[:80],))
        lines += ["prompt_footer_button Cancel|%s|error" % (cancel,),
                  "prompt_footer_button Skip|%s ID=0|secondary" % (select,)]
        if more:
            lines.append("prompt_footer_button More >|%s|info" % (more,))
        lines.append("prompt_show")
        if auto is not None:
            def pick(eventtime):
                self.gcode.respond_info("Filament Change: spool %s matches "
                                        "the wanted colour" % (auto["id"],))
                self.gcode.run_script_from_command(
                    "%s ID=%d" % (select, auto["id"]))
            self.reactor.register_async_callback(pick)
            return
        self.reactor.register_async_callback(
            lambda eventtime: self._show(eventtime, lines))
    def cmd_FC_SPOOL_PROMPT(self, gcmd):
        select = gcmd.get("SELECT")
        cancel = gcmd.get("CANCEL", "_FC_CANCEL")
        page = gcmd.get_int("PAGE", 0, minval=0)
        color = gcmd.get("COLOR", "").strip()
        if page == 0:
            self._show(None, ["prompt_end", "prompt_begin Select new spool",
                              "prompt_text Loading spools from Spoolman...",
                              "prompt_show"])
        t = threading.Thread(target=self._worker, args=(select, cancel, page, color))
        t.daemon = True
        t.start()

def load_config(config):
    return FCSpoolman(config)

"""Unit tests for the colour matching in klipper/fc_spoolman.py.
Run: python3 tests/test_fc_spoolman.py"""
import importlib.util, os, sys

path = os.path.join(os.path.dirname(__file__), "..", "klipper", "fc_spoolman.py")
spec = importlib.util.spec_from_file_location("fc_spoolman", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def spool(i, hexv):
    return {"id": i, "filament": {"color_hex": hexv}}

assert m.parse_hex("#FFD400") == (255, 212, 0)
assert m.parse_hex("ffd400") == (255, 212, 0)
assert m.parse_hex("#fd0") == (255, 221, 0)
assert m.parse_hex("#FFD400FF") == (255, 212, 0)
assert m.parse_hex("") is None and m.parse_hex("zzzzzz") is None
assert m.delta_e((255, 255, 255), (255, 255, 255)) == 0
assert m.delta_e((0, 0, 0), (255, 255, 255)) > 90
assert m.color_name((255, 255, 255)) == "White"
assert m.color_name(m.parse_hex("#FFD400")) == "Yellow"
assert m.color_name((10, 10, 10)) == "Black"

spools = [spool(1, "000000"), spool(2, "F5F5F0"), spool(3, "FFD000"),
          {"id": 4, "filament": {}}, spool(5, "E8E8E8")]
r = m.rank_by_color(spools, m.parse_hex("#FFFFFF"))
assert [s["id"] for _, s in r][:2] == [2, 5], r
assert r[-1][1]["id"] == 4 and r[-1][0] is None   # no colour -> last
r = m.rank_by_color(spools, m.parse_hex("#FFD400"))
assert r[0][1]["id"] == 3 and r[0][0] < 6
assert r[1][0] - r[0][0] >= 6                     # clear winner -> auto pick
r = m.rank_by_color(spools, m.parse_hex("#FFFFFF"))
assert r[1][0] - r[0][0] < 6                      # two whites -> ask the user
print("fc_spoolman colour tests passed")

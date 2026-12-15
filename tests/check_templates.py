"""Compile every macro template of klipper/filament-change.cfg the way Klipper
does (Jinja with { } delimiters) and mimic Klipper's config parser, which cuts
a value at '#' or ';' even without a space before it.  Needs jinja2; skipped
when it is not installed.  Run: python3 tests/check_templates.py"""
import configparser, os, sys
try:
    import jinja2
except ImportError:
    print("jinja2 not installed, skipped"); sys.exit(0)

path = os.path.join(os.path.dirname(__file__), "..", "klipper", "filament-change.cfg")
cp = configparser.RawConfigParser(strict=False, inline_comment_prefixes=('#', ';'))
cp.read(path)
env = jinja2.Environment('{%', '%}', '{', '}')
n = 0
for sec in cp.sections():
    if sec.startswith(("gcode_macro", "delayed_gcode")):
        env.from_string(cp.get(sec, "gcode")); n += 1
print("compiled %d templates" % n)

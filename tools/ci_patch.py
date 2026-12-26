"""Build the display-patched kernel for SM-G530H with the author's own patcher (run on Linux).

  python3 tools/ci_patch.py          -> out/kernel.fast  out/kernel.slow
"""
import os, struct, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'out')
os.makedirs(OUT, exist_ok=True)


def read(p):
    return open(os.path.join(ROOT, p), encoding='utf-8').read().replace('\r\n', '\n')


def sub(text, old, new, count=1):
    assert text.count(old) >= 1, 'not found: ' + old
    return text.replace(old, new) if count == 0 else text.replace(old, new, count)


# 1. Screen size reported to iOS: 540x960 instead of 800x1280.
disp = read('tools/gtel_display.c')
for a, b in (('OSNumber_withNumber(800, 32)', 'OSNumber_withNumber(540, 32)'),
             ('OSNumber_withNumber(1280, 32)', 'OSNumber_withNumber(960, 32)'),
             ('fi[0] = 800;', 'fi[0] = 540;'), ('fi[1] = 1280;', 'fi[1] = 960;'),
             ('fi[2] = 2400;', 'fi[2] = 1620;')):
    disp = sub(disp, a, b, 0)
disp_path = os.path.join(OUT, 'gtel_display.c')
open(disp_path, 'w').write(disp)

# 2. MobileGestalt cache without the entry that crashes backboardd (author's variant "B").
base = os.path.join(OUT, 'kernel.base')
subprocess.check_call([sys.executable, os.path.join(ROOT, 'tools/mkvar_gestalt.py'), base, 'B'],
                      env=dict(os.environ, SRC=os.path.join(ROOT, 'kernel.development.sweet')))

# 3. The author's patcher, with Linux paths and the local clang.
src = read('tools/patch_0107_0108.py')
paths = {'PROJ = ': ROOT, 'PATCH_0107 = ': os.path.join(ROOT, 'xnu/patches/0107-gtel-usb-fastboot.patch'),
         'SRC_DISP = ': disp_path, 'SCRATCH = ': os.path.join(OUT, 'scratch')}
lines = src.split('\n')
for i, line in enumerate(lines):
    for key, value in paths.items():
        if line.startswith(key):
            lines[i] = key + repr(value)
src = '\n'.join(lines)
src = sub(src, "'wsl', '-e', 'clang',", "'clang',", 0)

for name, fast in (('fast', '1'), ('slow', '0')):
    kern = os.path.join(OUT, 'kernel.' + name)
    code = sub(src, "KERN = os.path.join(PROJ, 'kernel.development.sweet')", f'KERN = {kern!r}')
    code = sub(code, "BAK = KERN + '.pre_0107_0108'", f'BAK = {base!r}')
    code = sub(code, 'def to_wsl(p):\n', 'def to_wsl(p):\n    return p\n')
    os.environ['GTEL_MMC_FAST'] = fast
    exec(compile(code, 'patch_0107_0108.py', 'exec'), {'__name__': '__main__', '__file__': __file__})

    # 4. eMMC never started the on-disk console log: call sweet_log_start() after attach.
    data = bytearray(open(kern, 'rb').read())
    fo = lambda va: 0x25C000 + va - 0xFFFFFFF007260000
    jump = lambda op, a, b: struct.pack('<I', op | (((b - a) // 4) & 0x3FFFFFF))
    site, stub, back, log = 0xFFFFFFF00748B3CC, 0xFFFFFFF007B1E978, 0xFFFFFFF00748AB90, 0xFFFFFFF00748D050
    assert data[fo(site):fo(site) + 4] == jump(0x14000000, site, back)
    assert data[fo(stub):fo(stub) + 8] == bytes(8)
    data[fo(site):fo(site) + 4] = jump(0x14000000, site, stub)
    data[fo(stub):fo(stub) + 8] = jump(0x94000000, stub, log) + jump(0x14000000, stub + 4, back)
    open(kern, 'wb').write(data)
    print('built', kern)

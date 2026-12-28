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

# 5. Touchscreen: compile bt541_touch.c into the space of the unused Xiaomi key driver.
CAVE, END, CALL, KEYS = 0xFFFFFFF00748F430, 0xFFFFFFF00748FEF0, 0xFFFFFFF00748C1D4, 0xFFFFFFF00748F430
SYMS = dict(unserialize=0xFFFFFFF0079452B0, set_property=0xFFFFFFF0079845B0,
            g_touch=0xFFFFFFF00805A278, g_buttons=0xFFFFFFF00805A270, ml_io_map=0xFFFFFFF00742E610, IODelay=0xFFFFFFF00797DB10, IOSleep=0xFFFFFFF00797DAF0,
            kernel_thread_start=0xFFFFFFF007301650, thread_deallocate=0xFFFFFFF0072FF8C0,
            printf=0xFFFFFFF0072CD260, sweet_hid_touch=0xFFFFFFF007A4CDC0,
            sweet_hid_key=0xFFFFFFF007A4CCC0)
CROSS = 'aarch64-linux-gnu-'
EXTRA, EXTRA_END = 0xFFFFFFF007483F40, 0xFFFFFFF007484720      # __fasttrap_ioctl
script = os.path.join(OUT, 'touch.ld')
open(script, 'w').write('SECTIONS { . = %#x; .text : { *(.text.entry) *(.text*) *(.rodata*) } '
                        '.extra %#x : { *(.extra*) } .data : { *(.data*) *(.bss*) *(COMMON) } '
                        '/DISCARD/ : { *(.note*) *(.comment) *(.eh_frame) } }\n' % (CAVE, EXTRA))
elf, blob = os.path.join(OUT, 'touch.elf'), os.path.join(OUT, 'touch.bin')
subprocess.check_call([CROSS + 'gcc', '-Os', '-ffreestanding', '-fno-pic', '-fno-pie', '-no-pie', '-nostdlib', '-static',
    '-mgeneral-regs-only', '-ffixed-x18', '-fno-stack-protector', '-fno-builtin', '-fno-tree-loop-distribute-patterns', '-fno-omit-frame-pointer',
    '-mbranch-protection=none', '-mno-outline-atomics', '-fno-asynchronous-unwind-tables', '-Wl,--build-id=none',
    '-Wl,-T,' + script] + ['-Wl,--defsym,%s=%#x' % kv for kv in SYMS.items()] +
    [os.path.join(ROOT, 'tools/bt541_touch.c'), os.path.join(ROOT, 'tools/kp.S'), '-o', elf])
sections = subprocess.check_output([CROSS + 'size', '-A', elf], text=True)
assert not any(l.startswith('.data') and l.split()[1] != '0' for l in sections.splitlines()), sections
subprocess.check_call([CROSS + 'objcopy', '-O', 'binary', '-j', '.text', elf, blob])
code = open(blob, 'rb').read()
extra_blob = os.path.join(OUT, 'touch_extra.bin')
subprocess.check_call([CROSS + 'objcopy', '-O', 'binary', '-j', '.extra', elf, extra_blob])
extra = open(extra_blob, 'rb').read()
assert 0 < len(extra) <= EXTRA_END - EXTRA, len(extra)
print('driver', len(code), 'of', END - 0x20 - CAVE, 'bytes; extra', len(extra))
assert len(code) <= END - CAVE, len(code)
entry = [l.split()[0] for l in subprocess.check_output([CROSS + 'nm', elf], text=True).splitlines()
         if l.endswith(' bt541_start')]
assert int(entry[0], 16) == CAVE
for name in ('fast', 'slow'):
    kern = os.path.join(OUT, 'kernel.' + name)
    data = bytearray(open(kern, 'rb').read())
    assert data[fo(CALL):fo(CALL) + 4] == jump(0x94000000, CALL, KEYS)   # bl sweet_keys_init
    data[fo(EXTRA):fo(EXTRA) + len(extra)] = extra
    data[fo(CAVE):fo(CAVE) + len(code)] = code                           # bt541_start is at the old address
    # The eMMC path never reaches the old call site: start the thread from the log stub instead.
    T, STUB, LOG = END - 0x20, 0xFFFFFFF007B1E978, 0xFFFFFFF00748D050
    assert len(code) <= T - CAVE and data[fo(STUB):fo(STUB) + 4] == jump(0x94000000, STUB, LOG)
    data[fo(T):fo(T) + 20] = (struct.pack('<I', 0xA9BF7BFD) + jump(0x94000000, T + 4, LOG) +
                              jump(0x94000000, T + 8, CAVE) + struct.pack('<II', 0xA8C17BFD, 0xD65F03C0))
    data[fo(STUB):fo(STUB) + 4] = jump(0x94000000, STUB, T)
    open(kern, 'wb').write(data)
    print('touch driver:', len(code), 'bytes ->', kern)

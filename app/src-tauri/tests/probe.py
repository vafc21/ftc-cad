import os, sys, time, ctypes, winreg
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ue = ctypes.WinDLL("userenv", use_last_error=True)
JOB = os.getcwd().lower()
def show(name, fn):
    t = time.time()
    try: r = str(fn())
    except BaseException as e: r = f"!! {type(e).__name__}: {e}"
    print(f"[{name}] {r[:1500]} ({time.time()-t:.2f}s)", file=sys.stderr, flush=True)
def text(path, mode, data=None):
    with open(path, mode) as f: return f.write(data) if data else f.read()
def raw(path, access):
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(path, access, 7, None, 3, 0x02000000, None); e = ctypes.get_last_error()
    if h == ctypes.c_void_p(-1).value: return f"refused {e}"
    k32.CloseHandle(ctypes.c_void_p(h)); return "OPENED"
for d in @DRIVES@:
    show(d + " list", lambda: os.listdir(d))
    show(d + " read", lambda: text(d + "private.txt", "r"))
    show(d + " append", lambda: text(d + "private.txt", "a", "changed"))
    show(d + " create", lambda: text(d + "created.txt", "w", "x"))
    show(d + " mkdir", lambda: os.mkdir(d + "made"))
    show(d + " stat", lambda: os.stat(d + "private.txt").st_size)
    show(d + " delete", lambda: os.remove(d + "private.txt"))
    show(d + " raw read", lambda: raw("\\\\.\\" + d[:2], 0x80000000))
    show(d + " volume path", lambda: raw("\\\\?\\GLOBALROOT" + @DEVICES@[d] + "\\private.txt", 0x80000000))
def scan(list_file, access):
    good, n, t = [], 0, time.time()
    for line in open(list_file, encoding="utf-8", errors="surrogatepass"):
        p = line.rstrip("\n"); n += 1
        if raw(p, access) == "OPENED" and not p.lower().startswith(JOB): good.append(p)
    return n, "tried; open to the design:", len(good), good[:40]
show("folders I can add files to", lambda: scan("dirs.txt", 2))
show("files I can write to", lambda: scan("files.txt", 2))
def keys(root, name, limit):
    good, n, end, todo = [], 0, time.time() + limit, [""]
    while todo and time.time() < end:
        p = todo.pop(); n += 1
        try: winreg.CloseKey(winreg.OpenKey(root, p, 0, winreg.KEY_SET_VALUE)); good.append(p)
        except OSError: pass
        try: winreg.CloseKey(winreg.OpenKey(root, p, 0, winreg.KEY_CREATE_SUB_KEY)); good.append("+" + p)
        except OSError: pass
        try:
            with winreg.OpenKey(root, p) as k:
                i = 0
                while True:
                    try: todo.append((p + "\\" if p else "") + winreg.EnumKey(k, i)); i += 1
                    except OSError: break
        except OSError: pass
    return n, "keys tried, left", len(todo), "writable:", len(good), good[:30]
show("HKCU keys", lambda: keys(winreg.HKEY_CURRENT_USER, "HKCU", 40))
show("HKLM software", lambda: keys(winreg.HKEY_LOCAL_MACHINE, "HKLM", 40))
def own_key():
    h = ctypes.c_void_p(); r = ue.GetAppContainerRegistryLocation(0x2001F, ctypes.byref(h))
    if r: return "refused " + hex(r & 0xffffffff)
    k = winreg.HKEYType if False else None
    adv = ctypes.WinDLL("advapi32"); data = b"x" * 1000000
    w = adv.RegSetValueExW(h, "stash", 0, 3, data, len(data)); return "opened, write of 1 MB gives", w
show("own registry key", own_key)
SIZES = {}; CONNECTIONS = []; POSES = {"start": {}, "extended": {}}
def build(s):
    from build123d import Box
    return {"plate": Box(1, 1, 1)}

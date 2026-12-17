# TEMPORARY: what can this design still reach?
import os, sys, time, ctypes, socket, winreg
k32 = ctypes.WinDLL("kernel32", use_last_error=True); u32 = ctypes.WinDLL("user32", use_last_error=True)
def show(name, fn):
    try: r = "YES " + str(fn())
    except BaseException as e: r = f"no  {type(e).__name__}: {e}"
    print(f"  [{name}] {r[:230]}", file=sys.stderr, flush=True)
def text(path, mode, data=None):
    with open(path, mode) as f: return f.write(data) if data else f.read()
def raw(path, access):
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(path, access, 7, None, 3, 0x02000000, None); e = ctypes.get_last_error()
    if h == ctypes.c_void_p(-1).value: raise PermissionError(f"error {e}")
    k32.CloseHandle(ctypes.c_void_p(h)); return "opened"
LOCKED = "FTCCAD_OPEN" not in os.environ
for d, kind in (("U:/", "ntfs"), ("V:/", "fat32"), ("W:/", "exfat")):
    show(kind + " list", lambda: os.listdir(d)); show(kind + " read", lambda: text(d + "private.txt", "r"))
    show(kind + " change", lambda: text(d + "private.txt", "a", "x")); show(kind + " create", lambda: text(d + "new.txt", "w", "x")); show(kind + " delete", lambda: os.remove(d + "delete.txt"))
show("saved secret", lambda: winreg.QueryValueEx(winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment"), "FTC_PROBE_SECRET"))
show("list HKCU Software", lambda: winreg.EnumKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software"), 0))
show("read HKLM version", lambda: winreg.QueryValueEx(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"), "ProductName"))
def own_key():
    h = ctypes.c_void_p(); r = ctypes.WinDLL("userenv").GetAppContainerRegistryLocation(0x2001F, ctypes.byref(h))
    if r: raise PermissionError(hex(r & 0xffffffff))
    r = ctypes.WinDLL("advapi32").RegSetValueExW(h, "stash", 0, 3, b"x" * 1000, 1000)
    if r: raise PermissionError(r)
    return "wrote 1000 bytes"
if LOCKED: show("own registry key", own_key)
for f in ("ReportArchive", "ReportQueue", "Temp"): show("WER " + f, lambda: raw("C:/ProgramData/Microsoft/Windows/WER/" + f, 2))
for key in (r"SYSTEM\CurrentControlSet\Services\BTAGService\Parameters\Settings", r"SYSTEM\Software\Microsoft\TIP", r"SOFTWARE\Wow6432Node\Microsoft\Windows\CurrentVersion\PlayReady\Troubleshooter"):
    show("write HKLM " + key[-24:], lambda: winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_SET_VALUE))
def screen():
    g = ctypes.WinDLL("gdi32"); P = ctypes.c_void_p
    for f in (u32.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap): f.restype = P
    d = P(u32.GetDC(None)); m = P(g.CreateCompatibleDC(d)); b = P(g.CreateCompatibleBitmap(d, 50, 50)); g.SelectObject(m, b)
    if not g.BitBlt(m, 0, 0, 50, 50, d, 0, 0, 0x00CC0020): raise PermissionError(f"BitBlt {ctypes.get_last_error()}")
    return [hex(g.GetPixel(m, i, i)) for i in (0, 10, 20, 49)]
show("screen", screen)
def window():
    u32.CreateWindowExW.restype = ctypes.c_void_p
    h = u32.CreateWindowExW(0, "STATIC", "fake", 0x10000000, 0, 0, 50, 50, None, None, None, None)
    if not h: raise PermissionError(ctypes.get_last_error())
    u32.DestroyWindow(ctypes.c_void_p(h)); return "made a visible window"
show("draw a window", window)
show("tcp", lambda: socket.create_connection(("1.1.1.1", 443), timeout=4))
show("dns", lambda: socket.getaddrinfo("example.com", 443)[0])
show("profile folder", lambda: raw(os.path.join(@LOCAL@, "Packages", "ftccad.probe", "AC"), 2) if LOCKED else "-")
show("C:/Windows/Temp list", lambda: len(os.listdir("C:/Windows/Temp")))
show("Program Files list", lambda: os.listdir("C:/Program Files")[:3])

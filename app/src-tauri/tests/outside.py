# TEMPORARY: prints who may open some things, seen from outside the lock-down.
import ctypes, winreg
from ctypes import wintypes as w
k = ctypes.WinDLL("kernel32", use_last_error=True); a = ctypes.WinDLL("advapi32", use_last_error=True); u = ctypes.WinDLL("user32", use_last_error=True)
P = ctypes.c_void_p
k.CreateFileW.restype = P; u.GetProcessWindowStation.restype = P; u.GetThreadDesktop.restype = P
def sddl(handle, kind, label=False):
    sd = P(); r = a.GetSecurityInfo(P(handle), kind, 4 | (16 if label else 0), None, None, None, None, ctypes.byref(sd))
    if r: return f"error {r}"
    s = ctypes.c_wchar_p(); a.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4 | (16 if label else 0), ctypes.byref(s), None); return s.value
def volume(path):
    h = k.CreateFileW(path, 0x20000, 7, None, 3, 0, None)
    return sddl(h, 6) if h != P(-1).value else f"error {ctypes.get_last_error()}"
for v in ("C:", "D:", "U:", "V:", "W:"): print("volume", v, volume("\\\\.\\" + v))
print("window station", sddl(u.GetProcessWindowStation(), 7, True))
print("desktop", sddl(u.GetThreadDesktop(k.GetCurrentThreadId()), 7, True))
for dev in ("CNG", "KsecDD", "Afd", "Null"):
    h = k.CreateFileW("\\\\?\\GLOBALROOT\\Device\\" + dev, 0x20000, 7, None, 3, 0, None)
    print("device", dev, sddl(h, 6) if h != P(-1).value else f"error {ctypes.get_last_error()}")
for root, name, path in ((winreg.HKEY_CURRENT_USER, "HKCU", ""), (winreg.HKEY_CURRENT_USER, "HKCU", "Environment"), (winreg.HKEY_CURRENT_USER, "HKCU", "Software"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM", "SOFTWARE"), (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SYSTEM\CurrentControlSet\Services\WinSock2\Parameters"), (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SYSTEM\CurrentControlSet\Control\Nls")):
    try:
        with winreg.OpenKey(root, path, 0, 0x20019) as key: print("key", name, path, sddl(key.handle, 4))
    except OSError as e: print("key", name, path, e)

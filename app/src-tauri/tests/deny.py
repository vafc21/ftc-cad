# TEMPORARY: deny.py KIND. Gives a scratch registry key the access list of HKCU\Environment, with or without a refusal.
import ctypes, sys, winreg
P = ctypes.c_void_p
a = ctypes.WinDLL("advapi32", use_last_error=True); e = ctypes.WinDLL("userenv"); b = ctypes.WinDLL("kernelbase", use_last_error=True)
def text(sid):
    s = ctypes.c_wchar_p(); a.ConvertSidToStringSidW(sid, ctypes.byref(s)); return s.value
def capability(name):
    g, gc, s, sc = P(), ctypes.c_uint32(), ctypes.POINTER(P)(), ctypes.c_uint32()
    b.DeriveCapabilitySidsFromName(name, ctypes.byref(g), ctypes.byref(gc), ctypes.byref(s), ctypes.byref(sc)); return text(P(s[0]))
profile = P(); e.DeriveAppContainerSidFromAppContainerName("FtcCad.probe", ctypes.byref(profile))
refuse = {"default": None, "open": "", "profile": f"(D;OICI;KA;;;{text(profile)})", "capability": f"(D;OICI;KA;;;{capability('ftccadDesign')})"}[sys.argv[1]]
key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\FtcCadProbe"); winreg.SetValueEx(key, "secret", 0, 1, "private")
if refuse is not None:
    sddl = "D:P" + refuse + "(A;OICI;KA;;;OW)(A;OICI;KA;;;SY)(A;OICI;KA;;;BA)(A;OICI;KR;;;RC)(A;OICI;KR;;;AC)(A;OICI;KR;;;" + capability("registryRead") + ")"
    sd, acl = P(), P(); yes, d = ctypes.c_int(), ctypes.c_int()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None): print("sddl error", ctypes.get_last_error())
    a.GetSecurityDescriptorDacl(sd, ctypes.byref(yes), ctypes.byref(acl), ctypes.byref(d))
    print("set", a.SetNamedSecurityInfoW(r"CURRENT_USER\Software\FtcCadProbe", 4, 0x80000004, None, None, acl, None))
with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\FtcCadProbe") as key: print("outside reads", winreg.QueryValueEx(key, "secret"))

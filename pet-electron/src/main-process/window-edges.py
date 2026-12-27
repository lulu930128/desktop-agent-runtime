"""Return visible, non-minimized desktop window edges in physical pixels, front to back."""
import ctypes as c
from ctypes import wintypes as w
import json
import sys

user = c.WinDLL("user32")
dwm = c.WinDLL("dwmapi")
user.SetProcessDpiAwarenessContext(c.c_void_p(-4))
callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user.EnumWindows.argtypes = (callback,w.LPARAM)
user.GetWindowThreadProcessId.argtypes = (w.HWND,c.POINTER(w.DWORD))
user.IsWindowVisible.argtypes = user.IsIconic.argtypes = (w.HWND,)
user.GetWindowLongW.argtypes = (w.HWND,c.c_int)
dwm.DwmGetWindowAttribute.argtypes = (w.HWND,w.DWORD,c.c_void_p,w.DWORD)
exclude = int(sys.argv[1])
edges = []

@callback
def visit(handle, _):
    if not user.IsWindowVisible(handle) or user.IsIconic(handle):
        return True
    pid = w.DWORD()
    user.GetWindowThreadProcessId(handle,c.byref(pid))
    if pid.value == exclude or user.GetWindowLongW(handle, -20) & 0x80:
        return True
    cloaked = w.DWORD()
    if dwm.DwmGetWindowAttribute(handle,14,c.byref(cloaked),c.sizeof(cloaked)) or cloaked.value:
        return True
    r = w.RECT()
    if not dwm.DwmGetWindowAttribute(handle,9,c.byref(r),c.sizeof(r)):
        if r.right-r.left >= 100 and r.bottom-r.top >= 50:
            edges.append([r.left,r.top,r.right-r.left,r.bottom-r.top])
    return len(edges) < 64

user.EnumWindows(visit,0)
print(json.dumps(edges))

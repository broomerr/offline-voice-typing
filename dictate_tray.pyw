# -*- coding: utf-8 -*-
"""Tray for the offline dictation core - Phase A (observer + launcher).

Stdlib only, Windows only. Run with the BASE interpreter (not the venv):
    C:\\Users\\StanislavDavydov\\miniforge3\\pythonw.exe dictate_tray.pyw [--autostart]
It never touches the microphone or the model. It shows the core's state
(state/heartbeat.json written by the core thread `ctl`), can start / restart
the core with a verified kill, send a "recognition problem" mark through the
existing state/mark.trigger file, open the log folders and exit.
Contract of the files it reads/writes: docs/tray-contract.md.

Test options (production runs use none of them): --app-dir DIR, --suffix S
(mutex names get .S), --core-cmd ARG... (last option), --poll-ms N, --grace-s N,
--no-shell (no Shell_NotifyIcon / TrackPopupMenu / MessageBox / ShellExecute is
sent to the user's desktop; window messages WM_APP+2 run menu commands),
--icon-dpis 96,144,192 (build the icon sets for those DPIs and log timings).
"""
import argparse
import ctypes
import faulthandler
import json
import math
import os
import secrets
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import languages  # noqa: E402  (stdlib only, same folder)
import engines  # noqa: E402
import ui_text  # noqa: E402
import time
from ctypes import wintypes as wt
from pathlib import Path

# ======================================================================= text
S_EN = {
    "state.no_core": "Not running",
    "state.starting": "Starting\u2026",
    "state.no_status": "No status file - check that state\\ is writable",
    "state.unknown": "No status for {s} s",
    "state.unreadable": "Status file unreadable",
    "state.model_missing": "Model not installed",
    "state.model_failed": "Model failed to load",
    "state.no_audio": "On, but no sound from the microphone for {s} s",
    "state.no_audio_open": "On, but the microphone did not start",
    "state.error": "Error: {what}",
    "state.loading": "Loading model {name}",
    "state.on": "On",
    "state.off": "Off",
    "state.exiting": "Stopping\u2026",
    "state.stopping": "Stopping\u2026",
    "state.restarting": "Restarting\u2026",
    "err.mic": "microphone", "err.paste": "paste", "err.asr": "recognition",
    "tip.format": "Dictation: {state}",
    "tip.outside": "started outside the tray",
    "tip.debug": "debug {m} min",
    "tip.debug_on": "debug on",
    "note.marked": "Marked",
    "note.mark_ignored": "Mark not confirmed",
    "note.stale": "That choice was out of date",
    "msg.title": "Voice typing",
    "msg.spawn_failed": "Could not start the dictation app: {err}",
    "msg.kill_refused": "Process {pid} was not stopped: it could not be confirmed as the dictation app ({why}). Use restart_dictate.cmd.",
    "msg.kill_failed": "Could not stop process {pid}: {err}",
    "msg.lock_busy": "Another process still holds the dictation lock. Try again or use restart_dictate.cmd.",
    "msg.tray_failed": "The voice typing tray could not start ({why}). Dictation is not affected. See logs\\tray.log.",
    "menu.dictation": "Dictation",
    "menu.debug": "Debug level: {state}",
    "debug.off": "off",
    "menu.mark": "Recognition problem",
    "menu.model": "Model",
    "menu.open_log": "Open log",
    "menu.open_folder": "Open marks folder",
    "menu.restart": "Restart core",
    "menu.start": "Start core",
    "menu.exit": "Exit",
    "menu.exit_keep": "Exit (dictation keeps running)",
    "menu.exit_stop": "Exit (stops dictation)",
    "reason.needs_diag": "(needs DIAG=1)",
    "reason.waiting": "(waiting\u2026)",
}


def T(key, **kw):
    s = S_EN.get(key, key)
    try:
        return s.format(**kw) if kw else s
    except Exception:
        return s


# ================================================================== constants
NID_SIZE_EXPECTED = 976
WM_APP = 0x8000
WM_TRAY = WM_APP + 1        # notify-icon callback (NOTIFYICON_VERSION_4)
WM_TESTCMD = WM_APP + 2     # --no-shell only: wParam = menu item id
WM_TIMER, WM_DESTROY, WM_COMMAND = 0x113, 0x2, 0x111
WM_CONTEXTMENU, WM_NULL = 0x7B, 0
WM_QUERYENDSESSION, WM_ENDSESSION, WM_POWERBROADCAST = 0x11, 0x16, 0x218
WM_DPICHANGED, WM_SETTINGCHANGE = 0x2E0, 0x1A
NIN_SELECT, NIN_KEYSELECT = 0x400, 0x401
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 1, 2, 4, 0x80
NOTIFYICON_VERSION_4 = 4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR, MF_POPUP = 0, 1, 8, 0x800, 0x10
TPM_RIGHTBUTTON, TPM_BOTTOMALIGN, TPM_RETURNCMD, TPM_NONOTIFY = 2, 0x20, 0x100, 0x80
PROCESS_TERMINATE, SYNCHRONIZE = 1, 0x100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
TH32CS_SNAPPROCESS = 2
MB_OK, MB_ICONWARNING, MB_TOPMOST, MB_SETFOREGROUND = 0, 0x30, 0x40000, 0x10000
SM_CXSMICON = 49
GR_GDIOBJECTS, GR_USEROBJECTS = 0, 1
PBT_RESUME = (0x7, 0x12)
ID_HEADER, ID_DICTATION, ID_DEBUG, ID_MARK, ID_MODEL, ID_MODEL1 = 1, 2, 3, 4, 5, 51
ID_OPEN_LOG, ID_OPEN_FOLDER, ID_RESTART, ID_EXIT = 6, 7, 8, 9
ID_LANG, ID_LANG_BASE = 10, 100          # 100+i = language checkbox i
ID_LAST_ACK = 53
ID_DBG_OFF, ID_DBG_15, ID_DBG_HOLD = 54, 55, 56
ID_MODEL_DETAILS, ID_MODEL_BASE = 52, 60  # 60+i = registry engine i (grey, info only)
YOUNG_S = 60.0
LAUNCH_MARK_S = 90.0
ICON_IDS = ("ring_grey", "ring_amber", "stripes", "x_red", "bang_red", "bar_orange",
            "disc_amber", "disc_green", "disc_grey")
STATE_ICON = {"no_core": "ring_grey", "starting": "ring_amber", "no_status": "stripes",
              "unknown": "stripes", "unreadable": "stripes", "model_missing": "x_red",
              "model_failed": "bang_red", "no_audio": "bar_orange",
              "no_audio_open": "bar_orange", "error": "bang_red",
              "loading": "disc_amber", "on": "disc_green", "off": "disc_grey",
              "exiting": "ring_amber"}

# ================================================================ win32 layer
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
g32 = ctypes.WinDLL("gdi32", use_last_error=True)
s32 = ctypes.WinDLL("shell32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
HANDLE = wt.HANDLE
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


def _f(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


class FILETIME(ctypes.Structure):
    _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]


class GUID(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT),
                ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT),
                ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wt.HICON)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", HANDLE), ("hbrBackground", HANDLE),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL), ("xHotspot", wt.DWORD), ("yHotspot", wt.DWORD),
                ("hbmMask", HANDLE), ("hbmColor", HANDLE)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]


CreateMutexW = _f(k32, "CreateMutexW", HANDLE, wt.LPVOID, wt.BOOL, wt.LPCWSTR)
OpenMutexW = _f(k32, "OpenMutexW", HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)
CloseHandle = _f(k32, "CloseHandle", wt.BOOL, HANDLE)
OpenProcess = _f(k32, "OpenProcess", HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
GetCurrentProcess = _f(k32, "GetCurrentProcess", HANDLE)
GetCurrentProcessId = _f(k32, "GetCurrentProcessId", wt.DWORD)
GetProcessTimes = _f(k32, "GetProcessTimes", wt.BOOL, HANDLE, ctypes.POINTER(FILETIME),
                     ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME))
GetExitCodeProcess = _f(k32, "GetExitCodeProcess", wt.BOOL, HANDLE, ctypes.POINTER(wt.DWORD))
QueryFullProcessImageNameW = _f(k32, "QueryFullProcessImageNameW", wt.BOOL, HANDLE, wt.DWORD,
                                wt.LPWSTR, ctypes.POINTER(wt.DWORD))
TerminateProcess = _f(k32, "TerminateProcess", wt.BOOL, HANDLE, wt.UINT)
WaitForSingleObject = _f(k32, "WaitForSingleObject", wt.DWORD, HANDLE, wt.DWORD)
GetProcessHandleCount = _f(k32, "GetProcessHandleCount", wt.BOOL, HANDLE, ctypes.POINTER(wt.DWORD))
CreateToolhelp32Snapshot = _f(k32, "CreateToolhelp32Snapshot", HANDLE, wt.DWORD, wt.DWORD)
Process32FirstW = _f(k32, "Process32FirstW", wt.BOOL, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
Process32NextW = _f(k32, "Process32NextW", wt.BOOL, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
GetSystemTimeAsFileTime = _f(k32, "GetSystemTimeAsFileTime", None, ctypes.POINTER(FILETIME))
GetLongPathNameW = _f(k32, "GetLongPathNameW", wt.DWORD, wt.LPCWSTR, wt.LPWSTR, wt.DWORD)
GetSystemPowerStatus = _f(k32, "GetSystemPowerStatus", wt.BOOL, ctypes.POINTER(SYSTEM_POWER_STATUS))
GetTickCount = _f(k32, "GetTickCount", wt.DWORD)
GetModuleHandleW = _f(k32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
try:
    K32GetProcessMemoryInfo = _f(k32, "K32GetProcessMemoryInfo", wt.BOOL, HANDLE,
                                 ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wt.DWORD)
except AttributeError:
    K32GetProcessMemoryInfo = None

RegisterClassExW = _f(u32, "RegisterClassExW", wt.ATOM, ctypes.POINTER(WNDCLASSEXW))
CreateWindowExW = _f(u32, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, HANDLE,
                     wt.HINSTANCE, wt.LPVOID)
DefWindowProcW = _f(u32, "DefWindowProcW", LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
GetMessageW = _f(u32, "GetMessageW", wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
TranslateMessage = _f(u32, "TranslateMessage", wt.BOOL, ctypes.POINTER(wt.MSG))
DispatchMessageW = _f(u32, "DispatchMessageW", LRESULT, ctypes.POINTER(wt.MSG))
PostQuitMessage = _f(u32, "PostQuitMessage", None, ctypes.c_int)
PostMessageW = _f(u32, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
SetTimer = _f(u32, "SetTimer", ctypes.c_size_t, wt.HWND, ctypes.c_size_t, wt.UINT, wt.LPVOID)
KillTimer = _f(u32, "KillTimer", wt.BOOL, wt.HWND, ctypes.c_size_t)
RegisterWindowMessageW = _f(u32, "RegisterWindowMessageW", wt.UINT, wt.LPCWSTR)
CreatePopupMenu = _f(u32, "CreatePopupMenu", HANDLE)
AppendMenuW = _f(u32, "AppendMenuW", wt.BOOL, HANDLE, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
DestroyMenu = _f(u32, "DestroyMenu", wt.BOOL, HANDLE)
TrackPopupMenuEx = _f(u32, "TrackPopupMenuEx", wt.BOOL, HANDLE, wt.UINT, ctypes.c_int,
                      ctypes.c_int, wt.HWND, wt.LPVOID)
EndMenu = _f(u32, "EndMenu", wt.BOOL)
SetForegroundWindow = _f(u32, "SetForegroundWindow", wt.BOOL, wt.HWND)
GetForegroundWindow = _f(u32, "GetForegroundWindow", wt.HWND)
GetWindowThreadProcessId = _f(u32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND,
                              ctypes.POINTER(wt.DWORD))
GetCursorPos = _f(u32, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
MessageBoxW = _f(u32, "MessageBoxW", ctypes.c_int, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT)
DestroyIcon = _f(u32, "DestroyIcon", wt.BOOL, wt.HICON)
DestroyWindow = _f(u32, "DestroyWindow", wt.BOOL, wt.HWND)
CreateIconIndirect = _f(u32, "CreateIconIndirect", wt.HICON, ctypes.POINTER(ICONINFO))
GetSystemMetrics = _f(u32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
GetLastInputInfo = _f(u32, "GetLastInputInfo", wt.BOOL, ctypes.POINTER(LASTINPUTINFO))
GetGuiResources = _f(u32, "GetGuiResources", wt.DWORD, HANDLE, wt.DWORD)
MonitorFromPoint = _f(u32, "MonitorFromPoint", HANDLE, wt.POINT, wt.DWORD)
GetMonitorInfoW = _f(u32, "GetMonitorInfoW", wt.BOOL, HANDLE, ctypes.POINTER(MONITORINFO))
FindWindowW = _f(u32, "FindWindowW", wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
try:
    GetSystemMetricsForDpi = _f(u32, "GetSystemMetricsForDpi", ctypes.c_int, ctypes.c_int, wt.UINT)
    GetDpiForWindow = _f(u32, "GetDpiForWindow", wt.UINT, wt.HWND)
    SetProcessDpiAwarenessContext = _f(u32, "SetProcessDpiAwarenessContext", wt.BOOL, HANDLE)
except AttributeError:
    GetSystemMetricsForDpi = GetDpiForWindow = SetProcessDpiAwarenessContext = None
CreateDIBSection = _f(g32, "CreateDIBSection", HANDLE, HANDLE, ctypes.c_void_p, wt.UINT,
                      ctypes.POINTER(ctypes.c_void_p), HANDLE, wt.DWORD)
CreateBitmap = _f(g32, "CreateBitmap", HANDLE, ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT,
                  ctypes.c_void_p)
DeleteObject = _f(g32, "DeleteObject", wt.BOOL, HANDLE)
Shell_NotifyIconW = _f(s32, "Shell_NotifyIconW", wt.BOOL, wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
ShellExecuteW = _f(s32, "ShellExecuteW", HANDLE, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR,
                   wt.LPCWSTR, ctypes.c_int)


# ============================================================== pure helpers
def filetime_int(ft):
    return (int(ft.hi) << 32) | int(ft.lo)


def filetime_now():
    ft = FILETIME()
    GetSystemTimeAsFileTime(ctypes.byref(ft))
    return filetime_int(ft)


def decode_anchor(wparam):
    """NOTIFYICON_VERSION_4: GET_X/Y_LPARAM(wParam) are SIGNED 16-bit values
    (monitors left of / above the primary one give negative coordinates)."""
    return (ctypes.c_short(wparam & 0xFFFF).value,
            ctypes.c_short((wparam >> 16) & 0xFFFF).value)


def norm(path):
    """Compare key for an image path: long (not 8.3) name, real path, case-folded."""
    try:
        p = str(path)
        buf = ctypes.create_unicode_buffer(1024)
        n = GetLongPathNameW(p, buf, 1024)
        if 0 < n < 1024:
            p = buf.value
        return os.path.normcase(os.path.realpath(p))
    except Exception:
        return os.path.normcase(str(path))


def read_settings(app):
    out = {}
    f = Path(app) / "settings.txt"
    try:
        for raw in f.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().upper()] = v.strip()
    except OSError:
        pass
    return out


def cfg(settings, name, default):
    return settings.get(name, os.environ.get("GD_" + name, default))


def venv_home(app):
    """`home =` of <app>\\venv\\pyvenv.cfg (the base interpreter's folder)."""
    try:
        for raw in (Path(app) / "venv" / "pyvenv.cfg").read_text(encoding="utf-8-sig").splitlines():
            k, _, v = raw.partition("=")
            if k.strip().lower() == "home":
                return v.strip()
    except OSError:
        pass
    return None


# ------------------------------------------------------------------ processes
def proc_info(pid, want_image=True):
    """{'alive','ctime','image'} for pid (query-limited access only)."""
    info = {"pid": pid, "alive": False, "ctime": None, "image": None}
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return info
    try:
        code = wt.DWORD()
        if GetExitCodeProcess(h, ctypes.byref(code)) and code.value != STILL_ACTIVE:
            return info
        info["alive"] = True
        c, e, k, u = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if GetProcessTimes(h, *map(ctypes.byref, (c, e, k, u))):
            info["ctime"] = filetime_int(c)
        if want_image:
            buf = ctypes.create_unicode_buffer(1024)
            n = wt.DWORD(1024)
            if QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                info["image"] = buf.value
    finally:
        CloseHandle(h)
    return info


def process_table():
    """[(pid, ppid, exe name)] from a Toolhelp32 snapshot."""
    out = []
    snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return out
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out.append((pe.th32ProcessID, pe.th32ParentProcessID, pe.szExeFile))
            ok = Process32NextW(snap, ctypes.byref(pe))
    finally:
        CloseHandle(snap)
    return out


def parent_pid(pid):
    for p, pp, _n in process_table():
        if p == pid:
            return pp
    return None


def mutex_exists(name):
    """OpenMutexW + IMMEDIATE CloseHandle: an open handle would keep the named
    object alive and a new core would see ERROR_ALREADY_EXISTS and exit."""
    h = OpenMutexW(SYNCHRONIZE, False, name)
    if h:
        CloseHandle(h)
        return True
    return False


def handle_count(pid=None):
    h = GetCurrentProcess() if pid is None else OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        n = wt.DWORD()
        return n.value if GetProcessHandleCount(h, ctypes.byref(n)) else None
    finally:
        if pid is not None:
            CloseHandle(h)


def verify_core(status, app, tray_pid):
    """Verified-kill gate (spec section 6 + SF-6). Returns (ok, why, info).
    info = {"P": proc_info, "R": proc_info or None, "r_why": str}."""
    pid, ctime, ppid = status.get("pid"), status.get("ctime"), status.get("ppid")
    if not isinstance(pid, int) or isinstance(pid, bool):
        return False, "no pid", None
    if pid == tray_pid or pid == os.getpid():
        return False, "pid is this tray", None
    if not isinstance(ctime, int):
        return False, "no start time", None
    P = proc_info(pid)
    if not P["alive"]:
        return False, "pid gone", None
    if P["ctime"] != ctime:
        return False, "start time differs", None
    home = venv_home(app)
    if not home:
        return False, "no venv home (pyvenv.cfg)", None
    allowed = {norm(Path(home) / "pythonw.exe"), norm(Path(home) / "python.exe")}
    if not P["image"] or norm(P["image"]) not in allowed:
        return False, "unexpected program %s" % P["image"], None
    pp = parent_pid(pid)
    if pp != ppid:
        return False, "parent differs (%s != %s)" % (pp, ppid), None
    vdir = Path(app) / "venv" / "Scripts"
    venv_images = {norm(vdir / "pythonw.exe"), norm(vdir / "python.exe")}
    R, r_why = None, "parent not verified"
    if isinstance(ppid, int) and ppid != os.getpid():
        r = proc_info(ppid)
        if not r["alive"]:
            r_why = "redirector already gone"
        elif not r["image"] or norm(r["image"]) not in venv_images:
            r_why = "redirector image %s outside the venv set" % r["image"]
        elif r["ctime"] is None or r["ctime"] > P["ctime"]:
            r_why = "redirector newer than the core"
        else:
            R, r_why = r, "ok"
    return True, "ok", {"P": P, "R": R, "r_why": r_why}


def young_venv_process(app, now_ft=None):
    """First process created < 60 s ago whose image is <app>\\venv\\Scripts\\python[w].exe,
    or that runs on <home>\\python[w].exe with such a parent. Command lines are
    not read. Returns (pid, age_s) or None."""
    now_ft = now_ft or filetime_now()
    vdir = Path(app) / "venv" / "Scripts"
    venv_images = {norm(vdir / "pythonw.exe"), norm(vdir / "python.exe")}
    home = venv_home(app)
    base_images = ({norm(Path(home) / "pythonw.exe"), norm(Path(home) / "python.exe")}
                   if home else set())
    me = os.getpid()
    table = process_table()
    young_venv = {}
    for pid, ppid, name in table:
        if pid == me or not name.lower().startswith("python"):
            continue
        info = proc_info(pid)
        if not info["alive"] or not info["image"] or info["ctime"] is None:
            continue
        age = (now_ft - info["ctime"]) / 1e7
        if age >= YOUNG_S or age < -5:
            continue
        img = norm(info["image"])
        if img in venv_images:
            young_venv[pid] = age
    for pid, ppid, name in table:
        if pid in young_venv:
            return pid, young_venv[pid]
    for pid, ppid, name in table:
        if pid == me or not name.lower().startswith("python") or ppid not in young_venv:
            continue
        info = proc_info(pid)
        if info["image"] and norm(info["image"]) in base_images and info["ctime"]:
            age = (now_ft - info["ctime"]) / 1e7
            if age < YOUNG_S:
                return pid, age
    return None


# ----------------------------------------------------------- state derivation
def derive(c):
    """Pure state function. c: dict with keys
      core_live, status (dict or None), mutex, since_valid (s), spawn_waiting,
      young, unreadable_for, stale_for, thr, err_visible
    Returns (state key, kwargs for the text)."""
    st = c.get("status") if c.get("core_live") else None
    if not c["core_live"]:
        if not c["mutex"]:
            if c.get("spawn_waiting") or c.get("young"):
                return "starting", {}
            return "no_core", {}
        if c.get("since_valid", 0) < 15.0:
            return "starting", {}
        return "no_status", {}
    if c.get("unreadable_for", 0) > 10.0:
        return "unreadable", {}
    if c.get("stale_for", 0) > c["thr"]:
        return "unknown", {"s": int(c["stale_for"])}
    eng = st.get("engine") or {}
    audio = st.get("audio") or {}
    if st.get("phase") == "starting":
        return "starting", {}
    if st.get("phase") == "exiting":
        return "exiting", {}
    if eng.get("state") == "missing":
        return "model_missing", {}
    if eng.get("state") == "failed":
        return "model_failed", {}
    if st.get("active"):
        if audio.get("cb_stalled_s") is not None:
            return "no_audio", {"s": int(audio["cb_stalled_s"])}
        if audio.get("no_cb_after_open"):
            return "no_audio_open", {}
    err = st.get("error") or {}
    if err.get("kind") and c.get("err_visible"):
        return "error", {"what": T("err." + str(err["kind"]))}
    if eng.get("state") == "loading":
        return "loading", {"name": eng.get("id") or "?"}
    if st.get("active"):
        return "on", {}
    return "off", {}


def tooltip(state_text, model, outside, debug=None):
    """<= 127 chars; the model name is truncated first. debug: None or the
    text of the debug line (tip.debug), shown on the second line."""
    head = T("tip.format", state=state_text)
    tail = T("tip.outside") if outside else ""
    if debug:
        tail = (tail + "\n" + debug) if tail else debug
    parts = [head]
    if model:
        parts.append(model)
    s = " \u00b7 ".join(parts)
    if tail:
        s += "\n" + tail
    if len(s) > 127:
        over = len(s) - 127
        if model and over < len(model):
            parts[1] = model[:len(model) - over - 1] + "\u2026"
            s = " \u00b7 ".join(parts) + ("\n" + tail if tail else "")
        s = s[:127]
    return s


# ================================================================ icon render
def _cov(shape, x, y):
    k = shape[0]
    if k == "disc":
        _, cx, cy, r = shape
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
    if k == "ring":
        _, cx, cy, r1, r2 = shape
        d = (x - cx) ** 2 + (y - cy) ** 2
        return r2 * r2 <= d <= r1 * r1
    if k == "rect":
        _, x0, y0, x1, y1 = shape
        return x0 <= x <= x1 and y0 <= y <= y1
    if k == "rrect":               # rotated rectangle: centre, half w/h, angle
        _, cx, cy, hw, hh, ang = shape
        ca, sa = math.cos(ang), math.sin(ang)
        dx, dy = x - cx, y - cy
        return abs(dx * ca + dy * sa) <= hw and abs(-dx * sa + dy * ca) <= hh
    return False


_GREY, _AMBER, _RED, _ORANGE, _GREEN, _WHITE, _BLUE = (
    (0x6E, 0x6E, 0x6E), (0xD9, 0xA4, 0x00), (0xD9, 0x30, 0x25), (0xFF, 0x7A, 0x00),
    (0x2F, 0xB3, 0x5A), (255, 255, 255), (0x2D, 0x7F, 0xF9))


def icon_layers(icon_id):
    """Layers (shape, rgb), painted in order (later wins). Unit square."""
    D = ("disc", 0.5, 0.5, 0.47)
    if icon_id == "ring_grey":
        return [(("ring", 0.5, 0.5, 0.45, 0.30), (0x8A, 0x8A, 0x8A))]
    if icon_id == "ring_amber":
        return [(("ring", 0.5, 0.5, 0.45, 0.30), _AMBER), (("disc", 0.5, 0.5, 0.10), _AMBER)]
    if icon_id == "stripes":
        L = [(D, (0x8A, 0x8A, 0x8A))]
        for off in (-0.28, 0.0, 0.28):
            L.append((("rrect", 0.5 + off, 0.5, 0.07, 0.62, math.radians(45)), _WHITE))
        return L
    if icon_id == "x_red":
        return [(D, _RED), (("rrect", 0.5, 0.5, 0.30, 0.07, math.radians(45)), _WHITE),
                (("rrect", 0.5, 0.5, 0.30, 0.07, math.radians(-45)), _WHITE)]
    if icon_id == "bang_red":
        return [(D, _RED), (("rect", 0.45, 0.20, 0.55, 0.56), _WHITE),
                (("disc", 0.5, 0.72, 0.07), _WHITE)]
    if icon_id == "bar_orange":
        return [(D, _ORANGE), (("rect", 0.22, 0.44, 0.78, 0.56), _WHITE)]
    if icon_id == "disc_amber":
        return [(D, _AMBER)]
    if icon_id == "disc_green":
        return [(D, _GREEN), (("disc", 0.5, 0.5, 0.15), _WHITE)]
    return [(D, _GREY)]


def render_icon(icon_id, n, debug=False, ss=4):
    """BGRA straight-alpha pixels (top-down), n x n, ss x ss supersampling."""
    layers = icon_layers(icon_id)
    if debug:
        layers = layers + [(("disc", 0.78, 0.78, 0.19), _WHITE), (("disc", 0.78, 0.78, 0.14), _BLUE)]
    out = bytearray(n * n * 4)
    inv, tot = 1.0 / (n * ss), ss * ss
    for py in range(n):
        for px in range(n):
            r = g = b = cnt = 0
            for sy in range(ss):
                y = (py * ss + sy + 0.5) * inv
                for sx in range(ss):
                    x = (px * ss + sx + 0.5) * inv
                    col = None
                    for shape, rgb in layers:
                        if _cov(shape, x, y):
                            col = rgb
                    if col:
                        r += col[0]; g += col[1]; b += col[2]; cnt += 1
            i = (py * n + px) * 4
            if cnt:
                out[i], out[i + 1], out[i + 2] = b // cnt, g // cnt, r // cnt
                out[i + 3] = (255 * cnt) // tot
    return bytes(out)


def make_hicon(bgra, n):
    bi = BITMAPINFOHEADER()
    bi.biSize, bi.biWidth, bi.biHeight = ctypes.sizeof(BITMAPINFOHEADER), n, -n
    bi.biPlanes, bi.biBitCount, bi.biCompression = 1, 32, 0
    bits = ctypes.c_void_p()
    hbm = CreateDIBSection(None, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    if not hbm or not bits.value:
        raise OSError("CreateDIBSection failed: %d" % ctypes.get_last_error())
    ctypes.memmove(bits, bgra, len(bgra))
    mask = CreateBitmap(n, n, 1, 1, None)
    try:
        ii = ICONINFO(True, 0, 0, mask, hbm)
        h = CreateIconIndirect(ctypes.byref(ii))
        if not h:
            raise OSError("CreateIconIndirect failed: %d" % ctypes.get_last_error())
        return h
    finally:
        DeleteObject(hbm)
        if mask:
            DeleteObject(mask)


# ===================================================================== tray
class Tray:
    def __init__(self, a):
        self.a = a
        self.app = Path(a.app_dir).resolve()
        self.logs = self.app / "logs"
        self.state_dir = self.app / "state"
        self.status_file = self.state_dir / "heartbeat.json"
        self.settings = read_settings(self.app)
        sfx = ("." + a.suffix) if a.suffix else ""
        self.core_mutex = "Local\\UkrainianVoiceTyping" + sfx
        self.tray_mutex = "Local\\UkrainianVoiceTyping.Tray" + sfx
        self.wnd_class = "DictateTrayWnd" + sfx
        self.core_cmd = a.core_cmd or [str(self.app / "venv" / "Scripts" / "pythonw.exe"),
                                       str(self.app / "dictate.py")]
        self.no_shell = a.no_shell
        self.hwnd = None
        self.icons = {}               # (icon_id, debug) -> HICON
        self.icon_n = 16
        self.dpi = 96
        self.added = False
        self.last_add_try = 0.0
        self.add_first = time.monotonic()
        self.cur_icon = "ring_grey"
        self.cur_tip = ""
        self.state = None
        self.state_text = ""
        self.last_state_sig = None
        self.menu_open = False
        self.seq = None               # running sequence generator
        self.seq_name = None
        self.seq_icon = None
        self.msg_queue = []
        self.note = ("", 0.0)
        self.menu_log_n = 0
        # status tracking
        self.status = None
        self.core_live = False
        self.read_fail_since = None
        self.last_key = None
        self.last_change = time.monotonic()
        self.dead_owner = None
        self.mutex_first = None
        self.closing = False
        self.shown = None             # (icon_id, tip) last sent to the shell
        self.add_fail = 0
        self.ctx = None
        self.last_active = None
        self.flip_wall = 0.0
        self.resume_until = 0.0
        self.core_gone_at = None
        self.popen = None
        self.spawn_t = None
        self.spawn_logged_exit = False
        self.auto_pending = True      # without --autostart the decision is taken at once
        self.start_wait_until = time.monotonic() + (
            float(cfg(self.settings, "TRAY_START_DELAY", "20")) if a.autostart else 0.0)
        self.t0 = time.monotonic()
        self.mark_wait = None
        self.last_state_lines = []
        self.timer_ms = 0
        self.last_slow_log = 0.0
        self.last_core_pid = None

    # ------------------------------------------------------------------ log
    def log(self, msg):
        line = "[%s.%03d] %s" % (time.strftime("%H:%M:%S"), int(time.time() * 1000) % 1000, msg)
        try:
            self.logs.mkdir(parents=True, exist_ok=True)
            with open(self.logs / "tray.log", "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        if msg.startswith("state:"):
            self.last_state_lines.append(line)
            del self.last_state_lines[:-20]

    def rotate_log(self):
        try:
            f = self.logs / "tray.log"
            if f.exists() and f.stat().st_size > 1048576:
                os.replace(f, self.logs / "tray.log.1")
        except OSError:
            pass

    # ------------------------------------------------------------- icons
    def build_icons(self, n=None, dpi=None):
        t0 = time.time()
        for h in self.icons.values():
            DestroyIcon(h)
        self.icons.clear()
        n = n or self.icon_n
        for iid in ICON_IDS:
            for dbg in (False, True):
                self.icons[(iid, dbg)] = make_hicon(render_icon(iid, n, dbg), n)
        self.log("icons: dpi=%s n=%d built %d icons in %.0f ms" % (dpi or self.dpi, n,
                 len(self.icons), (time.time() - t0) * 1000))

    def icon_size_for_dpi(self, dpi):
        if GetSystemMetricsForDpi:
            n = GetSystemMetricsForDpi(SM_CXSMICON, dpi)
            if n > 0:
                return n
        return GetSystemMetrics(SM_CXSMICON) or 16

    # ------------------------------------------------------------- shell
    def nid(self, flags, tip=None, icon=None):
        d = NOTIFYICONDATAW()
        d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        d.hWnd, d.uID, d.uFlags, d.uCallbackMessage = self.hwnd, 1, flags, WM_TRAY
        if icon:
            d.hIcon = icon
        if tip is not None:
            d.szTip = tip[:127]
        d.uVersion = NOTIFYICON_VERSION_4
        return d

    def notify(self, op, tip=None, icon=None):
        names = {NIM_ADD: "NIM_ADD", NIM_MODIFY: "NIM_MODIFY", NIM_DELETE: "NIM_DELETE",
                 NIM_SETVERSION: "NIM_SETVERSION"}
        if self.no_shell:
            self.log("shell: %s not sent (--no-shell)%s" % (
                names[op], " version=4" if op == NIM_SETVERSION else ""))
            return True
        flags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        if op == NIM_DELETE or op == NIM_SETVERSION:
            flags = 0
        d = self.nid(flags, tip, icon)
        ok = Shell_NotifyIconW(op, ctypes.byref(d))
        if not ok:
            self.log("shell: %s failed (GetLastError=%d)" % (names[op], ctypes.get_last_error()))
        return bool(ok)

    def shell_add(self):
        """NIM_ADD then NIM_SETVERSION(4) then NIM_MODIFY tooltip."""
        icon = self.icons.get((self.cur_icon, False))
        ok = self.notify(NIM_ADD, self.cur_tip, icon)
        if ok:
            self.notify(NIM_SETVERSION)
            self.notify(NIM_MODIFY, self.cur_tip, icon)
            self.added = True
            self.add_fail = 0
            self.shown = (self.cur_icon, self.cur_tip)
            self.log("shell: icon added (version 4)")
        else:
            self.add_fail += 1
        self.last_add_try = time.monotonic()
        return ok

    def set_icon(self, icon_id, tip, debug=False):
        self.cur_icon, self.cur_tip = icon_id, tip
        if self.menu_open or not self.added:
            return                        # timers may not NIM_MODIFY inside the modal menu
        if self.shown != (icon_id, tip):
            self.notify(NIM_MODIFY, tip, self.icons.get((icon_id, debug)))
            self.shown = (icon_id, tip)

    # ---------------------------------------------------------- status read
    def read_status(self):
        t0 = time.monotonic()
        try:
            with open(self.status_file, "rb") as fh:
                raw = fh.read()
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict) or obj.get("v") != 1 or not isinstance(obj.get("pid"), int):
                raise ValueError("not a v1 status object")
            if self.read_fail_since is not None and time.monotonic() - self.read_fail_since > 10:
                self.log("hb_fail: status readable again after %.0f s" % (time.monotonic() - self.read_fail_since))
            self.read_fail_since = None
            ok = obj
        except FileNotFoundError:
            self.read_fail_since = None
            ok = None
        except Exception as exc:
            if self.read_fail_since is None:
                self.read_fail_since = time.monotonic()
                self.log("status read error: %s" % exc)
            ok = False
        dt = time.monotonic() - t0
        if dt > 0.5 and time.monotonic() - self.last_slow_log > 5:
            self.last_slow_log = time.monotonic()
            self.log("slow status read: %.0f ms" % (dt * 1000))
        return ok

    def poll_status(self):
        """Read the file, adopt it when its owner (pid + exact creation time) is
        alive, drop it when the owner is gone. A dead owner's file is ignored
        until a different owner writes it."""
        now = time.monotonic()
        got = self.read_status()
        if isinstance(got, dict):
            owner = (got.get("pid"), got.get("ctime"))
            if owner != self.dead_owner:
                key = (owner, got.get("seq"))
                if key != self.last_key:
                    self.last_key = key
                    self.last_change = now
                self.status = got
        st = self.status
        live = False
        if st is not None:
            info = proc_info(st["pid"], want_image=False)
            live = bool(info["alive"] and st.get("ctime") is not None and info["ctime"] == st.get("ctime"))
            if not live:
                self.dead_owner = (st.get("pid"), st.get("ctime"))
                if self.core_live:
                    self.core_gone_at = now
                    self.log("core gone: pid=%s (status owner)" % st.get("pid"))
                else:
                    self.log("status ignored: owner pid %s not alive with ctime %s" % (st.get("pid"), st.get("ctime")))
                self.status, self.last_key = None, None
        if live and not self.core_live:
            self.core_gone_at = None
            self.last_change = now
        self.core_live = live
        if live:
            self.last_core_pid = st["pid"]
            act = bool(st.get("active"))
            if self.last_active is None or act != self.last_active:
                self.last_active = act
                self.flip_wall = time.time()
        # first moment a mutex without a live status is seen (for "starting" vs "no status")
        mx = (not live) and mutex_exists(self.core_mutex)
        if mx and self.mutex_first is None:
            self.mutex_first = now
        if not mx:
            self.mutex_first = None

    # ------------------------------------------------------------- derive
    def context(self):
        now = time.monotonic()
        st = self.status if self.core_live else None
        mutex = mutex_exists(self.core_mutex)
        thr_base = 10.0
        if st:
            thr_base = max(10.0, 5.0 * float(st.get("period_s") or 2.0))
            if st.get("phase") == "starting" or (st.get("engine") or {}).get("state") == "loading":
                thr_base = max(thr_base, 30.0)
        if now < self.resume_until:
            thr_base += 15.0
        young = None
        if not self.core_live and not mutex:
            young = young_venv_process(self.app)
        spawn_waiting = bool(self.spawn_t is not None and now - self.spawn_t < YOUNG_S
                             and not self.core_live and (self.popen is None or self.popen.poll() is None))
        err_visible = False
        if st:
            e = st.get("error") or {}
            if e.get("kind") and isinstance(e.get("age_s"), (int, float)) and e["age_s"] < 30:
                err_visible = (time.time() - e["age_s"]) > (self.flip_wall - 0.5)
        return {"core_live": self.core_live, "status": st, "mutex": mutex,
                "since_valid": (now - self.mutex_first) if self.mutex_first else 0.0,
                "spawn_waiting": spawn_waiting, "young": young,
                "unreadable_for": (now - self.read_fail_since) if self.read_fail_since else 0.0,
                "stale_for": now - self.last_change if st else 0.0, "thr": thr_base,
                "err_visible": err_visible}

    def current_state(self):
        c = self.context()
        key, kw = derive(c)
        self.ctx = c
        return key, kw, c

    def outside(self):
        st = self.status if self.core_live else None
        return bool(st) and st.get("launcher") != "tray"

    # ------------------------------------------------------------- tick
    def tick(self):
        self.poll_status()
        key, kw, c = self.current_state()
        if self.menu_open:
            return                      # modal menu: read the status only (R2.6)
        if self.seq is not None:
            self.advance_sequence()
        if self.seq is not None:
            key = "stopping" if self.seq_name == "exit" else "restarting"
            kw = {}
        if self.popen is not None and self.popen.poll() is not None and not self.spawn_logged_exit:
            self.spawn_logged_exit = True
            self.log("core launcher exited: code=%s (redirector pid=%s)" % (self.popen.returncode, self.popen.pid))
            if (self.popen.returncode == 0 and self.core_live and self.spawn_t is not None
                    and time.monotonic() - self.spawn_t < 30):
                self.log("spawn lost the race: redirector exited 0 within 30 s; core pid=%s owns the mutex"
                         % self.status.get("pid"))
        text = T("state." + key, **kw)
        st = c["status"]
        model = (st.get("engine") or {}).get("id") if st else None
        debug = False
        icon_id = STATE_ICON.get(key) or self.seq_icon or self.cur_icon
        if key in ("stopping", "restarting"):
            icon_id = self.cur_icon
        sig = (key, tuple(sorted(kw.items())), icon_id, model, self.outside())
        tip = tooltip(text, model, self.outside(), self.debug_tip())
        if sig != self.last_state_sig:
            old = self.state
            self.state, self.state_text = key, text
            self.last_state_sig = sig
            extra = ""
            if st:
                a = st.get("audio") or {}
                extra = " hook_age=%s cb_age=%s pending=%s" % (
                    st.get("hook_age_s"), a.get("cb_age_s"), (st.get("pipeline") or {}).get("pending"))
            self.log("state: %s -> %s icon=%s text=state.%s tip=%r%s%s" % (
                old, key, icon_id, key, tip, extra, " outside" if self.outside() else ""))
        self.set_icon(icon_id, tip, debug)
        if (not self.added and self.hwnd and self.icons and self.add_fail < 60
                and time.monotonic() - self.last_add_try >= 2.0):
            self.shell_add()
        self.autostart_decision(c)
        self.check_mark()
        if self.seq is None and self.msg_queue:
            self.msgbox_now(self.msg_queue.pop(0))

    # ---------------------------------------------------------- autostart
    def autostart_decision(self, c):
        if not self.auto_pending:
            return
        if time.monotonic() < self.start_wait_until:
            return
        if c["core_live"] or c["mutex"]:
            self.auto_pending = False
            self.log("start decision: observe only (core already running)")
            return
        ok, why = self.spawn_allowed(c)
        if ok:
            self.auto_pending = False
            self.spawn_core("start decision")
        elif why.startswith("young"):
            if getattr(self, "_deferred_logged", None) != why:
                self._deferred_logged = why
                self.log("start deferred: %s" % why)
        else:
            self.log("start decision: not spawning (%s)" % why)
            self.auto_pending = False

    # ------------------------------------------------------------ spawning
    def launch_marker_alive(self):
        f = self.state_dir / "launch.json"
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - float(m.get("ts", 0)) < LAUNCH_MARK_S:
                r = proc_info(int(m.get("redirector_pid", 0)), want_image=False)
                if r["alive"]:
                    return int(m["redirector_pid"])
        except Exception:
            pass
        return None

    def spawn_allowed(self, c):
        if c["core_live"] or c["mutex"]:
            return False, "core already running"
        m = self.launch_marker_alive()
        if m:
            return False, "launch marker alive (redirector pid %s)" % m
        y = c.get("young") or young_venv_process(self.app)
        if y:
            return False, "young venv process %s (%.0f s old)" % y
        if self.core_gone_at and time.monotonic() - self.core_gone_at < self.a.grace_s:
            return False, "grace: core vanished %.0f s ago" % (time.monotonic() - self.core_gone_at)
        return True, "ok"

    def spawn_core(self, why):
        env = dict(os.environ)
        env["DICTATE_LAUNCHER"] = "tray"
        try:
            flags = 0x00000200 | 0x08000000      # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            self.popen = subprocess.Popen(self.core_cmd, cwd=str(self.app), env=env,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
        except Exception as exc:
            self.log("spawn failed: %s" % exc)
            self.queue_msg(T("msg.spawn_failed", err=exc))
            return False
        self.spawn_t = time.monotonic()
        self.spawn_logged_exit = False
        self.core_gone_at = None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            (self.state_dir / "launch.json").write_text(json.dumps(
                {"v": 1, "tray_pid": os.getpid(), "redirector_pid": self.popen.pid,
                 "ts": time.time()}), encoding="utf-8")
        except OSError as exc:
            self.log("launch marker not written: %s" % exc)
        self.log("spawn (%s): redirector pid=%d cmd=%s" % (why, self.popen.pid, " ".join(self.core_cmd)))
        return True

    # --------------------------------------------------------------- kill
    def kill_verified(self, status):
        """Generator: verified kill of the core in `status` (steps by tick).
        Returns True when both processes are gone and the mutex is free."""
        ok, why, info = verify_core(status, self.app, os.getpid())
        if not ok:
            self.log("kill refused: %s (status pid=%s ctime=%s)" % (why, status.get("pid"), status.get("ctime")))
            self.queue_msg(T("msg.kill_refused", pid=status.get("pid"), why=why))
            return False
        P, R = info["P"], info["R"]
        self.log("kill: verified core pid=%d image=%s ctime=%d; redirector=%s (%s)" % (
            P["pid"], P["image"], P["ctime"], R and R["pid"], info["r_why"]))
        h = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, P["pid"])
        if not h:
            self.log("kill: OpenProcess(core) failed %d" % ctypes.get_last_error())
            self.queue_msg(T("msg.kill_failed", pid=P["pid"], err=ctypes.get_last_error()))
            return False
        try:
            if not TerminateProcess(h, 1):
                self.log("kill: TerminateProcess failed %d" % ctypes.get_last_error())
                self.queue_msg(T("msg.kill_failed", pid=P["pid"], err=ctypes.get_last_error()))
                return False
            t0 = time.monotonic()
            while WaitForSingleObject(h, 0) != 0:
                if time.monotonic() - t0 > 2.0:
                    break
                yield
            self.log("kill: core exited=%s after %.2f s" % (WaitForSingleObject(h, 0) == 0, time.monotonic() - t0))
        finally:
            CloseHandle(h)
        if R is not None:
            t0 = time.monotonic()
            while proc_info(R["pid"], want_image=False)["alive"] and time.monotonic() - t0 < 2.0:
                yield
            r2 = proc_info(R["pid"])
            if r2["alive"] and r2["ctime"] == R["ctime"]:
                hr = OpenProcess(PROCESS_TERMINATE, False, R["pid"])
                if hr:
                    TerminateProcess(hr, 1)
                    CloseHandle(hr)
                    self.log("kill: redirector pid=%d terminated after 2 s" % R["pid"])
            else:
                self.log("kill: redirector pid=%d exited by itself" % R["pid"])
        t0 = time.monotonic()
        while mutex_exists(self.core_mutex):
            if time.monotonic() - t0 > 5.0:
                self.log("kill: mutex still held after 5 s")
                self.queue_msg(T("msg.lock_busy"))
                return False
            yield
        self.log("kill: mutex free after %.2f s" % (time.monotonic() - t0))
        return True

    def wait_pending_gen(self):
        """Wait <= 5 s for pending == 0 and not pasting (N-5)."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < 5.0:
            st = self.status if self.core_live else None
            p = (st or {}).get("pipeline") or {}
            if not p.get("pending") and not p.get("pasting"):
                return
            yield
        self.log("wait pending: gave up after 5 s")

    # ---------------------------------------------------------- sequences
    def start_sequence(self, name, gen):
        if self.seq is not None:
            self.log("sequence %s ignored: %s already running" % (name, self.seq_name))
            return False
        self.seq, self.seq_name, self.seq_icon = gen, name, self.cur_icon
        self.log("sequence %s: start" % name)
        self.set_timer(100)
        return True

    def advance_sequence(self):
        try:
            next(self.seq)
        except StopIteration:
            self.log("sequence %s: done" % self.seq_name)
            self.seq = None
            if not self.closing:
                self.set_timer(self.base_interval())
        except Exception as exc:
            self.log("sequence %s: error %r" % (self.seq_name, exc))
            self.seq = None
            self.set_timer(self.base_interval())

    def g_restart(self):
        st = dict(self.status) if (self.core_live and self.status) else None
        if st is None:
            self.log("restart: no verified core to stop")
        else:
            yield from self.wait_pending_gen()
            ok = yield from self.kill_verified(st)
            if not ok:
                return
        t0 = time.monotonic()
        self.core_gone_at = None
        self.spawn_core("restart")

    def g_start(self):
        ok, why = self.spawn_allowed(self.ctx)
        if not ok:
            self.set_note(T("reason.waiting"))
            self.log("start refused: %s" % why)
            return
        self.spawn_core("start")
        yield

    def g_exit(self):
        st = dict(self.status) if (self.core_live and self.status) else None
        if st and st.get("launcher") == "tray":
            self.log("exit: stopping the core (launcher=tray)")
            yield from self.wait_pending_gen()
            ok = yield from self.kill_verified(st)
            self.log("exit: core stopped=%s" % ok)
        else:
            self.log("exit: leaving the core running (%s)" % ("none" if not st else "launcher=%r" % st.get("launcher")))
        self.shutdown("menu")

    # ------------------------------------------------------------ messages
    def queue_msg(self, text):
        self.msg_queue.append(text)

    def msgbox_now(self, text):
        if self.no_shell:
            self.log("msgbox: %s" % text)
            return
        MessageBoxW(self.hwnd, text, T("msg.title"), MB_OK | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND)

    # ----------------------------------------------------------------- menu
    def menu_model(self):
        st = self.status if self.core_live else None
        c = getattr(self, "ctx", None) or self.context()
        seq = self.seq is not None
        model = (st or {}).get("engine") or {}
        head = self.state_text or T("state.no_core")
        if model.get("id"):
            head += " \u00b7 " + model["id"]
        if self.note[0] and time.monotonic() < self.note[1]:
            head = self.note[0]
        diag_on = bool(st and (st.get("diag") or {}).get("on"))
        verified = self.core_live
        mark_label = T("menu.mark")
        if verified and not diag_on:
            mark_label += " " + T("reason.needs_diag")
        mark_hint = ((st or {}).get("hotkeys") or {}).get("mark")
        if mark_hint:
            mark_label += "\t" + "+".join(p.capitalize() for p in mark_hint.split("+"))
        no_core = (not c["core_live"] and not c["mutex"])
        outside = self.outside()
        if st and st.get("launcher") == "tray":
            exit_key = "menu.exit_stop"
        elif c["core_live"] or c["mutex"]:
            exit_key = "menu.exit_keep"
        else:
            exit_key = "menu.exit"
        if no_core:
            restart_key = "menu.start"
            grace_ok = not (self.core_gone_at and time.monotonic() - self.core_gone_at < self.a.grace_s)
            restart_en = (not seq) and grace_ok
        else:
            restart_key = "menu.restart"
            restart_en = verified and not seq
        mid = ""
        if model:
            mid = "%s (%s%s)" % (model.get("id"), model.get("quant"), ", " + model["rev"] if model.get("rev") else "")
        cur_langs = self.lang_selection()
        return [
            {"id": ID_HEADER, "label": head, "enabled": False},
            {"sep": True},
            {"id": ID_DICTATION, "label": T("menu.dictation"),
             "enabled": bool(verified and not seq and "cmd1" in ((st or {}).get("caps") or [])),
             "checked": bool(st and st.get("active"))},
            self.debug_item(verified and diag_on and not seq, diag_on, seq),
            {"id": ID_MARK, "label": mark_label, "enabled": bool(verified and diag_on and not seq)},
            {"id": ID_LAST_ACK, "label": self.last_ack_label(), "enabled": False},
            {"id": ID_MODEL, "label": T("menu.model"), "enabled": True,
             "sub": self.model_submenu()},
            {"id": ID_LANG, "label": "Languages (cloud only)", "enabled": True,
             "sub": [{"id": ID_LANG_BASE + i, "label": code.upper(), "enabled": True,
                      "checked": code in cur_langs}
                     for i, code in enumerate(languages.TRAY_ORDER)]},
            {"sep": True},
            {"id": ID_OPEN_LOG, "label": T("menu.open_log"), "enabled": (self.app / "dictate.log").exists()},
            {"id": ID_OPEN_FOLDER, "label": T("menu.open_folder"), "enabled": True},
            {"sep": True},
            {"id": ID_RESTART, "label": T(restart_key), "enabled": restart_en},
            {"id": ID_EXIT, "label": T(exit_key), "enabled": True},
        ]

    def hmenu_from(self, items):
        hm = CreatePopupMenu()
        for it in items:
            if it.get("sep"):
                AppendMenuW(hm, MF_SEPARATOR, 0, None)
                continue
            fl = MF_STRING | (0 if it.get("enabled") else MF_GRAYED) | (MF_CHECKED if it.get("checked") else 0)
            if it.get("sub"):
                sub = self.hmenu_from(it["sub"])
                AppendMenuW(hm, MF_POPUP | fl, sub, it["label"])
            else:
                AppendMenuW(hm, fl, it["id"], it["label"])
        return hm

    def menu_text(self, items):
        out = []
        for it in items:
            if it.get("sep"):
                continue
            out.append("%s%s%s" % (it["label"].replace("\t", " | "), "" if it.get("enabled") else " [grey]",
                                   " [x]" if it.get("checked") else ""))
        return "; ".join(out)

    def work_area_clamp(self, x, y):
        try:
            mon = MonitorFromPoint(wt.POINT(x, y), 2)       # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if mon and GetMonitorInfoW(mon, ctypes.byref(mi)):
                w = mi.rcWork
                return (min(max(x, w.left), w.right), min(max(y, w.top), w.bottom),
                        (w.left, w.top, w.right, w.bottom))
        except Exception:
            pass
        return x, y, None

    def open_menu(self, wparam, via):
        if self.menu_open:
            self.log("menu: open request ignored (already open) via %s" % via)
            return
        x, y = decode_anchor(wparam)
        if x == 0 and y == 0 and via == "NIN_KEYSELECT":
            p = wt.POINT()
            if GetCursorPos(ctypes.byref(p)):
                x, y = p.x, p.y
        ax, ay, wa = self.work_area_clamp(x, y)
        items = self.menu_model()
        hm = self.hmenu_from(items)
        self.menu_log_n += 1
        self.log("menu: open via %s anchor=(%d,%d) -> (%d,%d) work_area=%s items: %s" % (
            via, x, y, ax, ay, wa, self.menu_text(items)))
        self.menu_open = True
        chosen = 0
        try:
            if self.no_shell:
                self.menu_items_snapshot = items
            else:
                SetForegroundWindow(self.hwnd)
                chosen = TrackPopupMenuEx(hm, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_NONOTIFY,
                                          ax, ay, self.hwnd, None)
        finally:
            self.menu_open = False
            DestroyMenu(hm)
            PostMessageW(self.hwnd, WM_NULL, 0, 0)
        if chosen:
            self.do_command(chosen, "menu")

    def do_command(self, cid, via):
        """Re-validate against a fresh snapshot, then act (stale choices dropped)."""
        self.poll_status()
        self.current_state()
        items = {}
        for top in self.menu_model():
            if "id" in top:
                items[top["id"]] = top
            for sub in top.get("sub", []):
                items[sub["id"]] = sub
        it = items.get(cid)
        if it is None or not it.get("enabled"):
            self.log("command %s via %s dropped: not enabled now" % (cid, via))
            self.set_note(T("note.stale"))
            return
        self.log("command %s (%s) via %s" % (cid, it["label"].split("\t")[0], via))
        if cid >= ID_LANG_BASE:
            self.toggle_language(cid - ID_LANG_BASE)
        elif cid == ID_DBG_OFF:
            self.send_command("debug", "off")
        elif cid == ID_DBG_15:
            self.send_command("debug", "on", minutes=15)
        elif cid == ID_DBG_HOLD:
            self.send_command("debug", "on", minutes=0)
        elif cid == ID_MODEL_DETAILS:
            self.show_model_details()
        elif cid == ID_DICTATION:
            active = bool((self.status or {}).get("active"))
            self.send_command("dictation", "off" if active else "on")
        elif cid == ID_MARK:
            self.do_mark()
        elif cid == ID_OPEN_LOG:
            self.shell_open(self.app / "dictate.log")
        elif cid == ID_OPEN_FOLDER:
            d = self.logs / "marks"
            d.mkdir(parents=True, exist_ok=True)
            self.shell_open(d)
        elif cid == ID_RESTART:
            if self.ctx["core_live"] or self.ctx["mutex"]:
                self.start_sequence("restart", self.g_restart())
            else:
                self.start_sequence("start", self.g_start())
        elif cid == ID_EXIT:
            self.start_sequence("exit", self.g_exit())

    def last_ack_label(self):
        """Disabled menu line: the core's most recent command result (acks)."""
        lang = self.ui_lang()
        acks = (self.status or {}).get("acks") or []
        if not acks:
            return ui_text.t(lang, "menu.last_ack_none")
        a = acks[-1]
        result = a.get("result") or "?"
        if a.get("reason"):
            result += " (" + a["reason"] + ")"
        return ui_text.t(lang, "menu.last_ack", action=a.get("action") or "?", result=result)

    def debug_tip(self):
        """Tooltip line while the debug level is on (spec: tip.debug)."""
        dbg = (self.status or {}).get("debug") or {}
        if not dbg.get("on"):
            return None
        if dbg.get("hold") or dbg.get("left_s") is None:
            return T("tip.debug_on")
        return T("tip.debug", m=max(1, round(dbg["left_s"] / 60)))

    def debug_item(self, enabled, diag_on, seq):
        """Debug submenu (spec 2.4 B6 / menu 3): state from the core's status.
        Grey with a reason when DIAG is off or the level came from settings.txt."""
        dbg = (self.status or {}).get("debug") or {}
        lang = self.ui_lang()
        if not diag_on:
            state = T("reason.needs_diag")
        elif dbg.get("on") and dbg.get("hold"):
            state = T("debug.on")
        elif dbg.get("on") and dbg.get("left_s") is not None:
            state = "%d min" % max(1, round(dbg["left_s"] / 60))
        else:
            state = T("debug.off")
        from_settings = dbg.get("source") == "settings"
        ok = bool(enabled and "cmd1" in ((self.status or {}).get("caps") or []) and not from_settings)
        sub = [
            {"id": ID_DBG_OFF, "label": ui_text.t(lang, "menu.debug_off"), "enabled": ok,
             "checked": not dbg.get("on")},
            {"id": ID_DBG_15, "label": ui_text.t(lang, "menu.debug_15"), "enabled": ok,
             "checked": bool(dbg.get("on") and not dbg.get("hold"))},
            {"id": ID_DBG_HOLD, "label": ui_text.t(lang, "menu.debug_hold"), "enabled": ok,
             "checked": bool(dbg.get("on") and dbg.get("hold"))},
        ]
        if from_settings:
            sub = [{"id": ID_DBG_OFF, "label": ui_text.t(lang, "menu.debug_settings"),
                    "enabled": False, "checked": True}]
        return {"id": ID_DEBUG, "label": T("menu.debug", state=state),
                "enabled": diag_on, "sub": sub}

    def send_command(self, action, value=None, **extra):
        """Write one command file (state/cmd, spec B-section 2.4). Atomic: a dot
        temp file, then os.replace; the core ignores dot files."""
        st = self.status or {}
        cmd_dir = self.app / "state" / "cmd"
        cmd_dir.mkdir(parents=True, exist_ok=True)
        cid = secrets.token_hex(6)
        name = "%013d-%s.json" % (int(time.time() * 1000), cid)
        body = {"v": 1, "id": cid, "ts": time.time(),
                "target_pid": st.get("pid"), "target_ctime": st.get("ctime"),
                "action": action}
        if value is not None:
            body["value"] = value
        body.update(extra)
        tmp = cmd_dir / ("." + name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        os.replace(tmp, cmd_dir / name)
        self.log("command %s %s sent (id %s)" % (action, value or "", cid))
        return cid

    def ui_lang(self):
        """UI_LANG from settings.txt (en|ru|uk|auto); auto = system UI language."""
        try:
            setting = read_settings(self.app).get("UI_LANG", "auto")
        except Exception:
            setting = "auto"
        try:
            langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        except Exception:
            langid = None
        return ui_text.detect_lang(setting, langid)

    def hub_dir(self):
        """Same rule as the core's _hf_cache_dir (read-only)."""
        for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
            if os.environ.get(name):
                return Path(os.environ[name])
        return Path(os.environ.get("HF_HOME") or (self.app / "models")) / "hub"

    def registry(self):
        reg, warns = engines.load(str(self.app / "engines.json"))
        for w in warns:
            self.log("engines.json: %s" % w)
        return reg

    def current_engine_entry(self, reg):
        cur = ((self.status or {}).get("engine") or {}).get("id")
        for e in (reg or {}).get("engines", []):
            if e["load"].get("name") == cur or e["id"] == cur:
                return e
        return None

    def model_submenu(self):
        """Registry list (engine-registry 1.3): current checked, others grey with
        the first failing reason. Nothing here switches the engine."""
        lang = self.ui_lang()
        reg = self.registry()
        if reg is None:
            return [{"id": ID_MODEL1, "label": ui_text.t(lang, "menu.model_none"),
                     "enabled": False}]
        cur = self.current_engine_entry(reg)
        langs = self.lang_selection()
        items = []
        for i, e in enumerate(reg["engines"]):
            ok, why = engines.selectable(e, self.hub_dir())
            summary = engines.language_summary(e, langs)
            label = e["display"] + (" — " + summary if summary else "")
            is_cur = e is cur
            if not is_cur and not ok:
                label += " · " + ui_text.t(lang, {
                    "needs a separate runtime": "model.needs_runtime",
                    "not installed": "model.not_installed",
                    "not tested yet": "model.not_tested"}.get(why, "model.not_tested"))
            items.append({"id": ID_MODEL_BASE + i, "label": label,
                          "enabled": False, "checked": is_cur})
        items.append({"sep": True})
        items.append({"id": ID_MODEL_DETAILS, "label": ui_text.t(lang, "menu.model_details"),
                      "enabled": cur is not None})
        return items

    def show_model_details(self):
        lang = self.ui_lang()
        reg = self.registry()
        e = self.current_engine_entry(reg)
        if e is None:
            return
        load = e.get("load") or {}
        body = ui_text.t(lang, "model.details_body",
                         id=e["id"], quant=load.get("quant") or "-",
                         rev=(load.get("revision") or "-")[:12],
                         langs=engines.language_summary(e, self.lang_selection()),
                         report=e.get("lang_report"), streaming=e.get("streaming"),
                         status=e.get("status"))
        self.msgbox_now(ui_text.t(lang, "model.details_title") + "\n\n" + body)

    def lang_selection(self):
        """Current language set (state/languages.json or the default)."""
        try:
            return languages.read(str(self.app / "state" / "languages.json"),
                                  languages.DEFAULT)[0]
        except Exception as exc:
            self.log("languages: read failed: %s" % exc)
            return list(languages.DEFAULT)

    def toggle_language(self, index):
        """One checkbox click: write the new set; the core reads it per phrase."""
        code = languages.TRAY_ORDER[index]
        new, err = languages.toggle(self.lang_selection(), code)
        if err:
            self.set_note(err)
            self.log("languages: %s" % err)
            return
        try:
            (self.app / "state").mkdir(parents=True, exist_ok=True)
            languages.write(str(self.app / "state" / "languages.json"), new)
        except Exception as exc:
            self.set_note("Could not save languages: %s" % exc)
            self.log("languages: write failed: %s" % exc)
            return
        self.log("languages: %s" % ",".join(new))

    def set_note(self, text, secs=10):
        self.note = (text, time.monotonic() + secs)

    def shell_open(self, path):
        if self.no_shell:
            self.log("open: %s (not sent: --no-shell)" % path)
            return
        r = ShellExecuteW(self.hwnd, "open", str(path), None, None, 1)
        if (r or 0) <= 32:
            self.log("open failed: %s (%s)" % (path, r))

    # ----------------------------------------------------------------- mark
    def tray_facts(self):
        f = {}
        try:
            li = LASTINPUTINFO()
            li.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if GetLastInputInfo(ctypes.byref(li)):
                f["idle_input_s"] = round(((GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0, 1)
            pid = wt.DWORD()
            GetWindowThreadProcessId(GetForegroundWindow(), ctypes.byref(pid))
            f["foreground_exe"] = proc_info(pid.value)["image"] if pid.value else None
            sp = SYSTEM_POWER_STATUS()
            if GetSystemPowerStatus(ctypes.byref(sp)):
                f["power"] = {"ac": sp.ACLineStatus, "battery_pct": sp.BatteryLifePercent}
            st = self.status if self.core_live else None
            for nm, pid in (("core", st and st.get("pid")), ("redirector", st and st.get("ppid"))):
                if pid:
                    i = proc_info(pid)
                    d = {"alive": i["alive"], "ctime": i["ctime"], "handles": handle_count(pid)}
                    if K32GetProcessMemoryInfo and i["alive"]:
                        h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                        if h:
                            pm = PROCESS_MEMORY_COUNTERS()
                            pm.cb = ctypes.sizeof(pm)
                            if K32GetProcessMemoryInfo(h, ctypes.byref(pm), pm.cb):
                                d["working_set_mb"] = pm.WorkingSetSize // 1048576
                            CloseHandle(h)
                    f[nm] = d
        except Exception as exc:
            f["error"] = str(exc)
        return f

    def do_mark(self):
        st = self.status if self.core_live else None
        before = ((st or {}).get("marks") or {}).get("written", 0)
        if "cmd1" in ((st or {}).get("caps") or []):
            try:
                self.send_command("mark")
            except OSError as exc:
                self.log("mark: command not written: %s" % exc)
                return
        else:
            try:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                (self.state_dir / "mark.trigger").write_text(str(time.time()), encoding="utf-8")
            except OSError as exc:
                self.log("mark: trigger not written: %s" % exc)
                return
        facts = self.tray_facts()
        self.log("mark: sent; status=%s; idle_input=%ss; fg=%s" % (
            json.dumps({k: (st or {}).get(k) for k in ("active", "pipeline", "audio", "hook_age_s")},
                       ensure_ascii=True, default=str)[:300], facts.get("idle_input_s"), facts.get("foreground_exe")))
        self.mark_wait = {"deadline": time.monotonic() + 5.0, "before": before, "facts": facts,
                          "status": dict(st) if st else None, "t": time.time()}

    def check_mark(self):
        w = self.mark_wait
        if not w:
            return
        st = self.status if self.core_live else None
        written = ((st or {}).get("marks") or {}).get("written", 0)
        if written > w["before"]:
            self.mark_wait = None
            self.set_note(T("note.marked"))
            self.log("mark: confirmed (marks.written %d -> %d)" % (w["before"], written))
        elif time.monotonic() > w["deadline"]:
            self.mark_wait = None
            self.set_note(T("note.mark_ignored"))
            self.log("mark: NOT confirmed in 5 s - writing the tray-side artifact")
            self.write_mark_artifact(w)

    def write_mark_artifact(self, w):
        try:
            tdir = self.logs / "marks" / "tray"
            tdir.mkdir(parents=True, exist_ok=True)
            f = tdir / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(w["t"])) + ".json")
            n = 1
            while f.exists():
                n += 1
                f = tdir / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(w["t"])) + "_%d.json" % n)
            snap = w["status"]
            f.write_text(json.dumps({
                "reason": "not confirmed in 5 s", "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "status_snapshot": snap, "status_age_s": round(time.time() - w["t"], 1),
                "tray_facts": w["facts"], "tray_log_state_lines": self.last_state_lines[-20:]},
                indent=1, ensure_ascii=True, default=str), encoding="utf-8")
            trig = self.state_dir / "mark.trigger"
            if trig.exists():
                trig.unlink()
                self.log("mark: removed the unconsumed mark.trigger")
            old = sorted(tdir.glob("*.json"), key=lambda p: p.stat().st_mtime)
            for p in old[:-20]:
                p.unlink()
            self.log("mark: tray artifact %s" % f)
        except Exception as exc:
            self.log("mark: artifact failed: %s" % exc)

    # ------------------------------------------------------------- window
    def base_interval(self):
        return self.a.poll_ms

    def set_timer(self, ms):
        ms = self.a.poll_ms if self.a.poll_ms < ms else ms
        if ms != self.timer_ms and self.hwnd:
            SetTimer(self.hwnd, 1, ms, None)
            self.timer_ms = ms

    def wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == NIN_SELECT:
                    self.open_menu(wparam, "NIN_SELECT")
                elif ev == NIN_KEYSELECT:
                    self.open_menu(wparam, "NIN_KEYSELECT")
                elif ev == WM_CONTEXTMENU:
                    self.open_menu(wparam, "WM_CONTEXTMENU")
                return 0
            if msg == WM_TIMER:
                if self.menu_open and self.no_shell:
                    return 0
                self.tick()
                return 0
            if msg == WM_TESTCMD and self.no_shell:
                self.do_command(int(wparam), "test")
                return 0
            if msg == self.msg_taskbar:
                self.on_taskbar_created()
                return 0
            if msg == WM_POWERBROADCAST and wparam in PBT_RESUME:
                self.resume_until = time.monotonic() + 15.0
                self.log("power: resume - 15 s grace for the stale rule")
                return 1
            if msg == WM_QUERYENDSESSION:
                return 1
            if msg == WM_ENDSESSION and wparam:
                self.log("session ending (WM_ENDSESSION, lParam=0x%x)" % (lparam & 0xFFFFFFFF))
                self.cleanup()
                os._exit(0)
            if msg in (WM_DPICHANGED, WM_SETTINGCHANGE):
                self.rebuild_icons("dpi/settings change")
                return 0
            if msg == WM_DESTROY:
                PostQuitMessage(0)
                return 0
        except Exception:
            self.log("WNDPROC error msg=0x%x:\n%s" % (msg, __import__("traceback").format_exc().rstrip()))
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    def rebuild_icons(self, why):
        dpi = GetDpiForWindow(self.hwnd) if (GetDpiForWindow and self.hwnd) else 96
        self.dpi = dpi or 96
        self.icon_n = self.icon_size_for_dpi(self.dpi)
        self.build_icons(self.icon_n, self.dpi)

    def on_taskbar_created(self):
        self.log("taskbar: TaskbarCreated -> rebuild icons, NIM_ADD, NIM_SETVERSION 4, NIM_MODIFY")
        self.rebuild_icons("TaskbarCreated")
        self.added = False
        self.shell_add()

    def shutdown(self, why):
        self.log("exit via %s" % why)
        self.closing = True
        self.cleanup()
        if self.hwnd:
            DestroyWindow(self.hwnd)

    def cleanup(self):
        if self.added:
            self.notify(NIM_DELETE)
            self.added = False
        for h in self.icons.values():
            DestroyIcon(h)
        self.icons.clear()

    def run(self):
        self.msg_taskbar = RegisterWindowMessageW("TaskbarCreated")
        self.wp = WNDPROC(self.wndproc)         # kept alive for the whole run
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self.wp
        wc.hInstance = GetModuleHandleW(None)
        wc.lpszClassName = self.wnd_class
        if not RegisterClassExW(ctypes.byref(wc)):
            raise OSError("RegisterClassExW failed %d" % ctypes.get_last_error())
        self.hwnd = CreateWindowExW(0, self.wnd_class, "Dictation tray", 0, 0, 0, 0, 0, None, None,
                                    wc.hInstance, None)
        if not self.hwnd:
            raise OSError("CreateWindowExW failed %d" % ctypes.get_last_error())
        self.log("window: class=%s hwnd=0x%x" % (self.wnd_class, self.hwnd))
        self.rebuild_icons("start")
        if self.a.icon_dpis:
            for dpi in self.a.icon_dpis:
                n = self.icon_size_for_dpi(dpi)
                t0 = time.time()
                s = {iid: make_hicon(render_icon(iid, n), n) for iid in ICON_IDS}
                for h in s.values():
                    DestroyIcon(h)
                self.log("icons: dpi=%d n=%d set of %d built in %.0f ms (not shown)" % (
                    dpi, n, len(s), (time.time() - t0) * 1000))
        self.cur_tip = tooltip(T("state.no_core"), None, False)
        self.set_timer(self.base_interval())
        self.tick()
        msg = wt.MSG()
        while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            TranslateMessage(ctypes.byref(msg))
            DispatchMessageW(ctypes.byref(msg))
        self.cleanup()


def parse_args(argv):
    p = argparse.ArgumentParser(prog="dictate_tray.pyw", add_help=True)
    p.add_argument("--app-dir", default=str(Path(__file__).resolve().parent))
    p.add_argument("--suffix", default="")
    p.add_argument("--poll-ms", type=int, default=1000)
    p.add_argument("--grace-s", type=float, default=15.0)
    p.add_argument("--autostart", action="store_true")
    p.add_argument("--no-shell", action="store_true")
    p.add_argument("--icon-dpis", type=lambda s: [int(x) for x in s.split(",") if x], default=[])
    p.add_argument("--core-cmd", nargs=argparse.REMAINDER, default=None)
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    tray = Tray(a)
    tray.logs.mkdir(parents=True, exist_ok=True)
    tray.rotate_log()
    try:
        fh = open(tray.logs / "tray-faulthandler.log", "a", encoding="utf-8")
        fh.write("--- %s pid=%d start ---\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), os.getpid()))
        fh.flush()
        faulthandler.enable(file=fh, all_threads=True)
        tray._fh = fh
    except OSError:
        pass

    def hook(et, ev, tb):
        tray.log("UNCAUGHT %s: %s" % (et.__name__, ev))
    sys.excepthook = hook
    if SetProcessDpiAwarenessContext:
        try:
            SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
    mh = CreateMutexW(None, False, tray.tray_mutex)
    if ctypes.get_last_error() == 183:
        tray.log("tray already running - exiting")
        return 0
    tray.mutex_handle = mh
    size = ctypes.sizeof(NOTIFYICONDATAW)
    tray.log("tray start pid=%d exe=%s args=%s app=%s sizeof(NOTIFYICONDATAW)=%d no_shell=%d py=%s" % (
        os.getpid(), sys.executable, " ".join(sys.argv[1:]), tray.app, size, int(a.no_shell),
        sys.version.split()[0]))
    if size != NID_SIZE_EXPECTED:
        why = "sizeof(NOTIFYICONDATAW)=%d, expected %d" % (size, NID_SIZE_EXPECTED)
        tray.log("FATAL: " + why)
        tray.msgbox_now(T("msg.tray_failed", why=why))
        return 1
    try:
        tray.run()
    except Exception:
        import traceback
        tray.log("FATAL:\n" + traceback.format_exc().rstrip())
        tray.msgbox_now(T("msg.tray_failed", why=str(sys.exc_info()[1])))
        return 1
    tray.log("tray exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())

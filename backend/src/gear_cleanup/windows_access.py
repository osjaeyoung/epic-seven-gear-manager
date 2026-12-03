"""Read Windows integrity levels and reopen the cleanup panel on user request."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
from .runtime_paths import PUBLIC


def _api(library, name, arguments, result):
    function = getattr(library, name)
    function.argtypes = arguments
    function.restype = result
    return function


def _integrity_level(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    dword, handle, pointer = wintypes.DWORD, wintypes.HANDLE, wintypes.LPVOID
    open_process = _api(kernel, "OpenProcess", [dword, wintypes.BOOL, dword], handle)
    close_handle = _api(kernel, "CloseHandle", [handle], wintypes.BOOL)
    open_token = _api(security, "OpenProcessToken",
                      [handle, dword, ctypes.POINTER(handle)], wintypes.BOOL)
    token_info = _api(security, "GetTokenInformation",
                      [handle, ctypes.c_int, pointer, dword, ctypes.POINTER(dword)], wintypes.BOOL)
    count = _api(security, "GetSidSubAuthorityCount", [pointer], ctypes.POINTER(ctypes.c_ubyte))
    authority = _api(security, "GetSidSubAuthority", [pointer, dword], ctypes.POINTER(dword))
    process = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    token = handle()
    try:
        if not open_token(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            return None
        size = dword()
        token_info(token, 25, None, 0, ctypes.byref(size))  # TokenIntegrityLevel
        if not size.value:
            return None
        data = ctypes.create_string_buffer(size.value)
        if not token_info(token, 25, data, size, ctypes.byref(size)):
            return None
        sid = ctypes.cast(data, ctypes.POINTER(pointer))[0]
        sub_authorities = count(sid)[0]
        return authority(sid, sub_authorities - 1)[0] if sub_authorities else None
    finally:
        if token:
            close_handle(token)
        close_handle(process)


def read_client_access(hwnd):
    """A lower integrity level may restrict input. Only a failed send proves rejection."""
    local = client = None
    if os.name == "nt" and hwnd:
        pid = wintypes.DWORD()
        get_pid = _api(ctypes.WinDLL("user32"), "GetWindowThreadProcessId",
                       [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
        if get_pid(hwnd, ctypes.byref(pid)):
            local = _integrity_level(os.getpid())
            client = _integrity_level(pid.value)
    lower = local < client if local is not None and client is not None else None
    return {"lower_integrity": lower, "process_level": local, "client_level": client}


def restart_as_admin(argv=None):
    """Open the same panel via the standard Windows consent dialog."""
    if os.name != "nt":
        return False
    args = list(sys.argv[1:] if argv is None else argv)
    if not getattr(sys, "frozen", False):
        args = ["-m", "src.gear_cleanup.control_panel", *args]
    elif PUBLIC:
        args = ["--cleanup", *args]
    launch = _api(ctypes.WinDLL("shell32"), "ShellExecuteW",
                  [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                   wintypes.LPCWSTR, ctypes.c_int], wintypes.HINSTANCE)
    directory = str(Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2])
    result = launch(None, "runas", sys.executable, subprocess.list2cmdline(args), directory, 1)
    return (result or 0) > 32

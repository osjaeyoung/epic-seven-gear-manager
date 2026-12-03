"""A modeless Windows result dialog that leaves the foreground window alone."""
import ctypes
from ctypes import wintypes
import struct


def _text(value):
    return (value + "\0").encode("utf-16le")


def _template(title, message):
    # DLGTEMPLATE and DLGITEMTEMPLATE use 2-byte packing and DWORD-aligned items.
    popup_caption_sysmenu_font = 0x80C80040
    noactivate_topmost_toolwindow = 0x08000088
    template = bytearray(struct.pack("<IIH4h", popup_caption_sysmenu_font,
                                     noactivate_topmost_toolwindow, 2, 0, 0, 278, 101))
    template.extend(b"\0\0\0\0" + _text(title) + struct.pack("<H", 10) + _text("맑은 고딕"))
    for x, y, width, height, control_id, class_id, text in (
        (10, 8, 258, 57, 101, 0x82, message),  # static, wrapping text
        (213, 74, 55, 18, 1, 0x80, "확인"),      # push button, IDOK
    ):
        template.extend(b"\0" * (-len(template) % 4))
        template.extend(struct.pack("<II4h3H", 0x50000000, 0, x, y, width, height,
                                    control_id, 0xFFFF, class_id))
        template.extend(_text(text) + b"\0\0")
    return bytes(template)


class ResultNotice:
    def __init__(self, title, message):
        self.hwnd = None
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM)

        @proc_type
        def handle(hwnd, msg, wparam, lparam):
            if msg == 0x10 or (msg == 0x111 and (wparam & 0xFFFF) in (1, 2)):
                self.api.DestroyWindow(hwnd)
                return 1
            if msg == 0x82:  # WM_NCDESTROY, even when closed from its title bar
                self.hwnd = None
            return 0

        self._callback = handle
        create = self.api.CreateDialogIndirectParamW
        create.restype = wintypes.HWND
        create.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p, wintypes.HWND, proc_type, wintypes.LPARAM]
        self.api.DestroyWindow.argtypes = [wintypes.HWND]
        self.api.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        window = create(None, _template(title, message), None, handle, 0)
        if not window:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = window
        self.api.ShowWindow(window, 4)  # SW_SHOWNOACTIVATE

    def close(self):
        if self.hwnd:
            self.api.DestroyWindow(self.hwnd)

#!/usr/bin/env python3
"""Read text from an X11 selection (primary or clipboard).

Hyprland mirrors Wayland selections into X11, but not the other way round, so
XWayland apps (such as sioyek) own PRIMARY/CLIPBOARD only on the X server.
Reads through libX11 with ctypes, so it needs no xclip/xsel. Exits 1 when the
selection is absent, empty or unreadable; writes the UTF-8 text otherwise.
"""
import ctypes
import ctypes.util
import os
import select
import sys
import time

MAX_BYTES = 1048576 + 1
TIMEOUT = 0.8
ATTEMPT_TIMEOUT = 0.3


class SelectionEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("requestor", ctypes.c_ulong), ("selection", ctypes.c_ulong),
                ("target", ctypes.c_ulong), ("property", ctypes.c_ulong),
                ("time", ctypes.c_ulong)]


class Event(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("pad", ctypes.c_long * 24),
                ("selection", SelectionEvent)]


def load_x11():
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    try:
        x11 = ctypes.CDLL(name)
    except OSError:
        return None
    D = ctypes.c_void_p
    W = ctypes.c_ulong
    x11.XOpenDisplay.restype = D
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.argtypes = [D]
    x11.XDefaultRootWindow.restype = W
    x11.XDefaultRootWindow.argtypes = [D]
    x11.XInternAtom.restype = W
    x11.XInternAtom.argtypes = [D, ctypes.c_char_p, ctypes.c_int]
    x11.XCreateSimpleWindow.restype = W
    x11.XCreateSimpleWindow.argtypes = [D, W, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_uint, ctypes.c_uint,
                                        ctypes.c_uint, ctypes.c_ulong,
                                        ctypes.c_ulong]
    x11.XConvertSelection.argtypes = [D, W, W, W, W, W]
    x11.XNextEvent.argtypes = [D, ctypes.POINTER(Event)]
    x11.XConnectionNumber.argtypes = [D]
    x11.XConnectionNumber.restype = ctypes.c_int
    x11.XPending.argtypes = [D]
    x11.XPending.restype = ctypes.c_int
    x11.XFlush.argtypes = [D]
    x11.XGetWindowProperty.argtypes = [
        D, W, W, ctypes.c_long, ctypes.c_long, ctypes.c_int, W,
        ctypes.POINTER(W), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(W),
        ctypes.POINTER(W), ctypes.POINTER(ctypes.c_void_p)]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XFree.argtypes = [ctypes.c_void_p]
    return x11


def read_selection(selection_name):
    if not os.environ.get("DISPLAY"):
        return None
    x11 = load_x11()
    if x11 is None:
        return None
    display = x11.XOpenDisplay(None)
    if not display:
        return None
    try:
        root = x11.XDefaultRootWindow(display)
        win = x11.XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0)
        atom = lambda n: x11.XInternAtom(display, n.encode(), 0)
        selection = atom({"primary": "PRIMARY",
                          "clipboard": "CLIPBOARD"}[selection_name])
        prop = atom("OMARCHY_TTS_SELECTION")
        targets = [
            (atom("UTF8_STRING"), "utf-8"),
            (atom("text/plain;charset=utf-8"), "utf-8"),
            (atom("text/plain"), "utf-8"),
            (atom("STRING"), "latin-1"),
        ]
        fd = x11.XConnectionNumber(display)
        overall = time.monotonic() + TIMEOUT
        for target, encoding in targets:
            if time.monotonic() >= overall:
                break
            x11.XConvertSelection(display, selection, target, prop, win, 0)
            x11.XFlush(display)
            event = Event()
            deadline = min(overall, time.monotonic() + ATTEMPT_TIMEOUT)
            got = False
            while time.monotonic() < deadline:
                if not x11.XPending(display):
                    _r, ready, _x = select.select(
                        [fd], [], [], min(0.05, max(0.0, deadline - time.monotonic())))
                    if not ready:
                        continue
                x11.XNextEvent(display, ctypes.byref(event))
                if (event.type == 31 and event.selection.selection == selection
                        and event.selection.target == target):
                    got = True
                    if event.selection.property == 0:
                        break
                    data = _read_property(x11, display, win, prop)
                    if data:
                        text = data.decode(encoding, "replace")
                        if text:
                            return text
                    break
            if got:
                continue
        return None
    finally:
        x11.XCloseDisplay(display)


def _read_property(x11, display, win, prop):
    actual = ctypes.c_ulong()
    fmt = ctypes.c_int()
    nitems = ctypes.c_ulong()
    after = ctypes.c_ulong()
    data = ctypes.c_void_p()
    long_length = (MAX_BYTES + 3) // 4 + 1
    rc = x11.XGetWindowProperty(display, win, prop, 0, long_length, 0, 0,
                                ctypes.byref(actual), ctypes.byref(fmt),
                                ctypes.byref(nitems), ctypes.byref(after),
                                ctypes.byref(data))
    if rc != 0 or not data.value:
        return None
    try:
        if fmt.value == 8:
            return ctypes.string_at(data.value, min(nitems.value, MAX_BYTES))
        return None
    finally:
        x11.XFree(data)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("primary", "clipboard"):
        sys.stderr.write("usage: x11-selection.py <primary|clipboard>\n")
        return 2
    text = read_selection(sys.argv[1])
    if not text:
        return 1
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Viewport input and local coordinates for surface placement in 3ds Max."""

import ctypes
from ctypes import wintypes

import pymxs
from PySide6 import QtCore, QtWidgets

rt = pymxs.runtime

_MOUSE_MOVE = 0x0200
_LEFT_DOWN, _LEFT_UP = 0x0201, 0x0202
_RIGHT_DOWN, _RIGHT_UP = 0x0204, 0x0205
_ESCAPE = 0x1B
_MOUSE_HOOK, _KEYBOARD_HOOK = 7, 2
_HOOK = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class _MouseMessage(ctypes.Structure):
    _fields_ = [
        ("point", wintypes.POINT),
        ("hwnd", wintypes.HWND),
        ("hit_test", wintypes.UINT),
        ("extra", ctypes.c_size_t),
    ]


def surface_frame(position, normal):
    if rt.length(normal) < 1e-6:
        raise ValueError("The surface has no usable normal at this point.")
    z = rt.normalize(normal)
    reference = rt.Point3(1, 0, 0) if abs(z.x) < 0.95 else rt.Point3(0, 1, 0)
    y = rt.normalize(rt.cross(z, reference))
    x = rt.cross(y, z)
    return rt.matrix3(x, y, z, position)


class _ViewportPick(QtCore.QObject):
    def __init__(self, viewport, resolve_ray, on_event):
        super().__init__()
        self.viewport, self.resolve_ray, self.on_event = viewport, resolve_ray, on_event
        self.loop = QtCore.QEventLoop()
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dispatch)
        self.pending = None
        self.error = None
        self.hooks = []
        self.mouse_callback = _HOOK(self.mouse_message)
        self.key_callback = _HOOK(self.key_message)
        self.button_down = False

        windows = ctypes.windll.user32
        self.is_child = windows.IsChild
        self.is_child.argtypes = (wintypes.HWND, wintypes.HWND)
        self.is_child.restype = wintypes.BOOL
        self.to_client = windows.ScreenToClient
        self.to_client.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
        self.to_client.restype = wintypes.BOOL
        self.install = windows.SetWindowsHookExW
        self.install.argtypes = (ctypes.c_int, _HOOK, wintypes.HINSTANCE, wintypes.DWORD)
        self.install.restype = wintypes.HANDLE
        self.remove = windows.UnhookWindowsHookEx
        self.remove.argtypes = (wintypes.HANDLE,)
        self.remove.restype = wintypes.BOOL
        self.pass_event = windows.CallNextHookEx
        self.pass_event.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        self.pass_event.restype = ctypes.c_ssize_t

    def attach(self):
        thread = ctypes.windll.kernel32.GetCurrentThreadId()
        for kind, callback in ((_MOUSE_HOOK, self.mouse_callback), (_KEYBOARD_HOOK, self.key_callback)):
            handle = self.install(kind, callback, None, thread)
            if not handle:
                self.detach()
                raise RuntimeError("3ds Max could not activate viewport picking.")
            self.hooks.append(handle)

    def detach(self):
        self.timer.stop()
        for handle in reversed(self.hooks):
            self.remove(handle)
        self.hooks.clear()

    def mouse_message(self, code, event, data):
        if code != 0 or event not in (_MOUSE_MOVE, _LEFT_DOWN, _LEFT_UP, _RIGHT_DOWN, _RIGHT_UP):
            return self.pass_event(None, code, event, data)
        try:
            message = _MouseMessage.from_address(data)
            over_view = message.hwnd == self.viewport or self.is_child(self.viewport, message.hwnd)
            if not over_view:
                if event == _LEFT_DOWN:
                    self.queue("mouseabort")
                elif event == _LEFT_UP and self.button_down:
                    self.button_down = False
                    return 1
                return self.pass_event(None, code, event, data)

            if event == _RIGHT_DOWN:
                self.queue("mouseabort")
                return 1
            if event == _RIGHT_UP:
                return 1
            if event == _LEFT_DOWN:
                self.button_down = True
                return 1
            if event == _LEFT_UP and not self.button_down:
                return 1

            point = wintypes.POINT(message.point.x, message.point.y)
            if self.to_client(self.viewport, ctypes.byref(point)):
                if event == _LEFT_UP:
                    self.button_down = False
                    self.queue("mousepoint", point)
                    return 1
                if self.pending is None or self.pending[0] == "freemove":
                    self.queue("freemove", point, delay=16)
        except Exception as exc:
            self.error = exc
            self.loop.quit()
        return self.pass_event(None, code, event, data)

    def key_message(self, code, key, flags):
        if code == 0 and key == _ESCAPE and not flags & (1 << 31):
            self.queue("mouseabort")
            return 1
        return self.pass_event(None, code, key, flags)

    def queue(self, event, point=None, delay=0):
        self.pending = event, point
        if delay == 0 or not self.timer.isActive():
            self.timer.start(delay)

    def dispatch(self):
        event, point = self.pending
        self.pending = None
        try:
            hit = None
            if point is not None:
                if rt.viewport.getHWnd() != self.viewport:
                    self.loop.quit()
                    return
                ray = rt.mapScreenToWorldRay(rt.Point2(point.x, point.y))
                hit = self.resolve_ray(ray)
            if not self.on_event(event, hit):
                self.loop.quit()
        except Exception as exc:
            self.error = exc
            self.loop.quit()


def stop_surface_tracking():
    picker = getattr(track_surface, "active_picker", None)
    if picker is not None:
        picker.timer.stop()
        picker.loop.quit()


def track_surface(target, on_event, prompt, *, resolve_ray=None):
    """Track clicks in the active viewport until a point is accepted or cancelled."""
    if resolve_ray is None:
        if not rt.isValidNode(target):
            raise RuntimeError("Select a valid surface before picking a point.")

        def resolve_ray(ray):
            return rt.intersectRay(target, ray) if rt.isValidNode(target) else None
    if getattr(track_surface, "running", False):
        raise RuntimeError("Finish the active viewport pick first.")
    viewport = rt.viewport.getHWnd()
    if not viewport or QtWidgets.QApplication.instance() is None:
        raise RuntimeError("Activate a 3ds Max viewport before picking a point.")

    picker = _ViewportPick(viewport, resolve_ray, on_event)
    picker.attach()
    track_surface.running = True
    track_surface.active_picker = picker
    try:
        rt.pushPrompt(prompt)
        try:
            picker.loop.exec()
        finally:
            rt.popPrompt()
    finally:
        picker.detach()
        track_surface.running = False
        track_surface.active_picker = None
    if picker.error is not None:
        raise picker.error

"""Allow the Qt owner and floating Live2D models to share the desktop."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QTimer, Qt
from PySide6.QtGui import QGuiApplication


def visible_models(actors) -> tuple[QRect, ...]:
    """Use DIP model bounds. The transparent native shell spans all displays."""
    result = []
    if not isinstance(actors, dict):
        return ()
    for actor in actors.values():
        if not isinstance(actor, dict) or actor.get("visible") is not True:
            continue
        box = actor.get("placement") or actor.get("bounds")
        if not isinstance(box, dict):
            continue
        try:
            left, top, right, bottom = (float(box[name]) for name in ("left", "top", "right", "bottom"))
            if right > left and bottom > top:
                x, y = math.floor(left), math.floor(top)
                result.append(QRect(x, y, math.ceil(right)-x, math.ceil(bottom)-y))
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    return tuple(result)


def clear_position(panel: QRect, area: QRect, models: tuple[QRect, ...]) -> QPoint | None:
    """Find the nearest non-overlapping position without resizing or changing displays.

    A closest free rectangle either keeps the original coordinate or touches
    the boundary of a model or of the work area on each axis.
    """
    if not any(panel.intersects(box) for box in models):
        return None
    w, h = panel.width(), panel.height()
    xs = {panel.x(), area.x(), area.right()+1-w}
    ys = {panel.y(), area.y(), area.bottom()+1-h}
    obstacles = [box for box in models if area.intersects(box)]
    for box in obstacles:
        xs.update((box.left()-w, box.right()+1))
        ys.update((box.top()-h, box.bottom()+1))
    places = (QRect(x, y, w, h) for x in xs for y in ys)
    options = [((r.x()-panel.x())**2+(r.y()-panel.y())**2, r.x(), r.y())
               for r in places if area.contains(r) and not any(r.intersects(box) for box in obstacles)]
    if not options:
        return None
    _, x, y = min(options)
    return QPoint(x, y)


class PanelLayout(QObject):
    """Choose an initial position once. Keep subsequent user placement intact."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.models = ()
        self.initial = None
        self.positioned = False
        self.raised = False
        self.deferred = QTimer(self)
        self.deferred.setSingleShot(True)
        self.deferred.timeout.connect(self._sync_layer)
        QGuiApplication.instance().applicationStateChanged.connect(self._sync_layer)
        panel.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate):
            self.deferred.stop()
            self._release()
        elif kind in (QEvent.Type.Show, QEvent.Type.Move, QEvent.Type.Resize,
                      QEvent.Type.WindowActivate, QEvent.Type.WindowStateChange):
            if kind == QEvent.Type.Show and self.initial is None:
                self.initial = obj.geometry()
            self.deferred.start(0)
        return False

    def refresh(self, actors):
        self.models = visible_models(actors)
        panel = self.panel
        if self.models and not self.positioned and panel.isVisible() and not panel.isMinimized():
            self.positioned = True
            if panel.geometry() == self.initial and not panel.isMaximized() and not panel.isFullScreen():
                pos = clear_position(panel.frameGeometry(), panel.screen().availableGeometry(), self.models)
                if pos is not None:
                    panel.move(pos)
        self._sync_layer()

    def _release(self):
        if self.raised and _set_layer(int(self.panel.winId()), False):
            self.raised = False

    def _sync_layer(self):
        # Only the foreground owner may temporarily cover topmost pets, e.g.
        # maximized or dragging into an occupied area. Never activate a panel.
        panel = self.panel
        if QGuiApplication.platformName() != "windows":
            return
        if (panel.isVisible() and not panel.isMinimized() and panel.isActiveWindow()
                and QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive
                and any(panel.frameGeometry().intersects(box) for box in self.models)):
            if not self.raised:
                self.raised = _set_layer(int(panel.winId()), True)
        else:
            self._release()


def _set_layer(hwnd: int, above: bool) -> bool:
    # Changing Qt.WindowStaysOnTopHint can destroy the web host's native
    # handle. Keep the existing handle and normal Qt window flags instead.
    from ctypes import WinDLL, wintypes
    user32 = WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    foreground = user32.GetForegroundWindow()
    if above and foreground != hwnd:
        return False
    position = user32.SetWindowPos
    position.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.INT, wintypes.INT,
                         wintypes.INT, wintypes.INT, wintypes.UINT)
    position.restype = wintypes.BOOL
    after = -1 if above else -2  # HWND_TOPMOST / HWND_NOTOPMOST
    if not above and foreground and foreground != hwnd:
        # NOTOPMOST alone would place the inactive panel *over* the new
        # foreground window. Inserting after a normal window also demotes us.
        user32.GetWindowLongW.argtypes = (wintypes.HWND, wintypes.INT)
        user32.GetWindowLongW.restype = wintypes.LONG
        if not user32.GetWindowLongW(foreground, -20) & 8:  # GWL_EXSTYLE, WS_EX_TOPMOST
            after = foreground
    flags = 0x0001 | 0x0002 | 0x0010 | 0x0200  # NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER
    if position(hwnd, after, 0, 0, 0, 0, flags):
        return True
    # The other application can close between the two calls.
    return not above and after != -2 and bool(position(hwnd, -2, 0, 0, 0, 0, flags))

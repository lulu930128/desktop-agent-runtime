"""Native Windows overlap probe for three ephemeral Qt windows on one screen."""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from kuro_launcher.qt_pet_layout import PanelLayout


def main():
    app = QApplication([])
    assert app.platformName() == "windows"
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = (wintypes.HWND, wintypes.INT)
    user32.GetWindowLongW.restype = wintypes.LONG
    screen = app.primaryScreen()
    assert screen.devicePixelRatio() == 1
    area = screen.availableGeometry()
    start = area.topLeft() + QPoint(80,80)
    point = start + QPoint(208,160)
    common = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
    pet = QWidget(None, common | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    interactive = "--focus" in sys.argv
    panel = QWidget(None, Qt.WindowType.FramelessWindowHint if interactive else common)
    other = QWidget(None, common)
    panel.setWindowTitle("Panel layout test")
    pet.setWindowTitle("Model test")
    other.setWindowTitle("Temporary window test")
    pet.setStyleSheet("background:#406464")
    panel.setStyleSheet("background:#203044")
    other.setStyleSheet("background:#655d78")
    layout = PanelLayout(panel)
    box = QRect(point.x()-40,point.y()-40,160,125)
    actors = {"test":dict(visible=True, placement=dict(left=box.x(), top=box.y(),
                                                       right=box.right()+1,bottom=box.bottom()+1))}
    pet.setGeometry(box)
    panel.setGeometry(start.x(),start.y(),364,258)
    other.setGeometry(start.x(),start.y(),364,258)
    states = {}

    def settle():
        until = time.monotonic()+.15
        while time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)

    def show(window):
        window.show()
        window.raise_()
        window.activateWindow()
        settle()

    def check(phase, expected, raised, foreground=None):
        settle()
        top = user32.WindowFromPoint(wintypes.POINT(point.x(),point.y()))
        focus = user32.GetForegroundWindow()
        owned = {int(w.winId()):name for w,name in [(pet,"model"),(panel,"panel"),(other,"other")]}
        state = states[phase] = dict(atPoint=owned.get(top), foreground=owned.get(focus),
                                    raised=bool(user32.GetWindowLongW(panel.winId(), -20) & 8),
                                    petRaised=bool(user32.GetWindowLongW(pet.winId(), -20) & 8))
        print(phase, json.dumps(state), flush=True)
        assert top == int(expected.winId()) and state["raised"] == raised and state["petRaised"]
        if foreground is not None:
            assert focus == int(foreground.winId())

    try:
        pet.show()
        show(panel)
        if interactive:
            print("Waiting for focus of Panel layout test",flush=True)
            end = time.monotonic()+90
            while time.monotonic()<end and user32.GetForegroundWindow()!=int(panel.winId()):
                settle()
        check("obstructed",pet,False,panel)
        before = panel.frameGeometry()
        layout.refresh(actors)
        check("positioned",pet,False,panel)
        assert not panel.frameGeometry().intersects(box) and panel.frameGeometry()!=before
        panel.setGeometry(before)
        check("manual",panel,True,panel)
        show(other)
        check("deactivate",pet,False,other)
        # Outside the model the other window must also remain usable.
        assert user32.WindowFromPoint(wintypes.POINT(start.x()+10,start.y()+10)) == int(other.winId())
        show(panel)
        check("reactivate",panel,True,panel)
        panel.showMaximized()
        check("maximized",panel,True,panel)
        panel.showNormal()
        layout.refresh({})
        check("no-actors",pet,False,panel)
        layout.refresh(actors)
        check("actors-return",panel,True,panel)
        panel.hide()
        check("hide",pet,False)
        show(panel)
        check("reopen",panel,True,panel)
        assert panel.frameGeometry() == before
        print("OK",len(states))
    finally:
        for widget in (panel,other,pet):
            widget.close()
        app.processEvents()


if __name__ == "__main__":
    main()

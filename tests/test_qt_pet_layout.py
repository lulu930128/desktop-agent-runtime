"""Qt's first placement must respect visible model extents, not the host shell."""
import unittest

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from kuro_launcher.qt_pet_layout import PanelLayout, clear_position, visible_models


def model(x, y, right, bottom, visible=True):
    return dict(visible=visible, placement=dict(left=x, top=y, right=right, bottom=bottom))


PAIR = {"a": model(2972.1, 966.28, 3624.8, 2122.6), "b": model(3375.5, 989.2, 3900.1, 2169.9)}


class PlacementTests(unittest.TestCase):
    def test_dual_desktop_uses_nearest_clear_position_on_same_monitor(self):
        rect = QRect(2688, 267, 1380, 860)
        screen = QRect(2560, 0, 2560, 1440)
        spots = visible_models(PAIR)
        self.assertTrue(all(rect.intersects(r) for r in spots))
        point = clear_position(rect, screen, spots)
        self.assertEqual(point.x(), rect.x())
        self.assertTrue(0 <= point.y() <= 106)
        placed = rect.translated(point - rect.topLeft())
        self.assertTrue(screen.contains(placed))
        self.assertFalse(any(placed.intersects(r) for r in spots))
        self.assertIsNone(clear_position(placed, screen, spots))

    def test_left_screen_corner_and_irregular_model_rectangles(self):
        panel = QRect(-1400, 10, 800, 600)
        screen = QRect(-1600, -220, 1600, 1100)
        spots = visible_models({"a":model(-680, -300, -510, 900), "b":model(-1500, 505, -610, 700)})
        move = clear_position(panel, screen, spots)
        self.assertLess(move.x(), panel.x())
        self.assertLess(move.y(), panel.y())
        panel.moveTo(move)
        self.assertTrue(screen.contains(panel))
        self.assertFalse(any(panel.intersects(r) for r in spots))

    def test_no_room_does_not_resize_or_jump_monitors(self):
        area = QRect(2560,0,1200,900)
        self.assertIsNone(clear_position(area, area, (area,)))
        self.assertIsNone(clear_position(QRect(2560, 0, 1380, 860), area, (area,)))

    def test_only_visible_complete_models_are_obstacles(self):
        spots = visible_models({
            "hidden": model(100, 100, 300, 300, False),
            "loading": {"visible":True, "placement":None},
            "empty": model(100, 100, 100, 300),
            "invalid": model(0, 0, 300, float("inf")),
            "other": {"visible":True, "bounds":model(300, 500, 521, 661)["placement"]},
        })
        self.assertEqual(len(spots), 1)
        self.assertTrue(spots[0].contains(QPoint(520, 660)))
        self.assertEqual(visible_models(None), ())


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.widget.resize(360, 220)
        self.widget.move(90,130)
        self.layout = PanelLayout(self.widget)
        self.widget.show()
        self.app.processEvents()
        self.addCleanup(self.widget.close)

    def test_one_initial_adjustment_then_respect_user_moves_and_reopen(self):
        start = self.widget.geometry()
        self.layout.refresh({})
        self.layout.refresh({"a":model(240, 285, 540, 515)})
        self.assertNotEqual(self.widget.geometry(), start)
        self.widget.setGeometry(start)
        self.layout.refresh({"a":model(240, 285, 540, 515)})
        self.assertEqual(self.widget.geometry(), start)
        self.widget.hide()
        self.widget.show()
        self.layout.refresh({"a":model(240, 285, 540, 515)})
        self.assertEqual(self.widget.geometry(), start)

    def test_no_automatic_move_after_user_already_positioned_panel(self):
        self.widget.move(100,130)
        start = self.widget.geometry()
        self.layout.refresh({"a":model(240, 285, 540, 515)})
        self.assertEqual(self.widget.geometry(), start)

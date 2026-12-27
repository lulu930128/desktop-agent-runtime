"""Isolated Qt host acceptance. Run in a fresh ProjectTestTemp process."""
import json
import os
from pathlib import Path
import shutil
import socket
from types import SimpleNamespace
from unittest.mock import patch


def main():
    from kuro_launcher.qt_web_release import RELEASE_PIN, prepare_owner_presentation
    from kuro_launcher.asset_inventory import capacity
    from kuro_launcher.qt_control import desktop_status
    from kuro_launcher.runtime_lifecycle import RuntimeLifecycle
    from web_candidate_fixtures import controller_fixture
    from PySide6.QtCore import QTimer, QEvent
    from PySide6.QtWidgets import QApplication
    from kuro_launcher import qt_app

    root = Path(os.environ["PROJECT_TEST_TEMP"]) / "qt-host"
    repo = Path(__file__).resolve().parents[1]
    assert root.is_relative_to(repo / "temp")
    name = RELEASE_PIN.fingerprint
    qt = root / "assets/qt-owner"
    shutil.copytree(repo / "assets/qt-owner" / name, qt / name)
    source = root / "kuro_launcher/qt_web_release.py"
    source.parent.mkdir()
    shutil.copyfile(repo / "kuro_launcher/qt_web_release.py", source)
    loaded = prepare_owner_presentation(root)
    app = QApplication([])
    controller = controller_fixture()
    controller.cfg = SimpleNamespace(root=root, config_path=root/"settings", logs_dir=root/"logs")
    controller._next_capacity, controller.capacity_status = 0, {}
    controller.pet_agents = {}
    from kuro_launcher.runtime_revision import inventory
    with patch("kuro_launcher.runtime_lifecycle.inventory", return_value=inventory(root, ("qtBundle",))):
        controller.lifecycle = RuntimeLifecycle(root, lambda _: None)
    cls = qt_app.KuroQtLauncherWindow
    with (patch.object(qt_app, "QtLauncherController", return_value=controller),
          patch.object(cls, "_create_tray"), patch.object(cls, "_start_notification_delivery"),
          patch.object(cls, "_schedule_startup_auto_start"),
          patch.object(socket.socket, "connect", side_effect=AssertionError("No external services")) as network,
          patch("kuro_launcher.config.agent_spaces_root", return_value=root),
          patch("kuro_launcher.asset_inventory.scopes", return_value={"qt": qt})):
        window = cls(controller.cfg, web_bundle=loaded)
        assert not controller.lifecycle.snapshot()["restartRequired"]
        window.status_timer.stop()
        window.runtime_timer.stop()
        view = window.centralWidget()
        port = view.owner_port
        port.adapter.read_status = lambda: {"ok": False, "error": "synthetic-offline"}
        port.adapter._owned_call = lambda *_: {"ok": False, "error": "synthetic-unavailable"}
        results = []
        view.loadFinished.connect(lambda ok: (results.append(ok), app.quit()))
        QTimer.singleShot(15000, app.quit)
        app.exec()
        try:
            assert results == [True], results
            replied = view.security_snapshot()["assetReplied"]
            assert replied >= 2
            status = desktop_status(port, controller)
            assert status["bundle"] == name
            changed = "b"*64
            source.write_text("RELEASE_PIN = " + repr(RELEASE_PIN).replace(name, changed), encoding="utf8")
            capacity(controller)
            group = controller.capacity_status["groups"]["qt"]
            assert status["bundleBoot"] == group["loadedBoot"] == controller.lifecycle.boot_id
            assert group["loaded"] == name and group["disk"] == changed
            assert desktop_status(port, controller)["bundle"] == name
            network.assert_not_called()
            print(json.dumps(dict(assetReplied=replied, loaded=group["loaded"],
                                  disk=group["disk"], boot=group["loadedBoot"], state="pass")))
        finally:
            view.shutdown_candidate()
            window.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    main()

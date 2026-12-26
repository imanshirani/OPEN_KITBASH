
import importlib
import importlib.util
from pathlib import Path
import sys

from PySide6 import QtCore, QtWidgets

PACKAGE = "_mab_openkitbash"
DOCK_NAME = "MAB_OPENKITBASH_dock"


def _load_package():
    if PACKAGE in sys.modules:
        return
    directory = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location(
        PACKAGE, directory / "__init__.py", submodule_search_locations=[str(directory)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = package
    try:
        spec.loader.exec_module(package)
    except Exception:
        del sys.modules[PACKAGE]
        raise


def main():
    import qtmax

    _load_package()
    constants = importlib.import_module(f"{PACKAGE}.core.constants")
    logic = importlib.import_module(f"{PACKAGE}.core.logic")
    ui = importlib.import_module(f"{PACKAGE}.ui.main_window")

    main_window = qtmax.GetQMaxMainWindow()
    if main_window is None:
        raise RuntimeError("Open Kitbash requires the 3ds Max main window.")

    existing = main_window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if existing is not None and hasattr(existing, "_openkitbash_content"):
        existing.show()
        existing.raise_()
        return
    if existing is not None:
        existing.close()
        existing.deleteLater()

    class OpenKitbashDock(QtWidgets.QDockWidget):
        def closeEvent(self, event):
            logic.cancel_kitbash(self._openkitbash_content)
            if self._openkitbash_content.placement is not None:
                event.ignore()
                return
            super().closeEvent(event)

    dock = OpenKitbashDock(f"{constants.PRODUCT_NAME} v{constants.VERSION}", main_window)
    dock.setObjectName(DOCK_NAME)
    content = ui.OpenKitbashContent()
    for editor in (content.search_bar, content.spin_scale_uniform,
                   *(spin for _, spin, _ in content.transform_controls.values())):
        qtmax.DisableMaxAcceleratorsOnFocus(editor, True)
    dock._openkitbash_content = content
    dock.setWidget(content)

    main_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
    logic.initialize_app(content)
    dock.show()


if __name__ == "__main__":
    main()

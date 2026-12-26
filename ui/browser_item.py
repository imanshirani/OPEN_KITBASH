
import os

from PySide6 import QtWidgets, QtCore, QtGui

from . import style
from ..core import logic


class KitbashItem(QtWidgets.QFrame):
    WIDTH = 130
    clicked = QtCore.Signal(str)

    def __init__(self, name, thumb_path, file_path, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self.setFixedSize(self.WIDTH, 190)
        self.setFrameStyle(QtWidgets.QFrame.StyledPanel | QtWidgets.QFrame.Raised)
        self.setStyleSheet(style.ITEM_STYLE)
        self.setToolTip(name)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(4)

        self.img_label = QtWidgets.QLabel("No Preview")
        self.img_label.setFixedSize(120, 110)
        self.img_label.setAlignment(QtCore.Qt.AlignCenter)
        self.img_label.setStyleSheet("color: #888; background: #222; border-radius: 4px; font-size: 10px;")
        layout.addWidget(self.img_label)
        self.load_thumbnail(thumb_path)

        name_label = QtWidgets.QLabel(os.path.splitext(name)[0])
        name_label.setTextFormat(QtCore.Qt.PlainText)
        name_label.setAlignment(QtCore.Qt.AlignCenter)
        name_label.setStyleSheet("font-size: 10px; color: #bbb; font-weight: bold;")
        layout.addWidget(name_label)

        self.btn_insert = QtWidgets.QPushButton("INSERT")
        self.btn_insert.setFixedHeight(24)
        self.btn_insert.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_insert.setStyleSheet(style.BTN_ACTION)
        self.btn_insert.clicked.connect(lambda: self.clicked.emit(self.file_path))
        layout.addWidget(self.btn_insert)

    def load_thumbnail(self, path):
        try:
            stat = os.stat(path)
        except OSError:
            return
        key = f"openkitbash:{path}:{stat.st_mtime_ns}:{stat.st_size}"
        pixmap = QtGui.QPixmapCache.find(key)
        if pixmap is None:
            reader = QtGui.QImageReader(path)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(self.img_label.size(), QtCore.Qt.KeepAspectRatio))
            image = reader.read()
            if image.isNull():
                return
            pixmap = QtGui.QPixmap.fromImage(image)
            QtGui.QPixmapCache.insert(key, pixmap)
        self.img_label.setPixmap(pixmap)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self.file_path)
        else:
            super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        window = self.parentWidget()
        while window is not None and not hasattr(window, "log_message"):
            window = window.parentWidget()
        if window is None:
            return

        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(style.DARK_THEME)
        favorite = menu.addAction("Remove from Favorites" if logic.is_favorite(self.file_path)
                                  else "Add to Favorites")
        menu.addSeparator()
        placement = menu.addAction("Edit Asset Details")
        thumbnail = menu.addAction("Update Thumbnail from Viewport")
        rename = menu.addAction("Rename Asset")
        delete = menu.addAction("Delete Asset")

        action = menu.exec(event.globalPos())
        if action == favorite:
            logic.toggle_favorite(self.file_path, window)
        elif action == placement:
            logic.edit_asset_placement(self.file_path, window)
        elif action == thumbnail:
            logic.update_single_asset_thumbnail(self.file_path, window)
        elif action == rename:
            logic.rename_asset(self.file_path, window)
        elif action == delete:
            logic.delete_asset(self.file_path, window)

    def set_selected(self, selected):
        self.setStyleSheet(
            f"background-color: {style.COLOR_ITEM_HOVER}; border: 2px solid {style.COLOR_ACCENT};"
            if selected else style.ITEM_STYLE
        )

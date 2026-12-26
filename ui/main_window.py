from datetime import datetime

from PySide6 import QtWidgets, QtCore, QtGui
import os


from . import style
from .browser_item import KitbashItem
from ..core import constants, logic


class DraggableDoubleSpinBox(QtWidgets.QDoubleSpinBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.last_mouse_pos = None
        self.setCursor(QtCore.Qt.SizeHorCursor) 
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_custom_menu)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.last_mouse_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.last_mouse_pos is not None:
            
            delta = event.pos().x() - self.last_mouse_pos.x()            
            sensitivity = 0.01 if QtWidgets.QApplication.keyboardModifiers() == QtCore.Qt.ShiftModifier else 0.1
            self.setValue(self.value() + (delta * sensitivity))
            self.last_mouse_pos = event.pos()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.last_mouse_pos = None
        super().mouseReleaseEvent(event)

    def show_custom_menu(self, pos):
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(style.DARK_THEME) 
        
        reset_action = menu.addAction("Reset")
        copy_action = menu.addAction("Copy")
        paste_action = menu.addAction("Paste") 
        
        action = menu.exec_(self.mapToGlobal(pos))
        
        if action == reset_action: self.setValue(0.0 if self.minimum() <= 0 else 1.0)
            
        elif action == copy_action:
            QtWidgets.QApplication.clipboard().setText(str(self.value()))
            
        elif action == paste_action:
            clipboard_text = QtWidgets.QApplication.clipboard().text()
            try:
                val = float(clipboard_text)
                self.setValue(val)
            except ValueError:
                pass

class OpenKitbashContent(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setStyleSheet(style.DARK_THEME)
        
        self.current_models_data = []
        self.selected_asset_path = None
        self.placement = None
        self.workflow_busy = None
        self.mirror_signs = [1, 1, 1]
        self.cards = []
        self.all_models = []
        self.filtered_models = []
        self.columns = 0

        self.main_layout = QtWidgets.QVBoxLayout(self)
        self.main_layout.setContentsMargins(8, 8, 8, 8)
        self.main_layout.setSpacing(6)

        
        self.group_info = QtWidgets.QGroupBox("System & Info")
        self.group_info.setStyleSheet(style.GROUP_BOX_HEADER)
        self.group_info.setFixedHeight(75)
        
        self.header_layout = QtWidgets.QHBoxLayout(self.group_info)
        self.header_layout.setContentsMargins(10, 5, 10, 5)
        info_v_layout = QtWidgets.QVBoxLayout()
        self.app_title = QtWidgets.QLabel(f"<b>{constants.PRODUCT_NAME}</b>")
        self.app_title.setStyleSheet("font-size: 14px; color: #00aaff;")
        self.app_version = QtWidgets.QLabel(f"Version: {constants.VERSION}")
        self.app_version.setStyleSheet(style.APP_INFO_LABEL)
        
        info_v_layout.addWidget(self.app_title)
        info_v_layout.addWidget(self.app_version)
        self.header_layout.addLayout(info_v_layout)
        self.header_layout.addStretch()

        self.btn_settings = QtWidgets.QPushButton(" ⚙ Settings / About")
        self.btn_settings.setFixedWidth(140)
        self.btn_settings.setStyleSheet(style.BTN_SETTING) 
        self.header_layout.addWidget(self.btn_settings)
        self.main_layout.addWidget(self.group_info)

        
        self.search_bar = QtWidgets.QLineEdit()
        self.search_bar.setPlaceholderText("Search Kitbash Assets...")
        self.search_bar.setClearButtonEnabled(True)
        self.main_layout.addWidget(self.search_bar)

        filters = QtWidgets.QHBoxLayout()
        self.format_filter = QtWidgets.QComboBox()
        self.format_filter.addItem("All Formats", None)
        for extension in (".max", ".fbx", ".obj"):
            self.format_filter.addItem(extension[1:].upper(), extension)
        self.tag_filter = QtWidgets.QComboBox()
        self.tag_filter.addItem("All Tags", None)
        filters.addWidget(self.format_filter)
        filters.addWidget(self.tag_filter)
        self.main_layout.addLayout(filters)
        
        
        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        
        
        self.left_panel = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(self.left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        
        self.scroll = QtWidgets.QScrollArea()
        self.scroll_content = QtWidgets.QWidget()
        self.grid_layout = QtWidgets.QGridLayout(self.scroll_content)
        self.grid_layout.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        
        self.scroll.setWidget(self.scroll_content)
        self.scroll.setWidgetResizable(True)
        left_layout.addWidget(self.scroll)
        self.splitter.addWidget(self.left_panel)

        
        self.right_panel = QtWidgets.QWidget()
        self.right_layout = QtWidgets.QVBoxLayout(self.right_panel)
        self.right_layout.setContentsMargins(4, 0, 4, 0)
        self.right_layout.setSpacing(10)

        
        self.group_modifiers = QtWidgets.QGroupBox("Quick Modifiers")
        self.group_modifiers.setStyleSheet(style.GROUP_BOX_HEADER)
        mod_grid = QtWidgets.QGridLayout(self.group_modifiers)
        mod_grid.setSpacing(6)

        self.btn_add_conform = QtWidgets.QPushButton("Conform")
        self.btn_add_conform.setStyleSheet(style.BTN_ACTION)
        self.btn_add_conform.setToolTip("     ")
        mod_grid.addWidget(self.btn_add_conform, 0, 0)

        self.btn_add_boolean = QtWidgets.QPushButton("Boolean")
        self.btn_add_boolean.setStyleSheet(style.BTN_ACTION)
        self.btn_add_boolean.setToolTip("     ")
        mod_grid.addWidget(self.btn_add_boolean, 0, 1)

        
        self.btn_add_Array = QtWidgets.QPushButton("Array")
        self.btn_add_Array.setStyleSheet(style.BTN_ACTION)
        mod_grid.addWidget(self.btn_add_Array, 1, 0)

        self.btn_add_Symmetry = QtWidgets.QPushButton("Symmetry")        
        self.btn_add_Symmetry.setStyleSheet(style.BTN_ACTION)        
        mod_grid.addWidget(self.btn_add_Symmetry, 1, 1)

        self.btn_add_chamfer = QtWidgets.QPushButton("Chamfer")
        self.btn_add_chamfer.setStyleSheet(style.BTN_ACTION)
        mod_grid.addWidget(self.btn_add_chamfer, 2, 0)
        
        self.btn_add_Bend = QtWidgets.QPushButton("Bend")        
        self.btn_add_Bend.setStyleSheet(style.BTN_ACTION)        
        mod_grid.addWidget(self.btn_add_Bend, 2, 1)

        self.btn_add_FFD = QtWidgets.QPushButton("FFD")
        self.btn_add_FFD.setStyleSheet(style.BTN_ACTION)
        mod_grid.addWidget(self.btn_add_FFD, 3, 0)
        
        self.btn_add_xform = QtWidgets.QPushButton("Xform")        
        self.btn_add_xform.setStyleSheet(style.BTN_ACTION)        
        mod_grid.addWidget(self.btn_add_xform, 3, 1)

        self.right_layout.addWidget(self.group_modifiers)

        
        self.group_settings = QtWidgets.QGroupBox("Live Transformation")
        self.group_settings.setStyleSheet(style.GROUP_BOX_HEADER)
        settings_v = QtWidgets.QVBoxLayout(self.group_settings)
        settings_v.setSpacing(10)

        
        rot_row = QtWidgets.QHBoxLayout()
        rot_row.addWidget(QtWidgets.QLabel("Rotation:"))
        
        self.combo_rot_axis = QtWidgets.QComboBox()
        self.combo_rot_axis.addItems(["X", "Y", "Z"])
        self.combo_rot_axis.setCurrentIndex(2) 
        self.combo_rot_axis.setFixedWidth(45)
        self.combo_rot_axis.setStyleSheet(style.SPIN_BOX_STYLE)
        
        self.spin_rotation = DraggableDoubleSpinBox()
        self.spin_rotation.setRange(-360.0, 360.0)
        self.spin_rotation.setStyleSheet(style.SPIN_BOX_STYLE)
        
        rot_row.addWidget(self.combo_rot_axis)
        rot_row.addWidget(self.spin_rotation)
        settings_v.addLayout(rot_row)

         
        scale_xyz_row = QtWidgets.QHBoxLayout()
        scale_xyz_row.addWidget(QtWidgets.QLabel("Axis Scale:"))
        
        self.combo_scale_axis = QtWidgets.QComboBox()
        self.combo_scale_axis.addItems(["X", "Y", "Z"])
        self.combo_scale_axis.setCurrentIndex(0)
        self.combo_scale_axis.setFixedWidth(45)
        self.combo_scale_axis.setStyleSheet(style.SPIN_BOX_STYLE)
        
        self.spin_scale_axis_val = DraggableDoubleSpinBox()
        self.spin_scale_axis_val.setRange(0.01, 100.0)
        self.spin_scale_axis_val.setValue(1.0)
        self.spin_scale_axis_val.setStyleSheet(style.SPIN_BOX_STYLE)
        
        scale_xyz_row.addWidget(self.combo_scale_axis)
        scale_xyz_row.addWidget(self.spin_scale_axis_val)
        settings_v.addLayout(scale_xyz_row)

        
        global_scale_row = QtWidgets.QHBoxLayout()
        global_scale_row.addWidget(QtWidgets.QLabel("Global Scale:"))
        self.spin_scale_uniform = DraggableDoubleSpinBox()
        self.spin_scale_uniform.setRange(0.01, 100.0)
        self.spin_scale_uniform.setValue(1.0)
        self.spin_scale_uniform.setStyleSheet(style.SPIN_BOX_STYLE)
        global_scale_row.addWidget(self.spin_scale_uniform)
        settings_v.addLayout(global_scale_row)

        
        pos_row = QtWidgets.QHBoxLayout()
        pos_row.addWidget(QtWidgets.QLabel("Position Offset:"))
        
        self.combo_pos_axis = QtWidgets.QComboBox()
        self.combo_pos_axis.addItems(["X", "Y", "Z"])
        self.combo_pos_axis.setCurrentIndex(2) 
        self.combo_pos_axis.setFixedWidth(45)
        self.combo_pos_axis.setStyleSheet(style.SPIN_BOX_STYLE)
        
        self.spin_pos_offset = DraggableDoubleSpinBox()
        self.spin_pos_offset.setRange(-1000.0, 1000.0)
        self.spin_pos_offset.setValue(0.0)
        self.spin_pos_offset.setStyleSheet(style.SPIN_BOX_STYLE)
        
        pos_row.addWidget(self.combo_pos_axis)
        pos_row.addWidget(self.spin_pos_offset)
        settings_v.addLayout(pos_row)

        
        quick_tools = QtWidgets.QHBoxLayout()
        self.btn_mirror = QtWidgets.QPushButton("↔ Mirror")
        self.btn_reset_tm = QtWidgets.QPushButton("🔄 Reset All")
        self.btn_mirror.setStyleSheet(style.BTN_ACTION)
        self.btn_reset_tm.setStyleSheet(style.BTN_ACTION)
        quick_tools.addWidget(self.btn_mirror)
        quick_tools.addWidget(self.btn_reset_tm)
        settings_v.addLayout(quick_tools)

        self.transform_controls = {
            "rotation": (self.combo_rot_axis, self.spin_rotation, [0.0] * 3),
            "position": (self.combo_pos_axis, self.spin_pos_offset, [0.0] * 3),
            "scale": (self.combo_scale_axis, self.spin_scale_axis_val, [1.0] * 3),
        }
        self.right_layout.addWidget(self.group_settings)

        
        self.group_final = QtWidgets.QGroupBox("Finalize")
        self.group_final.setStyleSheet(style.GROUP_BOX_HEADER)
        final_v = QtWidgets.QVBoxLayout(self.group_final)
        self.workflow_stage = QtWidgets.QLabel()
        self.workflow_stage.setWordWrap(True)
        self.workflow_stage.setStyleSheet("color: #f0cb81; padding: 2px;")
        final_v.addWidget(self.workflow_stage)

        self.btn_commit = QtWidgets.QPushButton("Commit")
        self.btn_commit.setStyleSheet("background-color: #28a745; color: white; font-weight: bold; height: 35px;")
        
        self.btn_add_to_lib = QtWidgets.QPushButton("➕ Add Selection to Library")
        self.btn_add_to_lib.setStyleSheet(style.BTN_ACTION)
        self.btn_add_to_lib.setFixedHeight(30)

        self.btn_cancel = QtWidgets.QPushButton("Cancel Preview")
        self.btn_cancel.setStyleSheet(style.BTN_ACTION)
        self.check_collapse = QtWidgets.QCheckBox("Collapse to Editable Poly on Commit")
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.btn_commit)
        actions.addWidget(self.btn_cancel)
        self.btn_pick_surface = QtWidgets.QPushButton("Pick Surface Point")
        self.btn_pick_surface.setStyleSheet(style.BTN_ACTION)
        self.btn_pick_surface.setToolTip(
            "Click the target mesh in the viewport to choose the insert's position."
        )
        final_v.addWidget(self.btn_pick_surface)

        self.check_cut = QtWidgets.QCheckBox("Cut on Surface")
        self.check_cut_mode = QtWidgets.QComboBox()
        self.check_cut_mode.addItem("Boolean Cutter", "boolean")
        self.check_cut_mode.addItem("Manual Cut and Weld", "manual")
        self.check_cut_mode.setVisible(False)
        self.btn_select_cut_faces = QtWidgets.QPushButton("Select Cut Faces")
        self.btn_select_cut_faces.setStyleSheet(style.BTN_ACTION)
        self.btn_select_cut_faces.setVisible(False)
        self.btn_preview_cut = QtWidgets.QPushButton("Preview Cut")
        self.btn_preview_cut.setStyleSheet(style.BTN_ACTION)
        self.btn_preview_cut.setVisible(False)
        cut_row = QtWidgets.QHBoxLayout()
        cut_row.addWidget(self.check_cut)
        cut_row.addWidget(self.check_cut_mode, 1)
        final_v.addLayout(cut_row)
        cut_actions = QtWidgets.QHBoxLayout()
        cut_actions.addWidget(self.btn_select_cut_faces)
        cut_actions.addWidget(self.btn_preview_cut)
        final_v.addLayout(cut_actions)

        self.combo_stamp = QtWidgets.QComboBox()
        self.combo_stamp.addItem("Copy", False)
        self.combo_stamp.addItem("Instance", True)
        self.btn_stamp = QtWidgets.QPushButton("Stamp on Surface")
        self.btn_stamp.setStyleSheet(style.BTN_ACTION)
        stamp_row = QtWidgets.QHBoxLayout()
        stamp_row.addWidget(self.combo_stamp)
        stamp_row.addWidget(self.btn_stamp, 1)
        final_v.addLayout(stamp_row)
        final_v.addLayout(actions)
        final_v.addWidget(self.check_collapse)
        final_v.addWidget(self.btn_add_to_lib)
        self.right_layout.addWidget(self.group_final)

        
        self.group_tree = QtWidgets.QGroupBox("Library Explorer")
        self.group_tree.setStyleSheet(style.GROUP_BOX_HEADER)
        tree_v = QtWidgets.QVBoxLayout(self.group_tree)
        self.library_tree = QtWidgets.QTreeWidget()
        self.library_tree.setHeaderHidden(True)
        self.library_tree.setMinimumHeight(300)
        self.library_tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.library_tree.customContextMenuRequested.connect(self.open_tree_menu)
        self.fav_root = QtWidgets.QTreeWidgetItem(self.library_tree, ["⭐ Favorites"])
        self.fav_root.setData(0, QtCore.Qt.UserRole, ("collection", "favorites"))
        self.recent_root = QtWidgets.QTreeWidgetItem(self.library_tree, ["Recent"])
        self.recent_root.setData(0, QtCore.Qt.UserRole, ("collection", "recent"))
        self.folder_root = QtWidgets.QTreeWidgetItem(self.library_tree, ["📂 All Folders"])
        self.folder_root.setData(0, QtCore.Qt.UserRole, ".")
        self.btn_refresh = QtWidgets.QPushButton("🔄 Refresh Library")
        self.btn_refresh.setStyleSheet(style.BTN_ACTION)
        
        tree_v.addWidget(self.btn_refresh)
        tree_v.addWidget(self.library_tree)
        self.right_layout.addWidget(self.group_tree)
        self.set_placement_active(False)


        
        controls_scroll = QtWidgets.QScrollArea()
        controls_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        controls_scroll.setWidgetResizable(True)
        controls_scroll.setMinimumWidth(278)
        controls_scroll.setWidget(self.right_panel)
        self.splitter.addWidget(controls_scroll)
        self.splitter.setSizes([700, 300])
        self.main_layout.addWidget(self.splitter)

        
        log_group = QtWidgets.QGroupBox("Log")
        log_layout = QtWidgets.QVBoxLayout(log_group)
        self.log_area = QtWidgets.QPlainTextEdit("Ready.")
        self.log_area.setReadOnly(True)
        self.log_area.setMaximumBlockCount(350)
        self.log_area.setFixedHeight(85)
        log_layout.addWidget(self.log_area)
        copy_log = QtWidgets.QPushButton("Copy Log")
        copy_log.clicked.connect(
            lambda: QtWidgets.QApplication.clipboard().setText(self.log_area.toPlainText())
        )
        log_layout.addWidget(copy_log, alignment=QtCore.Qt.AlignRight)
        self.main_layout.addWidget(log_group)
        self.main_layout.setStretchFactor(self.splitter, 1)

        self.reflow_timer = QtCore.QTimer(self)
        self.reflow_timer.setSingleShot(True)
        self.reflow_timer.timeout.connect(self.reflow_cards)
        self.library_viewport = self.scroll.viewport()
        self.library_viewport.installEventFilter(self)
        self.load_timer = QtCore.QTimer(self)
        self.load_timer.setSingleShot(True)
        self.load_timer.timeout.connect(self.load_more_cards)
        scrollbar = self.scroll.verticalScrollBar()
        scrollbar.valueChanged.connect(self.request_more_cards)
        scrollbar.rangeChanged.connect(self.request_more_cards)
        self.format_filter.currentIndexChanged.connect(lambda: self.filter_models(self.search_bar.text()))
        self.tag_filter.currentIndexChanged.connect(lambda: self.filter_models(self.search_bar.text()))

    

    def log_message(self, message, msg_type="info"):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_area.appendPlainText(f"{stamp} [{msg_type.upper()}] {message}")

    def set_workflow_busy(self, message):
        self.workflow_busy = message
        self.set_placement_active(self.placement is not None)
        self.group_final.repaint()
        self.workflow_stage.repaint()

    def set_placement_active(self, active):
        placement = self.placement
        cut = self.check_cut.isChecked()
        manual = cut and self.check_cut_mode.currentData() == "manual"
        anchored = active and placement.surface_tm is not None
        selecting = manual and active and placement.cut_selection_open
        preview = manual and active and placement.cut_outline is not None
        available = active and self.workflow_busy is None
        keys = {
            self.btn_pick_surface: available,
            self.btn_select_cut_faces: available and manual,
            self.btn_preview_cut: available and selecting,
            self.btn_commit: available and (not cut or preview),
            self.btn_stamp: available and not cut,
            self.btn_cancel: available,
        }
        if self.workflow_busy:
            message, primary = self.workflow_busy, None
        elif not active:
            message, primary = "Insert an asset to start.", None
        elif preview:
            message, primary = "Review the cut, then Commit.", self.btn_commit
        elif selecting:
            message, primary = "Select polygons, then Preview Cut.", self.btn_preview_cut
        elif manual and anchored:
            message, primary = "Choose the polygons to weld.", self.btn_select_cut_faces
        elif manual:
            message, primary = "Pick the insert position on the surface.", self.btn_pick_surface
        elif cut:
            message, primary = "Place & Cut on the target surface.", self.btn_pick_surface
        else:
            message, primary = "Position the insert or Commit it as placed.", (
                self.btn_commit if anchored else self.btn_pick_surface
            )
        self.workflow_stage.setText(message)
        for button, enabled in keys.items():
            button.setEnabled(enabled)
            button.setStyleSheet(
                style.WORKFLOW_COMMIT if button is primary and button is self.btn_commit
                else style.WORKFLOW_NEXT if button is primary
                else style.WORKFLOW_BUTTON
            )
        self.check_cut.setEnabled(available)
        self.check_cut_mode.setEnabled(available)
        self.combo_stamp.setEnabled(available and not cut)
        for group in (self.group_modifiers, self.group_settings, self.group_tree, self.left_panel, self.group_info):
            group.setEnabled(self.workflow_busy is None)
        self.btn_add_to_lib.setEnabled(self.workflow_busy is None)

    def display_models(self, models):
        self.current_models_data = models
        self.filter_models(self.search_bar.text())

    def set_search_tags(self, tags):
        selected = self.tag_filter.currentData()
        with QtCore.QSignalBlocker(self.tag_filter):
            self.tag_filter.clear()
            self.tag_filter.addItem("All Tags", None)
            for tag in tags:
                self.tag_filter.addItem(tag, tag.casefold())
            self.tag_filter.setCurrentIndex(max(0, self.tag_filter.findData(selected)))

    def filter_models(self, text):
        search = text.casefold().split()
        tag = self.tag_filter.currentData()
        extension = self.format_filter.currentData()
        collection = self.library_tree.currentItem()
        models = (self.all_models if search and collection not in (self.fav_root, self.recent_root)
                  else self.current_models_data)

        self.load_timer.stop()
        for card in self.cards:
            self.grid_layout.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards.clear()

        self.filtered_models = [
            model for model in models
            if (extension is None or model["ext"] == extension)
            and (tag is None or any(item.casefold() == tag for item in model["tags"]))
            and all(term in " ".join((os.path.basename(model["max"]), model["folder"], *model["tags"])).casefold()
                    for term in search)
        ]
        self.scroll.verticalScrollBar().setValue(0)
        self.load_more_cards()

    def request_more_cards(self, *args):
        scrollbar = self.scroll.verticalScrollBar()
        if len(self.cards) < len(self.filtered_models) and scrollbar.maximum() - scrollbar.value() < 200:
            self.load_timer.start(0)

    def load_more_cards(self):
        self.reflow_cards()
        start = len(self.cards)
        for index, model in enumerate(self.filtered_models[start:start + 28], start):
            path = model["max"]
            card = KitbashItem(os.path.basename(path), model["thumb"], path, self.scroll_content)
            card.clicked.connect(lambda file_path: logic.execute_kitbash_process(file_path, self))
            self.cards.append(card)
            row, column = divmod(index, self.columns)
            self.grid_layout.addWidget(card, row, column)
            card.show()
        self.update_card_selection()

    def update_card_selection(self):
        selected = self.selected_asset_path
        selected_key = os.path.normcase(os.path.normpath(selected)) if selected else None
        for card in self.cards:
            card.set_selected(os.path.normcase(os.path.normpath(card.file_path)) == selected_key)

    def reflow_cards(self):
        margins = self.grid_layout.contentsMargins()
        spacing = self.grid_layout.horizontalSpacing()
        width = self.scroll.viewport().width() - margins.left() - margins.right()
        columns = max(1, (width + spacing) // (KitbashItem.WIDTH + spacing))
        if columns == self.columns:
            return
        self.columns = columns
        for index, card in enumerate(self.cards):
            row, column = divmod(index, columns)
            self.grid_layout.addWidget(card, row, column)
            card.show()

    def eventFilter(self, watched, event):
        if watched is self.library_viewport and event.type() == QtCore.QEvent.Resize:
            self.reflow_timer.start(0)
        return super().eventFilter(watched, event)

    def open_tree_menu(self, position):
        item = self.library_tree.itemAt(position)
        if item is None or item in (self.fav_root, self.recent_root):
            return
        relative = item.data(0, QtCore.Qt.UserRole)
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(style.DARK_THEME)
        create = menu.addAction("Create New Category")
        explore = menu.addAction("Open in Explorer")
        rename = delete = None
        if item is not self.folder_root:
            rename = menu.addAction("Rename Folder")
            delete = menu.addAction("Delete Folder")

        action = menu.exec(self.library_tree.mapToGlobal(position))
        if action is None:
            return
        if action == create:
            logic.create_new_category(self, relative)
        elif action == explore:
            self.open_in_explorer(relative)
        elif action == rename:
            logic.rename_category(self, relative)
        elif action == delete:
            logic.delete_category(self, relative)

    def open_in_explorer(self, relative):
        try:
            path = logic.io_manager.library_path(self.library_root, relative)
            os.startfile(path)
        except (OSError, ValueError) as exc:
            self.log_message(f"Could not open folder: {exc}", "error")

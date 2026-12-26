from PySide6 import QtWidgets

from . import style
from ..core.asset_profile import AXES, AssetProfile, normalize_tags


class AssetPlacementFields(QtWidgets.QGroupBox):
    def __init__(self, profile, contact_hint=None, parent=None):
        super().__init__("Surface Placement", parent)
        form = QtWidgets.QFormLayout(self)

        self.custom_contact = QtWidgets.QCheckBox("Specify contact point")
        self.custom_contact.setChecked(profile.contact is not None)
        form.addRow(self.custom_contact)
        self.coordinates = []
        fields = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(fields)
        row.setContentsMargins(0, 0, 0, 0)
        point = profile.contact or contact_hint or (0, 0, 0)
        for axis, value in zip("XYZ", point):
            field = QtWidgets.QDoubleSpinBox()
            field.setPrefix(f"{axis} ")
            field.setDecimals(4)
            field.setRange(-1e9, 1e9)
            field.setValue(value)
            field.setToolTip("Contact point in the asset's saved scene coordinates.")
            row.addWidget(field)
            self.coordinates.append(field)
        fields.setEnabled(self.custom_contact.isChecked())
        self.custom_contact.toggled.connect(fields.setEnabled)
        form.addRow(fields)

        self.outward = QtWidgets.QComboBox()
        self.outward.addItems(AXES)
        self.outward.setCurrentText(profile.outward)
        form.addRow("Outward axis", self.outward)

        self.scale = QtWidgets.QDoubleSpinBox()
        self.scale.setDecimals(3)
        self.scale.setRange(0.001, 1000)
        self.scale.setValue(profile.scale)
        form.addRow("Default scale", self.scale)

        self.tags = QtWidgets.QLineEdit(", ".join(profile.tags))
        self.tags.setPlaceholderText("e.g. panel, sci-fi")
        form.addRow("Tags", self.tags)

    def profile(self):
        point = tuple(field.value() for field in self.coordinates) if self.custom_contact.isChecked() else None
        tags = normalize_tags(self.tags.text().replace("،", ",").split(","))
        return AssetProfile(point, self.outward.currentText(), self.scale.value(), tags)


class EditAssetPlacementDialog(QtWidgets.QDialog):
    def __init__(self, name, profile, contact_hint, parent):
        super().__init__(parent)
        self.setWindowTitle(f"Edit Asset · {name}")
        self.setStyleSheet(style.DARK_THEME)
        layout = QtWidgets.QVBoxLayout(self)
        self.fields = AssetPlacementFields(profile, contact_hint, self)
        layout.addWidget(self.fields)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

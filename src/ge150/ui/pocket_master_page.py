"""Read-only view of the Pocket Master's preset directory and current chain."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ge150.i18n import tr
from ge150.pocket_master.alsa import read_usb_snapshot
from ge150.pocket_master.protocol import PocketMasterError, Snapshot
from ge150.ui.worker import TaskRunner


def _read() -> Snapshot | str:
    try:
        return read_usb_snapshot()
    except PocketMasterError as exc:
        return str(exc)


class PocketMasterPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.runner = TaskRunner(self)
        self.connection = QLabel()
        self.connection.setTextFormat(Qt.TextFormat.PlainText)
        self.connection.setWordWrap(True)
        self.refresh_button = QPushButton(tr("Volver a leer la pedalera"))
        self.refresh_button.clicked.connect(self.refresh)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.connection, 1)
        toolbar.addWidget(self.refresh_button)

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Buscar preset…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.presets = QListWidget()
        self.presets.setAccessibleName(tr("Presets"))
        left = QWidget()
        sidebar = QVBoxLayout(left)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.addWidget(self.search)
        sidebar.addWidget(self.presets)

        self.active = QLabel()
        self.active.setTextFormat(Qt.TextFormat.PlainText)
        self.active.setObjectName("presetName")
        self.chain = QTableWidget(0, 3)
        self.chain.setAccessibleName(tr("Cadena de efectos"))
        self.chain.setHorizontalHeaderLabels(
            [tr("Módulo"), tr("Estado"), tr("ID de modelo")],
        )
        self.chain.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chain.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.chain.verticalHeader().hide()
        self.chain.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        right = QWidget()
        detail = QVBoxLayout(right)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.addWidget(self.active)
        detail.addWidget(self.chain)
        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.addWidget(left)
        columns.addWidget(right)
        columns.setSizes([300, 800])
        columns.setStretchFactor(1, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(columns)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        if self.runner.busy:
            return
        self.refresh_button.setEnabled(False)
        self.connection.setText(tr("Leyendo Pocket Master por USB…"))
        self.active.clear()
        self.presets.clear()
        self.chain.setRowCount(0)
        self.runner.run(_read, self._display, self._display_error)

    def _display_error(self, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self.connection.setText(tr("Pocket Master no disponible. {reason}", reason=message))

    def _display(self, result: Snapshot | str) -> None:
        if isinstance(result, str):
            self._display_error(result)
            return
        self.refresh_button.setEnabled(True)
        self.connection.setText(tr("USB · Firmware {version}", version=result.firmware))
        preset = result.presets[result.active_slot]
        self.active.setText(tr("Preset activo: {slot} {name}", slot=preset.label, name=preset.name))
        for entry in result.presets:
            if entry.slot in (0, 50):
                bank = tr("Presets de usuario") if entry.slot == 0 else tr("Presets de fábrica")
                heading = QListWidgetItem(bank)
                heading.setFlags(Qt.ItemFlag.NoItemFlags)
                self.presets.addItem(heading)
            item = QListWidgetItem(f"{entry.label}  {entry.name}")
            self.presets.addItem(item)
            if entry.slot == result.active_slot:
                self.presets.setCurrentItem(item)
        self._filter(self.search.text())
        self.chain.setRowCount(len(result.chain))
        for row, module in enumerate(result.chain):
            state = tr("Encendido") if module.enabled else tr("Apagado")
            for column, value in enumerate((module.name, state, f"0x{module.model_id:08X}")):
                self.chain.setItem(row, column, QTableWidgetItem(value))

    def _filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.presets.count()):
            item = self.presets.item(row)
            heading = item.flags() == Qt.ItemFlag.NoItemFlags
            item.setHidden(bool(query) and (heading or query not in item.text().casefold()))

"""Preset browsing and live controls for a USB-connected Pocket Master."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ge150.i18n import tr
from ge150.pocket_master.alsa import open_usb, read_usb_snapshot
from ge150.pocket_master.catalog import Parameter, get_model
from ge150.pocket_master.protocol import (
    MidiTransport,
    ModuleState,
    PocketMasterError,
    PresetName,
    Snapshot,
    UnsavedPreset,
    select_preset,
    set_module_enabled,
    set_parameter,
)
from ge150.ui.worker import TaskRunner


def _run(operation: Callable[[], Snapshot]) -> Snapshot | PocketMasterError:
    try:
        return operation()
    except PocketMasterError as exc:
        return exc


def _with_usb(operation: Callable[[MidiTransport], Snapshot]) -> Snapshot:
    with open_usb() as transport:
        return operation(transport)


class PocketMasterPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.runner = TaskRunner(self)
        self.snapshot: Snapshot | None = None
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
        self.presets = QListWidget()
        self.presets.setAccessibleName(tr("Presets"))
        self.search.textChanged.connect(self._filter)
        self.presets.currentItemChanged.connect(self._update_load_button)
        self.presets.itemActivated.connect(self._load_selected)
        self.load_button = QPushButton(tr("Cargar preset"))
        self.load_button.setEnabled(False)
        self.load_button.clicked.connect(self._load_selected)
        left = QWidget()
        sidebar = QVBoxLayout(left)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.addWidget(self.search)
        sidebar.addWidget(self.presets)
        sidebar.addWidget(self.load_button)

        self.active = QLabel()
        self.active.setTextFormat(Qt.TextFormat.PlainText)
        self.active.setObjectName("presetName")
        self.chain = QTableWidget(0, 3)
        self.chain.setAccessibleName(tr("Cadena de efectos"))
        self.chain.setHorizontalHeaderLabels([tr("Módulo"), tr("Estado"), tr("Modelo")])
        self.chain.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chain.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.chain.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chain.verticalHeader().hide()
        self.chain.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self.parameter = QComboBox()
        self.parameter.setAccessibleName(tr("Parámetro"))
        self.value = QSpinBox()
        self.value.setAccessibleName(tr("Valor"))
        self.apply_button = QPushButton(tr("Aplicar en vivo"))
        self.apply_button.clicked.connect(self._apply_parameter)
        self.parameter.currentIndexChanged.connect(self._show_parameter_value)
        self.chain.currentCellChanged.connect(self._show_parameters)
        self.parameter_controls = QWidget()
        controls = QHBoxLayout(self.parameter_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(self.parameter, 1)
        controls.addWidget(self.value)
        controls.addWidget(self.apply_button)
        self.parameter_controls.hide()

        right = QWidget()
        detail = QVBoxLayout(right)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.addWidget(self.active)
        detail.addWidget(self.chain)
        detail.addWidget(self.parameter_controls)
        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.addWidget(left)
        columns.addWidget(right)
        columns.setSizes([300, 800])
        columns.setStretchFactor(1, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(columns)
        self.runner.busy_changed.connect(self._set_busy)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        if not self.runner.busy:
            self.connection.setText(tr("Leyendo Pocket Master por USB…"))
            self.runner.run(partial(_run, read_usb_snapshot), self._display, self._display_error)

    def _set_busy(self, busy: bool) -> None:
        self.refresh_button.setEnabled(not busy)
        self.presets.setEnabled(not busy)
        self.chain.setEnabled(not busy)
        self.parameter_controls.setEnabled(not busy)
        self._update_load_button()

    def _selected_preset(self) -> PresetName | None:
        item = self.presets.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _update_load_button(self) -> None:
        preset = self._selected_preset()
        self.load_button.setEnabled(
            not self.runner.busy and self.snapshot is not None and preset is not None
            and not self.presets.currentItem().isHidden()
            and preset.slot != self.snapshot.active_slot
        )

    def _load_selected(self) -> None:
        preset = self._selected_preset()
        if self.load_button.isEnabled() and preset is not None and self.snapshot is not None:
            self._load(preset, self.snapshot.active_slot)

    def _load(self, preset: PresetName, expected_slot: int, discard: bytes | None = None) -> None:
        def operation(transport: MidiTransport) -> Snapshot:
            return select_preset(transport, preset.slot, expected_slot, discard)

        def finished(result: Snapshot | PocketMasterError) -> None:
            if isinstance(result, UnsavedPreset):
                answer = QMessageBox.question(
                    self, tr("Cambios sin guardar"),
                    tr("¿Descartar los cambios del Pocket Master y cargar {slot}?",
                       slot=preset.label),
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self._load(preset, expected_slot, result.live)
                return
            self._display(result)

        self._edit(operation, finished)

    def _edit(
        self, operation: Callable[[MidiTransport], Snapshot],
        finished: Callable[[Snapshot | PocketMasterError], None],
    ) -> None:
        if not self.runner.busy:
            self.runner.run(partial(_run, partial(_with_usb, operation)),
                            finished, self._display_error)

    def _set_enabled(self, name: str, enabled: bool) -> None:
        if self.snapshot is not None:
            slot = self.snapshot.active_slot
            self._edit(lambda transport: set_module_enabled(transport, name, enabled, slot),
                       self._display)

    def _selected_module(self) -> ModuleState | None:
        row = self.chain.currentRow()
        if self.snapshot is None or not 0 <= row < len(self.snapshot.chain):
            return None
        return self.snapshot.chain[row]

    def _show_parameters(self, *_: int, selected_index: int | None = None) -> None:
        module = self._selected_module()
        model = get_model(module.name, module.model_id) if module is not None else None
        self.parameter.clear()
        if model and module is not None and module.parameters:
            for param in model.parameters:
                if isfinite(module.parameters[param.index]):
                    self.parameter.addItem(tr(param.label), param)
                    if param.index == selected_index:
                        self.parameter.setCurrentIndex(self.parameter.count() - 1)
        self.parameter_controls.setVisible(self.parameter.count() > 0)

    def _show_parameter_value(self) -> None:
        param: Parameter | None = self.parameter.currentData()
        module = self._selected_module()
        if param is not None and module is not None:
            self.value.setRange(param.minimum, param.maximum)
            self.value.setValue(round(module.parameters[param.index]))

    def _apply_parameter(self) -> None:
        module = self._selected_module()
        param: Parameter | None = self.parameter.currentData()
        if self.snapshot is not None and module is not None and param is not None:
            slot, value = self.snapshot.active_slot, self.value.value()

            def operation(transport: MidiTransport) -> Snapshot:
                return set_parameter(transport, module.name, module.model_id, param.index,
                                     value, slot)

            self._edit(operation, self._display)

    def _display_error(self, message: str) -> None:
        self.snapshot = None
        self.active.clear()
        self.presets.clear()
        self.chain.setRowCount(0)
        self.parameter_controls.hide()
        self.connection.setText(tr("Pocket Master no disponible. {reason}", reason=message))

    def _display(self, result: Snapshot | PocketMasterError) -> None:
        if isinstance(result, PocketMasterError):
            self._display_error(str(result))
            return
        previous_module = self._selected_module()
        previous_param: Parameter | None = self.parameter.currentData()
        self.snapshot = result
        self.connection.setText(tr("USB · Firmware {version}", version=result.firmware))
        preset = result.presets[result.active_slot]
        self.active.setText(tr("Preset activo: {slot} {name}", slot=preset.label, name=preset.name))
        self.presets.clear()
        for entry in result.presets:
            if entry.slot in (0, 50):
                bank = tr("Presets de usuario") if entry.slot == 0 else tr("Presets de fábrica")
                heading = QListWidgetItem(bank)
                heading.setFlags(Qt.ItemFlag.NoItemFlags)
                self.presets.addItem(heading)
            item = QListWidgetItem(f"{entry.label}  {entry.name}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.presets.addItem(item)
            if entry.slot == result.active_slot:
                self.presets.setCurrentItem(item)
        self._filter(self.search.text())
        self._display_chain(result, previous_module, previous_param)

    def _display_chain(
        self, result: Snapshot, previous_module: ModuleState | None,
        previous_param: Parameter | None,
    ) -> None:
        self.chain.blockSignals(True)
        self.chain.setRowCount(0)
        self.chain.setRowCount(len(result.chain))
        selected_row = 0
        for row, module in enumerate(result.chain):
            self.chain.setItem(row, 0, QTableWidgetItem(module.name))
            model = get_model(module.name, module.model_id)
            self.chain.setItem(row, 2, QTableWidgetItem(
                model.name if model is not None else f"0x{module.model_id:08X}",
            ))
            if module.name == "Clone":
                text = tr("Encendido") if module.enabled else tr("Apagado")
                self.chain.setItem(row, 1, QTableWidgetItem(text))
            else:
                toggle = QCheckBox(tr("Encendido"))
                toggle.setAccessibleName(f"{module.name}: {toggle.text()}")
                toggle.setChecked(module.enabled)
                toggle.toggled.connect(partial(self._set_enabled, module.name))
                self.chain.setCellWidget(row, 1, toggle)
            if previous_module is not None and previous_module.name == module.name:
                selected_row = row
        self.chain.setCurrentCell(selected_row, 0)
        self.chain.blockSignals(False)
        self._show_parameters(selected_index=previous_param.index if previous_param else None)

    def _filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.presets.count()):
            item = self.presets.item(row)
            heading = item.flags() == Qt.ItemFlag.NoItemFlags
            item.setHidden(bool(query) and (heading or query not in item.text().casefold()))
        self._update_load_button()

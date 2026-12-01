"""Preset browsing and live controls for a Sonicake Pocket Master."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from math import isfinite
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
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
from ge150.pocket_master.assistant import Suggestion, suggest
from ge150.pocket_master.backups import backup_user_presets, restore_with_backup, save_with_backup
from ge150.pocket_master.bluetooth import BluetoothLink
from ge150.pocket_master.catalog import Parameter, get_model
from ge150.pocket_master.protocol import (
    USER_PRESET_COUNT,
    MidiTransport,
    ModuleState,
    PocketMasterError,
    PresetName,
    Snapshot,
    UnsavedPreset,
    read_snapshot,
    select_preset,
    set_module_enabled,
    set_parameter,
)
from ge150.services.tone_ai import BACKENDS, available_backends, make_backend
from ge150.ui.worker import TaskRunner

_Result = TypeVar("_Result")


def _run(operation: Callable[[], _Result]) -> _Result | PocketMasterError:
    try:
        return operation()
    except PocketMasterError as exc:
        return exc


def _with_connection(
    connect: Callable[[], AbstractContextManager[MidiTransport]],
    operation: Callable[[MidiTransport], _Result],
) -> _Result:
    with connect() as transport:
        return operation(transport)


class PocketMasterPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.runner = TaskRunner(self)
        self._bluetooth = BluetoothLink()
        self.snapshot: Snapshot | None = None
        self.connection = QLabel()
        self.connection.setTextFormat(Qt.TextFormat.PlainText)
        self.connection.setWordWrap(True)
        self.refresh_button = QPushButton(tr("Volver a leer la pedalera"))
        self.refresh_button.clicked.connect(self.refresh)
        self.backup_button = QPushButton(tr("Respaldar presets de usuario…"))
        self.backup_button.clicked.connect(self._backup_presets)
        self.backup_button.setEnabled(False)
        self.connection_type = QComboBox()
        self.connection_type.setAccessibleName(tr("Conexión de Pocket Master"))
        self.connection_type.addItem("USB", False)
        self.connection_type.addItem("Bluetooth", True)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.connection, 1)
        toolbar.addWidget(self.connection_type)
        toolbar.addWidget(self.backup_button)
        toolbar.addWidget(self.refresh_button)

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Buscar preset…"))
        self.search.setClearButtonEnabled(True)
        self.presets = QListWidget()
        self.presets.setAccessibleName(tr("Presets"))
        self.search.textChanged.connect(self._filter)
        self.presets.currentItemChanged.connect(self._update_preset_actions)
        self.presets.itemActivated.connect(self._load_selected)
        self.load_button = QPushButton(tr("Cargar preset"))
        self.load_button.setEnabled(False)
        self.load_button.clicked.connect(self._load_selected)
        self.restore_button = QPushButton(tr("Restaurar preset…"))
        self.restore_button.setEnabled(False)
        self.restore_button.clicked.connect(self._restore_selected)
        left = QWidget()
        sidebar = QVBoxLayout(left)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.addWidget(self.search)
        sidebar.addWidget(self.presets)
        sidebar.addWidget(self.load_button)
        sidebar.addWidget(self.restore_button)

        self.active = QLabel()
        self.active.setTextFormat(Qt.TextFormat.PlainText)
        self.active.setObjectName("presetName")
        self.save_button = QPushButton(tr("Guardar preset activo…"))
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save_active)
        header = QHBoxLayout()
        header.addWidget(self.active, 1)
        header.addWidget(self.save_button)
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
        detail.addLayout(header)
        detail.addWidget(self.chain)
        detail.addWidget(self.parameter_controls)
        self.ai_runner = TaskRunner(self)
        self.ai_prompt = QLineEdit()
        self.ai_prompt.setPlaceholderText(tr("Pregunta sobre el sonido de este preset…"))
        self.ai_provider = QComboBox()
        for key in available_backends():
            self.ai_provider.addItem(BACKENDS[key].name, key)
        self.ask_button = QPushButton(tr("Preguntar a la IA"))
        self.ask_button.clicked.connect(self._ask_ai)
        self.ai_prompt.returnPressed.connect(self._ask_ai)
        self.ai_reply = QLabel()
        self.ai_reply.setTextFormat(Qt.TextFormat.PlainText)
        self.ai_reply.setWordWrap(True)
        ai_controls = QHBoxLayout()
        ai_controls.addWidget(self.ai_prompt, 1)
        ai_controls.addWidget(self.ai_provider)
        ai_controls.addWidget(self.ask_button)
        detail.addLayout(ai_controls)
        detail.addWidget(self.ai_reply)
        self.ai_runner.busy_changed.connect(self._update_preset_actions)
        if not self.ai_provider.count():
            self.ai_reply.setText(tr("Instala Codex o Claude Code para usar el asistente."))
        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.addWidget(left)
        columns.addWidget(right)
        columns.setSizes([300, 800])
        columns.setStretchFactor(1, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(columns)
        self.runner.busy_changed.connect(self._set_busy)
        self.connection_type.currentIndexChanged.connect(self._connection_changed)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        if not self.runner.busy:
            if self._is_wireless():
                self.connection.setText(tr("Conectando a Pocket Master por Bluetooth…"))
                read = self._operation(read_snapshot)
            else:
                self.connection.setText(tr("Leyendo Pocket Master por USB…"))
                read = read_usb_snapshot
            self.runner.run(partial(_run, read), self._display, self._display_error)

    def _is_wireless(self) -> bool:
        return bool(self.connection_type.currentData())

    def _connection_changed(self) -> None:
        if self._is_wireless():
            self._bluetooth = BluetoothLink()
        self._clear_snapshot()
        self.refresh()

    def _operation(self, operation: Callable[[MidiTransport], _Result]) -> Callable[[], _Result]:
        connect = self._bluetooth.open if self._is_wireless() else open_usb
        return partial(_with_connection, connect, operation)

    def _set_busy(self, busy: bool) -> None:
        self.refresh_button.setEnabled(not busy)
        self.connection_type.setEnabled(not busy)
        self.presets.setEnabled(not busy)
        self.chain.setEnabled(not busy)
        self.parameter_controls.setEnabled(not busy)
        self._update_preset_actions()

    def _selected_preset(self) -> PresetName | None:
        item = self.presets.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _update_preset_actions(self) -> None:
        preset = self._selected_preset()
        snapshot = self.snapshot
        ready = not self.runner.busy and snapshot is not None
        self.ask_button.setEnabled(ready and bool(self.ai_provider.count())
                                   and not self.ai_runner.busy)
        persistent = ready and not self._is_wireless()
        selected = (
            preset if preset is not None and not self.presets.currentItem().isHidden() else None
        )
        self.load_button.setEnabled(
            ready and selected is not None and snapshot is not None
            and selected.slot != snapshot.active_slot,
        )
        self.restore_button.setEnabled(
            persistent and selected is not None and selected.slot < USER_PRESET_COUNT,
        )
        self.save_button.setEnabled(
            persistent and snapshot is not None and snapshot.active_slot < USER_PRESET_COUNT,
        )
        hint = tr("Usa USB para guardar o restaurar presets.") if self._is_wireless() else ""
        self.restore_button.setToolTip(hint)
        self.save_button.setToolTip(hint)
        self.backup_button.setEnabled(ready)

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
            self.runner.run(partial(_run, self._operation(operation)),
                            finished, self._display_error)

    def _set_enabled(self, name: str, enabled: bool) -> None:
        if self.snapshot is not None:
            slot = self.snapshot.active_slot
            self._edit(lambda transport: set_module_enabled(transport, name, enabled, slot),
                       self._display)

    def _backup_presets(self) -> None:
        dialog = QFileDialog(
            self, tr("Respaldar presets de usuario…"), "pocket-master-presets.zip", "ZIP (*.zip)",
        )
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("zip")
        if not dialog.exec():
            return
        path = Path(dialog.selectedFiles()[0])
        self.connection.setText(tr("Respaldando los presets de usuario de Pocket Master…"))
        self.runner.run(
            self._operation(lambda transport: backup_user_presets(transport, path)),
            lambda _: self.connection.setText(tr("Backup guardado en {path}", path=path)),
            self._storage_error,
        )

    def _save_active(self) -> None:
        if self.snapshot is None or not self.save_button.isEnabled():
            return
        preset = self.snapshot.presets[self.snapshot.active_slot]
        name, accepted = QInputDialog.getText(
            self, tr("Guardar preset activo…"),
            tr("Sobrescribir {slot} con el sonido actual. Nombre (1 a 10 bytes UTF-8):",
               slot=preset.label),
            text=preset.name,
        )
        if accepted:
            self._write_preset(
                preset, lambda transport: save_with_backup(transport, preset.slot, name),
            )

    def _restore_selected(self) -> None:
        preset = self._selected_preset()
        if preset is None or not self.restore_button.isEnabled():
            return
        source, _ = QFileDialog.getOpenFileName(
            self, tr("Restaurar preset…"), "", "Pocket Master (*.prst *.zip)",
        )
        if not source:
            return
        answer = QMessageBox.question(
            self, tr("Restaurar preset…"),
            tr("¿Sobrescribir el preset guardado {slot}? Se creará una copia local primero.",
               slot=preset.label),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._write_preset(
                preset, lambda transport: restore_with_backup(transport, preset.slot, Path(source)),
            )

    def _storage_error(self, message: str) -> None:
        self.connection.setText(tr("Error de Pocket Master: {reason}", reason=message))

    def _write_preset(
        self, preset: PresetName,
        operation: Callable[[MidiTransport], tuple[Snapshot, Path | None]],
    ) -> None:
        if self.runner.busy or self._is_wireless():
            return

        def finished(result: tuple[Snapshot, Path | None] | PocketMasterError) -> None:
            if isinstance(result, PocketMasterError):
                self._display_error(str(result))
                return
            snapshot, backup = result
            self._display(snapshot)
            message = tr("Preset guardado verificado en {slot}", slot=preset.label)
            if backup is not None:
                message += "\n" + tr("Backup guardado en {path}", path=backup)
            self.connection.setText(message)

        self.connection.setText(tr("Guardando preset en {slot}…", slot=preset.label))
        self.runner.run(partial(_run, self._operation(operation)), finished, self._display_error)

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

    def _ask_ai(self) -> None:
        request = self.ai_prompt.text().strip()
        snapshot = self.snapshot
        if not request or snapshot is None or not self.ask_button.isEnabled():
            return
        key = self.ai_provider.currentData()
        model = str(QSettings("ge150", "editor").value(f"ai/{key}/model", ""))
        self.ai_reply.setText(tr("Consultando al asistente…"))

        def preview(answer: Suggestion) -> None:
            if self.snapshot is not snapshot or self.runner.busy:
                self.ai_reply.setText(tr("El preset ha cambiado. Vuelve a preguntar."))
                return
            self.ai_reply.setText(answer.explanation)
            if answer.module:
                row = next(i for i, block in enumerate(snapshot.chain)
                           if block.name == answer.module)
                self.chain.setCurrentCell(row, 0)
                self._show_parameters(selected_index=answer.parameter)
                self.value.setValue(answer.value)
                self.ai_reply.setText(answer.explanation + "\n" + tr(
                    "Pulsa Aplicar en vivo para probar el cambio."))

        self.ai_runner.run(lambda: suggest(make_backend(key, model), snapshot, request),
                           preview, self.ai_reply.setText)

    def _apply_parameter(self) -> None:
        module = self._selected_module()
        param: Parameter | None = self.parameter.currentData()
        if self.snapshot is not None and module is not None and param is not None:
            slot, value = self.snapshot.active_slot, self.value.value()

            def operation(transport: MidiTransport) -> Snapshot:
                return set_parameter(transport, module.name, module.model_id, param.index,
                                     value, slot)

            self._edit(operation, self._display)

    def _clear_snapshot(self) -> None:
        self.snapshot = None
        self.active.clear()
        self.presets.clear()
        self.chain.setRowCount(0)
        self.parameter_controls.hide()
        self._update_preset_actions()

    def _display_error(self, message: str) -> None:
        self._clear_snapshot()
        self.connection.setText(tr("Pocket Master no disponible. {reason}", reason=message))

    def _display(self, result: Snapshot | PocketMasterError) -> None:
        if isinstance(result, PocketMasterError):
            self._display_error(str(result))
            return
        previous_module = self._selected_module()
        previous_param: Parameter | None = self.parameter.currentData()
        self.snapshot = result
        connection_label = (
            "Bluetooth · Firmware {version}" if self._is_wireless() else "USB · Firmware {version}"
        )
        self.connection.setText(tr(connection_label, version=result.firmware))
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
        self._update_preset_actions()

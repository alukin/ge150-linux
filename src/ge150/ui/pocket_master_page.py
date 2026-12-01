"""Preset browsing and live controls for a Sonicake Pocket Master."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ge150.i18n import tr
from ge150.model.catalog import Param
from ge150.pocket_master.alsa import open_usb, read_usb_snapshot
from ge150.pocket_master.assistant import Suggestion, suggest
from ge150.pocket_master.backups import backup_user_presets, restore_with_backup, save_with_backup
from ge150.pocket_master.bluetooth import BluetoothLink
from ge150.pocket_master.catalog import Parameter, get_model, model_choices
from ge150.pocket_master.protocol import (
    USER_PRESET_COUNT,
    MidiTransport,
    ModuleState,
    PocketMasterError,
    PresetName,
    Snapshot,
    UnsavedPreset,
    move_module,
    moved_order,
    read_snapshot,
    select_preset,
    set_model,
    set_module_enabled,
    set_parameter,
)
from ge150.services.tone_ai import available_backends, make_backend
from ge150.ui.gear_view import GearView
from ge150.ui.knob import Knob
from ge150.ui.pocket_chain import PocketChain, appearance
from ge150.ui.pocket_chat import PocketChat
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
        self.presets.itemClicked.connect(self._load_selected)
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
        self.save_button.setObjectName("saveButton")
        self.ai_button = QPushButton(tr("✦ IA"))
        self.ai_button.setObjectName("aiButton")
        self.ai_button.setCheckable(True)
        self.ai_button.setToolTip(tr("Asistente de tono con IA (Ctrl+K)"))
        shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.ai_button.toggle)
        header_bar = QFrame()
        header_bar.setObjectName("headerBar")
        header = QHBoxLayout(header_bar)
        header.addWidget(self.active, 1)
        header.addWidget(self.ai_button)
        header.addWidget(self.save_button)
        self.chain = PocketChain()
        self.chain.move_requested.connect(self._move_named_module)
        self.chain.toggled.connect(self._set_enabled)
        self.gear = GearView()
        self.gear.hide()
        self.gear_title = QLabel()
        self.gear_title.setObjectName("presetName")
        self.gear_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.parameter = QComboBox()
        self.parameter.setAccessibleName(tr("Parámetro"))
        self.value = QDoubleSpinBox()
        self.value.setAccessibleName(tr("Valor"))
        self.parameter.currentIndexChanged.connect(self._show_parameter_value)
        self.chain.selected.connect(self._show_parameters)
        self.parameter_controls = QWidget()
        self.pending: dict[tuple[str, int, int], float] = {}
        self.sending: dict[tuple[str, int, int], float] = {}
        self.knob_timer = QTimer(self)
        self.knob_timer.setSingleShot(True)
        self.knob_timer.setInterval(60)
        self.knob_timer.timeout.connect(self._send_knobs)
        self.knobs: dict[int, Knob] = {}
        self.dials = QGridLayout()
        self.value.valueChanged.connect(self._sync_knob)
        group = QVBoxLayout(self.parameter_controls)
        group.addLayout(self.dials)
        controls = QHBoxLayout()
        group.addLayout(controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(self.parameter, 1)
        controls.addWidget(self.value)
        self.parameter_controls.hide()

        right = QWidget()
        detail = QVBoxLayout(right)
        detail.setContentsMargins(0, 0, 0, 0)
        self.effect_controls = QWidget()
        effect_row = QHBoxLayout(self.effect_controls)
        self.models = QComboBox()
        self.models.setAccessibleName(tr("Modelo"))
        self.models.activated.connect(self._change_model)
        effect_row.addWidget(self.models, 1)
        self.moves = {}
        for direction, label in ((-1, "←"), (1, "→")):
            button = QPushButton(label)
            button.setToolTip(tr("Mover antes" if direction < 0 else "Mover después"))
            button.clicked.connect(partial(self._move_module, direction))
            effect_row.addWidget(button)
            self.moves[direction] = button
        self.effect_controls.hide()
        detail.addWidget(self.gear_title)
        detail.addWidget(self.effect_controls)
        detail.addWidget(self.gear, 1)
        detail.addWidget(self.parameter_controls)
        self.ai_runner = TaskRunner(self)
        self.chat = PocketChat(available_backends())
        self.chat.send.clicked.connect(self._ask_ai)
        self.chat.prompt.submitted.connect(self._ask_ai)
        self.ai_runner.busy_changed.connect(self.chat.set_busy)
        self.ai_runner.busy_changed.connect(self._update_preset_actions)
        self.ai_button.toggled.connect(self.chat.setVisible)
        self.chat.hide()
        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.addWidget(left)
        columns.addWidget(right)
        columns.addWidget(self.chat)
        columns.setSizes([260, 650, 360])
        columns.setStretchFactor(1, 1)

        layout = QVBoxLayout(self)
        layout.addWidget(header_bar)
        layout.addLayout(toolbar)
        layout.addWidget(columns, 1)
        layout.addWidget(self.chain)
        self.runner.busy_changed.connect(self._set_busy)
        self.connection_type.currentIndexChanged.connect(self._connection_changed)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        if not (self.runner.busy or self.pending or self.sending):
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
        busy = busy or bool(self.pending or self.sending)
        self.refresh_button.setEnabled(not busy)
        self.connection_type.setEnabled(not busy)
        self.presets.setEnabled(not busy)
        self.chain.setEnabled(not busy)
        self.effect_controls.setEnabled(not busy)
        self.parameter_controls.setEnabled(not self.runner.busy or bool(self.sending))
        self._update_preset_actions()

    def _selected_preset(self) -> PresetName | None:
        item = self.presets.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _update_preset_actions(self) -> None:
        preset = self._selected_preset()
        snapshot = self.snapshot
        ready = not (self.runner.busy or self.pending or self.sending) and snapshot is not None
        self.chat.send.setEnabled(ready and bool(self.chat.provider.count())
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
                elif self.snapshot is not None:
                    self._display(self.snapshot)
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
        row = self.chain.row
        if self.snapshot is None or not 0 <= row < len(self.snapshot.chain):
            return None
        return self.snapshot.chain[row]

    def _change_model(self, row: int) -> None:
        module = self._selected_module()
        target = self.models.itemData(row)
        if self.snapshot and module and target is not None and target != module.model_id:
            snapshot = self.snapshot
            self.connection.setText(tr("Cambiando el modelo de Pocket Master…"))
            self._edit(lambda transport: set_model(transport, module, target, snapshot),
                       self._live_edit_result)

    def _live_edit_result(self, result: Snapshot | PocketMasterError) -> None:
        if isinstance(result, PocketMasterError):
            # The write may have succeeded even though its reply was lost.
            # Reopen the selected transport and reconcile without repeating it.
            self.connection.setText(tr("Volviendo a leer Pocket Master…"))
            def recovered(state: Snapshot | PocketMasterError) -> None:
                self._display(state)
                if isinstance(state, Snapshot):
                    self.connection.setText(tr("Estado actualizado después del error: {reason}",
                                               reason=str(result)))
            self.runner.run(partial(_run, self._operation(read_snapshot)),
                            recovered, self._display_error)
        else:
            self._display(result)

    def _move_module(self, direction: int) -> None:
        module = self._selected_module()
        if module:
            self._move_named_module(module.name, direction)

    def _move_named_module(self, name: str, direction: int) -> None:
        snapshot = self.snapshot
        if snapshot:
            self._edit(lambda t: move_module(t, snapshot, name, direction), self._display)

    def _show_parameters(self, *_: int, selected_index: int | None = None) -> None:
        module = self._selected_module()
        model = get_model(module.name, module.model_id) if module is not None else None
        self.models.clear()
        self.effect_controls.setVisible(module is not None)
        if module and self.snapshot:
            choices = model_choices(module.name)
            for number, choice in choices.items():
                self.models.addItem(choice.name, number)
            if self.models.findData(module.model_id) < 0:
                self.models.addItem(model.name if model else hex(module.model_id), module.model_id)
            self.models.setCurrentIndex(self.models.findData(module.model_id))
            self.models.setEnabled(bool(choices))
            for direction, button in self.moves.items():
                button.setEnabled(bool(moved_order(self.snapshot.chain, module.name, direction)))
        self.gear.setVisible(module is not None)
        if module:
            self.gear.set_gear(*appearance(module))
        self.gear_title.setText(self.gear.title if module else "")
        self.gear.setToolTip(f"{module.name} · 0x{module.model_id:08X}" if module else "")
        for knob in self.knobs.values():
            self.dials.removeWidget(knob)
            knob.hide()
            knob.deleteLater()
        self.knobs.clear()
        self.parameter.blockSignals(True)
        self.parameter.clear()
        if model and module:
            for param in model.parameters:
                if not param.readable(module.parameters):
                    continue
                dial = Param(tr(param.label), "number", param.minimum, param.maximum,
                             step=param.step, decimals=int(param.step < 1), word=param.index)
                value = self.pending.get((module.name, module.model_id, param.index),
                                         module.parameters[param.index])
                value = max(param.minimum, min(param.maximum, value))
                knob = Knob(dial, dial.to_raw(value))
                knob.setAccessibleName(tr(param.label))
                knob.raw_changed.connect(self._dial_changed)
                self.knobs[param.index] = knob
                row = self.parameter.count()
                self.dials.addWidget(knob, row // 4, row % 4)
                self.parameter.addItem(tr(param.label), param)
                if param.index == selected_index:
                    self.parameter.setCurrentIndex(row)
        self.parameter.blockSignals(False)
        self._show_parameter_value()
        self.parameter_controls.setVisible(bool(self.knobs))

    def _dial_changed(self, index: int, raw: int) -> None:
        row = next(i for i in range(self.parameter.count())
                   if self.parameter.itemData(i).index == index)
        value = float(self.knobs[index].param.from_raw(raw))
        self.parameter.setCurrentIndex(row)
        self.value.setValue(value)
        self._sync_knob(value)

    def _show_parameter_value(self) -> None:
        param = self.parameter.currentData()
        module = self._selected_module()
        if param and module:
            knob = self.knobs[param.index]
            self.value.blockSignals(True)
            self.value.setDecimals(int(param.step < 1))
            self.value.setSingleStep(param.step)
            self.value.setRange(param.minimum, param.maximum)
            self.value.setValue(float(knob.param.from_raw(knob.raw)))
            self.value.blockSignals(False)

    def _sync_knob(self, value: float) -> None:
        param = self.parameter.currentData()
        if param and param.index in self.knobs:
            knob = self.knobs[param.index]
            knob.set_raw(knob.param.to_raw(value))
            module = self._selected_module()
            if module:
                key = (module.name, module.model_id, param.index)
                baseline = self.sending.get(key, module.parameters[param.index])
                if abs(value - baseline) < 1e-5:
                    self.pending.pop(key, None)
                else:
                    self.pending[key] = value
                if self.pending and not self.sending and not self.knob_timer.isActive():
                    self.knob_timer.start()
                self._set_busy(self.runner.busy)

    def _ask_ai(self) -> None:
        request = self.chat.prompt.toPlainText().strip()
        snapshot = self.snapshot
        if not request or snapshot is None or not self.chat.send.isEnabled():
            return
        key = self.chat.provider.currentData()
        model, effort = self.chat.options.selection()
        preset = snapshot.presets[snapshot.active_slot]
        request = self.chat.begin(request, preset.slot + 1, preset.name)

        def generate() -> Suggestion:
            backend = make_backend(key, model)
            backend.effort = effort
            return suggest(backend, snapshot, request)

        def preview(answer: Suggestion) -> None:
            if self.snapshot is not snapshot or self.runner.busy:
                self.chat.reply(tr("El preset ha cambiado. Vuelve a preguntar."))
                return
            message = answer.explanation
            if answer.model_change or answer.move:
                details = []
                if answer.model_change:
                    name, number = answer.model_change
                    details.append(f"{name} → {model_choices(name)[number].name}")
                if answer.move:
                    order = moved_order(snapshot.chain, *answer.move)
                    details.append(" → ".join(m for m in order if m != "Clone"))
                self.chat.reply(message + "\n" + "\n".join(details))
                if QMessageBox.question(self, tr("Aplicar en vivo"), "\n".join(details)
                                        ) == QMessageBox.StandardButton.Yes:
                    def apply(transport: MidiTransport) -> Snapshot:
                        result = snapshot
                        if answer.model_change:
                            name, number = answer.model_change
                            block = next(m for m in result.chain if m.name == name)
                            result = set_model(transport, block, number, result)
                        if answer.move:
                            result = move_module(transport, result, *answer.move)
                        return result
                    self._edit(apply, self._live_edit_result)
                return
            if answer.module:
                row = next(i for i, block in enumerate(snapshot.chain)
                           if block.name == answer.module)
                block = snapshot.chain[row]
                model_info = get_model(block.name, block.model_id)
                param = next(p for p in model_info.parameters if p.index == answer.parameter)
                change = f"{block.name} · {param.label} → {answer.value}"
                if QMessageBox.question(self, tr("Aplicar en vivo"), message + "\n" + change
                                        ) == QMessageBox.StandardButton.Yes:
                    self.chain.select(row)
                    self._show_parameters(selected_index=answer.parameter)
                    self.value.setValue(answer.value)
            self.chat.reply(message)

        self.ai_runner.run(generate, preview, self.chat.reply)

    def _send_knobs(self) -> None:
        snapshot = self.snapshot
        if snapshot is None or not self.pending or self.runner.busy:
            return
        self.sending, self.pending = self.pending, {}
        changes = list(self.sending.items())

        def operation(transport: MidiTransport) -> Snapshot:
            result = snapshot
            for (name, model, index), value in changes:
                result = set_parameter(transport, name, model, index, value, result)
            return result

        def finished(result: Snapshot | PocketMasterError) -> None:
            self.sending.clear()
            if isinstance(result, PocketMasterError):
                self.pending.clear()
                self._live_edit_result(result)
                return
            if [(b.name, b.model_id) for b in snapshot.chain] != [
                (b.name, b.model_id) for b in result.chain
            ]:
                self._display(result)
            self.snapshot = result
            module = self._selected_module()
            if module:
                self.gear.set_gear(*appearance(module))
            for tile, block in zip(self.chain.tiles, result.chain, strict=True):
                tile.view.set_gear(*appearance(block))
            if self.pending:
                self.knob_timer.start()
            self._set_busy(False)

        self._edit(operation, finished)

    def _clear_snapshot(self) -> None:
        self.pending.clear()
        self.snapshot = None
        self.active.clear()
        self.presets.clear()
        self.chain.display(())
        self.chat.context.setText("Pocket Master")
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
        if self.snapshot is None or self.snapshot.active_slot != result.active_slot:
            self.pending.clear()
        else:
            self.pending = {
                (block.name, block.model_id, index): value
                for block in result.chain for index, actual in enumerate(block.parameters)
                if (value := self.pending.get((block.name, block.model_id, index))) is not None
                and abs(actual - value) > 1e-5
            }
        self.snapshot = result
        connection_label = (
            "Bluetooth · Firmware {version}" if self._is_wireless() else "USB · Firmware {version}"
        )
        self.connection.setText(tr(connection_label, version=result.firmware))
        preset = result.presets[result.active_slot]
        self.chat.context.setText(f"{preset.label}  {preset.name}")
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
        selected_row = next((i for i, block in enumerate(result.chain)
                             if previous_module and block.name == previous_module.name), 0)
        self.chain.display(result.chain, selected_row)
        self._show_parameters(selected_index=previous_param.index if previous_param else None)

    def _filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.presets.count()):
            item = self.presets.item(row)
            heading = item.flags() == Qt.ItemFlag.NoItemFlags
            item.setHidden(bool(query) and (heading or query not in item.text().casefold()))
        self._update_preset_actions()

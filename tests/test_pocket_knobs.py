import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from ge150.pocket_master.protocol import ModuleState, PresetName, Snapshot
from ge150.ui.pocket_master_page import PocketMasterPage


def test_turning_another_knob_preserves_both_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("ge150.ui.pocket_master_page.available_backends", lambda: [])
    page = PocketMasterPage()
    block = ModuleState("FX1", True, 0, (10.0, 20.0) + (0.0,) * 6)
    page._display(Snapshot("2.2", (PresetName(0, "Test"),), 0, (block,)))
    page.knobs[0].setValue(11)
    page.knobs[1].setValue(21)
    page.chain.select(0)
    assert [knob.raw for knob in page.knobs.values()] == [11, 21]
    page.knobs[0].setValue(10)
    assert page.pending == {("FX1", 0, 1): 21}
    page.close()
    app.processEvents()


def test_model_timeout_recovers_without_freezing_or_replaying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext
    from dataclasses import replace
    from time import monotonic, sleep
    from unittest.mock import Mock

    from PySide6.QtCore import QTimer

    from ge150.pocket_master.protocol import ReadTimeout
    from ge150.ui import pocket_master_page as ui

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ui, "available_backends", lambda: [])
    monkeypatch.setattr(ui, "open_usb", lambda: nullcontext(None))
    page = PocketMasterPage()
    comp = ModuleState("FX2", True, 1, (20.0,) * 8)
    before = Snapshot("2.2", (PresetName(0, "Test"),), 0, (comp,))
    flanger = replace(comp, model_id=0x04000011, parameters=(40, 1, 20, 30, 0, 0, 0, 0))
    after = replace(before, chain=(flanger,))
    def timeout(*args: object) -> None:
        sleep(0.1)
        raise ReadTimeout("missing reply")
    write = Mock(side_effect=timeout)
    monkeypatch.setattr(ui, "set_model", write)
    monkeypatch.setattr(ui, "read_snapshot", lambda _: after)
    page._display(before)
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(page.runner.busy))
    page.models.activated.emit(page.models.findText("Flanger"))
    deadline = monotonic() + 3
    while page.runner.busy and monotonic() < deadline:
        app.processEvents()
        sleep(0.005)
    assert ticks == [True]
    assert not page.runner.busy and page.refresh_button.isEnabled()
    assert page.snapshot == after and page.models.currentText() == "Flanger"
    assert page.models.isEnabled() and page.knobs
    write.assert_called_once()
    page.close()

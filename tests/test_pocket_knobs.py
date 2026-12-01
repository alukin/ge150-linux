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

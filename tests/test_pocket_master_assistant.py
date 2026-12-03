from unittest.mock import Mock

import pytest

from ge150.pocket_master.assistant import suggest
from ge150.pocket_master.protocol import ModuleState, Snapshot
from ge150.services.tone_ai import ToneAIError


@pytest.mark.parametrize(("control", "value"), [
    ("NR/Threshold", 101), ("NR/Threshold", True), ("AMP/Gain", 5),
])
def test_invalid_provider_suggestions_are_rejected(control: str, value: int) -> None:
    snapshot = Snapshot("2.2.1", (), 0, (ModuleState("NR", True, 27, (5.0,)),))
    backend = Mock()
    backend.run.return_value = {"explanation": "Try this", "control": control, "value": value}
    with pytest.raises(ToneAIError):
        suggest(backend, snapshot, "Reduce idle noise")


def test_assistant_can_propose_fx2_model_and_order_together() -> None:
    from ge150.pocket_master.protocol import MODULE_NAMES, moved_order

    blocks = tuple(ModuleState(name, True, 0) for name in MODULE_NAMES)
    snapshot = Snapshot("2.2.1", (), 0, blocks)
    backend = Mock()
    backend.run.return_value = {"explanation": "Flanger before the amp", "control": "",
                                "value": 0, "model": "FX2/Flanger", "move": "FX2 before AMP"}
    answer = suggest(backend, snapshot, "Put a flanger before the amp")
    assert answer.model_change == ("FX2", 0x04000011)
    assert answer.move and moved_order(blocks, *answer.move).index("FX2") == 2
    backend.run.return_value["move"] = "AMP before NR"
    with pytest.raises(ToneAIError):
        suggest(backend, snapshot, "Move the amp to the front")


def test_ordered_model_controls_and_moves() -> None:
    from ge150.pocket_master.protocol import MODULE_NAMES

    blocks = tuple(ModuleState(name, False, 0) for name in MODULE_NAMES)
    snapshot = Snapshot("2.2.1", (), 0, blocks)
    backend = Mock()
    ops = [{"kind": "model", "module": "FX1", "value": "Touch Wah"},
           {"kind": "control", "module": "FX1", "control": "Q", "value": 68},
           {"kind": "enabled", "module": "FX1", "value": True},
           {"kind": "before", "module": "FX2", "value": "DRV"},
           {"kind": "before", "module": "DLY", "value": "FX2"}]
    backend.run.return_value = {"explanation": "Funk", "operations": ops}
    answer = suggest(backend, snapshot, "Funk")
    assert "new model default → 68" in answer.steps[1].preview
    assert answer.steps[-1].order == ("NR", "FX1", "DLY", "FX2", "DRV", "AMP", "IR",
                                       "EQ", "RVB", "Clone")
    ops[1]["control"] = "Sustain"
    with pytest.raises(ToneAIError, match="Unavailable control"):
        suggest(backend, snapshot, "Funk")


def test_failed_pocket_write_reconciles_without_replaying(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    from ge150.pocket_master import plan, protocol
    from ge150.services.edit_plan import Operation

    gate = ModuleState("NR", True, 27, (5.0,) * 8)
    original = Snapshot("2.2.1", (), 0, (gate,))
    actual = replace(original, chain=(replace(gate, enabled=False),))
    reads = Mock(side_effect=[original, actual])
    monkeypatch.setattr(protocol, "read_snapshot", reads)
    toggle = Mock(side_effect=protocol.ReadTimeout("lost reply"))
    monkeypatch.setattr(protocol, "set_module_enabled", toggle)
    control = Mock()
    monkeypatch.setattr(protocol, "set_parameter", control)
    steps = plan.plan(original, (Operation("enabled", "NR", False),
                                 Operation("control", "NR", 30, "Threshold")))
    with pytest.raises(protocol.PocketMasterError, match="verified on pedal") as error:
        plan.apply(Mock(), original, steps)
    assert "Unattempted: NR Noise Gate · Threshold" in str(error.value)
    toggle.assert_called_once()
    control.assert_not_called()

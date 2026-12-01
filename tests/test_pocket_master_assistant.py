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

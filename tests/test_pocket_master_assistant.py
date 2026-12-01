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

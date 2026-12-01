"""Pocket Master signal chain using the editor's illustrated module tiles."""

from math import isfinite

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QWidget

from ge150.i18n import tr
from ge150.model.gear import Gear
from ge150.pocket_master.catalog import get_model
from ge150.pocket_master.protocol import ModuleState
from ge150.ui.chain_view import ModuleTile
from ge150.ui.gear_art import KnobState

_APPEARANCE = {
    "NR": ("micro", "#535c67"), "FX1": ("boss", "#318281"), "FX2": ("boss", "#725ca3"),
    "DRV": ("stomp", "#47855a"), "AMP": ("head", "#392f29"), "IR": ("cab", "#514741"),
    "EQ": ("eq", "#86734f"), "DLY": ("bigbox", "#518599"), "RVB": ("stomp", "#66548f"),
    "Clone": ("head", "#4a4e5b"),
}


def appearance(block: ModuleState) -> tuple[Gear, str, list[KnobState], bool]:
    model = get_model(block.name, block.model_id)
    title = model.name if model else block.name
    kind, body = _APPEARANCE.get(block.name, ("micro", "#54585d"))
    knobs = [
        KnobState(p.label, (v - p.minimum) / (p.maximum - p.minimum), f"{v:g}")
        for p in (model.parameters if model else ())
        if p.index < len(block.parameters) and isfinite(v := block.parameters[p.index])
    ]
    gear = Gear(f"pocket-{block.name}-{block.model_id:08x}", title, kind, body)
    return gear, title, knobs, block.enabled


class PocketChain(QScrollArea):
    selected = Signal(int)
    toggled = Signal(str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName(tr("Cadena de efectos"))
        self.setWidgetResizable(True)
        self.setFixedHeight(155)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self.strip = QHBoxLayout(body)
        self.strip.setContentsMargins(4, 4, 4, 4)
        self.setWidget(body)
        self.tiles: list[ModuleTile] = []
        self.row = -1

    def display(self, blocks: tuple[ModuleState, ...], row: int = 0) -> None:
        names = [b.name for b in blocks]
        if names != [t.name.text() for t in self.tiles]:
            for tile in self.tiles:
                self.strip.removeWidget(tile)
                tile.hide()
                tile.deleteLater()
            self.tiles.clear()
            for index, name in enumerate(names):
                tile = ModuleTile(index, label=name)
                tile.clicked.connect(self.select)
                tile.toggled.connect(lambda i, on: self.toggled.emit(self.tiles[i].name.text(), on))
                tile.power.setEnabled(name != "Clone")
                self.tiles.append(tile)
                self.strip.addWidget(tile)
        for tile, block in zip(self.tiles, blocks, strict=True):
            gear, title, knobs, on = appearance(block)
            tile.view.set_gear(gear, title, knobs, on)
            tile.set_state(on, title)
        self.select(row if blocks else -1)

    def select(self, row: int) -> None:
        self.row = row
        for i, tile in enumerate(self.tiles):
            tile.set_selected(i == row)
        if row >= 0:
            self.ensureWidgetVisible(self.tiles[row])
        self.selected.emit(row)

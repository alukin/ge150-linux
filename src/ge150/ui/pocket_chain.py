"""Pocket Master signal chain using the editor's illustrated module tiles."""


from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QScrollArea, QWidget

from ge150.i18n import tr
from ge150.model.gear import Gear
from ge150.pocket_master.catalog import get_model
from ge150.pocket_master.protocol import ModuleState, drop_distance, moved_order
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
        KnobState(p.label, (block.parameters[p.index] - p.minimum) / (p.maximum - p.minimum),
                  f"{block.parameters[p.index]:g}")
        for p in (model.parameters if model else ())
        if p.readable(block.parameters)
    ]
    gear = Gear(f"pocket-{block.name}-{block.model_id:08x}", title, kind, body)
    return gear, title, knobs, block.enabled


class _ChainTile(ModuleTile):
    def __init__(self, index: int, label: str, chain: "PocketChain") -> None:
        super().__init__(index, label=label)
        self.chain = chain
        self.origin: QPoint | None = None
        self.dragging = False
        self.marked: ModuleTile | None = None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.origin = None
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
        super().mousePressEvent(event)
        if self.origin is not None:
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.origin is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return super().mouseMoveEvent(event)
        if not self.dragging:
            distance = (event.position().toPoint() - self.origin).manhattanLength()
            if distance < QApplication.startDragDistance() or not any(
                moved_order(self.chain.blocks, self.name.text(), d) for d in (-1, 1)
            ):
                return
            self.dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._mark(event.globalPosition().toPoint())
        event.accept()

    def _destination(self, global_pos: QPoint) -> tuple[ModuleTile | None, bool]:
        for tile in self.chain.tiles:
            pos = tile.mapFromGlobal(global_pos)
            if tile.rect().contains(pos) and self.chain.viewport().rect().contains(
                self.chain.viewport().mapFromGlobal(global_pos)
            ):
                return tile, pos.x() >= tile.width() / 2
        return None, False

    def _mark(self, pos: QPoint) -> None:
        tile, after = self._destination(pos)
        if self.marked:
            self.marked.setStyleSheet("")
            self.marked = None
        if tile and drop_distance(self.chain.blocks, self.name.text(), tile.name.text(), after):
            side = "right" if after else "left"
            tile.setStyleSheet(f"QFrame#moduleTile {{ border-{side}: 3px solid #ff8a1f; }}")
            self.marked = tile

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.origin = None
        if self.dragging:
            self.dragging = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if self.marked:
                self.marked.setStyleSheet("")
                self.marked = None
            tile, after = self._destination(event.globalPosition().toPoint())
            if tile:
                distance = drop_distance(
                    self.chain.blocks, self.name.text(), tile.name.text(), after)
                if distance:
                    self.chain.move_requested.emit(self.name.text(), distance)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class PocketChain(QScrollArea):
    move_requested = Signal(str, int)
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
        self.blocks: tuple[ModuleState, ...] = ()

    def display(self, blocks: tuple[ModuleState, ...], row: int = 0) -> None:
        self.blocks = blocks
        names = [b.name for b in blocks]
        if names != [t.name.text() for t in self.tiles]:
            for tile in self.tiles:
                self.strip.removeWidget(tile)
                tile.hide()
                tile.deleteLater()
            self.tiles.clear()
            for index, name in enumerate(names):
                tile = _ChainTile(index, name, self)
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

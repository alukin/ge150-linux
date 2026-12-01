"""Pocket Master's assistant panel, sharing the editor's chat and model controls."""

import html
import time

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ge150.i18n import tr
from ge150.services.chat_history import Chat, ChatEntry, ChatStore, new_id, title_for
from ge150.services.tone_ai import BACKENDS
from ge150.ui import markdown
from ge150.ui.ai_chat import AI, USER, ChatPrompt
from ge150.ui.ai_options import AgentOptions
from ge150.ui.chat_history import ChatHistory
from ge150.ui.icons import icon
from ge150.ui.theme import MUTED as MUTED_ICON
from ge150.ui.working import WorkingIndicator


class PocketChat(QWidget):
    def __init__(self, providers: list[str]) -> None:
        super().__init__()
        self.store = ChatStore()
        self.entry: ChatEntry | None = None
        self.blocks: list[str] = []
        self.provider = QComboBox()
        for key in providers:
            self.provider.addItem(BACKENDS[key].name, key)
        self.new = QPushButton(tr("Nueva"))
        self.new.clicked.connect(self.reset)
        self.history_button = QToolButton()
        self.history_button.setObjectName("iconButton")
        self.history_button.setIcon(icon("history", MUTED_ICON, 16))
        self.history_button.setToolTip(tr("Historial de conversaciones"))
        self.history_button.setCheckable(True)
        top = QHBoxLayout()
        top.addWidget(self.provider, 1)
        top.addWidget(self.history_button)
        top.addWidget(self.new)
        self.transcript = QTextBrowser()
        self.transcript.setObjectName("aiChat")
        self.transcript.document().setDefaultStyleSheet(markdown.STYLE)
        self.working = WorkingIndicator()
        self.composer = QFrame()
        self.composer.setObjectName("composer")
        box = QVBoxLayout(self.composer)
        self.context = QLabel("Pocket Master")
        self.context.setObjectName("contextChip")
        box.addWidget(self.context)
        self.prompt = ChatPrompt()
        self.prompt.setObjectName("aiPrompt")
        self.prompt.setFixedHeight(64)
        self.prompt.setPlaceholderText(tr("Describe el sonido…  (Enter envía, Shift+Enter salto)"))
        box.addWidget(self.prompt)
        self.options = AgentOptions()
        self.provider.currentIndexChanged.connect(
            lambda: self.options.set_provider(self.provider.currentData()))
        self.options.set_provider(self.provider.currentData() or "")
        self.send = QToolButton()
        self.send.setObjectName("sendButton")
        self.send.setIcon(icon("arrow-up", "#1b1205", 16))
        self.send.setToolTip(tr("Enviar (Enter)"))
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.options)
        toolbar.addStretch()
        toolbar.addWidget(self.send)
        box.addLayout(toolbar)
        conversation = QWidget()
        page = QVBoxLayout(conversation)
        page.addWidget(self.transcript, 1)
        page.addWidget(self.working)
        page.addWidget(self.composer)
        self.pages = QStackedWidget()
        self.pages.addWidget(conversation)
        self.history = ChatHistory(self.store, "pocket-master")
        self.pages.addWidget(self.history)
        self.history.opened.connect(self.open_chat)
        self.history.closed.connect(lambda: self.history_button.setChecked(False))
        self.history.deleted.connect(self._deleted)
        self.history_button.toggled.connect(self.show_history)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.pages)
        self.reset()

    def reset(self) -> None:
        self.entry = None
        self.blocks.clear()
        self.transcript.clear()
        self.prompt.clear()
        self.history_button.setChecked(False)
        if self.provider.count():
            self.transcript.setPlainText(tr("Pregunta sobre el sonido de este preset…"))
        else:
            self.transcript.setPlainText(tr("Instala Codex o Claude Code para usar el asistente."))

    def _deleted(self, chat_id: str) -> None:
        if self.entry and self.entry.id == chat_id:
            self.entry = None

    def show_history(self, show: bool) -> None:
        if show:
            self.history.current = self.entry.id if self.entry else ""
            self.history.reload()
        self.pages.setCurrentIndex(int(show))

    def open_chat(self, chat_id: str) -> None:
        chat = self.store.load(chat_id)
        if chat and chat.entry.scope == "pocket-master":
            self.entry, self.blocks = chat.entry, chat.blocks
            self.transcript.setHtml("".join(self.blocks))
            index = self.provider.findData(chat.entry.provider)
            if index >= 0:
                self.provider.setCurrentIndex(index)
            self.history_button.setChecked(False)

    def begin(self, request: str, slot: int, name: str) -> str:
        history = self.transcript.toPlainText() if self.blocks else ""
        if self.entry is None:
            self.entry = ChatEntry(new_id(), "pocket-master", title_for(request),
                                   self.provider.currentData(), time.time(), 0, slot, name)
        self._bubble(tr("Tú"), html.escape(request), USER)
        self.prompt.clear()
        return f"{history}\n\n{request}" if history else request

    def reply(self, message: str) -> None:
        self._bubble(self.provider.currentText(), markdown.to_html(message), AI)
        if self.entry:
            try:
                self.store.save(Chat(self.entry, self.blocks))
            except (OSError, ValueError) as exc:
                self.transcript.append(html.escape(str(exc)))

    def _bubble(self, name: str, body: str, colour: str) -> None:
        self.blocks.append(f"<p><b style='color:{colour}'>{html.escape(name)}</b></p>{body}")
        self.transcript.setHtml("".join(self.blocks))
        bar = self.transcript.verticalScrollBar()
        bar.setValue(bar.maximum())

    def set_busy(self, busy: bool) -> None:
        for control in (self.provider, self.options, self.new, self.history_button):
            control.setEnabled(not busy)
        self.prompt.setReadOnly(busy)
        if busy:
            self.working.start(tr("Consultando al asistente…"))
        else:
            self.working.stop()

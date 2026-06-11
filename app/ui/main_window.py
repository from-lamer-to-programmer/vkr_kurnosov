from __future__ import annotations

import asyncio
from typing import Any

from app.core.classifier import RISK_INTENTS
from app.core.database import Database
from app.core.models import AnalysisResult, HandlingMode, Intent, KnowledgeItem
from app.core.service import AssistantService
from app.core.telegram_client import TelegramGateway, TelegramSettings


try:
    from PySide6.QtCore import QEvent, Qt, QTimer
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (
        QApplication,
        QAbstractItemView,
        QDialog,
        QFormLayout,
        QFrame,
        QGraphicsDropShadowEffect,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QPlainTextEdit,
        QProgressBar,
        QScrollArea,
        QSpinBox,
        QSplitter,
        QTabWidget,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except Exception:  # pragma: no cover - allows importing service tests without PySide6.
    QApplication = None
    QEvent = None
    Qt = None
    QColor = None
    QDialog = object
    QGraphicsDropShadowEffect = object
    QWidget = object
    QMainWindow = object


MODE_TITLES = {
    HandlingMode.AUTO_REPLY: "Автоответ",
    HandlingMode.OPERATOR_HINT: "Подсказка",
    HandlingMode.MANUAL_REVIEW: "Ручная обработка",
}

INTENT_TITLES = {
    Intent.PRICE: "Стоимость",
    Intent.DEADLINE: "Сроки",
    Intent.PHOTOS: "Фотографии",
    Intent.ORDER_PROCESS: "Оформление",
    Intent.PAYMENT: "Оплата",
    Intent.PERSONALIZATION: "Персонализация",
    Intent.STATUS: "Статус",
    Intent.COMPLAINT: "Жалоба",
    Intent.DISCOUNT: "Скидка",
    Intent.URGENT: "Срочно",
    Intent.CUSTOM_REQUEST: "Нестандартно",
    Intent.UNKNOWN: "Неизвестно",
}


class AddKnowledgeDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, item: KnowledgeItem | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Редактировать инструкцию" if item else "Добавить инструкцию")
        self.resize(560, 360)

        self.title_input = QLineEdit(item.title if item else "")
        self.category_input = QLineEdit(item.category if item else "")
        self.text_input = QPlainTextEdit(item.text if item else "")
        self.text_input.setMinimumHeight(170)

        save_button = QPushButton("Сохранить")
        cancel_button = QPushButton("Отмена")
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel_button)
        buttons.addWidget(save_button)

        layout = QFormLayout(self)
        layout.addRow("Название", self.title_input)
        layout.addRow("Категория", self.category_input)
        layout.addRow("Текст инструкции", self.text_input)
        layout.addRow(buttons)

    def values(self) -> tuple[str, str, str]:
        return (
            self.title_input.text().strip(),
            self.category_input.text().strip() or "custom",
            self.text_input.toPlainText().strip(),
        )


class MainWindow(QMainWindow):
    def __init__(self, database: Database) -> None:
        super().__init__()
        self.database = database
        self.service = AssistantService(database)
        self.current_dialog_id: int | None = None
        self.last_answer = ""
        self.last_result: AnalysisResult | None = None
        self.telegram_poll_in_progress = False
        self.telegram_poll_timer = QTimer(self)
        self.telegram_poll_timer.setInterval(12000)
        self.telegram_poll_timer.timeout.connect(self._poll_telegram_updates)
        self.model_warmup_timer = QTimer(self)
        self.model_warmup_timer.setInterval(1200)
        self.model_warmup_timer.timeout.connect(self._refresh_model_warmup_status)
        self.compact_layout = self._detect_compact_layout()

        self.setWindowTitle("Интеллектуальный помощник для персонализированных журналов")
        self._apply_initial_window_size()

        self.dialogs_list = QListWidget()
        self.dialogs_list.setObjectName("dialogsList")
        self.dialogs_list.setSpacing(8)
        self.dialog_search_input = QLineEdit()
        self.dialog_search_input.setPlaceholderText("Поиск по клиентам и сообщениям")
        self.dialog_search_input.setClearButtonEnabled(True)
        self.dialogs_hint_label = QLabel("Можно держать рядом реальные Telegram-чаты и демо-диалоги для показа на защите.")
        self.dialogs_hint_label.setObjectName("muted")
        self.dialogs_hint_label.setWordWrap(True)

        self.messages_area = QScrollArea()
        self.messages_area.setWidgetResizable(True)
        self.messages_area.setObjectName("messagesArea")
        self.messages_container = QWidget()
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setContentsMargins(14, 14, 14, 14)
        self.messages_layout.setSpacing(10)
        self.messages_area.setWidget(self.messages_container)

        self.context_area = QScrollArea()
        self.context_area.setWidgetResizable(True)
        self.context_area.setObjectName("contextArea")
        self.context_container = QWidget()
        self.context_layout = QVBoxLayout(self.context_container)
        self.context_layout.setContentsMargins(8, 8, 8, 8)
        self.context_layout.setSpacing(8)
        self.context_area.setWidget(self.context_container)

        self.answer_edit = QPlainTextEdit()
        self.answer_edit.setObjectName("answerEditor")
        self.answer_edit.setReadOnly(True)
        self.answer_edit.installEventFilter(self)
        self.answer_edit.viewport().installEventFilter(self)
        self.answer_edit.setToolTip("После генерации кликните по тексту, чтобы сразу отредактировать ответ.")
        self.answer_edit.setPlaceholderText("Здесь появится предложенный ответ или подсказка оператору")
        self.answer_edit.setMinimumHeight(105 if self.compact_layout else 150)
        self.answer_feedback_input = QPlainTextEdit()
        self.answer_feedback_input.setObjectName("feedbackInput")
        self.answer_feedback_input.setPlaceholderText(
            "Что исправить? Например: короче, мягче, без обещаний по срокам, подробнее про фото."
        )
        self.answer_feedback_input.setMinimumHeight(60 if self.compact_layout else 84)
        self.answer_note_label = QLabel("Сгенерируйте ответ, затем при необходимости уточните тон, длину или ограничения.")
        self.answer_note_label.setObjectName("muted")
        self.answer_note_label.setWordWrap(True)

        self.selected_client_label = QLabel("Выберите диалог")
        self.selected_client_label.setObjectName("clientTitle")
        self.selected_source_badge = QLabel("Источник: -")
        self.selected_count_badge = QLabel("Сообщений: -")
        self.selected_meta_label = QLabel("История и решения появятся после выбора клиента")
        self.selected_meta_label.setObjectName("muted")
        self.selected_meta_label.setWordWrap(True)

        self.intent_badge = QLabel("Категория: -")
        self.mode_badge = QLabel("Режим: -")
        self.confidence_badge = QLabel("Уверенность: -")
        self.reason_label = QLabel("Причины: -")
        self.reason_label.setWordWrap(True)
        self.confidence_meter = QProgressBar()
        self.confidence_meter.setRange(0, 100)
        self.confidence_meter.setValue(0)
        self.confidence_meter.setFormat("0%")

        self.mode_status = QLabel("Решение: не рассчитано")
        self.model_status = QLabel()
        self.telegram_status = QLabel()
        self.kb_status = QLabel()

        self.generate_button = QPushButton("Сгенерировать ответ")
        self.generate_button.setToolTip("Найти инструкции, определить режим обработки и подготовить ответ")
        self.regenerate_button = QPushButton("Перегенерировать")
        self.regenerate_button.setToolTip("Переписать ответ с учетом замечаний оператора и тех же инструкций")
        self.clear_feedback_button = QPushButton("Сбросить замечания")
        self.clear_feedback_button.setToolTip("Очистить поле замечаний к ответу")
        self.send_button = QPushButton("Отправить")
        self.send_button.setToolTip("Сохранить ответ в истории или отправить его в Telegram-диалог")
        self.sync_telegram_button = QPushButton("Загрузить Telegram")
        self.sync_telegram_button.setToolTip("Подключиться через Telethon и загрузить последние входящие сообщения")
        self.simulate_client_button = QPushButton("Клиент написал")
        self.simulate_client_button.setToolTip("Добавить следующее входящее сообщение в выбранный демо-диалог")
        self.reset_demo_button = QPushButton("Сбросить демо")
        self.reset_demo_button.setToolTip("Вернуть демо-диалоги к исходному состоянию для показа офлайн")
        self.add_instruction_button = QPushButton("Добавить инструкцию")
        self.edit_instruction_button = QPushButton("Изменить")
        self.delete_instruction_button = QPushButton("Удалить")
        self.rebuild_button = QPushButton("Перестроить индекс")

        self.kb_search_input = QLineEdit()
        self.kb_search_input.setPlaceholderText("Поиск по названию, категории или тексту инструкции")
        self.kb_search_input.setClearButtonEnabled(True)
        self.kb_table = QTableWidget(0, 4)
        self.kb_table.setHorizontalHeaderLabels(["ID", "Название", "Категория", "Инструкция"])
        self.kb_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.kb_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.kb_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.kb_table.setAlternatingRowColors(False)
        self.kb_table.verticalHeader().setVisible(False)
        self.kb_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.kb_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.kb_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.kb_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)

        self.api_url_input = QLineEdit(self.database.get_setting("ollama_api_url", "http://localhost:11434/api/chat"))
        self.model_input = QLineEdit(self.database.get_setting("ollama_model", "qwen3:8b"))
        self.threshold_input = QLineEdit(self.database.get_setting("confidence_threshold", "0.45"))
        self.delay_input = QSpinBox()
        self.delay_input.setRange(0, 3600)
        self.delay_input.setValue(int(self.database.get_setting("auto_reply_delay_seconds", "300")))
        self.tg_api_id = QLineEdit(self.database.get_setting("telegram_api_id", ""))
        self.tg_api_hash = QLineEdit(self.database.get_setting("telegram_api_hash", ""))
        self.tg_phone = QLineEdit(self.database.get_setting("telegram_phone", ""))

        self._apply_style()
        self._build_ui()
        self._apply_visual_effects()
        self._prune_non_telegram_dialogs_if_needed()
        self._connect_signals()
        self._load_dialogs()
        self._load_knowledge()
        self._load_messages()
        self._render_context_results([])
        self._update_status_bar()
        self._configure_telegram_polling()
        QTimer.singleShot(150, self._start_model_warmup)

    def eventFilter(self, watched: object, event: Any) -> bool:
        if (
            QEvent is not None
            and (watched is self.answer_edit or watched is self.answer_edit.viewport())
            and event.type() == QEvent.Type.MouseButtonPress
            and self.answer_edit.isReadOnly()
            and self.answer_edit.toPlainText().strip()
        ):
            self._edit_answer()
            return False
        return super().eventFilter(watched, event)

    @staticmethod
    def _detect_compact_layout() -> bool:
        if QApplication is None:
            return False
        screen = QApplication.primaryScreen()
        if screen is None:
            return False
        available = screen.availableGeometry()
        return available.width() <= 1400 or available.height() <= 820

    def _apply_initial_window_size(self) -> None:
        screen = QApplication.primaryScreen() if QApplication is not None else None
        if screen is None:
            self.resize(1120 if self.compact_layout else 1320, 700 if self.compact_layout else 820)
            return
        available = screen.availableGeometry()
        if self.compact_layout:
            width = min(1180, max(900, available.width() - 36))
            height = min(720, max(540, available.height() - 64))
            self.setMinimumSize(860, 500)
        else:
            width = min(1320, max(1180, available.width() - 120))
            height = min(820, max(720, available.height() - 120))
            self.setMinimumSize(1080, 680)
        self.resize(width, height)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background: #101114;
                color: #f2eee8;
                font-family: Segoe UI, Arial, sans-serif;
                font-size: 13px;
            }
            QToolTip {
                background: #17191f;
                color: #f2eee8;
                border: 1px solid #343b46;
                padding: 6px 8px;
                border-radius: 5px;
            }
            QLabel {
                background: transparent;
                border: none;
            }
            QLabel#sectionTitle,
            QLabel#appTitle,
            QLabel#clientTitle,
            QLabel#muted,
            QLabel#dialogNameDemo,
            QLabel#dialogNameTelegram,
            QLabel#dialogNameRisk,
            QLabel#dialogTime,
            QLabel#messageAuthorClient,
            QLabel#messageAuthorOperator,
            QLabel#messageText,
            QLabel#messageTime {
                background: transparent;
                border: none;
            }
            QTabWidget::pane {
                border: 0;
            }
            QTabBar::tab {
                background: transparent;
                padding: 10px 16px;
                margin-right: 4px;
                border-radius: 8px;
                color: #9ca3af;
            }
            QTabBar::tab:selected {
                background: #1d2027;
                color: #f2eee8;
                border: 1px solid #e58b6f;
            }
            QFrame#topBar, QFrame#panel, QGroupBox {
                background: #17191f;
                border: 1px solid #252b34;
                border-radius: 8px;
            }
            QFrame#topBar {
                background: #17191f;
                border: 1px solid #343b46;
            }
            QFrame#selectedDialogBar {
                background: #17191f;
                border: 1px solid #252b34;
                border-radius: 8px;
            }
            QFrame#answerSummary, QFrame#feedbackPanel {
                background: #17191f;
                border: 1px solid #252b34;
                border-radius: 8px;
            }
            QFrame#contextCard {
                background: #1d2027;
                border: 1px solid #2c333d;
            }
            QGroupBox {
                margin-top: 14px;
                padding: 18px 12px 12px 12px;
                font-weight: 600;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
                color: #e58b6f;
            }
            QListWidget, QTableWidget, QPlainTextEdit, QScrollArea {
                background: #111317;
                border: 1px solid #252b34;
                border-radius: 8px;
            }
            QScrollArea#messagesArea {
                background: #101114;
                border: 1px solid #252b34;
            }
            QScrollArea#panelScroll {
                background: transparent;
                border: none;
            }
            QTableWidget {
                color: #f2eee8;
                background: #111317;
                alternate-background-color: #111317;
                gridline-color: #252b34;
                selection-background-color: #252b34;
                selection-color: #f2eee8;
            }
            QListWidget#dialogsList {
                padding: 8px;
                background: #111317;
                border: 1px solid #252b34;
            }
            QListWidget::item:selected {
                background: transparent;
            }
            QListWidget::item:hover {
                background: transparent;
            }
            QListWidget::item {
                border: 0;
                padding: 0;
                margin: 0;
            }
            QLineEdit, QSpinBox {
                background: #151820;
                border: 1px solid #2c333d;
                border-radius: 8px;
                padding: 8px 10px;
                color: #f2eee8;
                selection-background-color: #33434b;
            }
            QPlainTextEdit#feedbackInput {
                background: #151820;
            }
            QPlainTextEdit#answerEditor {
                background: #111317;
                border: 1px solid #343b46;
            }
            QLineEdit:focus, QPlainTextEdit:focus {
                border: 1px solid #e58b6f;
                background: #151820;
            }
            QPushButton {
                background: #1d2027;
                color: #f2eee8;
                border: 1px solid #343b46;
                border-radius: 8px;
                padding: 8px 14px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #252a33;
                border: 1px solid #4a5361;
            }
            QPushButton:disabled {
                background: #17191f;
                color: #626b78;
                border: 1px solid #252b34;
            }
            QPushButton#primaryButton {
                background: #e58b6f;
                color: #101114;
                border: 1px solid #f0a28b;
            }
            QPushButton#primaryButton:hover {
                background: #f0a28b;
                border: 1px solid #f4b6a3;
            }
            QPushButton#successButton {
                background: #5fc6bd;
                color: #101114;
                border: 1px solid #82d8d1;
            }
            QPushButton#successButton:hover {
                background: #82d8d1;
                border: 1px solid #9be4df;
            }
            QPushButton#secondaryButton {
                background: #1d2027;
                color: #f2eee8;
                border: 1px solid #343b46;
            }
            QPushButton#secondaryButton:hover {
                background: #252a33;
                border: 1px solid #4a5361;
            }
            QPushButton#ghostButton {
                background: transparent;
                color: #9ca3af;
                border: 1px solid #343b46;
            }
            QPushButton#ghostButton:hover {
                background: #17191f;
                border: 1px solid #4a5361;
            }
            QPushButton#dangerButton {
                background: #e66f86;
                color: #101114;
                border: 1px solid #f093a5;
            }
            QPushButton#dangerButton:hover {
                background: #f093a5;
                border: 1px solid #f4a9b8;
            }
            QLabel#sectionTitle {
                font-size: 15px;
                font-weight: 700;
                color: #f2eee8;
            }
            QLabel#appTitle {
                font-size: 17px;
                font-weight: 800;
                color: #f2eee8;
            }
            QLabel#clientTitle {
                font-size: 16px;
                font-weight: 800;
                color: #f2eee8;
            }
            QLabel#muted {
                color: #9ca3af;
            }
            QLabel#badge {
                background: transparent;
                border: none;
                padding: 0;
                font-weight: 700;
                color: #c7cdd6;
            }
            QLabel#badgeAuto {
                background: transparent;
                border: none;
                padding: 0;
                font-weight: 700;
                color: #8fe0d8;
            }
            QLabel#badgeHint {
                background: transparent;
                border: none;
                padding: 0;
                font-weight: 700;
                color: #f0c178;
            }
            QLabel#badgeManual {
                background: transparent;
                border: none;
                padding: 0;
                font-weight: 700;
                color: #f4b6c3;
            }
            QFrame#dialogCard {
                background: #17191f;
                border: 1px solid #252b34;
                border-radius: 8px;
            }
            QFrame#dialogCard[active="true"] {
                background: #1d2027;
                border: 1px solid #e58b6f;
            }
            QFrame#dialogCardTelegram {
                background: #17191f;
                border: 1px solid #2c5554;
                border-radius: 8px;
            }
            QFrame#dialogCardTelegram[active="true"] {
                background: #1d2027;
                border: 1px solid #5fc6bd;
            }
            QFrame#dialogCardRisk {
                background: #17191f;
                border: 1px solid #5a303a;
                border-radius: 8px;
            }
            QFrame#dialogCardRisk[active="true"] {
                background: #1d2027;
                border: 1px solid #e66f86;
            }
            QFrame#contextCard {
                background: #1d2027;
                border: 1px solid #2c333d;
                border-radius: 8px;
            }
            QLabel#dialogNameDemo {
                color: #f2eee8;
                font-weight: 700;
            }
            QLabel#dialogNameTelegram {
                color: #5fc6bd;
                font-weight: 700;
            }
            QLabel#dialogNameRisk {
                color: #e66f86;
                font-weight: 700;
            }
            QLabel#dialogTime {
                color: #7f8793;
                font-size: 11px;
            }
            QFrame#emptyState {
                background: #17191f;
                border: 1px dashed #343b46;
                border-radius: 8px;
            }
            QFrame#clientBubble {
                background: #17191f;
                border: 1px solid #343b46;
                border-radius: 8px;
            }
            QFrame#operatorBubble {
                background: #151820;
                border: 1px solid #343b46;
                border-radius: 8px;
            }
            QLabel#messageAuthorClient {
                color: #e58b6f;
                font-weight: 700;
            }
            QLabel#messageAuthorOperator {
                color: #5fc6bd;
                font-weight: 700;
            }
            QLabel#messageText {
                color: #f2eee8;
                background: transparent;
            }
            QLabel#messageTime {
                color: #7f8793;
                background: transparent;
                font-size: 11px;
            }
            QProgressBar {
                height: 14px;
                border: 1px solid #343b46;
                border-radius: 7px;
                background: #111317;
                text-align: center;
                color: #f2eee8;
                font-size: 11px;
            }
            QProgressBar::chunk {
                background: #5fc6bd;
                border-radius: 7px;
            }
            QHeaderView::section {
                background: #17191f;
                color: #f2eee8;
                border: 0;
                border-bottom: 1px solid #252b34;
                padding: 8px;
                font-weight: 700;
            }
            QTableWidget::item {
                padding: 7px;
                border-bottom: 1px solid #252b34;
            }
            QTableWidget::item:selected {
                background: #252b34;
                color: #f2eee8;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 10px;
                margin: 3px;
            }
            QScrollBar::handle:vertical {
                background: #3b4450;
                border-radius: 5px;
                min-height: 28px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
            QSplitter::handle {
                background: #1d2027;
            }
            QTabWidget::pane {
                border: 1px solid #252b34;
                border-radius: 8px;
                background: #101114;
                top: -1px;
            }
            QTabBar::tab {
                background: #17191f;
                color: #c7cdd6;
                border: 1px solid #252b34;
                padding: 7px 12px;
                margin-right: 3px;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
            }
            QTabBar::tab:selected {
                background: #1d2027;
                color: #f2eee8;
                border-bottom: 1px solid #1d2027;
            }
            """
        )

        for button in (
            self.regenerate_button,
            self.clear_feedback_button,
            self.sync_telegram_button,
            self.simulate_client_button,
            self.reset_demo_button,
            self.add_instruction_button,
            self.edit_instruction_button,
            self.rebuild_button,
        ):
            button.setObjectName("secondaryButton")
            button.style().unpolish(button)
            button.style().polish(button)
        self.generate_button.setObjectName("primaryButton")
        self.send_button.setObjectName("successButton")
        self.generate_button.style().unpolish(self.generate_button)
        self.generate_button.style().polish(self.generate_button)
        self.send_button.style().unpolish(self.send_button)
        self.send_button.style().polish(self.send_button)
        self.clear_feedback_button.setObjectName("ghostButton")
        self.clear_feedback_button.style().unpolish(self.clear_feedback_button)
        self.clear_feedback_button.style().polish(self.clear_feedback_button)
        self.delete_instruction_button.setObjectName("dangerButton")
        self.delete_instruction_button.style().unpolish(self.delete_instruction_button)
        self.delete_instruction_button.style().polish(self.delete_instruction_button)

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        margin = 8 if self.compact_layout else 14
        root_layout.setContentsMargins(margin, margin, margin, margin)
        root_layout.setSpacing(8 if self.compact_layout else 12)
        root_layout.addWidget(self._build_top_bar())

        tabs = QTabWidget()
        tabs.addTab(self._build_operator_tab(), "Оператор")
        tabs.addTab(self._build_knowledge_tab(), "База знаний")
        tabs.addTab(self._build_settings_tab(), "Настройки")
        root_layout.addWidget(tabs)
        self.setCentralWidget(root)

    def _apply_visual_effects(self) -> None:
        if self.compact_layout or QGraphicsDropShadowEffect is object or QColor is None:
            return
        for widget, color, blur in (
            (self.generate_button, QColor(229, 139, 111, 86), 16),
        ):
            if widget is not None:
                self._apply_glow(widget, color, blur)

    def _apply_glow(self, widget: QWidget, color: QColor, blur_radius: int) -> None:
        effect = QGraphicsDropShadowEffect(self)
        effect.setBlurRadius(blur_radius)
        effect.setOffset(0, 6)
        effect.setColor(color)
        widget.setGraphicsEffect(effect)

    def _build_top_bar(self) -> QFrame:
        bar = QFrame()
        self.top_bar = bar
        bar.setObjectName("topBar")
        title_block = QVBoxLayout()
        title = QLabel("Помощник оператора")
        title.setObjectName("appTitle")
        subtitle = QLabel("Персонализированные журналы: RAG, Telegram и контроль ручной обработки")
        subtitle.setObjectName("muted")
        title_block.addWidget(title)
        title_block.addWidget(subtitle)
        if self.compact_layout:
            subtitle.setText("Локальный Qwen, RAG и демо-диалоги")
            layout = QVBoxLayout(bar)
            layout.setContentsMargins(10, 8, 10, 8)
            layout.setSpacing(6)
            status_row = QHBoxLayout()
            status_row.setSpacing(10)
            layout.addLayout(title_block)
            for label in (self.mode_status, self.model_status, self.telegram_status, self.kb_status):
                label.setObjectName("badge")
                status_row.addWidget(label)
            status_row.addStretch()
            layout.addLayout(status_row)
        else:
            layout = QHBoxLayout(bar)
            layout.setContentsMargins(16, 12, 16, 12)
            layout.setSpacing(10)
            layout.addLayout(title_block)
            layout.addStretch()
            for label in (self.mode_status, self.model_status, self.telegram_status, self.kb_status):
                label.setObjectName("badge")
                layout.addWidget(label)
        return bar

    def _build_operator_tab(self) -> QWidget:
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setOpaqueResize(False)
        root_layout.addWidget(splitter)

        left = self._panel("Диалоги")
        left.layout().addWidget(self.dialog_search_input)
        left.layout().addWidget(self.sync_telegram_button)
        demo_actions = QHBoxLayout()
        demo_actions.addWidget(self.simulate_client_button)
        demo_actions.addWidget(self.reset_demo_button)
        left.layout().addLayout(demo_actions)
        left.layout().addWidget(self.dialogs_hint_label)
        left.layout().addWidget(self.dialogs_list)
        splitter.addWidget(left)

        center = self._panel("История сообщений")
        center.layout().addWidget(self._build_selected_dialog_bar())
        center.layout().addWidget(self.messages_area)
        actions = QHBoxLayout()
        actions.addWidget(self.generate_button)
        actions.addWidget(self.send_button)
        center.layout().addLayout(actions)
        splitter.addWidget(center)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        right_content = QWidget()
        right_content_layout = QVBoxLayout(right_content)
        right_content_layout.setContentsMargins(0, 0, 0, 0)
        right_content_layout.setSpacing(10)
        right_content_layout.addWidget(self._build_decision_panel())
        right_content_layout.addWidget(self._build_context_panel())
        right_content_layout.addWidget(self._build_answer_panel())
        right_content_layout.addStretch()

        right_scroll = QScrollArea()
        right_scroll.setObjectName("panelScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        right_scroll.setWidget(right_content)
        right_layout.addWidget(right_scroll)
        splitter.addWidget(right)

        splitter.setSizes([230, 470, 420] if self.compact_layout else [280, 520, 520])
        return root

    def _build_decision_panel(self) -> QFrame:
        panel = self._panel("Решение ИИ")
        panel.setMinimumHeight(170)
        self.decision_panel = panel
        badges = QHBoxLayout()
        badges.addWidget(self.intent_badge)
        badges.addWidget(self.confidence_badge)
        self.mode_badge.setMinimumHeight(34)
        self.mode_badge.setAlignment(Qt.AlignCenter)
        panel.layout().addWidget(self.mode_badge)
        panel.layout().addLayout(badges)
        panel.layout().addWidget(self.confidence_meter)
        panel.layout().addWidget(self.reason_label)
        self._set_plain_badge(self.intent_badge)
        self._set_plain_badge(self.mode_badge)
        self._set_plain_badge(self.confidence_badge)
        return panel

    def _build_selected_dialog_bar(self) -> QFrame:
        frame = QFrame()
        self.selected_dialog_bar = frame
        frame.setObjectName("selectedDialogBar")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.addWidget(self.selected_client_label)
        title_row.addStretch()
        title_row.addWidget(self.selected_source_badge)
        title_row.addWidget(self.selected_count_badge)
        layout.addLayout(title_row)
        self._set_plain_badge(self.selected_source_badge)
        self._set_plain_badge(self.selected_count_badge)
        layout.addWidget(self.selected_meta_label)
        return frame

    def _build_context_panel(self) -> QFrame:
        panel = self._panel("Найденные инструкции")
        panel.setMinimumHeight(220)
        self.context_panel = panel
        panel.layout().addWidget(self.context_area)
        return panel

    def _build_answer_panel(self) -> QFrame:
        panel = self._panel("Предложенный ответ")
        panel.setMinimumHeight(460)
        summary = QFrame()
        self.answer_summary_panel = summary
        summary.setObjectName("answerSummary")
        summary_layout = QVBoxLayout(summary)
        summary_layout.setContentsMargins(12, 10, 12, 10)
        summary_layout.setSpacing(4)
        summary_layout.addWidget(self.answer_note_label)
        panel.layout().addWidget(summary)
        panel.layout().addWidget(self.answer_edit)
        feedback_panel = QFrame()
        self.feedback_panel = feedback_panel
        feedback_panel.setObjectName("feedbackPanel")
        feedback_layout = QVBoxLayout(feedback_panel)
        feedback_layout.setContentsMargins(12, 10, 12, 10)
        feedback_layout.setSpacing(8)
        feedback_title = QLabel("Замечания к перегенерации")
        feedback_title.setStyleSheet("font-weight: 700; color: #f2eee8;")
        feedback_hint = QLabel("Опишите, что не нравится в текущем варианте: длина, тон, формулировки, осторожность по условиям.")
        feedback_hint.setObjectName("muted")
        feedback_hint.setWordWrap(True)
        feedback_actions = QHBoxLayout()
        feedback_actions.addWidget(self.regenerate_button)
        feedback_actions.addWidget(self.clear_feedback_button)
        feedback_actions.addStretch()
        feedback_layout.addWidget(feedback_title)
        feedback_layout.addWidget(feedback_hint)
        feedback_layout.addWidget(self.answer_feedback_input)
        feedback_layout.addLayout(feedback_actions)
        panel.layout().addWidget(feedback_panel)
        return panel

    def _build_knowledge_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header = QFrame()
        header.setObjectName("panel")
        header_layout = QHBoxLayout(header)
        header_layout.addWidget(QLabel("Рабочая база знаний SQLite"))
        header_layout.addWidget(self.kb_search_input, 1)
        header_layout.addWidget(self.add_instruction_button)
        header_layout.addWidget(self.edit_instruction_button)
        header_layout.addWidget(self.delete_instruction_button)
        header_layout.addWidget(self.rebuild_button)
        layout.addWidget(header)
        layout.addWidget(self.kb_table)
        return root

    def _build_settings_tab(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        llm_group = QGroupBox("Локальная языковая модель")
        llm_layout = QFormLayout(llm_group)
        llm_layout.addRow("Ollama API URL", self.api_url_input)
        llm_layout.addRow("Модель", self.model_input)

        rag_group = QGroupBox("RAG и автоответы")
        rag_layout = QFormLayout(rag_group)
        rag_layout.addRow("Порог уверенности", self.threshold_input)
        rag_layout.addRow("Задержка автоответа, сек.", self.delay_input)

        tg_group = QGroupBox("Telegram")
        tg_layout = QFormLayout(tg_group)
        tg_layout.addRow("API ID", self.tg_api_id)
        tg_layout.addRow("API HASH", self.tg_api_hash)
        tg_layout.addRow("Телефон", self.tg_phone)

        save_button = QPushButton("Сохранить настройки")
        save_button.clicked.connect(self._save_settings)

        layout.addWidget(llm_group)
        layout.addWidget(rag_group)
        layout.addWidget(tg_group)
        layout.addWidget(save_button, alignment=Qt.AlignRight)
        layout.addStretch()
        return root

    def _panel(self, title: str) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        margin = 8 if self.compact_layout else 12
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(7 if self.compact_layout else 10)
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        layout.addWidget(title_label)
        return panel

    def _scrollable_panel(self, panel: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setAlignment(Qt.AlignTop)
        scroll.setWidget(panel)
        return scroll

    def _connect_signals(self) -> None:
        self.dialogs_list.currentItemChanged.connect(self._select_dialog)
        self.dialog_search_input.textChanged.connect(lambda _: self._load_dialogs())
        self.generate_button.clicked.connect(self._generate_answer)
        self.regenerate_button.clicked.connect(self._regenerate_answer)
        self.clear_feedback_button.clicked.connect(self._clear_feedback)
        self.send_button.clicked.connect(self._send_answer)
        self.sync_telegram_button.clicked.connect(self._sync_telegram)
        self.simulate_client_button.clicked.connect(self._simulate_demo_message)
        self.reset_demo_button.clicked.connect(self._reset_demo_dialogs)
        self.add_instruction_button.clicked.connect(self._add_instruction)
        self.edit_instruction_button.clicked.connect(self._edit_instruction)
        self.delete_instruction_button.clicked.connect(self._delete_instruction)
        self.rebuild_button.clicked.connect(self._rebuild_index)
        self.kb_search_input.textChanged.connect(lambda _: self._load_knowledge())
        self.kb_table.doubleClicked.connect(lambda _: self._edit_instruction())

    def _load_dialogs(self) -> None:
        selected_id = self.current_dialog_id
        self.dialogs_list.blockSignals(True)
        self.dialogs_list.clear()
        query = self.dialog_search_input.text().strip().lower()
        new_row = 0
        visible_index = 0
        for row in self.database.list_dialog_summaries():
            dialog_id = int(row["id"])
            message_count = int(row["message_count"] or 0)
            preview = row["preview_text"] or "Сообщений пока нет"
            sender = row["preview_sender"] or "client"
            created_at = row["preview_created_at"] or ""
            dialog_status = row["status"] or "new"
            last_client_text = row["last_client_text"]
            intent = self.service.classifier.classify(last_client_text, []) if last_client_text else Intent.UNKNOWN
            haystack = f"{row['client_name']} {row['source']} {preview}".lower()
            if query and query not in haystack:
                continue
            item = QListWidgetItem()
            item.setData(Qt.UserRole, dialog_id)
            card = self._dialog_card(
                row["client_name"],
                preview,
                sender,
                intent,
                row["source"],
                dialog_status,
                message_count,
                created_at,
            )
            item.setSizeHint(card.sizeHint())
            self.dialogs_list.addItem(item)
            self.dialogs_list.setItemWidget(item, card)
            if selected_id == dialog_id:
                new_row = visible_index
            visible_index += 1
        if self.dialogs_list.count():
            self.dialogs_list.setCurrentRow(new_row)
        self.dialogs_list.blockSignals(False)
        self._refresh_dialog_card_states()
        if self.dialogs_list.count():
            current_item = self.dialogs_list.currentItem()
            if current_item is not None:
                current_id = int(current_item.data(Qt.UserRole))
                if selected_id == current_id:
                    self.current_dialog_id = current_id
                    self._refresh_dialog_card_states()
                    self._update_selected_dialog_header()
                    self._load_messages()
                else:
                    self._select_dialog(current_item)
        else:
            self.current_dialog_id = None
            self._reset_dialog_header()
            self._load_messages()
            self._render_context_results([])

    def _dialog_card(
        self,
        name: str,
        preview: str,
        sender: str,
        intent: Intent,
        source: str,
        status: str,
        message_count: int,
        created_at: str,
    ) -> QFrame:
        card = QFrame()
        requires_manual = status == "manual" or intent in RISK_INTENTS
        if requires_manual:
            card.setObjectName("dialogCardRisk")
        elif source == "telegram":
            card.setObjectName("dialogCardTelegram")
        else:
            card.setObjectName("dialogCard")
        card.setProperty("active", False)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        name_label = QLabel(name)
        if requires_manual:
            name_label.setObjectName("dialogNameRisk")
        elif source == "telegram":
            name_label.setObjectName("dialogNameTelegram")
        else:
            name_label.setObjectName("dialogNameDemo")
        if requires_manual:
            status_label = QLabel("проверка")
            status_label.setObjectName("badgeManual")
        elif status == "answered":
            status_label = QLabel("отвечено")
            status_label.setObjectName("badgeAuto")
        else:
            status_label = QLabel("новое")
            status_label.setObjectName("badgeHint")
        status_label.setAlignment(Qt.AlignCenter)
        status_label.setMinimumWidth(58)
        status_label.setFixedHeight(22)
        time_label = QLabel(self._compact_time(created_at))
        time_label.setObjectName("dialogTime")
        top.addWidget(name_label)
        top.addStretch()
        top.addWidget(time_label)
        top.addWidget(status_label)
        layout.addLayout(top)

        prefix = "Клиент: " if sender == "client" else "Оператор: "
        preview_label = QLabel(prefix + self._shorten(preview, 78))
        preview_label.setWordWrap(True)
        preview_label.setObjectName("muted")
        layout.addWidget(preview_label)

        meta = QLabel(f"{source} · {message_count} сообщ. · {INTENT_TITLES.get(intent, intent.value)}")
        meta.setObjectName("muted")
        layout.addWidget(meta)
        return card

    def _select_dialog(self, current: QListWidgetItem | None, previous: QListWidgetItem | None = None) -> None:
        if current is None:
            return
        new_dialog_id = int(current.data(Qt.UserRole))
        same_dialog = self.current_dialog_id == new_dialog_id
        if same_dialog:
            return
        self.current_dialog_id = new_dialog_id
        self._refresh_dialog_card_states()
        self._update_selected_dialog_header()
        self._load_messages()
        self.last_result = None
        self.last_answer = ""
        self._render_context_results([])
        self.answer_edit.clear()
        self.answer_edit.setReadOnly(True)
        self.answer_feedback_input.clear()
        self.answer_note_label.setText("Сгенерируйте ответ, затем при необходимости уточните тон, длину или ограничения.")
        self._reset_decision_labels()

    def _refresh_dialog_card_states(self) -> None:
        for index in range(self.dialogs_list.count()):
            item = self.dialogs_list.item(index)
            card = self.dialogs_list.itemWidget(item)
            if card is None:
                continue
            active = self.current_dialog_id is not None and int(item.data(Qt.UserRole)) == self.current_dialog_id
            card.setProperty("active", active)
            card.style().unpolish(card)
            card.style().polish(card)

    def _update_selected_dialog_header(self) -> None:
        if self.current_dialog_id is None:
            self._reset_dialog_header()
            return
        dialog = self.database.get_dialog(self.current_dialog_id)
        if dialog is None:
            self._reset_dialog_header()
            return
        messages = self.database.list_messages(self.current_dialog_id, limit=200)
        message_count = self.database.count_messages(self.current_dialog_id)
        last_client = next((row for row in reversed(messages) if row["sender"] == "client"), None)
        last_text = self._shorten(last_client["text"], 110) if last_client else "Нет входящих сообщений"
        source = "Telegram" if dialog["source"] == "telegram" else "Демо"
        self.selected_client_label.setText(dialog["client_name"])
        self.selected_source_badge.setText(f"Источник: {source}")
        self.selected_count_badge.setText(f"Сообщений: {message_count}")
        self._set_plain_badge(self.selected_source_badge)
        self._set_plain_badge(self.selected_count_badge)
        self.selected_meta_label.setText(f"{source} · {message_count} сообщений · последний вопрос: {last_text}")

    def _reset_dialog_header(self) -> None:
        self.selected_client_label.setText("Выберите диалог")
        self.selected_source_badge.setText("Источник: -")
        self.selected_count_badge.setText("Сообщений: -")
        self._set_plain_badge(self.selected_source_badge)
        self._set_plain_badge(self.selected_count_badge)
        self.selected_meta_label.setText("История и решения появятся после выбора клиента")

    def _load_messages(self) -> None:
        self._clear_layout(self.messages_layout)
        if self.current_dialog_id is None:
            self.messages_layout.addWidget(self._empty_state("Выберите диалог слева, чтобы увидеть историю сообщений."))
            self.messages_layout.addStretch()
            return
        messages = self.database.list_messages(self.current_dialog_id, limit=200)
        if not messages:
            self.messages_layout.addWidget(self._empty_state("В этом диалоге пока нет сообщений."))
            self.messages_layout.addStretch()
            return
        for row in messages:
            self.messages_layout.addLayout(self._message_row(row["sender"], row["text"], row["created_at"]))
        self.messages_layout.addStretch()

    def _message_row(self, sender: str, text: str, created_at: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(8)
        bubble = QFrame()
        bubble.setObjectName("clientBubble" if sender == "client" else "operatorBubble")
        bubble.setMaximumWidth(460 if self.compact_layout else 620)
        layout = QVBoxLayout(bubble)
        if self.compact_layout:
            layout.setContentsMargins(10, 8, 10, 8)
        else:
            layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(5 if self.compact_layout else 6)
        who = QLabel("Клиент" if sender == "client" else "Оператор")
        who.setObjectName("messageAuthorClient" if sender == "client" else "messageAuthorOperator")
        message = QLabel(text)
        message.setObjectName("messageText")
        message.setWordWrap(True)
        message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        timestamp = QLabel(created_at)
        timestamp.setObjectName("messageTime")
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(8)
        meta_row.addWidget(who)
        meta_row.addStretch()
        meta_row.addWidget(timestamp)
        layout.addLayout(meta_row)
        layout.addWidget(message)
        if sender == "client":
            row.addWidget(bubble)
            row.addStretch()
        else:
            row.addStretch()
            row.addWidget(bubble)
        return row

    def _load_knowledge(self) -> None:
        query = self.kb_search_input.text().strip().lower()
        items = [
            item
            for item in self.database.list_knowledge_items()
            if not query or query in f"{item.title} {item.category} {item.text}".lower()
        ]
        self.kb_table.setRowCount(len(items))
        for row_index, item in enumerate(items):
            values = [str(item.id), item.title, item.category, item.text]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 0:
                    cell.setData(Qt.UserRole, item.id)
                self.kb_table.setItem(row_index, column, cell)
        self._update_status_bar()

    def _collect_current_analysis_input(self) -> tuple[str, list[str]] | None:
        if self.current_dialog_id is None:
            return None
        messages = self.database.list_messages(self.current_dialog_id, limit=51)
        if not messages:
            return None
        latest_message = messages[-1]
        if latest_message["sender"] != "client":
            return None
        history = [f"{row['sender']}: {row['text']}" for row in messages[:-1]]
        return latest_message["text"], history

    def _generate_answer(self) -> None:
        payload = self._collect_current_analysis_input()
        if payload is None:
            self.answer_note_label.setText("Сейчас нет нового входящего сообщения клиента для ответа. Последнее сообщение в диалоге уже от оператора.")
            return
        message, history = payload
        try:
            result = self.service.analyze(message, history)
        except RuntimeError as exc:
            self._show_generation_error(exc)
            return
        self.last_result = result
        self.last_answer = result.answer
        self._show_analysis(result)
        self.answer_edit.setPlainText(result.answer)
        self.answer_edit.setReadOnly(True)
        self.answer_note_label.setText("Ответ собран из истории диалога и релевантных инструкций. Кликните по тексту ответа, чтобы сразу отредактировать его.")
        self._update_status_bar(result.mode)

    def _regenerate_answer(self) -> None:
        payload = self._collect_current_analysis_input()
        if payload is None:
            self.answer_note_label.setText("Сейчас нет нового входящего сообщения клиента для ответа. Последнее сообщение в диалоге уже от оператора.")
            return
        if not self.answer_edit.toPlainText().strip():
            self._generate_answer()
            return
        message, history = payload
        revision_request = self.answer_feedback_input.toPlainText().strip()
        if not revision_request:
            revision_request = "Переформулируй ответ естественнее и чуть аккуратнее, сохрани факты и ограничения."
        previous_answer = self.answer_edit.toPlainText().strip() or self.last_answer
        try:
            result = self.service.analyze(
                message,
                history,
                revision_request=revision_request,
                previous_answer=previous_answer,
            )
        except RuntimeError as exc:
            self._show_generation_error(exc)
            return
        self.last_result = result
        self.last_answer = result.answer
        self._show_analysis(result)
        self.answer_edit.setPlainText(result.answer)
        self.answer_edit.setReadOnly(True)
        self.answer_note_label.setText("Новый вариант собран с учетом замечаний оператора. Кликните по тексту ответа, чтобы сразу отредактировать его.")
        self._update_status_bar(result.mode)

    def _show_generation_error(self, error: RuntimeError) -> None:
        message = str(error)
        self.answer_note_label.setText(message)
        self._update_status_bar()
        QMessageBox.warning(self, "Ollama", message)

    def _show_analysis(self, result: AnalysisResult) -> None:
        self.intent_badge.setText("Категория: " + INTENT_TITLES.get(result.intent, result.intent.value))
        self._set_plain_badge(self.intent_badge)
        self.mode_badge.setText("Режим: " + MODE_TITLES.get(result.mode, result.mode.value))
        self._set_mode_badge(self.mode_badge, result.mode)
        self.confidence_badge.setText(f"Уверенность: {result.confidence:.2f}")
        self._set_plain_badge(self.confidence_badge)
        confidence_percent = round(max(0.0, min(1.0, result.confidence)) * 100)
        self.confidence_meter.setValue(confidence_percent)
        self.confidence_meter.setFormat(f"{confidence_percent}%")
        reasons = "; ".join(result.risk_reasons) if result.risk_reasons else "Ограничений не обнаружено."
        self.reason_label.setText("Причины: " + reasons)
        self._render_context_results(result.retrieved)

    def _render_context_results(self, results) -> None:
        self._clear_layout(self.context_layout)
        if not results:
            self.context_layout.addWidget(
                self._empty_state("Нажмите «Сгенерировать ответ», чтобы увидеть найденные инструкции.")
            )
            self.context_layout.addStretch()
            return
        for index, result in enumerate(results, start=1):
            self.context_layout.addWidget(self._context_card(index, result.item, result.score))
        self.context_layout.addStretch()

    def _context_card(self, index: int, item: KnowledgeItem, score: float) -> QFrame:
        card = QFrame()
        card.setObjectName("contextCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        title_row = QHBoxLayout()
        title = QLabel(f"{index}. {item.title}")
        title.setStyleSheet("font-weight: 700; color: #f2eee8;")
        category = QLabel(item.category)
        category.setObjectName("badge")
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(category)
        layout.addLayout(title_row)

        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.setValue(round(max(0.0, min(1.0, score)) * 100))
        progress.setFormat(f"{score:.2f}")
        layout.addWidget(progress)

        text = QLabel(item.text)
        text.setWordWrap(True)
        layout.addWidget(text)
        return card

    def _edit_answer(self) -> None:
        self.answer_edit.setReadOnly(False)
        self.answer_edit.setFocus()
        self.answer_note_label.setText("Ручное редактирование включено. После правок ответ можно отправить сразу или снова перегенерировать.")

    def _copy_answer(self) -> None:
        text = self.answer_edit.toPlainText().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.mode_status.setText("Ответ скопирован")
        self.answer_note_label.setText("Ответ скопирован в буфер обмена.")

    def _clear_feedback(self) -> None:
        self.answer_feedback_input.clear()
        self.answer_note_label.setText("Замечания к перегенерации очищены.")

    def _prune_non_telegram_dialogs_if_needed(self) -> int:
        self.database.ensure_demo_dialogs()
        return 0

    def _simulate_demo_message(self) -> None:
        if self.current_dialog_id is None:
            QMessageBox.information(self, "Демо-режим", "Сначала выберите диалог в левой колонке.")
            return
        dialog = self.database.get_dialog(self.current_dialog_id)
        if dialog is None or dialog["source"] != "demo":
            QMessageBox.information(self, "Демо-режим", "Эта кнопка работает только для демо-диалогов.")
            return
        messages = self.database.list_messages(self.current_dialog_id, limit=200)
        if messages and messages[-1]["sender"] == "client":
            self.answer_note_label.setText(
                "В этом демо-диалоге уже есть новое сообщение клиента. "
                "Сначала сгенерируйте и отправьте ответ, потом добавьте следующую реплику клиента."
            )
            return
        text = self.database.append_demo_follow_up(self.current_dialog_id)
        if not text:
            QMessageBox.information(
                self,
                "Демо-режим",
                "Для выбранного диалога больше нет заготовленных сообщений клиента.",
            )
            return
        self._load_messages()
        self._load_dialogs()
        self._update_selected_dialog_header()
        self.answer_note_label.setText("В демо-диалог добавлено новое сообщение клиента. Можно сразу показать повторный анализ и ответ.")

    def _reset_demo_dialogs(self) -> None:
        answer = QMessageBox.question(
            self,
            "Сбросить демо",
            "Вернуть все демо-диалоги к исходному состоянию?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = self.database.reset_demo_dialogs()
        self.current_dialog_id = None
        self._load_dialogs()
        self._load_messages()
        self._reset_decision_labels()
        self.answer_edit.clear()
        self.answer_feedback_input.clear()
        self.answer_note_label.setText("Демо-диалоги восстановлены. Можно снова показать сценарии без Telegram и без сети.")
        self.mode_status.setText(f"Демо: восстановлено {removed} диалогов")

    def _sync_telegram(self) -> None:
        settings = self._telegram_settings()
        if not settings.configured:
            QMessageBox.warning(self, "Telegram", "Заполните API ID, API HASH и телефон во вкладке настроек.")
            return
        self.sync_telegram_button.setEnabled(False)
        self.mode_status.setText("Telegram: загрузка сообщений...")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            imported, error = asyncio.run(self._sync_telegram_async(settings))
        finally:
            QApplication.restoreOverrideCursor()
            self.sync_telegram_button.setEnabled(True)
        removed = 0
        if not error:
            removed = self._prune_non_telegram_dialogs_if_needed()
        self._load_dialogs()
        self._update_status_bar()
        if error:
            QMessageBox.warning(self, "Telegram", error)
            return
        message = f"Загрузка завершена. Новых сообщений: {imported}."
        if removed:
            message += f"\nУдалено не-Telegram диалогов: {removed}."
        self.answer_note_label.setText("Telegram-диалоги обновлены. Для каждого чата можно отдельно сгенерировать или перегенерировать ответ.")
        QMessageBox.information(self, "Telegram", message)

    async def _sync_telegram_async(self, settings: TelegramSettings) -> tuple[int, str]:
        gateway = TelegramGateway(settings)
        try:
            connected = await asyncio.wait_for(
                gateway.connect(self._ask_telegram_code, self._ask_telegram_password),
                timeout=35,
            )
        except asyncio.TimeoutError:
            return 0, "Не удалось подключиться к Telegram за 35 секунд. Проверьте интернет, VPN/прокси и доступ к Telegram MTProto."
        if not connected:
            details = gateway.last_error or "Не удалось подключиться к Telegram."
            if "Timeout" in details or "connection" in details.lower():
                details += "\n\nЧастая причина: VPN работает только для браузера, а Python/Telethon идет напрямую. Включите VPN в режиме TUN/System proxy или проверьте доступ к Telegram MTProto."
            return 0, details
        try:
            try:
                messages = await asyncio.wait_for(
                    gateway.fetch_recent_messages(dialogs_limit=20, messages_per_dialog=100),
                    timeout=35,
                )
            except asyncio.TimeoutError:
                return 0, "Telegram не ответил за 35 секунд. Проверьте интернет, VPN/прокси и доступ к Telegram MTProto."
            imported = 0
            for message in messages:
                dialog_id = self.database.get_or_create_dialog(
                    message.sender_name or message.peer_id,
                    source="telegram",
                    external_id=message.peer_id,
                )
                external_id = f"tg:{message.peer_id}:{message.message_id}" if message.message_id is not None else None
                if external_id and self.database.message_exists(dialog_id, message.sender, external_id):
                    continue
                self.database.add_message(
                    dialog_id,
                    message.sender,
                    message.text,
                    external_id=external_id,
                    external_message_id=message.message_id,
                    created_at=message.created_at,
                )
                imported += 1
            return imported, ""
        finally:
            await gateway.disconnect()

    def _sync_telegram(self) -> None:
        self._run_telegram_sync(show_popup=True, dialogs_limit=20, messages_per_dialog=100)

    def _configure_telegram_polling(self) -> None:
        # Automatic Telegram polling blocks the desktop UI when the network
        # is unavailable, so for the thesis demo we keep only manual sync.
        self.telegram_poll_timer.stop()

    def _start_model_warmup(self) -> None:
        self.service.warmup_model_async()
        self.model_warmup_timer.start()
        self._update_status_bar()

    def _refresh_model_warmup_status(self) -> None:
        self._update_status_bar()
        if getattr(self.service, "model_warmup_state", "idle") in {"ready", "error", "idle"}:
            self.model_warmup_timer.stop()

    def _poll_telegram_updates(self) -> None:
        settings = self._telegram_settings()
        gateway = TelegramGateway(settings)
        if not settings.configured or not gateway.has_saved_session():
            self.telegram_poll_timer.stop()
            return
        self._run_telegram_sync(show_popup=False, dialogs_limit=20, messages_per_dialog=40)

    def _run_telegram_sync(self, show_popup: bool, dialogs_limit: int, messages_per_dialog: int) -> None:
        settings = self._telegram_settings()
        if not settings.configured:
            if show_popup:
                QMessageBox.warning(self, "Telegram", "Заполните API ID, API HASH и телефон во вкладке настроек.")
            return
        if self.telegram_poll_in_progress:
            return

        self.telegram_poll_in_progress = True
        self.sync_telegram_button.setEnabled(False)
        if show_popup:
            self.mode_status.setText("Telegram: загрузка сообщений...")
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            imported, error = asyncio.run(
                self._sync_telegram_async(
                    settings,
                    dialogs_limit=dialogs_limit,
                    messages_per_dialog=messages_per_dialog,
                )
            )
        finally:
            if show_popup:
                QApplication.restoreOverrideCursor()
            self.sync_telegram_button.setEnabled(True)
            self.telegram_poll_in_progress = False

        removed = 0
        if not error:
            removed = self._prune_non_telegram_dialogs_if_needed()
        self._load_dialogs()
        self._update_status_bar()
        if error:
            if show_popup:
                QMessageBox.warning(self, "Telegram", error)
            else:
                self.answer_note_label.setText("Автообновление Telegram временно недоступно. Проверьте сеть или VPN.")
            return

        self._configure_telegram_polling()
        message = f"Загрузка завершена. Новых сообщений: {imported}."
        if removed:
            message += f"\nУдалено не-Telegram диалогов: {removed}."
        if imported > 0:
            self.answer_note_label.setText("Появились новые сообщения из Telegram. Диалоги обновлены автоматически.")
        elif show_popup:
            self.answer_note_label.setText("Telegram-диалоги синхронизированы. Можно сразу отвечать или перегенерировать текст.")
        if show_popup:
            QMessageBox.information(self, "Telegram", message)

    async def _sync_telegram_async(
        self,
        settings: TelegramSettings,
        dialogs_limit: int = 20,
        messages_per_dialog: int = 100,
    ) -> tuple[int, str]:
        gateway = TelegramGateway(settings)
        try:
            connected = await asyncio.wait_for(
                gateway.connect(self._ask_telegram_code, self._ask_telegram_password),
                timeout=35,
            )
        except asyncio.TimeoutError:
            return 0, "Не удалось подключиться к Telegram за 35 секунд. Проверьте интернет, VPN/прокси и доступ к Telegram MTProto."
        if not connected:
            details = gateway.last_error or "Не удалось подключиться к Telegram."
            if "Timeout" in details or "connection" in details.lower():
                details += "\n\nЧастая причина: VPN работает только для браузера, а Python/Telethon идет напрямую. Включите VPN в режиме TUN/System proxy или проверьте доступ к Telegram MTProto."
            return 0, details
        try:
            try:
                messages = await asyncio.wait_for(
                    gateway.fetch_recent_messages(
                        dialogs_limit=dialogs_limit,
                        messages_per_dialog=messages_per_dialog,
                    ),
                    timeout=35,
                )
            except asyncio.TimeoutError:
                return 0, "Telegram не ответил за 35 секунд. Проверьте интернет, VPN/прокси и доступ к Telegram MTProto."
            imported = 0
            for message in messages:
                dialog_id = self.database.get_or_create_dialog(
                    message.sender_name or message.peer_id,
                    source="telegram",
                    external_id=message.peer_id,
                )
                external_id = f"tg:{message.peer_id}:{message.message_id}" if message.message_id is not None else None
                if external_id and self.database.message_exists(dialog_id, message.sender, external_id):
                    continue
                self.database.add_message(
                    dialog_id,
                    message.sender,
                    message.text,
                    external_id=external_id,
                    external_message_id=message.message_id,
                    created_at=message.created_at,
                )
                imported += 1
            return imported, ""
        finally:
            await gateway.disconnect()

    def _ask_telegram_code(self) -> str | None:
        code, ok = QInputDialog.getText(
            self,
            "Код Telegram",
            "Введите код, который Telegram отправил в приложение:",
            QLineEdit.Normal,
        )
        return code.strip() if ok else None

    def _ask_telegram_password(self) -> str | None:
        password, ok = QInputDialog.getText(
            self,
            "Пароль Telegram",
            "Введите облачный пароль Telegram, если включена двухфакторная защита:",
            QLineEdit.Password,
        )
        return password if ok else None

    def _telegram_settings(self) -> TelegramSettings:
        return TelegramSettings(
            api_id=self.database.get_setting("telegram_api_id", "").strip(),
            api_hash=self.database.get_setting("telegram_api_hash", "").strip(),
            phone=self.database.get_setting("telegram_phone", "").strip(),
        )

    def _send_answer(self) -> None:
        if self.current_dialog_id is None:
            return
        text = self.answer_edit.toPlainText().strip()
        if not text:
            return
        sent_to_telegram = False
        telegram_message_id: int | None = None
        dialog = self.database.get_dialog(self.current_dialog_id)
        if dialog and dialog["source"] == "telegram" and dialog["external_id"]:
            sent_to_telegram, error, telegram_message_id = self._send_telegram_message(dialog["external_id"], text)
            if error:
                QMessageBox.warning(self, "Telegram", error)
                return
        external_id = None
        if sent_to_telegram and telegram_message_id is not None and dialog is not None:
            external_id = f"tg:{dialog['external_id']}:{telegram_message_id}"
        self.database.add_message(
            self.current_dialog_id,
            "operator",
            text,
            external_id=external_id,
            external_message_id=telegram_message_id,
        )
        self.answer_edit.setReadOnly(True)
        self.answer_feedback_input.clear()
        self._load_messages()
        self._load_dialogs()
        if sent_to_telegram:
            self.answer_note_label.setText("Ответ отправлен в Telegram и сохранен в истории.")
            QMessageBox.information(self, "Telegram", "Ответ отправлен в Telegram и сохранен в истории.")
        else:
            self.answer_note_label.setText("Ответ сохранен в истории локального прототипа.")
            QMessageBox.information(self, "Демо-режим", "Ответ сохранен в истории. Для демо-диалогов отправка имитируется.")

    def _send_telegram_message(self, peer_id: str, text: str) -> tuple[bool, str, int | None]:
        settings = self._telegram_settings()
        if not settings.configured:
            return False, "Telegram-настройки не заполнены.", None
        try:
            message_id = asyncio.run(self._send_telegram_message_async(settings, peer_id, text))
            if message_id is None:
                return False, "Не удалось отправить сообщение в Telegram.", None
            return True, "", message_id
        except Exception as exc:
            return False, str(exc), None

    async def _send_telegram_message_async(self, settings: TelegramSettings, peer_id: str, text: str) -> int | None:
        gateway = TelegramGateway(settings)
        connected = await gateway.connect(self._ask_telegram_code, self._ask_telegram_password)
        if not connected:
            raise RuntimeError(gateway.last_error or "Не удалось подключиться к Telegram.")
        try:
            return await gateway.send_message(peer_id, text)
        finally:
            await gateway.disconnect()

    def _mark_manual(self) -> None:
        if self.current_dialog_id is None:
            return
        self.database.set_dialog_status(self.current_dialog_id, "manual")
        self.answer_edit.setPlainText("Спасибо, я уточню детали по вашему вопросу и вернусь к вам с корректным ответом.")
        self.answer_edit.setReadOnly(True)
        self.answer_note_label.setText("Диалог помечен как требующий проверки. Карточка в списке обновлена.")
        self.mode_badge.setText("Режим: Ручная обработка")
        self._set_mode_badge(self.mode_badge, HandlingMode.MANUAL_REVIEW)
        self.mode_status.setText("Решение: ручная обработка")
        self._load_dialogs()

    def _add_instruction(self) -> None:
        dialog = AddKnowledgeDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        title, category, text = dialog.values()
        if not title or not text:
            QMessageBox.warning(self, "Недостаточно данных", "Нужно заполнить название и текст инструкции.")
            return
        self.database.add_knowledge_item(title, category, text)
        self._after_knowledge_changed("Инструкция добавлена.")

    def _edit_instruction(self) -> None:
        item = self._selected_knowledge_item()
        if item is None:
            QMessageBox.information(self, "База знаний", "Выберите инструкцию в таблице.")
            return
        dialog = AddKnowledgeDialog(self, item)
        if dialog.exec() != QDialog.Accepted:
            return
        title, category, text = dialog.values()
        if not title or not text:
            QMessageBox.warning(self, "Недостаточно данных", "Нужно заполнить название и текст инструкции.")
            return
        self.database.update_knowledge_item(int(item.id), title, category, text)
        self._after_knowledge_changed("Инструкция обновлена.")

    def _delete_instruction(self) -> None:
        item = self._selected_knowledge_item()
        if item is None:
            QMessageBox.information(self, "База знаний", "Выберите инструкцию в таблице.")
            return
        answer = QMessageBox.question(
            self,
            "Удаление инструкции",
            f"Удалить инструкцию «{item.title}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.database.delete_knowledge_item(int(item.id))
        self._after_knowledge_changed("Инструкция удалена.")

    def _after_knowledge_changed(self, message: str) -> None:
        self._load_knowledge()
        self.service.rebuild_index()
        self.mode_status.setText(message)

    def _selected_knowledge_item(self) -> KnowledgeItem | None:
        row = self.kb_table.currentRow()
        if row < 0:
            return None
        id_item = self.kb_table.item(row, 0)
        title_item = self.kb_table.item(row, 1)
        category_item = self.kb_table.item(row, 2)
        text_item = self.kb_table.item(row, 3)
        if not all((id_item, title_item, category_item, text_item)):
            return None
        return KnowledgeItem(
            int(id_item.text()),
            title_item.text(),
            category_item.text(),
            text_item.text(),
        )

    def _rebuild_index(self) -> None:
        self.service.rebuild_index()
        self.mode_status.setText("Индекс базы знаний перестроен")
        QMessageBox.information(self, "Индекс", "Индекс базы знаний перестроен.")

    def _save_settings(self) -> None:
        try:
            threshold = float(self.threshold_input.text().strip() or "0.45")
        except ValueError:
            QMessageBox.warning(self, "Настройки", "Порог уверенности должен быть числом, например 0.45.")
            return
        values: dict[str, Any] = {
            "ollama_api_url": self.api_url_input.text().strip() or "http://localhost:11434/api/chat",
            "ollama_model": self.model_input.text().strip() or "qwen3:8b",
            "confidence_threshold": str(threshold),
            "auto_reply_delay_seconds": str(self.delay_input.value()),
            "telegram_api_id": self.tg_api_id.text().strip(),
            "telegram_api_hash": self.tg_api_hash.text().strip(),
            "telegram_phone": self.tg_phone.text().strip(),
        }
        for key, value in values.items():
            self.database.set_setting(key, value)
        self.service = AssistantService(self.database)
        self._update_status_bar()
        self._configure_telegram_polling()
        self._start_model_warmup()
        QMessageBox.information(self, "Настройки", "Настройки сохранены.")

    def _reset_decision_labels(self) -> None:
        self.intent_badge.setText("Категория: -")
        self.mode_badge.setText("Режим: -")
        self.confidence_badge.setText("Уверенность: -")
        self.confidence_meter.setValue(0)
        self.confidence_meter.setFormat("0%")
        self.reason_label.setText("Причины: -")
        self._set_plain_badge(self.intent_badge)
        self._set_plain_badge(self.mode_badge)
        self._set_plain_badge(self.confidence_badge)
        self._update_status_bar()

    def _update_status_bar(self, mode: HandlingMode | None = None) -> None:
        if mode is None:
            self.mode_status.setText("Решение: не рассчитано")
            self._set_plain_badge(self.mode_status)
        else:
            self.mode_status.setText("Решение: " + MODE_TITLES.get(mode, mode.value))
            self._set_mode_badge(self.mode_status, mode)
        model = self.database.get_setting("ollama_model", "qwen3:8b")
        self.model_status.setText(f"Генерация: Ollama / {model}")
        self.model_status.setToolTip("")
        warmup_state = getattr(self.service, "model_warmup_state", "idle")
        warmup_error = getattr(self.service, "model_warmup_error", "")
        self.generate_button.setEnabled(True)
        self.regenerate_button.setEnabled(True)
        self.generate_button.setToolTip("Найти инструкции, определить режим обработки и подготовить ответ")
        self.regenerate_button.setToolTip("Переписать ответ с учетом замечаний оператора и тех же инструкций")
        if warmup_state == "warming":
            self.model_status.setText(f"Генерация: Ollama / {model} (прогрев...)")
            self.model_status.setToolTip("Локальная модель прогревается в фоне. После первого запуска это может занять немного времени.")
        elif warmup_state == "error":
            self.model_status.setText(f"Генерация: Ollama / {model} (ошибка)")
            self.model_status.setToolTip(warmup_error)
        telegram_ready = bool(
            self.database.get_setting("telegram_api_id")
            and self.database.get_setting("telegram_api_hash")
            and self.database.get_setting("telegram_phone")
        )
        self.telegram_status.setText("Telegram: настроен" if telegram_ready else "Telegram: демо")
        self.kb_status.setText(f"База знаний: {len(self.database.list_knowledge_items())}")

    def _update_status_bar(self, mode: HandlingMode | None = None) -> None:
        if mode is None:
            self.mode_status.setText("Решение: не рассчитано")
            self._set_plain_badge(self.mode_status)
        else:
            self.mode_status.setText("Решение: " + MODE_TITLES.get(mode, mode.value))
            self._set_mode_badge(self.mode_status, mode)
        model = self.database.get_setting("ollama_model", "qwen3:8b")
        self.model_status.setText(f"Генерация: Ollama / {model}")
        self.model_status.setToolTip("")
        telegram_ready = bool(
            self.database.get_setting("telegram_api_id")
            and self.database.get_setting("telegram_api_hash")
            and self.database.get_setting("telegram_phone")
        )
        warmup_state = getattr(self.service, "model_warmup_state", "idle")
        warmup_error = getattr(self.service, "model_warmup_error", "")
        self.generate_button.setEnabled(True)
        self.regenerate_button.setEnabled(True)
        self.generate_button.setToolTip("Найти инструкции, определить режим обработки и подготовить ответ")
        self.regenerate_button.setToolTip("Переписать ответ с учетом замечаний оператора и тех же инструкций")
        if warmup_state == "warming":
            self.model_status.setText(f"Генерация: Ollama / {model} (прогрев...)")
            self.model_status.setToolTip("Локальная модель прогревается в фоне. После первого запуска это может занять немного времени.")
        elif warmup_state == "error":
            self.model_status.setText(f"Генерация: Ollama / {model} (ошибка)")
            self.model_status.setToolTip(warmup_error)
        telegram_count = self.database.count_dialogs("telegram")
        if telegram_count:
            self.telegram_status.setText(f"Telegram: {telegram_count} чатов")
        else:
            self.telegram_status.setText("Telegram: настроен" if telegram_ready else "Telegram: демо")
        rag_status = getattr(self.service.rag, "semantic_status", "fallback")
        rag_label_map = {
            "ready": "semantic",
            "loading": "semantic...",
            "fallback": "lexical",
            "disabled": "lexical",
            "empty": "empty",
        }
        rag_label = rag_label_map.get(rag_status, "lexical")
        self.kb_status.setText(f"База знаний: {len(self.database.list_knowledge_items())} / {rag_label}")
        self.kb_status.setToolTip(getattr(self.service.rag, "semantic_error", ""))

    def _set_plain_badge(self, label: QLabel) -> None:
        label.setObjectName("badge")
        label.style().unpolish(label)
        label.style().polish(label)

    def _set_mode_badge(self, label: QLabel, mode: HandlingMode) -> None:
        if mode == HandlingMode.AUTO_REPLY:
            label.setObjectName("badgeAuto")
        elif mode == HandlingMode.OPERATOR_HINT:
            label.setObjectName("badgeHint")
        else:
            label.setObjectName("badgeManual")
        label.style().unpolish(label)
        label.style().polish(label)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                MainWindow._clear_layout(child_layout)

    @staticmethod
    def _empty_state(text: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("emptyState")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 14, 14, 14)
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        layout.addWidget(label)
        return frame

    @staticmethod
    def _compact_time(value: str) -> str:
        text = str(value or "").replace("T", " ").strip()
        if not text:
            return ""
        head = text.split("+", 1)[0].split(".", 1)[0]
        parts = head.split()
        if len(parts) >= 2:
            return parts[1][:5]
        return head[:5]

    @staticmethod
    def _shorten(text: str, limit: int) -> str:
        normalized = " ".join(text.split())
        if len(normalized) <= limit:
            return normalized
        return normalized[: limit - 1].rstrip() + "..."


def run_app(database: Database) -> int:
    if QApplication is None:
        print("PySide6 is not installed. Install dependencies with: pip install -r requirements.txt")
        return 1
    app = QApplication([])
    app.setStyle("Fusion")
    window = MainWindow(database)
    window.show()
    return app.exec()

import sys
import time
import threading
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QFrame,
    QScrollArea,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QMessageBox,
    QPlainTextEdit,
)

from pico_hid import PicoHID




LEFT_PINS = [
    (1, "GP0", "gpio"),
    (2, "GP1", "gpio"),
    (3, "GND", "ground"),
    (4, "GP2", "gpio"),
    (5, "GP3", "gpio"),
    (6, "GP4", "gpio"),
    (7, "GP5", "gpio"),
    (8, "GND", "ground"),
    (9, "GP6", "gpio"),
    (10, "GP7", "gpio"),
    (11, "GP8", "gpio"),
    (12, "GP9", "gpio"),
    (13, "GND", "ground"),
    (14, "GP10", "gpio"),
    (15, "GP11", "gpio"),
    (16, "GP12", "gpio"),
    (17, "GP13", "gpio"),
    (18, "GND", "ground"),
    (19, "GP14", "gpio"),
    (20, "GP15", "gpio"),
]

RIGHT_PINS = [
    (40, "VBUS", "power"),
    (39, "VSYS", "power"),
    (38, "GND", "ground"),
    (37, "3V3_EN", "system"),
    (36, "3V3(OUT)", "power"),
    (35, "ADC_VREF", "system"),
    (34, "GP28 / ADC2", "adc"),
    (33, "AGND", "ground"),
    (32, "GP27 / ADC1", "adc"),
    (31, "GP26 / ADC0", "adc"),
    (30, "RUN", "system"),
    (29, "GP22", "gpio"),
    (28, "GND", "ground"),
    (27, "GP21", "gpio"),
    (26, "GP20", "gpio"),
    (25, "GP19", "gpio"),
    (24, "GP18", "gpio"),
    (23, "GND", "ground"),
    (22, "GP17", "gpio"),
    (21, "GP16", "gpio"),
]

PIN_COLORS = {
    "gpio": "#206b53",
    "adc": "#805a21",
    "power": "#913b48",
    "ground": "#414957",
    "system": "#55427f",
}

PIN_DESCRIPTIONS = {
    "gpio": "Digitalni GPIO: INPUT, OUTPUT ili DISABLED.",
    "adc": (
        "GPIO sa ADC funkcijom. Digitalni rezimi su dostupni; "
        "podrzano je i analogno citanje (ADC)."
    ),
    "power": "Pin za napajanje; nije digitalni GPIO.",
    "ground": "Referentna masa (GND); nema softverski rezim.",
    "system": "Sistemski pin; nije dostupan za GPIO konfiguraciju.",
}


class PinSyncWorker(QThread):
    """Ocitava svih 26 GPIO pinova bez blokiranja Qt GUI niti.

    Svaki upit ide kroz PicoHID red komandi, tako da samo njegov
    centralni I/O worker direktno cita i pise USB HID izvestaje.
    """

    pin_received = Signal(object)
    sync_error = Signal(str)

    def __init__(self, pico, pins, parent=None):
        super().__init__(parent)
        self.pico = pico
        self.pins = tuple(pins)

    def run(self):
        for pin in self.pins:
            if self.isInterruptionRequested():
                return
            try:
                info = self.pico.get_pin_info(pin)
            except Exception as error:
                self.sync_error.emit(f"GP{pin}: {error}")
                return
            self.pin_received.emit(info)


class ADCMonitorWorker(QThread):
    """Ocitava sve konfigurisane ADC pinove u pozadini.

    Samo PicoHID I/O worker direktno pristupa USB HID uredjaju.
    Ova nit koristi postojeci red komandi (pico.read_adc).
    """

    sample_received = Signal(object)
    sample_error = Signal(int, str)

    def __init__(self, pico, parent=None):
        super().__init__(parent)
        self.pico = pico
        self._pins = ()
        self._pins_lock = threading.Lock()
        self._stop_requested = threading.Event()

    def set_pins(self, pins):
        with self._pins_lock:
            self._pins = tuple(sorted(set(pins)))

    def stop(self):
        self._stop_requested.set()

    def run(self):
        while not self._stop_requested.is_set():
            cycle_started = time.monotonic()
            with self._pins_lock:
                pins = self._pins

            for pin in pins:
                if self._stop_requested.is_set():
                    break
                try:
                    reading = self.pico.read_adc(pin)
                except Exception as error:
                    self.sample_error.emit(pin, str(error))
                else:
                    self.sample_received.emit(reading)

            elapsed = time.monotonic() - cycle_started
            self._stop_requested.wait(max(0.01, 0.1 - elapsed))


class PicoWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.pico = None
        self.pin_buttons = {}
        self.selected_gpio_pin = None
        self.applied_mode = None


        self.pin_cache = {}
        self.adc_cache = {}
        self._adc_errors_announced = set()
        self.pin_activity_until = {}
        self.pin_base_text = {}
        self.pin_meta = {}
        self._last_sequence = None
        self.stream_enabled = False

        self.pin_sync_worker = None
        self.pin_sync_count = 0
        self.pin_sync_error = None
        self._pins_with_live_event = set()
        self._disconnect_after_sync = False
        self._close_after_sync = False



        self.adc_worker = None
        self._disconnect_after_adc = False
        self._close_after_adc = False

        self.setWindowTitle("Pico W - GPIO Controller")
        self.resize(1050, 850)
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #101722;
                color: #e5eaf2;
                font-family: "Segoe UI";
                font-size: 13px;
            }
            QPushButton#actionButton {
                background-color: #286f91;
                color: white;
                padding: 9px 16px;
                border: none;
                border-radius: 7px;
                font-weight: bold;
            }
            QPushButton#actionButton:hover {
                background-color: #3587ad;
            }
            QPushButton#actionButton:disabled {
                background-color: #354453;
                color: #9aa7b5;
            }
            QComboBox {
                padding: 6px;
                background: #1d2939;
                border: 1px solid #536679;
                border-radius: 5px;
            }
            QComboBox QAbstractItemView {
                background: #1d2939;
                color: #e5eaf2;
                selection-background-color: #286f91;
            }
        """)
        self.setup_ui()

        self.event_timer = QTimer(self)
        self.event_timer.setInterval(50)
        self.event_timer.timeout.connect(self.process_gpio_events)


    def setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Raspberry Pi Pico W")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 26px; font-weight: bold;")
        subtitle = QLabel("USB HID GPIO Controller - Pin Overview")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("color: #a9b8c9;")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        connection_row = QHBoxLayout()
        self.status_label = QLabel("● Disconnected")
        self.status_label.setStyleSheet("color: #f07178; font-size: 16px;")
        self.connect_button = QPushButton("Connect")
        self.disconnect_button = QPushButton("Disconnect")
        for button in (self.connect_button, self.disconnect_button):
            button.setObjectName("actionButton")
        self.disconnect_button.setEnabled(False)
        self.connect_button.clicked.connect(self.connect_pico)
        self.disconnect_button.clicked.connect(self.disconnect_pico)
        connection_row.addWidget(self.status_label)
        connection_row.addStretch()
        connection_row.addWidget(self.connect_button)
        connection_row.addWidget(self.disconnect_button)
        layout.addLayout(connection_row)

        self.info_label = QLabel("Connect Pico W to verify HID communication.")
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info_label.setStyleSheet("color: #a9b8c9;")
        layout.addWidget(self.info_label)

        legend = QHBoxLayout()
        for category, label in [
            ("gpio", "GPIO"),
            ("adc", "GPIO + ADC"),
            ("power", "Power"),
            ("ground", "GND"),
            ("system", "System"),
        ]:
            item = QLabel("  " + label + "  ")
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setStyleSheet(
                f"background-color: {PIN_COLORS[category]};"
                "border-radius: 6px; padding: 7px; font-weight: bold;"
            )
            legend.addWidget(item)
        legend.addStretch()
        layout.addLayout(legend)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        pin_container = QWidget()
        pin_layout = QGridLayout(pin_container)
        pin_layout.setContentsMargins(10, 12, 10, 12)
        pin_layout.setHorizontalSpacing(14)
        pin_layout.setVerticalSpacing(5)

        board = QFrame()
        board.setMinimumWidth(230)
        board.setStyleSheet("""
            QFrame {
                background-color: #165c47;
                border: 2px solid #3d9479;
                border-radius: 15px;
            }
        """)
        board_layout = QVBoxLayout(board)
        board_layout.setContentsMargins(16, 18, 16, 18)
        usb = QLabel("USB")
        usb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        usb.setStyleSheet(
            "background-color: #9da8b5; color: #15202d;"
            "border-radius: 5px; padding: 12px; font-weight: bold;"
        )
        board_layout.addWidget(usb)
        board_layout.addStretch()
        board_name = QLabel("PICO W")
        board_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        board_name.setStyleSheet("font-size: 25px; font-weight: bold; border: none;")
        processor = QLabel("RP2040")
        processor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        processor.setStyleSheet("color: #b6e5d4; border: none;")
        board_layout.addWidget(board_name)
        board_layout.addWidget(processor)
        board_layout.addStretch()
        footer = QLabel("USB HID\nGPIO Manager")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setStyleSheet("color: #b6e5d4; border: none;")
        board_layout.addWidget(footer)
        pin_layout.addWidget(board, 0, 1, 20, 1)

        for row in range(20):
            left_button = self.create_pin_button(LEFT_PINS[row], "left")
            right_button = self.create_pin_button(RIGHT_PINS[row], "right")
            pin_layout.addWidget(left_button, row, 0)
            pin_layout.addWidget(right_button, row, 2)
        scroll.setWidget(pin_container)
        layout.addWidget(scroll, 1)

        # Panel sa detaljima pina. Prikazuje se tek kada izaberemo pin.
        self.details_panel = QFrame()
        self.details_panel.setObjectName("pinDetailsPanel")
        self.details_panel.setStyleSheet(
            "QFrame#pinDetailsPanel { background-color: #1d2939;"
            "border: 1px solid #35465b; border-radius: 8px; }"
        )
        details_layout = QVBoxLayout(self.details_panel)
        details_layout.setContentsMargins(12, 10, 12, 10)
        details_layout.setSpacing(8)

        details_header = QHBoxLayout()
        self.details_title = QLabel("Pin details")
        self.details_title.setStyleSheet("font-size: 15px; font-weight: bold;")
        details_header.addWidget(self.details_title)
        details_header.addStretch()

        self.close_pin_button = QPushButton("✕")
        self.close_pin_button.setToolTip("Close pin details")
        self.close_pin_button.setFixedSize(30, 30)
        self.close_pin_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_pin_button.setStyleSheet(
            "QPushButton { background-color: #354453; color: #e5eaf2;"
            "border: none; border-radius: 5px; font-size: 16px; }"
            "QPushButton:hover { background-color: #a33a46; color: white; }"
        )
        self.close_pin_button.clicked.connect(self.close_pin_details)
        details_header.addWidget(self.close_pin_button)
        details_layout.addLayout(details_header)

        self.pin_details = QLabel("Select a pin to view its information.")
        self.pin_details.setWordWrap(True)
        self.pin_details.setMinimumHeight(44)
        self.pin_details.setStyleSheet(
            "background-color: #172231; border: 1px solid #35465b;"
            "border-radius: 8px; padding: 10px;"
        )
        details_layout.addWidget(self.pin_details)

        self.create_config_panel(details_layout)
        self.details_panel.setVisible(False)
        layout.addWidget(self.details_panel)


        events_panel = QFrame()
        events_panel.setStyleSheet(
            "QFrame { background-color: #172231;"
            "border: 1px solid #35465b; border-radius: 8px; }"
        )
        events_layout = QVBoxLayout(events_panel)
        events_layout.setContentsMargins(12, 9, 12, 9)
        events_layout.setSpacing(6)
        events_header = QHBoxLayout()
        self.event_status_label = QLabel("● GPIO monitoring inactive")
        self.event_status_label.setStyleSheet(
            "color: #a9b8c9; border: none; font-weight: bold;"
        )
        events_header.addWidget(self.event_status_label)
        events_header.addStretch()
        clear_log_button = QPushButton("Clear history")
        clear_log_button.setObjectName("actionButton")
        clear_log_button.clicked.connect(self.clear_event_history)
        events_header.addWidget(clear_log_button)
        events_layout.addLayout(events_header)
        self.event_log = QPlainTextEdit()
        self.event_log.setReadOnly(True)
        self.event_log.document().setMaximumBlockCount(400)
        self.event_log.setFixedHeight(112)
        self.event_log.setPlaceholderText(
            "GPIO dogadjaji ce se prikazati nakon povezivanja i promene INPUT pina."
        )
        self.event_log.setStyleSheet(
            "background: #101722; border: 1px solid #35465b;"
            "border-radius: 5px; font-family: Consolas; font-size: 12px;"
        )
        events_layout.addWidget(self.event_log)
        layout.addWidget(events_panel)

    def create_pin_button(self, pin_data, side):
        physical, name, category = pin_data
        if side == "left":
            text, alignment = f"{physical:02d}  ●  {name}", "left"
        else:
            text, alignment = f"{name}  ●  {physical:02d}", "right"
        button = QPushButton(text)
        button.setMinimumHeight(34)
        button.setMinimumWidth(190)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        color = PIN_COLORS[category]
        button.setStyleSheet(
            "QPushButton {"
            f"background-color: {color};"
            "color: white; border: 1px solid #64748b; border-radius: 6px;"
            f"padding: 7px; text-align: {alignment}; font-weight: bold;"
            "}"
            "QPushButton:hover { border: 2px solid white; }"
        )
        button.clicked.connect(
            lambda checked=False, p=physical, n=name, c=category:
                self.show_pin_info(p, n, c)
        )
        self.pin_buttons[physical] = button
        if category in ("gpio", "adc"):
            pin = int(name.split(" /")[0][2:])
            self.pin_base_text[pin] = text
            self.pin_meta[pin] = (physical, side, category)
        return button

    def create_config_panel(self, parent_layout):
        self.config_panel = QFrame()
        self.config_panel.setStyleSheet(
            "QFrame#configPanel { background: #1d2939;"
            "border: 1px solid #35465b; border-radius: 8px; }"
        )
        self.config_panel.setObjectName("configPanel")
        panel_layout = QVBoxLayout(self.config_panel)
        panel_layout.setSpacing(8)

        self.config_title = QLabel("GPIO configuration")
        self.config_title.setStyleSheet("font-weight: bold; font-size: 15px;")
        panel_layout.addWidget(self.config_title)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Mode:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["DISABLED", "INPUT", "OUTPUT"])
        controls.addWidget(self.mode_combo)
        self.pull_label = QLabel("Pull:")
        controls.addWidget(self.pull_label)
        self.pull_combo = QComboBox()
        self.pull_combo.addItems(["UP", "DOWN", "NONE"])
        controls.addWidget(self.pull_combo)

        self.apply_button = QPushButton("Apply mode")
        self.apply_button.setObjectName("actionButton")
        self.apply_button.clicked.connect(self.apply_pin_mode)
        controls.addWidget(self.apply_button)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setObjectName("actionButton")
        self.refresh_button.clicked.connect(self.refresh_pin_info)
        controls.addWidget(self.refresh_button)
        panel_layout.addLayout(controls)

        output_controls = QHBoxLayout()
        self.pin_state_label = QLabel("Current state: unknown")
        output_controls.addWidget(self.pin_state_label)
        output_controls.addStretch()
        self.high_button = QPushButton("HIGH")
        self.low_button = QPushButton("LOW")
        for button in (self.high_button, self.low_button):
            button.setObjectName("actionButton")
        self.high_button.clicked.connect(lambda: self.write_selected_pin(1))
        self.low_button.clicked.connect(lambda: self.write_selected_pin(0))
        output_controls.addWidget(self.high_button)
        output_controls.addWidget(self.low_button)
        panel_layout.addLayout(output_controls)

        self.adc_panel = QFrame()
        self.adc_panel.setStyleSheet(
            "QFrame { background-color: #172231;"
            "border: 1px solid #35465b; border-radius: 7px; }"
        )
        adc_layout = QVBoxLayout(self.adc_panel)
        adc_layout.setContentsMargins(12, 9, 12, 9)
        adc_header = QHBoxLayout()
        self.adc_voltage_label = QLabel("Voltage: -- V")
        self.adc_voltage_label.setStyleSheet(
            "font-size: 16px; font-weight: bold; border: none;"
        )
        self.adc_percent_label = QLabel("Level: -- %")
        self.adc_percent_label.setStyleSheet(
            "font-size: 16px; font-weight: bold; border: none;"
        )
        adc_header.addWidget(self.adc_voltage_label)
        adc_header.addStretch()
        adc_header.addWidget(self.adc_percent_label)
        adc_layout.addLayout(adc_header)
        self.adc_panel.setVisible(False)
        panel_layout.addWidget(self.adc_panel)

        self.mode_combo.currentTextChanged.connect(self.update_controls)
        self.config_panel.setVisible(False)
        parent_layout.addWidget(self.config_panel)
        self.update_controls()

    def clear_event_history(self):
        self.event_log.clear()

    def update_pin_indicator(self, pin):
        """Prikaz trenutnog stanja i nedavne aktivnosti samo za GPIO."""
        meta = self.pin_meta.get(pin)
        if meta is None:
            return

        physical, side, category = meta
        button = self.pin_buttons[physical]
        info = self.pin_cache.get(pin, {})
        mode = info.get("mode")
        value = info.get("value")
        text = self.pin_base_text[pin]

        if mode == "INPUT":
            level = "?" if value is None else ("HIGH" if value else "LOW")
            text += f"  | IN {level}"
        elif mode == "OUTPUT":
            level = "?" if value is None else ("HIGH" if value else "LOW")
            text += f"  | OUT {level}"
        elif mode == "DISABLED":
            text += "  | OFF"
        elif mode == "ADC":
            sample = self.adc_cache.get(pin)
            if sample is None:
                text += "  | ADC --"
            else:
                text += f"  | ADC {sample['percent']}%"

        button.setText(text)
        recent = (
            mode == "INPUT"
            and time.monotonic() < self.pin_activity_until.get(pin, 0)
        )
        background = PIN_COLORS[category]
        border = "#ffc857" if recent else "#64748b"
        border_width = 3 if recent else 1
        alignment = "left" if side == "left" else "right"
        button.setStyleSheet(
            "QPushButton {"
            f"background-color: {background};"
            f"border: {border_width}px solid {border};"
            "color: white; border-radius: 6px; padding: 7px;"
            f"text-align: {alignment}; font-weight: bold;"
            "} QPushButton:hover { border: 2px solid white; }"
        )

    def process_gpio_events(self):
        """Qt nit azurira UI; HID citanje radi u PicoHID worker niti."""
        if self.pico is None or not self.stream_enabled:
            return

        for event in self.pico.get_events(max_count=128):
            if event.get("type") == "lost":
                self._last_sequence = None
                self.event_log.appendPlainText(
                    "[WARNING] Izgubljeni GPIO dogadjaji: "
                    + event.get("source", "unknown")
                    + ". Osvezi stanje pina pomocu Refresh."
                )
                continue

            if event.get("type") != "gpio":
                continue

            pin = event["pin"]
            value = event["value"]
            sequence = event["sequence"]
            if self._last_sequence is not None:
                expected = (self._last_sequence + 1) % 256
                if sequence != expected:
                    self.event_log.appendPlainText(
                        "[WARNING] Preskocen redni broj HID dogadjaja "
                        f"(ocekivan {expected}, primljen {sequence})."
                    )
            self._last_sequence = sequence

            previous = self.pin_cache.get(pin, {})
            self.pin_cache[pin] = {
                "pin": pin,
                "mode": "INPUT",
                "value": value,
                "pull": previous.get("pull"),
            }
            self._pins_with_live_event.add(pin)
            self.pin_activity_until[pin] = time.monotonic() + 2.5
            self.update_pin_indicator(pin)

            level = "HIGH" if value else "LOW"
            now = datetime.now().strftime("%H:%M:%S")
            self.event_log.appendPlainText(
                f"[{now}] GP{pin} -> {level} "
                f"| seq={sequence} | Pico={event['timestamp_ms']} ms"
            )
            if self.selected_gpio_pin == pin and self.applied_mode == "INPUT":
                self.display_pin_state(self.pin_cache[pin])

        # Uklanjamo vizuelno isticanje posle 2.5 sekunde.
        now = time.monotonic()
        expired = [pin for pin, until in self.pin_activity_until.items()
                   if now >= until]
        for pin in expired:
            del self.pin_activity_until[pin]
            self.update_pin_indicator(pin)

    def close_pin_details(self):
        # Zatvaranje panela ne menja konfiguraciju na Pico W.
        self.details_panel.setVisible(False)
        self.selected_gpio_pin = None
        self.applied_mode = None
        self.update_controls()

    def _set_available_modes(self, pin):
        """ADC se nudi samo za GP26, GP27 i GP28."""
        previous = self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        modes = ["DISABLED", "INPUT", "OUTPUT"]
        if pin in PicoHID.ADC_PINS:
            modes.append("ADC")
        self.mode_combo.addItems(modes)
        self.mode_combo.blockSignals(previous)

    def show_pin_info(self, physical, name, category):
        self.details_title.setText(f"{name} — physical pin {physical}")
        self.pin_details.setText(
            f"Physical pin {physical} | {name}\n"
            + PIN_DESCRIPTIONS[category]
        )
        self.details_panel.setVisible(True)
        if category not in ("gpio", "adc"):
            self.selected_gpio_pin = None
            self.applied_mode = None
            self.config_panel.setVisible(False)
            return

        # Za 'GP26 / ADC0' uzimamo prefiks 'GP26'.
        self.selected_gpio_pin = int(name.split(" /")[0][2:])
        self.applied_mode = None
        self.config_title.setText(f"GP{self.selected_gpio_pin} configuration")
        self._set_available_modes(self.selected_gpio_pin)
        self.mode_combo.setCurrentText("DISABLED")
        self.pull_combo.setCurrentText("UP")
        self.pin_state_label.setText("Current state: not loaded")
        self.config_panel.setVisible(True)
        self.update_controls()
        if self.pico is not None:
            # Tokom sinhronizacije podatke isporucuje PinSyncWorker.
            # Ne saljemo dodatni blokirajuci HID zahtev iz GUI niti.
            if self._sync_running():
                cached = self.pin_cache.get(self.selected_gpio_pin)
                if cached is not None:
                    self._show_cached_pin(cached)
                else:
                    self.pin_state_label.setText("Loading GPIO state...")
            else:
                self.refresh_pin_info()

    def _sync_running(self):
        return (self.pin_sync_worker is not None
                and self.pin_sync_worker.isRunning())

    def _show_cached_pin(self, info):
        """Prikazuje stvarnu konfiguraciju bez slanja nove HID komande."""
        self.applied_mode = info["mode"]
        self.mode_combo.setCurrentText(info["mode"])
        self.pull_combo.setCurrentText(info["pull"] or "UP")
        self.display_pin_state(info)
        self.update_controls()

    def update_controls(self, *_):
        connected = (self.pico is not None
                     and self.selected_gpio_pin is not None
                     and not self._sync_running())
        self.mode_combo.setEnabled(connected)
        is_input = self.mode_combo.currentText() == "INPUT"
        # Pull ima smisla samo u INPUT rezimu: sakrijemo i naziv i izbor.
        self.pull_label.setVisible(is_input)
        self.pull_combo.setVisible(is_input)
        self.pull_combo.setEnabled(connected and is_input)
        self.apply_button.setEnabled(connected)
        self.refresh_button.setEnabled(connected)
        can_write = (
            connected
            and self.applied_mode == "OUTPUT"
            and self.mode_combo.currentText() == "OUTPUT"
        )
        self.high_button.setEnabled(can_write)
        self.low_button.setEnabled(can_write)

        adc_selected = (
            self.selected_gpio_pin in PicoHID.ADC_PINS
            and self.mode_combo.currentText() == "ADC"
        )
        self.adc_panel.setVisible(adc_selected)
        self.pin_state_label.setVisible(not adc_selected)
        self.high_button.setVisible(not adc_selected)
        self.low_button.setVisible(not adc_selected)
        if adc_selected:
            self._display_adc_reading(self.selected_gpio_pin)

    def _display_adc_reading(self, pin):
        if pin is None or self.applied_mode != "ADC":
            self.adc_voltage_label.setText("Voltage: -- V")
            self.adc_percent_label.setText("Level: -- %")
            return

        sample = self.adc_cache.get(pin)
        if sample is None:
            self.adc_voltage_label.setText("Voltage: -- V")
            self.adc_percent_label.setText("Level: -- %")
            return

        self.adc_voltage_label.setText(f"Voltage: {sample['voltage']:.3f} V")
        self.adc_percent_label.setText(f"Level: {sample['percent']}%")

    def refresh_pin_info(self):
        if self.pico is None or self.selected_gpio_pin is None:
            return
        pin = self.selected_gpio_pin
        try:
            info = self.pico.get_pin_info(pin)
        except Exception as error:
            QMessageBox.warning(self, "Read GPIO error", str(error))
            return

        self.applied_mode = info["mode"]
        self.pin_cache[pin] = info
        if info["mode"] != "ADC":
            self.adc_cache.pop(pin, None)
        self._sync_adc_monitored_pins()
        self.update_pin_indicator(pin)
        self.mode_combo.setCurrentText(info["mode"])
        self.pull_combo.setCurrentText(info["pull"] or "UP")
        self.display_pin_state(info)
        self.update_controls()

    def display_pin_state(self, info):
        if info["mode"] == "ADC":
            self.pin_state_label.setText("Applied: ADC")
            self._display_adc_reading(info["pin"])
            return
        value = info["value"]
        level = "N/A" if value is None else ("HIGH" if value else "LOW")
        self.pin_state_label.setText(
            f"Applied: {info['mode']} | State: {level}"
        )

    def apply_pin_mode(self):
        if self.pico is None or self.selected_gpio_pin is None:
            return
        pin = self.selected_gpio_pin
        new_mode = self.mode_combo.currentText()
        pull = self.pull_combo.currentText() if new_mode == "INPUT" else "NONE"

        if new_mode == "OUTPUT" and self.applied_mode != "OUTPUT":
            confirmation = QMessageBox.question(
                self,
                "Confirm OUTPUT mode",
                f"GP{pin} will actively drive LOW when OUTPUT is enabled.\n\n"
                "Make sure it is not connected to an external voltage "
                "source or an incompatible circuit. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmation != QMessageBox.StandardButton.Yes:
                self.refresh_pin_info()
                return

        try:
            info = self.pico.set_pin_mode(pin, new_mode, pull)
        except Exception as error:
            QMessageBox.warning(self, "GPIO configuration error", str(error))
            self.refresh_pin_info()
            return

        self.applied_mode = info["mode"]
        self.pin_cache[pin] = info
        self.adc_cache.pop(pin, None)
        self._adc_errors_announced.discard(pin)
        self._sync_adc_monitored_pins()
        self._pins_with_live_event.discard(pin)
        self.pin_activity_until.pop(pin, None)
        self.update_pin_indicator(pin)
        self.display_pin_state(info)
        self.update_controls()

    def write_selected_pin(self, value):
        if (
            self.pico is None
            or self.selected_gpio_pin is None
            or self.applied_mode != "OUTPUT"
        ):
            return
        pin = self.selected_gpio_pin
        try:
            self.pico.set_digital(pin, value)
            self.refresh_pin_info()
        except Exception as error:
            QMessageBox.warning(self, "GPIO output error", str(error))

    def start_pin_sync(self):
        """Pokrece citanje stanja svih dostupnih GPIO pinova u pozadini."""
        if self.pico is None or self._sync_running():
            return

        self.pin_sync_count = 0
        self.pin_sync_error = None
        self.info_label.setText("Synchronizing GPIO pins: 0/26")

        worker = PinSyncWorker(self.pico, PicoHID.VALID_PINS, self)
        self.pin_sync_worker = worker
        worker.pin_received.connect(self.on_pin_sync_info)
        worker.sync_error.connect(self.on_pin_sync_error)
        worker.finished.connect(self.on_pin_sync_finished)
        worker.start()
        self.update_controls()

    def on_pin_sync_info(self, info):
        if self.pico is None:
            return
        pin = info["pin"]
        # GPIO_EVENT primljen tokom sinhronizacije moze biti sveziji
        # od GET_PIN_INFO odgovora. Ne prepisujemo noviji signal.
        previous = self.pin_cache.get(pin)
        if (pin in self._pins_with_live_event
                and info["mode"] == "INPUT"
                and previous is not None):
            info["value"] = previous["value"]

        self.pin_cache[pin] = info
        self.pin_sync_count += 1
        self.update_pin_indicator(pin)
        self.info_label.setText(
            f"Synchronizing GPIO pins: {self.pin_sync_count}/26"
        )
        if self.selected_gpio_pin == pin:
            self._show_cached_pin(info)

    def on_pin_sync_error(self, message):
        self.pin_sync_error = message
        self.event_log.appendPlainText(
            "[WARNING] GPIO sync interrupted: " + message
        )

    def on_pin_sync_finished(self):
        worker = self.pin_sync_worker
        self.pin_sync_worker = None
        if worker is not None:
            worker.deleteLater()
        self.update_controls()

        if self._close_after_sync:
            QTimer.singleShot(0, self.close)
            return
        if self._disconnect_after_sync:
            self._disconnect_after_sync = False
            QTimer.singleShot(0, self.disconnect_pico)
            return

        if self.pico is None:
            return
        if self.pin_sync_error is not None:
            self.info_label.setText(
                "GPIO sync incomplete ({} of 26): {}".format(
                    self.pin_sync_count, self.pin_sync_error
                )
            )
        else:
            self.info_label.setText(
                "Pico W connected. All 26 GPIO pin states synchronized."
            )
            self.event_log.appendPlainText(
                "[SYSTEM] Synchronized all 26 GPIO pins."
            )

        self.start_adc_monitor()

    def start_adc_monitor(self):
        if self.pico is None or self.adc_worker is not None:
            return
        worker = ADCMonitorWorker(self.pico, self)
        worker.sample_received.connect(self.on_adc_sample)
        worker.sample_error.connect(self.on_adc_error)
        worker.finished.connect(self.on_adc_monitor_finished)
        self.adc_worker = worker
        self._sync_adc_monitored_pins()
        worker.start()

    def _sync_adc_monitored_pins(self):
        if self.adc_worker is None:
            return
        pins = [pin for pin, info in self.pin_cache.items()
                if info.get("mode") == "ADC" and pin in PicoHID.ADC_PINS]
        self.adc_worker.set_pins(pins)

    def on_adc_sample(self, reading):
        if self.pico is None:
            return
        pin = reading["pin"]
        if self.pin_cache.get(pin, {}).get("mode") != "ADC":
            return  # Zakasneli odgovor nakon promene rezima.

        reference_voltage = reading["reference_voltage"]
        voltage = max(0.0, min(reference_voltage, reading["voltage"]))
        # Tacnih 0 V prikazujemo kao 0%. Ostale vrednosti 1..100%.
        percent = max(0, min(100, round(voltage / reference_voltage * 100)))
        if voltage > 0 and percent == 0:
            percent = 1

        self.adc_cache[pin] = {
            "voltage": voltage,
            "reference_voltage": reference_voltage,
            "percent": percent,
        }
        self._adc_errors_announced.discard(pin)
        self.update_pin_indicator(pin)
        if self.selected_gpio_pin == pin and self.applied_mode == "ADC":
            self._display_adc_reading(pin)

    def on_adc_error(self, pin, error):
        if self.pin_cache.get(pin, {}).get("mode") != "ADC":
            return
        if pin not in self._adc_errors_announced:
            self._adc_errors_announced.add(pin)
            self.event_log.appendPlainText(
                f"[WARNING] GP{pin} ADC read: {error}"
            )

    def on_adc_monitor_finished(self):
        worker = self.adc_worker
        self.adc_worker = None
        if worker is not None:
            worker.deleteLater()

        if self._close_after_adc:
            self._close_after_adc = False
            QTimer.singleShot(0, self.close)
        elif self._disconnect_after_adc:
            self._disconnect_after_adc = False
            QTimer.singleShot(0, self.disconnect_pico)

    def connect_pico(self):
        if self.pico is not None:
            return
        pico = PicoHID()
        try:
            pico.connect()
            pico.ping()
            pico.set_event_stream(True)
        except Exception as error:
            try:
                pico.close()
            except Exception:
                pass
            QMessageBox.critical(self, "Connection Error", str(error))
            return

        self.pico = pico
        self.stream_enabled = True
        self._last_sequence = None
        self.pin_cache.clear()
        self.adc_cache.clear()
        self._adc_errors_announced.clear()
        self.pin_activity_until.clear()
        self._pins_with_live_event.clear()
        self._disconnect_after_sync = False
        self._close_after_sync = False
        self._disconnect_after_adc = False
        self._close_after_adc = False
        for pin in self.pin_meta:
            self.update_pin_indicator(pin)
        self.event_status_label.setText("● Live GPIO monitoring active")
        self.event_status_label.setStyleSheet(
            "color: #52d6a4; border: none; font-weight: bold;"
        )
        self.event_log.appendPlainText("[SYSTEM] GPIO listener ukljucen.")
        self.event_timer.start()
        self.status_label.setText("● Connected")
        self.status_label.setStyleSheet("color: #52d6a4; font-size: 16px;")
        self.info_label.setText("Pico W connected. PING/PONG verified.")
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(True)
        self.start_pin_sync()

    def disconnect_pico(self):
        if self.pico is None:
            return
        if self._sync_running():
            self._disconnect_after_sync = True
            self.pin_sync_worker.requestInterruption()
            self.disconnect_button.setEnabled(False)
            self.info_label.setText("Ending GPIO synchronization...")
            return
        if self.adc_worker is not None:
            self._disconnect_after_adc = True
            self.adc_worker.stop()
            self.disconnect_button.setEnabled(False)
            self.info_label.setText("Stopping ADC monitoring...")
            return
        try:
            self.pico.close()
        except Exception as error:
            QMessageBox.warning(self, "Disconnect Error", str(error))
            return
        self.event_timer.stop()
        self.stream_enabled = False
        self.pico = None
        self.applied_mode = None
        self.pin_cache.clear()
        self.adc_cache.clear()
        self._adc_errors_announced.clear()
        self.pin_activity_until.clear()
        self._pins_with_live_event.clear()
        for pin in self.pin_meta:
            self.update_pin_indicator(pin)
        self.event_status_label.setText("● GPIO monitoring inactive")
        self.event_status_label.setStyleSheet(
            "color: #a9b8c9; border: none; font-weight: bold;"
        )
        self.event_log.appendPlainText("[SYSTEM] GPIO listener iskljucen.")
        self.status_label.setText("● Disconnected")
        self.status_label.setStyleSheet("color: #f07178; font-size: 16px;")
        self.info_label.setText("Pico W disconnected.")
        self.connect_button.setEnabled(True)
        self.disconnect_button.setEnabled(False)
        self.pin_state_label.setText("Current state: disconnected")
        self.update_controls()

    def closeEvent(self, event):
        if self._sync_running():
            self._close_after_sync = True
            self.pin_sync_worker.requestInterruption()
            self.info_label.setText("Closing after GPIO synchronization...")
            event.ignore()
            return
        if self.adc_worker is not None:
            self._close_after_adc = True
            self.adc_worker.stop()
            self.info_label.setText("Closing after ADC monitoring stops...")
            event.ignore()
            return
        if self.pico is not None:
            try:
                self.pico.close()
            except Exception:
                event.ignore()
                QMessageBox.warning(
                    self, "Disconnect Error", "Could not safely close the HID connection."
                )
                return
        self.event_timer.stop()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = PicoWindow()
    window.show()
    sys.exit(app.exec())

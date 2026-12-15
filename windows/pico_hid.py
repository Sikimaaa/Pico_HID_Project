"""Windows USB HID interface for a CircuitPython Raspberry Pi Pico W.

Vendor-defined, unnumbered HID reports: 8 bytes of payload.
Commands are serialized by one worker; asynchronous GPIO events are queued.
"""

import queue
import threading
import time
from collections import deque

import hid


class PicoHID:
    VID = 0x239A
    PID = 0x8120
    USAGE_PAGE = 0xFF00
    USAGE = 0x01

    VALID_PINS = tuple(range(23)) + (26, 27, 28)
    ADC_PINS = (26, 27, 28)

    MODE_CODES = {
        "DISABLED": 0,
        "INPUT": 1,
        "OUTPUT": 2,
        "ADC": 3,
        "PWM": 4,
    }

    PULL_CODES = {
        "NONE": 0,
        "UP": 1,
        "DOWN": 2,
    }

    def __init__(self):
        self.device = None

        # Red zahteva; jedan HID worker salje i cita sve izvestaje.
        self._commands = queue.Queue()

        # Spontani GPIO dogadjaji; GUI ih samo preuzima.
        self._events = deque(maxlen=256)
        self._events_lock = threading.Lock()
        self._host_events_lost = False

        self._stop = threading.Event()
        self._worker = None
        self._worker_error = None
        self._streaming = False

    def connect(self):
        if self.device is not None:
            raise RuntimeError("Already connected")

        devices = hid.enumerate(self.VID, self.PID)

        for info in devices:
            if (
                info.get("usage_page") == self.USAGE_PAGE
                and info.get("usage") == self.USAGE
            ):
                device = hid.device()
                device.open_path(info["path"])

                self.device = device
                self._worker_error = None
                self._streaming = False
                self._stop.clear()

                self._worker = threading.Thread(
                    target=self._io_loop,
                    daemon=True,
                )
                self._worker.start()
                print("Connected to Pico W!")
                return

        raise RuntimeError("Pico HID device not found!")

    def _push_event(self, event):
        with self._events_lock:
            if len(self._events) == self._events.maxlen:
                self._host_events_lost = True
            self._events.append(event)

    def _io_loop(self):
        # Samo ova nit koristi device.write() i device.read().
        pending = None
        deadline = 0.0

        try:
            while not self._stop.is_set():
                if pending is None:
                    try:
                        payload, expected, reply = self._commands.get_nowait()
                    except queue.Empty:
                        pass
                    else:
                        try:
                            written = self.device.write(bytes([0]) + payload)
                            if written != 9:
                                raise OSError("Incomplete HID write")

                            pending = (expected, reply)
                            deadline = time.monotonic() + 2.0
                        except Exception as error:
                            reply.put(error)

                received = self.device.read(8, 40)
                if received:
                    report = bytes(received)
                    if len(report) != 8:
                        if pending is not None:
                            pending[1].put(RuntimeError("Invalid HID report length"))
                            pending = None
                        continue

                    code = report[0]

                    if code == 0x90:
                        self._push_event({
                            "type": "gpio",
                            "pin": report[1],
                            "value": report[2],
                            "sequence": report[3],
                            "timestamp_ms": int.from_bytes(report[4:8], "little"),
                        })

                    elif code == 0x91:
                        self._push_event({
                            "type": "lost",
                            "source": "pico",
                        })

                    elif pending is not None:
                        expected, reply = pending
                        if code == 0xE0:
                            reply.put(RuntimeError(
                                "Pico error {} (command=0x{:02X}, pin={})".format(
                                    report[1], report[2], report[3]
                                )
                            ))
                        elif code != expected:
                            reply.put(RuntimeError(
                                "Unexpected HID response: {}".format(list(report))
                            ))
                        else:
                            reply.put(report)
                        pending = None

                if pending is not None and time.monotonic() >= deadline:
                    pending[1].put(TimeoutError("Pico did not respond!"))
                    pending = None

        except Exception as error:
            self._worker_error = error

        finally:
            self._stop.set()
            reason = self._worker_error or ConnectionError("HID connection closed")

            if pending is not None:
                pending[1].put(reason)

            while True:
                try:
                    _, _, reply = self._commands.get_nowait()
                    reply.put(reason)
                except queue.Empty:
                    break

    def _request(self, payload, expected_code):
        if self.device is None or self._stop.is_set():
            raise ConnectionError("Pico is not connected")

        if len(payload) != 8:
            raise ValueError("HID payload must contain 8 bytes")

        reply = queue.Queue(maxsize=1)
        self._commands.put((bytes(payload), expected_code, reply))

        try:
            result = reply.get(timeout=4.0)
        except queue.Empty:
            raise TimeoutError("HID request timed out")

        if isinstance(result, Exception):
            raise result
        return result

    def _check_pin(self, pin):
        if type(pin) is not int or pin not in self.VALID_PINS:
            raise ValueError("Unsupported GPIO pin")

    def ping(self):
        report = self._request([0x01, 0, 0, 0, 0, 0, 0, 0], 0x81)
        if report[1:5] != b"PONG":
            raise RuntimeError("Invalid PONG response")
        return report

    def set_digital(self, pin, value):
        self._check_pin(pin)
        if type(value) is not int or value not in (0, 1):
            raise ValueError("Value must be 0 or 1")

        report = self._request(
            [0x02, pin, value, 0, 0, 0, 0, 0], 0x82
        )
        if report[1] != pin or report[2] != value:
            raise RuntimeError("Incorrect SET_DIGITAL acknowledgement")
        return report[2]

    @staticmethod
    def _parse_pin_info(report, pin):
        if report[1] != pin:
            raise RuntimeError("Response belongs to another pin")

        modes = {0: "DISABLED", 1: "INPUT", 2: "OUTPUT", 3: "ADC", 4: "PWM"}
        pulls = {0: "NONE", 1: "UP", 2: "DOWN"}

        mode = modes.get(report[2])
        if mode is None:
            raise RuntimeError("Unknown GPIO mode in response")

        value = None if report[3] == 0xFF else report[3]
        if mode in ("ADC", "PWM"):
            # ADC i PWM nemaju digitalno HIGH/LOW stanje.
            value = None

        return {
            "pin": pin,
            "mode": mode,
            "value": value,
            "pull": pulls.get(report[4]) if mode == "INPUT" else None,
        }

    def set_pin_mode(self, pin, mode, pull="UP"):
        self._check_pin(pin)
        mode = mode.upper()
        pull = pull.upper()

        if mode not in self.MODE_CODES:
            raise ValueError("Invalid GPIO mode")
        if pull not in self.PULL_CODES:
            raise ValueError("Invalid pull setting")
        if mode == "ADC" and pin not in self.ADC_PINS:
            raise ValueError("ADC is only available on GP26, GP27 and GP28")

        # Pull konfiguracija ima znacaj samo za digitalni INPUT.
        pull_code = self.PULL_CODES[pull] if mode == "INPUT" else 0
        report = self._request(
            [0x03, pin, self.MODE_CODES[mode], pull_code, 0, 0, 0, 0],
            0x83,
        )
        return self._parse_pin_info(report, pin)

    def get_pin_info(self, pin):
        self._check_pin(pin)
        report = self._request([0x04, pin, 0, 0, 0, 0, 0, 0], 0x84)
        return self._parse_pin_info(report, pin)

    def read_adc(self, pin):
        """Read a GP26/GP27/GP28 analog input configured in ADC mode.

        Firmware reply (8 bytes):
        [0x86, pin, raw_lo, raw_hi, vref_mv_lo, vref_mv_hi, 0, 0].
        """
        self._check_pin(pin)
        if pin not in self.ADC_PINS:
            raise ValueError("ADC is only available on GP26, GP27 and GP28")

        report = self._request([0x06, pin, 0, 0, 0, 0, 0, 0], 0x86)
        if report[1] != pin:
            raise RuntimeError("ADC response belongs to another pin")

        raw = int.from_bytes(report[2:4], "little")
        reference_mv = int.from_bytes(report[4:6], "little")
        if reference_mv <= 0:
            raise RuntimeError("Invalid ADC reference voltage")

        reference_voltage = reference_mv / 1000.0
        return {
            "pin": pin,
            "raw": raw,
            "voltage": raw * reference_voltage / 65535,
            "reference_voltage": reference_voltage,
        }

    def set_pwm(self, pin, duty_cycle):
        """Postavlja PWM izlaz (0..65535); pin prethodno mora biti u PWM rezimu.

        HID zahtev: [0x07, pin, duty_lo, duty_hi, 0, 0, 0, 0]
        Potvrda:    [0x87, pin, duty_lo, duty_hi, 0, 0, 0, 0]
        """
        self._check_pin(pin)
        if type(duty_cycle) is not int or not 0 <= duty_cycle <= 65535:
            raise ValueError("PWM duty_cycle must be an integer 0..65535")

        duty_lo = duty_cycle & 0xFF
        duty_hi = (duty_cycle >> 8) & 0xFF
        report = self._request(
            [0x07, pin, duty_lo, duty_hi, 0, 0, 0, 0], 0x87
        )
        if report[1] != pin or report[2] != duty_lo or report[3] != duty_hi:
            raise RuntimeError("Incorrect PWM acknowledgement")
        return duty_cycle

    def set_event_stream(self, enabled):
        enabled = int(bool(enabled))
        report = self._request([0x05, enabled, 0, 0, 0, 0, 0, 0], 0x85)
        if report[1] != enabled:
            raise RuntimeError("Incorrect event stream acknowledgement")
        self._streaming = bool(enabled)
        return self._streaming

    def get_events(self, max_count=16):
        if max_count < 1:
            return []
        result = []
        with self._events_lock:
            if self._host_events_lost:
                result.append({"type": "lost", "source": "windows"})
                self._host_events_lost = False

            while self._events and len(result) < max_count:
                result.append(self._events.popleft())
        return result

    def close(self):
        if self.device is None:
            return

        if self._streaming and not self._stop.is_set():
            try:
                self.set_event_stream(False)
            except (OSError, RuntimeError, TimeoutError, ConnectionError):
                pass

        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=1.0)
            if self._worker.is_alive():
                raise RuntimeError("HID thread still active; device not closed")

        self.device.close()
        self.device = None
        self._worker = None
        self._streaming = False

"""Pico W CircuitPython firmware: USB HID GPIO, ADC and PWM command handler.

Copy this file to CIRCUITPY/code.py. Requires gpio_controller.py and
custom 8-byte vendor HID interface defined in boot.py.
"""
import time
import usb_hid

from gpio_controller import GPIOController


# HID komande (Windows -> Pico)
CMD_PING = 0x01
CMD_SET_DIGITAL = 0x02
CMD_SET_PIN_MODE = 0x03
CMD_GET_PIN_INFO = 0x04
CMD_SET_EVENT_STREAM = 0x05
CMD_READ_ADC = 0x06
CMD_SET_PWM = 0x07

# HID odgovori (Pico -> Windows)
RESP_PONG = 0x81
RESP_DIGITAL_ACK = 0x82
RESP_MODE_ACK = 0x83
RESP_PIN_INFO = 0x84
RESP_STREAM_ACK = 0x85
RESP_ADC = 0x86
RESP_PWM_ACK = 0x87

# Asinhrone poruke
EVENT_GPIO = 0x90
EVENT_LOST = 0x91

# Greske
RESP_ERROR = 0xE0

# Numericke vrednosti za GPIO rezime
MODES = {
    0: "DISABLED",
    1: "INPUT",
    2: "OUTPUT",
    3: "ADC",
    4: "PWM",
}

MODE_CODES = {
    "DISABLED": 0,
    "INPUT": 1,
    "OUTPUT": 2,
    "ADC": 3,
    "PWM": 4,
}

PULLS = {
    0: "NONE",
    1: "UP",
    2: "DOWN",
}

PULL_CODES = {
    None: 0,
    "NONE": 0,
    "UP": 1,
    "DOWN": 2,
}


# Pronadji nas vendor-defined HID interfejs.
hid_device = None

for device in usb_hid.devices:
    if device.usage_page == 0xFF00 and device.usage == 0x01:
        hid_device = device
        break

if hid_device is None:
    raise RuntimeError("Custom HID device not found!")

gpio = GPIOController()

# Streaming ostaje iskljucen dok ga Windows izricito ne ukljuci.
stream_enabled = False
event_sequence = 0
pending_event = None
overflow_pending = False

print("Pico HID GPIO + ADC + PWM Manager ready!")


def error_response(error_code, command=0, pin=0):
    return bytes([
        RESP_ERROR, error_code, command, pin,
        0, 0, 0, 0
    ])


def pin_info_response(response_type, pin):
    info = gpio.get_pin_info(pin)

    mode = MODE_CODES[info["mode"]]
    value = info["value"]

    # Za DISABLED, ADC i PWM ne postoji obicna HIGH/LOW vrednost.
    if value is None:
        value = 0xFF

    pull = PULL_CODES[info["pull"]]

    return bytes([
        response_type, pin, mode, value,
        pull, 0, 0, 0
    ])


def adc_response(pin):
    reading = gpio.read_adc(pin)

    # CircuitPython vraca ADC u 16-bitnom opsegu (0..65535).
    raw = int(reading["raw"])

    # Saljemo i referentni napon u milivoltima (uint16), tako da
    # Windows ne mora da pretpostavlja da je Vref tacno 3.3 V.
    reference_mv = int(round(reading["reference_voltage"] * 1000))

    return bytes([
        RESP_ADC,
        pin,
        raw & 0xFF,
        (raw >> 8) & 0xFF,
        reference_mv & 0xFF,
        (reference_mv >> 8) & 0xFF,
        0, 0
    ])


def handle_command(report):
    global stream_enabled
    global event_sequence
    global pending_event
    global overflow_pending

    if len(report) != 8:
        return error_response(1)

    command = report[0]
    pin = report[1]

    try:
        if command == CMD_PING:
            return bytes([
                RESP_PONG, 80, 79, 78, 71,
                0, 0, 0
            ])

        elif command == CMD_SET_DIGITAL:
            value = report[2]

            if pin not in gpio.VALID_PINS or value not in (0, 1):
                return error_response(1, command, pin)

            gpio.write_pin(pin, value)

            return bytes([
                RESP_DIGITAL_ACK, pin,
                gpio.get_pin_state(pin),
                0, 0, 0, 0, 0
            ])

        elif command == CMD_SET_PIN_MODE:
            mode_code = report[2]
            pull_code = report[3]

            if pin not in gpio.VALID_PINS:
                return error_response(1, command, pin)

            if mode_code not in MODES or pull_code not in PULLS:
                return error_response(1, command, pin)

            # GPIOController proverava i da ADC mogu biti samo
            # GP26, GP27 i GP28, te pravilno oslobadja stare resurse.
            gpio.set_mode(
                pin,
                MODES[mode_code],
                pull=PULLS[pull_code]
            )

            return pin_info_response(RESP_MODE_ACK, pin)

        elif command == CMD_GET_PIN_INFO:
            if pin not in gpio.VALID_PINS:
                return error_response(1, command, pin)

            return pin_info_response(RESP_PIN_INFO, pin)

        elif command == CMD_SET_EVENT_STREAM:
            enabled = report[1]

            if enabled not in (0, 1):
                return error_response(1, command)

            if enabled:
                # Pocetak nove sesije: cistimo stare GPIO dogadjaje.
                gpio.get_events(128)
                gpio.events_lost()

                event_sequence = 0
                pending_event = None
                overflow_pending = False
            else:
                pending_event = None
                overflow_pending = False

            stream_enabled = bool(enabled)

            return bytes([
                RESP_STREAM_ACK, enabled,
                0, 0, 0, 0, 0, 0
            ])

        elif command == CMD_READ_ADC:
            if pin not in gpio.ADC_PINS:
                return error_response(1, command, pin)

            # GPIOController prijavljuje gresku ako pin nije u ADC rezimu.
            return adc_response(pin)

        elif command == CMD_SET_PWM:
            if pin not in gpio.VALID_PINS:
                return error_response(1, command, pin)

            # Report: [0x07, GPIO, duty_low, duty_high, 0, 0, 0, 0]
            duty_cycle = report[2] | (report[3] << 8)
            gpio.set_pwm(pin, duty_cycle)

            # Potvrda: [0x87, GPIO, duty_low, duty_high, 0, 0, 0, 0]
            return bytes([
                RESP_PWM_ACK, pin,
                duty_cycle & 0xFF,
                (duty_cycle >> 8) & 0xFF,
                0, 0, 0, 0
            ])

        else:
            return error_response(2, command)

    except (ValueError, RuntimeError, TypeError) as error:
        print("GPIO/ADC command error:", error)
        return error_response(3, command, pin)


def make_event_report(event, sequence):
    timestamp = event["timestamp"] & 0xFFFFFFFF

    return bytes([
        EVENT_GPIO,
        event["pin"],
        event["value"],
        sequence,
        timestamp & 0xFF,
        (timestamp >> 8) & 0xFF,
        (timestamp >> 16) & 0xFF,
        (timestamp >> 24) & 0xFF,
    ])


while True:
    report = hid_device.get_last_received_report()

    if report is not None:
        response = handle_command(report)
        hid_device.send_report(response)

    elif stream_enabled:
        if gpio.events_lost():
            overflow_pending = True

        if overflow_pending:
            try:
                hid_device.send_report(bytes([
                    EVENT_LOST, 1,
                    0, 0, 0, 0, 0, 0
                ]))
                overflow_pending = False
            except OSError:
                pass
        else:
            if pending_event is None:
                events = gpio.get_events(max_count=1)
                if events:
                    pending_event = events[0]

            if pending_event is not None:
                event_report = make_event_report(
                    pending_event,
                    event_sequence
                )

                try:
                    hid_device.send_report(event_report)
                    pending_event = None
                    event_sequence = (event_sequence + 1) % 256
                except OSError:
                    pass

    time.sleep(0.01)

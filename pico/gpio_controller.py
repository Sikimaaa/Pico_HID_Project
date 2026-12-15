import board
import digitalio
import keypad
import analogio
import pwmio


class GPIOController:
    # GPIO pinovi dostupni na Raspberry Pi Pico W
    VALID_PINS = tuple(range(23)) + (26, 27, 28)
    ADC_PINS = (26, 27, 28)

    MODE_INPUT = "INPUT"
    MODE_OUTPUT = "OUTPUT"
    MODE_ADC = "ADC"
    MODE_PWM = "PWM"

    PWM_FREQUENCY_HZ = 1000  # Hardware PWM, stabilan bez Windows petlje
    MODE_DISABLED = "DISABLED"

    MAX_BUFFERED_EVENTS = 128

    def __init__(self):
        # Konfiguracija pinova
        self._modes = {}
        self._outputs = {}       # pin -> DigitalInOut
        self._adcs = {}          # pin -> analogio.AnalogIn
        self._pwms = {}          # pin -> pwmio.PWMOut
        self._pulls = {}
        self._input_states = {}

        # Pozadinsko pracenje digitalnih ulaza
        self._scanners = {}
        self._events = []
        self._events_lost = False

        # Kompatibilnost sa postojecim LED testom
        self.set_mode(15, self.MODE_OUTPUT)

    def _validate_pin(self, pin):
        if type(pin) is not int or pin not in self.VALID_PINS:
            raise ValueError("Unsupported GPIO pin")

    def _board_pin(self, pin):
        return getattr(board, "GP" + str(pin))

    def _initial_input_state(self, pin, pull):
        temporary = digitalio.DigitalInOut(self._board_pin(pin))

        try:
            pull_mode = None
            if pull == "UP":
                pull_mode = digitalio.Pull.UP
            elif pull == "DOWN":
                pull_mode = digitalio.Pull.DOWN

            temporary.switch_to_input(pull=pull_mode)
            return int(temporary.value)
        finally:
            temporary.deinit()

    def _collect_group_events(self, pull):
        info = self._scanners.get(pull)
        if info is None:
            return

        scanner, pins = info
        while True:
            event = scanner.events.get()
            if event is None:
                break

            pin = pins[event.key_number]
            value = (0 if event.pressed else 1) if pull == "UP" else (1 if event.pressed else 0)
            self._input_states[pin] = value
            self._events.append({
                "pin": pin,
                "value": value,
                "timestamp": event.timestamp
            })

            if len(self._events) > self.MAX_BUFFERED_EVENTS:
                self._events.pop(0)
                self._events_lost = True

        if scanner.events.overflowed:
            self._events_lost = True
            scanner.events.clear()

    def _collect_all_events(self):
        for pull in tuple(self._scanners):
            self._collect_group_events(pull)

    def _rebuild_scanner(self, pull):
        self._collect_group_events(pull)

        old = self._scanners.pop(pull, None)
        if old is not None:
            old[0].deinit()

        pins = tuple(
            pin for pin in self.VALID_PINS
            if self._modes.get(pin) == self.MODE_INPUT
            and self._pulls.get(pin) == pull
        )

        if not pins:
            return

        scanner = keypad.Keys(
            tuple(self._board_pin(pin) for pin in pins),
            value_when_pressed=(pull != "UP"),
            pull=(pull != "NONE"),
            interval=0.01,
            max_events=64,
            debounce_threshold=2
        )
        self._scanners[pull] = (scanner, pins)
        scanner.reset()

    def set_mode(self, pin, mode, pull="UP"):
        self._validate_pin(pin)

        mode = mode.upper()
        pull = pull.upper()

        if mode not in (
            self.MODE_INPUT,
            self.MODE_OUTPUT,
            self.MODE_ADC,
            self.MODE_PWM,
            self.MODE_DISABLED
        ):
            raise ValueError("Invalid GPIO mode")

        if mode == self.MODE_INPUT and pull not in ("UP", "DOWN", "NONE"):
            raise ValueError("Invalid pull configuration")

        if mode == self.MODE_ADC and pin not in self.ADC_PINS:
            raise ValueError("ADC is supported only on GP26, GP27 and GP28")

        old_mode = self.get_mode(pin)

        if old_mode == mode:
            if mode != self.MODE_INPUT:
                return
            if self._pulls[pin] == pull:
                return

        # Oslobadjamo resurse prethodnog rezima
        if old_mode == self.MODE_OUTPUT:
            self._outputs.pop(pin).deinit()

        elif old_mode == self.MODE_INPUT:
            old_pull = self._pulls[pin]
            self._collect_group_events(old_pull)

            del self._pulls[pin]
            self._input_states.pop(pin, None)
            self._modes.pop(pin, None)
            self._rebuild_scanner(old_pull)

        elif old_mode == self.MODE_ADC:
            self._adcs.pop(pin).deinit()

        elif old_mode == self.MODE_PWM:
            self._pwms.pop(pin).deinit()

        self._modes.pop(pin, None)

        if mode == self.MODE_DISABLED:
            return

        if mode == self.MODE_OUTPUT:
            output = digitalio.DigitalInOut(self._board_pin(pin))
            output.switch_to_output(value=False)
            self._outputs[pin] = output
            self._modes[pin] = self.MODE_OUTPUT

        elif mode == self.MODE_INPUT:
            state = self._initial_input_state(pin, pull)
            self._input_states[pin] = state
            self._pulls[pin] = pull
            self._modes[pin] = self.MODE_INPUT
            self._rebuild_scanner(pull)

        elif mode == self.MODE_ADC:
            adc = analogio.AnalogIn(self._board_pin(pin))
            self._adcs[pin] = adc
            self._modes[pin] = self.MODE_ADC

        elif mode == self.MODE_PWM:
            # GP15 LED koristi RP2040 hardverski PWM, 1 kHz.
            pwm = pwmio.PWMOut(
                self._board_pin(pin),
                duty_cycle=0,
                frequency=self.PWM_FREQUENCY_HZ,
            )
            self._pwms[pin] = pwm
            self._modes[pin] = self.MODE_PWM

    def get_mode(self, pin):
        self._validate_pin(pin)
        return self._modes.get(pin, self.MODE_DISABLED)

    def write_pin(self, pin, value):
        self._validate_pin(pin)

        if self.get_mode(pin) != self.MODE_OUTPUT:
            raise RuntimeError("Pin is not OUTPUT")

        if value not in (0, 1):
            raise ValueError("Value must be 0 or 1")

        self._outputs[pin].value = bool(value)

    def set_pwm(self, pin, duty_cycle):
        """Postavlja 16-bitni PWM duty cycle (0..65535) na PWM izlazu."""
        self._validate_pin(pin)
        if self.get_mode(pin) != self.MODE_PWM:
            raise RuntimeError("Pin is not configured as PWM")
        if type(duty_cycle) is not int or not 0 <= duty_cycle <= 65535:
            raise ValueError("PWM duty_cycle must be between 0 and 65535")

        self._pwms[pin].duty_cycle = duty_cycle
        return duty_cycle

    def get_pin_state(self, pin):
        self._validate_pin(pin)
        mode = self.get_mode(pin)

        if mode == self.MODE_OUTPUT:
            return int(self._outputs[pin].value)

        if mode == self.MODE_INPUT:
            self._collect_all_events()
            return self._input_states[pin]

        # ADC i PWM nemaju obicno digitalno HIGH/LOW stanje.
        # Koristi read_adc(pin) za analogno ocitavanje.
        return None

    def read_adc(self, pin):
        self._validate_pin(pin)

        if self.get_mode(pin) != self.MODE_ADC:
            raise RuntimeError("Pin is not configured as ADC")

        adc = self._adcs[pin]
        raw = adc.value
        reference_voltage = adc.reference_voltage

        return {
            "pin": pin,
            "raw": raw,                           # 0..65535
            "voltage": raw * reference_voltage / 65535,
            "reference_voltage": reference_voltage
        }

    def get_pin_info(self, pin):
        self._validate_pin(pin)
        mode = self.get_mode(pin)

        return {
            "pin": pin,
            "mode": mode,
            "value": self.get_pin_state(pin),
            "pull": self._pulls.get(pin)
        }

    def get_events(self, max_count=16):
        self._collect_all_events()

        if max_count < 1:
            return []

        result = self._events[:max_count]
        del self._events[:max_count]
        return result

    def events_lost(self):
        self._collect_all_events()
        result = self._events_lost
        self._events_lost = False
        return result

    # Kompatibilnost sa postojecim code.py
    def set_digital(self, value, pin=15):
        self.write_pin(pin, value)

    def get_digital(self, pin=15):
        return self.get_pin_state(pin)

    def deinit(self):
        for scanner, pins in self._scanners.values():
            scanner.deinit()

        for output in self._outputs.values():
            output.deinit()

        for adc in self._adcs.values():
            adc.deinit()

        for pwm in self._pwms.values():
            pwm.deinit()

        self._scanners.clear()
        self._outputs.clear()
        self._adcs.clear()
        self._pwms.clear()
        self._modes.clear()
        self._pulls.clear()
        self._input_states.clear()
        self._events.clear()

import time
from pico_hid import PicoHID

ADC_PIN = 26
LED_PIN = 15
SAMPLE_INTERVAL_S = 0.05     # 10 ADC ocitavanja/s
MIN_DUTY_CHANGE = 64        # Smanjuje suvisne USB komande zbog ADC suma
PRINT_INTERVAL_S = 0.5       # Ne zatrpavamo terminal


def main():
    pico = PicoHID()
    connected = False
    pwm_configured = False
    adc_configured = False
    last_duty = None
    last_print = 0.0

    try:
        pico.connect()
        connected = True
        pico.ping()

        # GP15 je prvo izlaz u PWM rezimu; pocetni duty_cycle je 0.
        pico.set_pin_mode(LED_PIN, "PWM")
        pwm_configured = True
        pico.set_pwm(LED_PIN, 0)

        # GP26 meri potenciometar (0..3.3 V).
        pico.set_pin_mode(ADC_PIN, "ADC")
        adc_configured = True

        print("Potenciometar GP26 -> LED GP15 (PWM, 1 kHz)")
        print("Okreci potenciometar da menjas osvetljenje LED diode.")
        print("Za prekid pritisni Ctrl+C.\n")

        while True:
            reading = pico.read_adc(ADC_PIN)
            duty_cycle = reading["raw"]  # 0..65535 -> 0..65535

            # Osvetljenje prati ADC. Dovoljno je osveziti PWM kada
            # se duty primetno promeni, jer RP2040 sam generise PWM.
            if (last_duty is None or
                    abs(duty_cycle - last_duty) >= MIN_DUTY_CHANGE or
                    duty_cycle in (0, 65535) and duty_cycle != last_duty):
                pico.set_pwm(LED_PIN, duty_cycle)
                last_duty = duty_cycle

            now = time.monotonic()
            if now - last_print >= PRINT_INTERVAL_S:
                level = round(duty_cycle * 100 / 65535)
                print(
                    "GP26: {:.3f} V ({:3d}%) | GP15 PWM: {:3d}%".format(
                        reading["voltage"], level,
                        round((last_duty or 0) * 100 / 65535)
                    )
                )
                last_print = now

            time.sleep(SAMPLE_INTERVAL_S)

    except KeyboardInterrupt:
        print("\nKraj testa.")
    except Exception as error:
        print("Greska:", error)
    finally:
        if connected:
            # LED gasimo i PWM pin vracamo u obicni OUTPUT LOW
            # kako postojeci GUI ponovo moze da se koristi bez izmena.
            if pwm_configured:
                try:
                    pico.set_pwm(LED_PIN, 0)
                except Exception as error:
                    print("Nije moguce postaviti PWM na 0:", error)

                try:
                    pico.set_pin_mode(LED_PIN, "OUTPUT")
                    pico.set_digital(LED_PIN, 0)
                except Exception as error:
                    print("Nije moguce vratiti GP15 na OUTPUT LOW:", error)

            if adc_configured:
                try:
                    pico.set_pin_mode(ADC_PIN, "DISABLED")
                except Exception as error:
                    print("Nije moguce osloboditi GP26:", error)

            try:
                pico.close()
            except Exception as error:
                print("Greska pri zatvaranju HID veze:", error)


if __name__ == "__main__":
    main()

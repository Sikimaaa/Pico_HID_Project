import time

from pico_hid import PicoHID

BUTTON_PIN = 14
LED_PIN = 15


def main():
    pico = PicoHID()
    connected = False
    led_on = False

    try:
        pico.connect()
        connected = True
        pico.ping()

        # Priprema hardvera postojecim API metodama.
        pico.set_pin_mode(BUTTON_PIN, "INPUT", "UP")
        pico.set_pin_mode(LED_PIN, "OUTPUT")
        pico.set_digital(LED_PIN, 0)

        # Pico spontano salje promene digitalnih ulaza.
        pico.set_event_stream(True)

        print("GP14: dugme -> GND (INPUT, pull-up)")
        print("GP15: LED (OUTPUT)")
        print("Svaki pritisak dugmeta menja LED ON/OFF.")
        print("Za izlaz pritisni Ctrl+C.\n")

        while True:
            # get_events() preuzima vec pristigle poruke iz reda.
            # Ne cita direktno USB i ne salje READ_DIGITAL zahteve.
            for event in pico.get_events(max_count=64):
                if event.get("type") == "lost":
                    print("[UPOZORENJE] Izgubljeni GPIO dogadjaji:",
                          event.get("source"))
                    continue

                if event.get("type") != "gpio":
                    continue

                if event.get("pin") != BUTTON_PIN:
                    continue

                if event.get("value") == 0:  # Pritisak: active-low
                    led_on = not led_on
                    pico.set_digital(LED_PIN, int(led_on))
                    print("GP14: PRITISNUTO -> GP15 LED:",
                          "ON" if led_on else "OFF")

                elif event.get("value") == 1:  # Otpustanje
                    print("GP14: OTPUSTENO (LED zadrzava stanje)")

            # Smanjuje opterecenje procesora; HID listener vec radi
            # u pozadini unutar klase PicoHID.
            time.sleep(0.03)

    except KeyboardInterrupt:
        print("\nZatvaranje programa...")
    except Exception as error:
        print("Greska:", error)
    finally:
        if connected:
            # Zavrsetak: zaustavi streaming i ugasi LED.
            try:
                pico.set_event_stream(False)
            except Exception as error:
                print("Nije moguce zaustaviti streaming:", error)

            try:
                pico.set_digital(LED_PIN, 0)
            except Exception as error:
                print("Nije moguce ugasiti LED:", error)

            try:
                pico.close()
            except Exception as error:
                print("Greska pri zatvaranju HID veze:", error)


if __name__ == "__main__":
    main()

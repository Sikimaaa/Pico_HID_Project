
import threading

from pico_hid import PicoHID


def show_help():
    print("\n=== Pico W GPIO Controller ===")
    print("Commands:")
    print("  ping")
    print("  on [pin]          - HIGH (default: GP15)")
    print("  off [pin]         - LOW  (default: GP15)")
    print("  mode <pin> in up")
    print("  mode <pin> in down")
    print("  mode <pin> in none")
    print("  mode <pin> out")
    print("  mode <pin> disabled")
    print("  info <pin>")
    print("  listen            - Start GPIO events")
    print("  stop              - Stop GPIO events")
    print("  help")
    print("  exit")


def print_gpio_events(pico, stop_event):


    while not stop_event.is_set():
        events = pico.get_events(max_count=64)

        for event in events:
            if event["type"] == "gpio":
                pin = event["pin"]
                value = event["value"]
                sequence = event["sequence"]
                timestamp = event["timestamp_ms"]

                level = "HIGH" if value else "LOW"

                print(
                    f"\n[GPIO EVENT] GP{pin} -> {level}"
                    f" | seq={sequence}"
                    f" | Pico time={timestamp}ms",
                    flush=True
                )

            elif event["type"] == "lost":
                print(
                    "\n[WARNING] GPIO events lost "
                    f"({event['source']}). "
                    "Use 'info <pin>' to check current state.",
                    flush=True
                )

        stop_event.wait(0.05)


def main():
    pico = PicoHID()

    monitor_stop = threading.Event()
    monitor_thread = None

    try:
        pico.connect()
        show_help()

        while True:
            try:
                text = input("\nEnter command: ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                break

            if not text:
                continue

            parts = text.split()
            command = parts[0]

            try:
                if command == "ping":
                    response = pico.ping()
                    print("Pico response:", list(response))

                elif command in ("on", "off"):
                    if len(parts) > 2:
                        print("Usage: on [pin] / off [pin]")
                        continue

                    pin = int(parts[1]) if len(parts) == 2 else 15
                    value = 1 if command == "on" else 0

                    state = pico.set_digital(pin, value)

                    print(
                        f"GP{pin} set to "
                        f"{'HIGH' if state else 'LOW'}"
                    )

                elif command == "mode":
                    if len(parts) not in (3, 4):
                        print("Usage: mode <pin> <mode> [pull]")
                        continue

                    pin = int(parts[1])

                    mode_names = {
                        "in": "INPUT",
                        "out": "OUTPUT",
                        "disabled": "DISABLED"
                    }

                    if parts[2] not in mode_names:
                        print("Invalid mode: in/out/disabled")
                        continue

                    mode = mode_names[parts[2]]

                    if mode == "INPUT":
                        pull = (
                            parts[3].upper()
                            if len(parts) == 4
                            else "UP"
                        )
                    else:
                        if len(parts) == 4:
                            print("Pull is only valid for INPUT")
                            continue

                        pull = "NONE"

                    info = pico.set_pin_mode(
                        pin, mode, pull
                    )

                    print("Pin configured:", info)

                elif command == "info":
                    if len(parts) != 2:
                        print("Usage: info <pin>")
                        continue

                    pin = int(parts[1])

                    info = pico.get_pin_info(pin)
                    print("Pin info:", info)

                elif command == "listen":
                    if monitor_thread is not None:
                        print("Listener already running!")
                        continue

                    pico.get_events(max_count=256)

                    pico.set_event_stream(True)

                    monitor_stop.clear()

                    monitor_thread = threading.Thread(
                        target=print_gpio_events,
                        args=(pico, monitor_stop),
                        daemon=True
                    )

                    monitor_thread.start()

                    print("GPIO listener started!")

                elif command == "stop":
                    if monitor_thread is None:
                        print("Listener is not running!")
                        continue

                    pico.set_event_stream(False)

                    monitor_stop.set()
                    monitor_thread.join(timeout=1.0)
                    monitor_thread = None

                    print("GPIO listener stopped!")

                elif command == "help":
                    show_help()

                elif command == "exit":
                    break

                else:
                    print("Unknown command. Type 'help'.")

            except Exception as error:
                print("Error:", error)

    finally:
        monitor_stop.set()

        if monitor_thread is not None:
            monitor_thread.join(timeout=1.0)

        pico.close()
        print("Connection closed.")


if __name__ == "__main__":
    main()

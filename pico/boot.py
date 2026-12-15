
import usb_hid

# Prilagodjeni USB HID Report Descriptor
HID_REPORT_DESCRIPTOR = bytes((
    0x06, 0x00, 0xFF,  # Usage Page: Vendor Defined (0xFF00)
    0x09, 0x01,        # Usage: 1
    0xA1, 0x01,        # Collection: Application

    0x15, 0x00,        # Logical Minimum: 0
    0x26, 0xFF, 0x00,  # Logical Maximum: 255
    0x75, 0x08,        # Report Size: 8 bits

    # Input Report: Pico -> Windows
    0x95, 0x08,        # Report Count: 8 bytes
    0x09, 0x01,        # Usage: 1
    0x81, 0x02,        # Input: Data, Variable, Absolute

    # Output Report: Windows -> Pico
    0x95, 0x08,        # Report Count: 8 bytes
    0x09, 0x01,        # Usage: 1
    0x91, 0x02,        # Output: Data, Variable, Absolute

    0xC0               # End Collection
))



pico_hid = usb_hid.Device(
    report_descriptor=HID_REPORT_DESCRIPTOR,
    usage_page=0xFF00,
    usage=0x01,
    report_ids=(0,),
    in_report_lengths=(8,),
    out_report_lengths=(8,)
)


usb_hid.enable((pico_hid,))

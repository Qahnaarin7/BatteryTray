"""Standard battery interfaces for USB HID peripherals and game controllers."""

import ctypes as ct
import logging
import re
from dataclasses import replace
from ctypes.wintypes import HANDLE, DWORD, LPCWSTR
from uuid import UUID

import hid
import winrt.windows.devices.power
from winrt.windows.gaming.input import RawGameController
from winrt.windows.system.power import BatteryStatus

from device_icons import hint
from bluetooth_battery import Device, PropertyKey, classify, present_device_ids

LOG = logging.getLogger(__name__)
HID_SUCCESS = 0x00110000
INVALID_HANDLE = ct.c_void_p(-1).value
USHORT, BYTE, LONG, ULONG, PTR = ct.c_ushort, ct.c_ubyte, ct.c_long, ct.c_ulong, ct.c_void_p
USB_RECEIVER_NAMES = {
    (0x045E, 0x02E6): "Xbox Wireless Adapter",
    (0x045E, 0x02FE): "Xbox Wireless Adapter",
    (0x046D, 0xC52B): "Logitech Unifying",
    (0x046D, 0xC532): "Logitech Unifying",
    (0x046D, 0xC548): "Logi Bolt",
}
USB_RADIO = re.compile(r"\b(?:2[.,]4\s*g(?:hz)?|unifying|logi\s+bolt|lightspeed)\b", re.I)
USB_DEVICE_ID = re.compile(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})\\", re.I)
BUS_DESCRIPTION = PropertyKey(
    (BYTE * 16).from_buffer_copy(UUID("540b947e-8b40-45bc-a8a2-6a0b894cbda2").bytes_le), 4,
)


def usb_receiver_name(vendor, product, name):
    known = USB_RECEIVER_NAMES.get((vendor, product))
    if known:
        return known
    normalized = name.casefold()
    if "bluetooth" in normalized or re.search(r"\b(?:wi[- ]?fi|wlan|802\.11[a-z]*)\b", normalized):
        return None
    if USB_RADIO.search(name) or re.search(
        r"\b(?:wireless|nano)\b.*\b(?:receiver|dongle|adapter)\b", normalized,
    ):
        return name
    return None


def usb_receivers(excluded):
    cfg = ct.WinDLL("cfgmgr32")
    pulong = ct.POINTER(ULONG)
    cfg.CM_Locate_DevNodeW.argtypes = [pulong, LPCWSTR, ULONG]
    cfg.CM_Get_DevNode_PropertyW.argtypes = [
        ULONG, ct.POINTER(PropertyKey), pulong, PTR, pulong, ULONG,
    ]
    devices = {}
    for instance in present_device_ids(cfg, "USB"):
        match = USB_DEVICE_ID.match(instance)
        if match is None:
            continue
        hardware = tuple(int(value, 16) for value in match.groups())
        if hardware in excluded:
            continue
        description = ct.create_unicode_buffer(256)
        node, kind, size = ULONG(), ULONG(), ULONG(ct.sizeof(description))
        if cfg.CM_Locate_DevNodeW(ct.byref(node), instance, 0):
            continue
        status = cfg.CM_Get_DevNode_PropertyW(
            node, ct.byref(BUS_DESCRIPTION), ct.byref(kind), description, ct.byref(size), 0,
        )
        name = description.value if status == 0 and kind.value == 0x12 else ""
        receiver = usb_receiver_name(*hardware, name)
        if receiver:
            devices.setdefault(hardware, []).append((receiver, instance.casefold()))
    return devices


class HidCaps(ct.Structure):
    _fields_ = [
        ("usage", USHORT), ("page", USHORT), ("input_length", USHORT),
        ("output_length", USHORT), ("feature_length", USHORT), ("reserved", USHORT * 17),
        ("links", USHORT), ("input_buttons", USHORT), ("input_values", USHORT),
        ("input_data", USHORT), ("output_buttons", USHORT), ("output_values", USHORT),
        ("output_data", USHORT), ("feature_buttons", USHORT), ("feature_values", USHORT),
        ("feature_data", USHORT),
    ]


class ValueCaps(ct.Structure):
    _fields_ = [
        ("page", USHORT), ("report_id", BYTE), ("alias", BYTE), ("bit_field", USHORT),
        ("link", USHORT), ("link_usage", USHORT), ("link_page", USHORT),
        ("is_range", BYTE), ("string_range", BYTE), ("designator_range", BYTE),
        ("absolute", BYTE), ("has_null", BYTE), ("reserved", BYTE), ("bit_size", USHORT),
        ("report_count", USHORT), ("reserved2", USHORT * 5), ("unit_exp", ULONG),
        ("units", ULONG), ("minimum", LONG), ("maximum", LONG), ("physical_min", LONG),
        ("physical_max", LONG), ("ranges", USHORT * 8),
    ]


def read_hid_level(driver, handle, data):
    caps = HidCaps()
    if driver.HidP_GetCaps(data, ct.byref(caps)) != HID_SUCCESS:
        return None
    for report_type, count, length, read in (
        (2, caps.feature_values, caps.feature_length, driver.HidD_GetFeature),
        (0, caps.input_values, caps.input_length, driver.HidD_GetInputReport),
    ):
        if not count or not length:
            continue
        for page, usage in ((0x06, 0x20), (0x85, 0x64)):
            values = (ValueCaps * count)()
            found = USHORT(count)
            if driver.HidP_GetSpecificValueCaps(
                    report_type, page, 0, usage, values, ct.byref(found), data) != HID_SUCCESS:
                continue
            for value in values[:found.value]:
                if value.minimum < 0 or value.minimum >= value.maximum:
                    continue
                report = (BYTE * length)()
                report[0] = value.report_id
                if not read(handle, report, length):
                    continue
                raw = ULONG()
                if driver.HidP_GetUsageValue(
                        report_type, page, value.link, usage, ct.byref(raw), data, report, length
                ) == HID_SUCCESS and value.minimum <= raw.value <= value.maximum:
                    if page == 0x85:
                        return raw.value if raw.value <= 100 else None
                    return round(100 * (raw.value - value.minimum) / (value.maximum - value.minimum))
    return None


def standard_hid_devices(excluded):
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [LPCWSTR, DWORD, DWORD, PTR, DWORD, DWORD, HANDLE]
    kernel.CreateFileW.restype = HANDLE
    kernel.CloseHandle.argtypes = [HANDLE]
    driver = ct.WinDLL("hid")
    driver.HidD_GetPreparsedData.argtypes = [HANDLE, ct.POINTER(PTR)]
    driver.HidD_FreePreparsedData.argtypes = [PTR]
    driver.HidP_GetCaps.argtypes = [PTR, ct.POINTER(HidCaps)]
    driver.HidP_GetSpecificValueCaps.argtypes = [
        ct.c_int, USHORT, USHORT, USHORT, ct.POINTER(ValueCaps), ct.POINTER(USHORT), PTR,
    ]
    driver.HidP_GetUsageValue.argtypes = [
        ct.c_int, USHORT, USHORT, USHORT, ct.POINTER(ULONG), PTR, PTR, ULONG,
    ]
    for read in (driver.HidD_GetFeature, driver.HidD_GetInputReport):
        read.argtypes = [HANDLE, PTR, ULONG]
        read.restype = BYTE
    driver.HidD_GetPreparsedData.restype = BYTE
    nodes = [
        node for node in hid.enumerate()
        if node.get("bus_type") == 1 and (node["vendor_id"], node["product_id"]) not in excluded
    ]
    receivers = usb_receivers(excluded)
    seen_receivers = set()
    devices = {}
    for node in nodes:
        vendor, product = node["vendor_id"], node["product_id"]
        name = (node.get("product_string") or "").strip() or f"USB {vendor:04X}:{product:04X}"
        receiver = usb_receiver_name(vendor, product, name)
        candidates = receivers.get((vendor, product), ())
        if not receiver and len(candidates) == 1:
            receiver = candidates[0][0]
        if receiver:
            seen_receivers.add((vendor, product))
        key = (vendor, product, node.get("serial_number") or name)
        identity = f"usb:{vendor:04X}:{product:04X}:{key[2]}"
        if receiver and key not in devices:
            devices[key] = Device(receiver, hint(receiver) or "usb", "USB", True,
                                  detail="заряд недоступний", identity=identity, usb_receiver=True)
        path = node["path"].decode("utf-8")
        handle = kernel.CreateFileW(path, 0, 3, None, 3, 0, None)
        if handle == INVALID_HANDLE:
            continue
        data = PTR()
        try:
            if not driver.HidD_GetPreparsedData(handle, ct.byref(data)):
                continue
            try:
                level = read_hid_level(driver, handle, data)
            finally:
                driver.HidD_FreePreparsedData(data)
        finally:
            kernel.CloseHandle(handle)
        if level is None:
            continue
        kind = {
            (1, 2): "mouse", (1, 4): "joystick", (1, 5): "controller",
            (1, 6): "keyboard", (0x84, 4): "ups",
            (13, 2): "pen", (13, 5): "touchpad", (13, 1): "tablet",
        }.get((node["usage_page"], node["usage"]))
        if kind is None:
            kind = classify(name, (), None, None, None, None)
            if kind == "bluetooth":
                kind = "usb"
        previous = devices.get(key)
        if previous is None or previous.level is None:
            devices[key] = Device(receiver or name, kind, "USB", True, level,
                                  identity=identity, usb_receiver=bool(receiver))
        else:
            devices[key] = replace(previous, level=min(previous.level, level))
    for hardware, attached in receivers.items():
        if hardware not in seen_receivers:
            for name, instance in attached:
                devices[instance] = Device(name, hint(name) or "usb", "USB", True, identity=f"pnp:{instance}",
                                           usb_receiver=True)
    return list(devices.values())


class XInputBattery(ct.Structure):
    _fields_ = [("battery_type", BYTE), ("level", BYTE)]


def xinput_devices():
    try:
        xinput = ct.WinDLL("xinput1_4.dll", winmode=0x800)
    except OSError:
        return []
    get_battery = xinput.XInputGetBatteryInformation
    get_battery.argtypes = [DWORD, BYTE, ct.POINTER(XInputBattery)]
    get_battery.restype = DWORD
    devices = []
    states = ("розряджено", "низький заряд", "середній заряд", "високий заряд")
    for index in range(4):
        battery = XInputBattery()
        if get_battery(index, 0, ct.byref(battery)) == 0 and battery.battery_type in (2, 3):
            if battery.level < len(states):
                devices.append(Device(f"Геймпад XInput {index + 1}", "controller", "XInput", True,
                                      detail=states[battery.level], identity=f"xinput:{index}"))
    return devices


def controller_devices():
    devices = []
    try:
        controllers = list(RawGameController.raw_game_controllers)
    except OSError as exc:
        LOG.debug("Windows game controllers unavailable: %r", exc)
        controllers = []
    for controller in controllers:
        try:
            report = controller.try_get_battery_report()
            if report is None or report.status == BatteryStatus.NOT_PRESENT:
                continue
            full = report.full_charge_capacity_in_milliwatt_hours
            remaining = report.remaining_capacity_in_milliwatt_hours
            if full and full > 0 and remaining is not None and 0 <= remaining <= full:
                detail = "заряджається" if report.status == BatteryStatus.CHARGING else ""
                devices.append(Device(controller.display_name or "Геймпад", "controller", "Windows",
                                      True, round(100 * remaining / full), detail,
                                      identity=f"controller:{controller.non_roamable_id}"))
        except OSError as exc:
            LOG.debug("Game controller battery unavailable: %r", exc)
    return devices or xinput_devices()

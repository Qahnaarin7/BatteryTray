"""Read paired Bluetooth accessories through Windows and GATT Battery Service."""

import asyncio
import ctypes as ct
import logging
import socket
import time
from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

import winrt.windows.foundation.collections
from winrt.windows.devices.bluetooth import BluetoothCacheMode, BluetoothDevice, BluetoothLEDevice
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicUuids, GattCommunicationStatus, GattServiceUuids,
)
from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind
from winrt.windows.foundation import IPropertyValue
from winrt.windows.storage.streams import DataReader

LOG = logging.getLogger(__name__)
AEP = "System.Devices.Aep."
PROPERTIES = {
    "DeviceAddress": "get_string",
    "ContainerId": "get_guid",
    "IsConnected": "get_boolean",
    "Category": "get_string_array",
    "Bluetooth.Cod.Major": "get_uint16",
    "Bluetooth.Cod.Minor": "get_uint16",
    "Bluetooth.Le.Appearance.Category": "get_uint16",
    "Bluetooth.Le.Appearance.Subcategory": "get_uint16",
}


@dataclass(frozen=True)
class Device:
    name: str
    kind: str
    connection: str
    connected: bool
    level: int | None = None
    detail: str = ""
    batteries: tuple[tuple[str, int, bool], ...] = ()
    identity: str = ""
    usb_receiver: bool = False


def classify(name, categories, appearance, subcategory, major, minor):
    categories = " ".join(categories).casefold()
    for token, kind in (
        ("mouse", "mouse"), ("keyboard", "keyboard"), ("gaming", "controller"),
        ("gamepad", "controller"), ("controller", "controller"),
        ("headphone", "headphones"), ("headset", "headphones"), ("earbud", "headphones"),
        ("speaker", "speaker"), ("phone", "phone"), ("watch", "watch"),
    ):
        if token in categories:
            return kind
    if appearance == 15:
        kind = {1: "keyboard", 2: "mouse", 3: "controller", 4: "controller"}.get(subcategory)
        if kind:
            return kind
    if appearance == 0x21 and subcategory in (1, 2, 3, 4, 5):
        return "speaker"
    if appearance in (0x25, 0x29):
        return "headphones"
    if appearance in (1, 3):
        return {1: "phone", 3: "watch"}[appearance]
    if major == 5 and minor is not None:
        if minor & 0x20:
            return "mouse"
        if minor & 0x10:
            return "keyboard"
        if (minor & 0x0F) in (1, 2):
            return "controller"
    if major == 4:
        if minor == 5:
            return "speaker"
        if minor in (1, 2, 6):
            return "headphones"
    if major == 2:
        return "phone"
    name = name.casefold()
    for tokens, kind in (
        (("mouse", "basilisk", "миша", "мишка"), "mouse"),
        (("keyboard", "клавіатур"), "keyboard"),
        (("gamepad", "controller", "контролер", "dualsense"), "controller"),
        (("buds", "headphones", "headset", "навушники"), "headphones"),
        (("speaker", "колонка"), "speaker"),
        (("watch", "годинник"), "watch"),
    ):
        if any(token in name for token in tokens):
            return kind
    return "bluetooth"


class PropertyKey(ct.Structure):
    _fields_ = [("guid", ct.c_ubyte * 16), ("pid", ct.c_ulong)]


BATTERY_KEY = PropertyKey(
    (ct.c_ubyte * 16).from_buffer_copy(UUID("104ea319-6ee2-4701-bd47-8ddbf425bbe5").bytes_le), 2,
)


def present_device_ids(cfg, enumerator):
    ulong = ct.c_ulong
    cfg.CM_Get_Device_ID_List_SizeW.argtypes = [ct.POINTER(ulong), ct.c_wchar_p, ulong]
    cfg.CM_Get_Device_ID_ListW.argtypes = [ct.c_wchar_p, ct.c_wchar_p, ulong, ulong]
    present_enumerator = 0x101
    size = ulong()
    if cfg.CM_Get_Device_ID_List_SizeW(ct.byref(size), enumerator, present_enumerator):
        return []
    ids = ct.create_unicode_buffer(size.value)
    if cfg.CM_Get_Device_ID_ListW(enumerator, ids, size, present_enumerator):
        return []
    return [instance for instance in ids[:].split("\0") if instance]


def windows_battery_levels(addresses):
    if not addresses:
        return {}
    cfg = ct.WinDLL("cfgmgr32")
    ulong = ct.c_ulong
    pulong = ct.POINTER(ulong)
    cfg.CM_Locate_DevNodeW.argtypes = [pulong, ct.c_wchar_p, ulong]
    cfg.CM_Get_DevNode_PropertyW.argtypes = [
        ulong, ct.POINTER(PropertyKey), pulong, ct.POINTER(ct.c_ubyte), pulong, ulong,
    ]
    levels = {}
    for enumerator in ("BTHLE", "BTHENUM", "BTHLEDEVICE"):
        for instance in present_device_ids(cfg, enumerator):
            address = next((value for value in addresses if value in instance.upper()), None)
            if address is None or address in levels:
                continue
            node = ulong()
            if cfg.CM_Locate_DevNodeW(ct.byref(node), instance, 0):
                continue
            kind, length, data = ulong(), ulong(1), ct.c_ubyte()
            status = cfg.CM_Get_DevNode_PropertyW(
                node, ct.byref(BATTERY_KEY), ct.byref(kind), ct.byref(data), ct.byref(length), 0,
            )
            if status == 0 and kind.value == 3 and length.value == 1 and data.value <= 100:
                levels[address] = data.value
    return levels


async def read_gatt_level(device_id):
    device = await BluetoothLEDevice.from_id_async(device_id)
    if device is None:
        return None
    services = []
    levels = []
    try:
        result = await device.get_gatt_services_for_uuid_with_cache_mode_async(
            GattServiceUuids.battery, BluetoothCacheMode.CACHED,
        )
        if result.status != GattCommunicationStatus.SUCCESS:
            return None
        services = list(result.services)
        for service in services:
            characteristics = await service.get_characteristics_for_uuid_with_cache_mode_async(
                GattCharacteristicUuids.battery_level, BluetoothCacheMode.CACHED,
            )
            if characteristics.status != GattCommunicationStatus.SUCCESS:
                continue
            for characteristic in characteristics.characteristics:
                result = await characteristic.read_value_with_cache_mode_async(BluetoothCacheMode.UNCACHED)
                if result.status == GattCommunicationStatus.SUCCESS and result.value.length == 1:
                    reader = DataReader.from_buffer(result.value)
                    try:
                        level = reader.read_byte()
                        if level <= 100:
                            levels.append(level)
                    finally:
                        reader.close()
    finally:
        for service in services:
            service.close()
        device.close()
    return min(levels) if levels else None


def read_redmi_buds(address):
    # GET_DEVICE_INFO, battery flag only. Port 6 is the model's RFCOMM service.
    request = bytes.fromhex("FE DC BA C4 02 00 05 0B 00 00 00 80 EF")
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM) as link:
        link.settimeout(3)
        link.connect((address, 6))
        link.sendall(request)
        deadline = time.monotonic() + 3
        pending = bytearray()
        while (remaining := deadline - time.monotonic()) > 0:
            link.settimeout(remaining)
            chunk = link.recv(1024)
            if not chunk:
                break
            pending.extend(chunk)
            while len(pending) >= 8:
                start = pending.find(b"\xfe\xdc\xba")
                if start < 0:
                    del pending[:-2]
                    break
                if start:
                    del pending[:start]
                if len(pending) < 8:
                    break
                length = int.from_bytes(pending[5:7], "big")
                if length > 1024:
                    del pending[0]
                    continue
                total = 8 + length
                if len(pending) < total:
                    break
                frame = bytes(pending[:total])
                del pending[:total]
                if (frame[3] & 0x80 or frame[4] != 2 or frame[7:11] != b"\x00\x0b\x04\x07"
                        or frame[-1] != 0xEF or length != 7):
                    continue
                return tuple(
                    (name, value & 0x7F, bool(value & 0x80))
                    for name, value in zip(("лівий", "правий", "футляр"), frame[11:14])
                    if (value & 0x7F) <= 100
                )
    return ()


async def endpoints(device_class):
    selector = device_class.get_device_selector_from_pairing_state(True)
    info = await DeviceInformation.find_all_async_with_kind_aqs_filter_and_additional_properties(
        selector, [AEP + name for name in PROPERTIES], DeviceInformationKind.ASSOCIATION_ENDPOINT,
    )
    paired = []
    for device in info:
        if not device.pairing.is_paired:
            continue
        properties = {}
        for name, getter in PROPERTIES.items():
            try:
                value = device.properties[AEP + name]
                if value is not None:
                    properties[name] = getattr(IPropertyValue._from(value), getter)()
            except (KeyError, OSError, TypeError):
                continue
        paired.append((device.id, device.name or "Bluetooth", properties))
    return paired


async def get_devices():
    discovered = await asyncio.gather(
        asyncio.wait_for(endpoints(BluetoothDevice), 8),
        asyncio.wait_for(endpoints(BluetoothLEDevice), 8),
        return_exceptions=True,
    )
    groups = defaultdict(list)
    for rows in discovered:
        if isinstance(rows, Exception):
            LOG.warning("Bluetooth enumeration failed: %r", rows)
            continue
        for endpoint in rows:
            identifier, _, props = endpoint
            address = props.get("DeviceAddress")
            container = props.get("ContainerId")
            key = container if container and container.int else address or identifier
            groups[key].append(endpoint)

    addresses = {
        address.replace(":", "").upper()
        for group in groups.values()
        for _, _, props in group
        if props.get("IsConnected") and (address := props.get("DeviceAddress"))
    }
    levels = windows_battery_levels(addresses)
    return await asyncio.gather(*(read_group(group, levels, key) for key, group in groups.items()))


async def read_group(group, levels, key):
    connected = False
    ble_id = None
    level = None
    kind = "bluetooth"
    name = group[0][1]
    active_name = None
    redmi_address = None
    for identifier, endpoint_name, props in group:
        if kind == "bluetooth":
            kind = classify(
                endpoint_name, props.get("Category", ()), props.get("Bluetooth.Le.Appearance.Category"),
                props.get("Bluetooth.Le.Appearance.Subcategory"), props.get("Bluetooth.Cod.Major"),
                props.get("Bluetooth.Cod.Minor"),
            )
        if not props.get("IsConnected"):
            continue
        connected = True
        active_name = active_name or endpoint_name
        if identifier.casefold().startswith("bluetoothle#"):
            ble_id = identifier
        if identifier.casefold().startswith("bluetooth#") and endpoint_name.casefold() == "redmi buds 6 play":
            redmi_address = props.get("DeviceAddress")
        address = props.get("DeviceAddress", "").replace(":", "").upper()
        if level is None:
            level = levels.get(address)

    source = "Windows" if level is not None else ""
    batteries = ()
    if redmi_address:
        try:
            batteries = await asyncio.to_thread(read_redmi_buds, redmi_address)
        except OSError as exc:
            LOG.debug("Redmi Buds battery unavailable: %r", exc)
        if batteries:
            earbuds = [value for name, value, _ in batteries if name != "футляр"]
            level = min(earbuds) if earbuds else batteries[0][1]
            source = "Redmi Buds"
    if level is None and ble_id:
        try:
            level = await asyncio.wait_for(read_gatt_level(ble_id), timeout=9)
            if level is not None:
                source = "Bluetooth LE"
        except (OSError, asyncio.TimeoutError) as exc:
            LOG.debug("GATT battery unavailable for %s: %r", name, exc)
    return Device(active_name or name, kind, "Bluetooth", connected, level, source, batteries,
                  identity=f"bluetooth:{key}")

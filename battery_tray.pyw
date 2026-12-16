"""Windows notification area monitor for wireless accessories."""

import asyncio
import json
from device_icons import DEVICE_TYPES, extra_glyph
import ctypes as ct
import logging
import math
import sys
import threading
import time
import winreg
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import hid
import pystray
from PIL import Image, ImageDraw, ImageFont
from pystray._util import serialized_image, win32

import bluetooth_battery
import razer_battery
import windows_peripherals
from battery_alerts import BatteryAlerts, charge_color
from bluetooth_battery import Device

APP = "Заряд пристроїв"
POLL_SECONDS = 30
LOG = logging.getLogger(__name__)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SETTINGS_KEY = r"Software\BatteryTray"
STARTUP_VALUE = "BatteryTray"
XENTA_PRODUCTS = {0xFA60, 0xFA65, 0xFA55, 0xFA61, 0x2155}
# Scales differ between firmware families even on receivers with the same USB ID.
XENTA_MODELS = {
    0x10: ("Attack Shark · 0x10", 10),
    0x55: ("Attack Shark X11", 1),
    0xE5: ("Миша Xenta · 0xE5", 1),
}


def decode_xenta(report):
    if len(report) != 5 or report[0] != 3 or report[2] not in (0x40, 0x41) or report[3] not in (1, 2, 3):
        return None
    model, state, raw = report[1], report[3], report[4]
    name, scale = XENTA_MODELS.get(model, (f"Миша Xenta · 0x{model:02X}", None))
    if scale is None or raw * scale > 100:
        return name, state, None, ""
    return name, state, raw * scale, "крок 10%" if scale == 10 else ""


def read_xenta(path):
    deadline = time.monotonic() + 6
    previous = None
    device = hid.device()
    device.open_path(path)
    try:
        while time.monotonic() < deadline:
            report = device.read(5, 600)
            if not report:
                continue
            current = decode_xenta(report)
            if current is not None and current == previous:
                return current
            previous = current
    finally:
        device.close()
    return None


def xenta_devices():
    result = []
    nodes = hid.enumerate(0x1D57, 0)
    radio_products = {node["product_id"] for node in nodes if node["product_id"] in (0xFA60, 0xFA65)}
    handled = set()
    for node in nodes:
        if node["product_id"] not in XENTA_PRODUCTS or (node["usage_page"], node["usage"]) != (10, 0):
            continue
        receiver = node["product_id"] in (0xFA60, 0xFA65)
        if receiver:
            handled.add(node["product_id"])
        connection = "2,4 ГГц" if receiver else "USB"
        identity = f"xenta:{node['path'].decode('utf-8', errors='replace')}"
        try:
            report = read_xenta(node["path"])
        except OSError as exc:
            LOG.debug("Mouse battery collection could not be opened: %r", exc)
            report = None
        if report:
            name, state, level, detail = report
            if state == 3:
                detail = " · ".join(filter(None, (detail, "заряджається")))
            result.append(Device(name, "mouse", connection, True, level, detail, identity=identity,
                                 usb_receiver=receiver))
        else:
            name = "Приймач миші Xenta" if receiver else "Миша Xenta"
            kind = "usb" if receiver else "mouse"
            result.append(Device(name, kind, connection, True, None, "очікує сигналу миші",
                                 identity=identity, usb_receiver=receiver))
    for product in sorted(radio_products - handled):
        result.append(Device("Приймач Xenta", "usb", "2,4 ГГц", True,
                             identity=f"xenta:1d57:{product:04x}", usb_receiver=True))
    return result


def razer_devices():
    if not razer_battery.candidates():
        return []
    level, detail = razer_battery.get_level()
    return [Device("Razer Basilisk V3 X HyperSpeed", "mouse", "2,4 ГГц", True, level, detail,
                   identity="razer:1532:00B9", usb_receiver=True)]


def snapshot():
    readers = (
        xenta_devices, razer_devices, lambda: asyncio.run(bluetooth_battery.get_devices()),
        lambda: windows_peripherals.standard_hid_devices(
            {(0x1D57, product) for product in XENTA_PRODUCTS} | {(razer_battery.VID, razer_battery.PID)}
        ),
        windows_peripherals.controller_devices,
    )
    devices = []
    with ThreadPoolExecutor(max_workers=len(readers)) as workers:
        jobs = [workers.submit(reader) for reader in readers]
        for job in jobs:
            try:
                devices.extend(job.result())
            except Exception:
                LOG.exception("Device reader failed")
    if any(d.connection == "Bluetooth" and d.connected and "basilisk v3 x" in d.name.casefold() for d in devices):
        devices = [d for d in devices if d.connection != "2,4 ГГц" or "basilisk v3 x" not in d.name.casefold()]
    for controller in tuple(devices):
        if controller.connection != "Windows":
            continue
        match = next((i for i, device in enumerate(devices)
                      if device.connection in ("Bluetooth", "USB") and device.connected
                      and device.kind == "controller" and device.name.casefold() == controller.name.casefold()), None)
        if match is not None:
            if devices[match].level is None:
                devices[match] = replace(devices[match], level=controller.level, detail=controller.detail)
            devices.remove(controller)
    return tuple(sorted(devices, key=lambda d: (
        not d.connected, d.level is None, d.kind != "mouse", d.name.casefold(),
    )))


def status(device):
    if not device.connected:
        return device.detail or "від’єднано"
    if device.level is None:
        return device.detail or "заряд недоступний"
    return f"{device.level}%" + (" · заряджається" if "заряджається" in device.detail else "")


def connection_label(device):
    if not device.usb_receiver:
        return device.connection
    return "USB-адаптер (2,4 ГГц)" if device.connection == "2,4 ГГц" else "USB-адаптер"


def describe(device):
    reading = status(device)
    if device.batteries:
        reading = ", ".join(
            f"{name} {level}%" + (" (заряджається)" if charging else "")
            for name, level, charging in device.batteries
        )
    return f"{device.name} · {DEVICE_TYPES.get(device.kind, 'Пристрій')} · {connection_label(device)} · {reading}"


def draw_device_type(draw, kind, ink, scale):
    def shape(method, coordinates, *angles, **style):
        points = tuple(
            tuple(value * scale for value in point) if isinstance(point, tuple) else point * scale
            for point in coordinates
        )
        for key in ("radius", "width"):
            if key in style:
                style[key] *= scale
        getattr(draw, method)(points, *angles, **style)

    cutout = (0, 0, 0, 0)
    if kind == "mouse":
        shape("rounded_rectangle", (17, 1, 45, 36), radius=14, outline=ink, width=4)
        shape("rounded_rectangle", (29, 8, 33, 17), radius=3, fill=ink)
    elif kind == "headphones":
        shape("arc", (10, 1, 53, 43), 180, 360, fill=ink, width=5)
        shape("rounded_rectangle", (10, 17, 22, 36), radius=5, outline=ink, width=4)
        shape("rounded_rectangle", (41, 17, 53, 36), radius=5, outline=ink, width=4)
    elif kind == "keyboard":
        shape("rounded_rectangle", (3, 5, 60, 34), radius=7, fill=ink)
        for x in (14, 26, 38, 50):
            shape("rounded_rectangle", (x - 3, 12, x + 3, 18), radius=1, fill=cutout)
        shape("rounded_rectangle", (17, 23, 46, 28), radius=2, fill=cutout)
    elif kind == "controller":
        shape("rounded_rectangle", (4, 5, 59, 36), radius=14, fill=ink)
        shape("line", (12, 19, 29, 19), fill=cutout, width=6)
        shape("line", (20, 11, 20, 28), fill=cutout, width=6)
        shape("ellipse", (37, 12, 44, 19), fill=cutout)
        shape("ellipse", (46, 20, 53, 27), fill=cutout)
    elif kind == "speaker":
        shape("polygon", ((13, 14), (22, 14), (32, 6), (32, 35), (22, 28), (13, 28)), fill=ink)
        shape("arc", (26, 7, 51, 34), -68, 68, fill=ink, width=5)
    elif kind == "phone":
        shape("rounded_rectangle", (19, 2, 44, 36), radius=5, outline=ink, width=5)
        shape("rounded_rectangle", (28, 26, 35, 30), radius=2, fill=ink)
    elif kind == "watch":
        shape("rectangle", (25, 2, 38, 7), fill=ink)
        shape("rectangle", (25, 31, 38, 36), fill=ink)
        shape("rounded_rectangle", (16, 6, 47, 32), radius=7, outline=ink, width=5)
        shape("line", (31, 13, 31, 20, 38, 20), fill=ink, width=4)
    elif kind == "bluetooth":
        shape("line", ((20, 11), (43, 29), (31, 35), (31, 4), (43, 12), (20, 31)), fill=ink, width=5)
    elif kind == "power":
        shape("polygon", ((31, 4), (45, 4), (35, 16), (45, 16), (25, 35), (29, 22), (19, 22)), fill=ink)
    elif kind == "usb":
        shape("rounded_rectangle", (16, 14, 47, 35), radius=5, outline=ink, width=5)
        shape("rectangle", (22, 3, 41, 15), outline=ink, width=4)


def tray_ink(setting="SystemUsesLightTheme"):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            light, _ = winreg.QueryValueEx(key, setting)
    except OSError:
        light = 0
    return "#161616" if light else "#f6f6f6"


def transport_mark(connection, usb_receiver):
    if usb_receiver:
        return "receiver"
    return {"Bluetooth": "bluetooth", "USB": "usb"}.get(connection)


def transport_accent(mark, ink):
    shades = {
        "receiver": ("#ffbd73", "#914800"),
        "bluetooth": ("#69caff", "#005eaa"),
        "usb": ("#67dcc4", "#006b58"),
    }
    colors = shades.get(mark)
    return colors[int(ink == "#161616")] if colors else ink


def make_device_glyph(kind, accent, width=54, height=36):
    if kind not in {"mouse","headphones","keyboard","controller","speaker","phone","watch","bluetooth","power","usb"}:
        return extra_glyph(kind, accent, width, height)
    scale = max(4, math.ceil(max(width, height) / 28) * 3)
    glyph = Image.new("RGBA", (64 * scale, 38 * scale))
    draw_device_type(ImageDraw.Draw(glyph), kind, accent, scale)
    box = glyph.getbbox()
    if box:
        glyph = glyph.crop(box)
        glyph.thumbnail((width, height), Image.Resampling.LANCZOS)
    return glyph



def make_icon(level=None, kind=None, usb_receiver=False, ink="#f6f6f6", connection=None,
              digits=False, thresholds=(20, 10)):
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    if not kind:
        draw.rounded_rectangle((2, 14, 55, 49), radius=9, outline=ink, width=6)
        draw.rounded_rectangle((58, 24, 63, 39), radius=2, fill=ink)
        draw.rounded_rectangle((12, 24, 35, 39), radius=3, fill=charge_color(100,ink,thresholds))
        return image
    if digits and level is not None:
        label = str(level)
        font = ImageFont.truetype("segoeuib.ttf", 48 if level < 100 else 35)
        x,y,r,b = draw.textbbox((0,0), label, font=font)
        draw.text(((64-r-x)//2,(48-b-y)//2),label,font=font,fill=ink)
    else:
        height = 46 if level is not None else 58
        glyph = make_device_glyph(kind, ink, 60, height)
        image.alpha_composite(glyph, ((64-glyph.width)//2, ((48 if level is not None else 64)-glyph.height)//2))
    if level is not None:
        draw.rounded_rectangle((4,52,59,61), 5, fill=ink+"55")
        draw.rounded_rectangle((4,52,3+max(8,round(56*level/100)),61), 5,
                               fill=charge_color(level,ink,thresholds))
    return image


def read_setting(key_path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return value if kind == winreg.REG_SZ else ""
    except FileNotFoundError:
        return ""


def write_setting(key_path, name, value):
    if value:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


def startup_command():
    executable = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        return f'"{executable}"'
    return f'"{executable.with_name("pythonw.exe")}" "{Path(__file__).resolve()}"'


def configuration_error(text):
    window = ct.WinDLL("user32").MessageBoxW
    window.argtypes = [ct.c_void_p, ct.c_wchar_p, ct.c_wchar_p, ct.c_uint]
    window(None, text, APP, 0x10)


def tray_title(text):
    return text.encode("utf-16-le")[:254].decode("utf-16-le", errors="ignore")


class DeviceTray(pystray.Icon):
    """Use the main Windows tray window and menu for every device icon."""

    def __init__(self, image, menu, on_theme_change):
        super().__init__("wireless_battery", image, APP, menu)
        self.device_icons = {}
        self.registered = {}
        self.display_lock = threading.RLock()
        app_path = Path(sys.executable).resolve()
        self.icon_namespace = uuid5(NAMESPACE_URL, str(app_path).casefold())
        self._message_handlers[0x001A] = on_theme_change  # WM_SETTINGCHANGE
        self._message_handlers[0x031A] = on_theme_change  # WM_THEMECHANGED

    def set_device_icons(self, devices, ink, digits, alerts):
        with self.display_lock:
            self.device_icons = {
                uuid5(self.icon_namespace, device.identity): (
                    device.kind, device.level, device.usb_receiver, ink, device.connection,
                    tray_title(describe(device)), digits, alerts.thresholds(device.identity),
                )
                for device in devices
            }
            if self.visible:
                self.sync_device_icons()

    def sync_device_icons(self):
        for guid in self.registered.keys() - self.device_icons.keys():
            self.notify_device(win32.NIM_DELETE, guid)
            del self.registered[guid]
        for guid, appearance in self.device_icons.items():
            previous = self.registered.get(guid)
            if appearance == previous:
                continue
            operation = win32.NIM_ADD if previous is None else win32.NIM_MODIFY
            if self.notify_device(operation, guid, appearance):
                self.registered[guid] = appearance
            else:
                self.registered.pop(guid, None)

    def notify_device(self, operation, guid, appearance=None):
        notice = win32.NOTIFYICONDATAW(
            cbSize=ct.sizeof(win32.NOTIFYICONDATAW), hWnd=self._hwnd,
            uID=(guid.int & 0x7FFFFFFF) or 1, uFlags=win32.NIF_GUID,
            guidItem=win32.NOTIFYICONDATAW.GUID.from_buffer_copy(guid.bytes_le),
        )
        if appearance is None:
            return win32.Shell_NotifyIcon(operation, ct.byref(notice))
        kind, level, usb_receiver, ink, connection, tooltip, digits, thresholds = appearance
        with serialized_image(make_icon(level, kind, usb_receiver, ink, connection, digits, thresholds), "ICO") as path:
            handle = win32.LoadImage(
                None, path, win32.IMAGE_ICON, 0, 0,
                win32.LR_DEFAULTSIZE | win32.LR_LOADFROMFILE,
            )
        try:
            notice.uFlags |= win32.NIF_ICON | win32.NIF_TIP | win32.NIF_MESSAGE
            notice.uCallbackMessage = win32.WM_NOTIFY
            notice.hIcon = handle
            notice.szTip = tooltip
            return win32.Shell_NotifyIcon(operation, ct.byref(notice))
        finally:
            win32.DestroyIcon(handle)

    def _show(self):
        with self.display_lock:
            super()._show()
            self.registered.clear()
            self.sync_device_icons()

    def _hide(self):
        with self.display_lock:
            for guid in self.registered:
                self.notify_device(win32.NIM_DELETE, guid)
            self.registered.clear()
            super()._hide()


class App:
    def __init__(self):
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.lock = threading.RLock()
        self.devices = None
        self.dashboard_thread = None
        self.dashboard_focus = threading.Event()
        self.ink = tray_ink()
        try:
            self.digits = read_setting(SETTINGS_KEY, "Digits") == "1"
            self.selected = read_setting(SETTINGS_KEY, "TrayDevice")
            stored_alerts = read_setting(SETTINGS_KEY, "Alerts")
        except OSError:
            self.digits = False
            self.selected = ""
            stored_alerts = ""
        self.detected = None
        self.overrides = {}
        try:
            saved = json.loads(read_setting(SETTINGS_KEY, "DeviceIcons") or "{}")
            if isinstance(saved, dict):
                self.overrides = {k:v for k,v in saved.items() if isinstance(v,str) and v in DEVICE_TYPES}
        except (ValueError, OSError):
            pass
        self.alerts = BatteryAlerts(stored_alerts)
        self.icon = DeviceTray(make_icon(ink=self.ink), self.menu(), self.refresh_theme)

    def startup_enabled(self, _):
        try:
            return read_setting(RUN_KEY, STARTUP_VALUE) == startup_command()
        except OSError:
            return False

    def toggle_startup(self):
        try:
            command = "" if self.startup_enabled(None) else startup_command()
            if len(command) > 260:
                configuration_error("Шлях до BatteryTray задовгий для автозапуску Windows.")
                return
            write_setting(RUN_KEY, STARTUP_VALUE, command)
        except OSError:
            configuration_error("Не вдалося змінити автозапуск Windows.")

    def refresh_theme(self, *_):
        with self.lock:
            ink = tray_ink()
            if ink != self.ink:
                self.ink = ink
                self.update_indicator(self.icon, self.devices or ())

    def dashboard_state(self):
        with self.lock:
            return self.devices, tray_ink("AppsUseLightTheme"), self.selected

    def get_alerts(self, identity):
        with self.lock:
            return self.alerts.thresholds(identity)

    def save_alerts(self, identity, values):
        def save(value):
            write_setting(SETTINGS_KEY, "Alerts", value)
        with self.lock:
            self.alerts.set_thresholds(identity, values, save)
            self.update_indicator(self.icon, self.devices or ())
        self.wake.set()

    def display_devices(self):
        return tuple(replace(item, kind=self.overrides[item.identity])
                     if item.identity in self.overrides else item for item in self.detected or ())

    def set_device_kind(self, identity, kind):
        with self.lock:
            updated = self.overrides.copy()
            if kind is None:
                updated.pop(identity, None)
            elif kind in DEVICE_TYPES:
                updated[identity] = kind
            else:
                raise ValueError(kind)
            write_setting(SETTINGS_KEY, "DeviceIcons", json.dumps(updated) if updated else "")
            self.overrides = updated
            self.devices = self.display_devices()
            self.update_indicator(self.icon, self.devices)

    def set_digits(self, enabled):
        with self.lock:
            write_setting(SETTINGS_KEY, "Digits", "1" if enabled else "")
            self.digits = enabled
            self.update_indicator(self.icon, self.devices or ())

    def set_primary(self, identity):
        with self.lock:
            write_setting(SETTINGS_KEY, "TrayDevice", identity)
            self.selected = identity
            self.update_indicator(self.icon, self.devices or ())

    def open_dashboard(self):
        with self.lock:
            if self.stop.is_set():
                return
            if self.dashboard_thread is not None and self.dashboard_thread.is_alive():
                self.dashboard_focus.set()
                return
            self.dashboard_thread = threading.Thread(target=self.run_dashboard, name="BatteryTray settings")
            self.dashboard_thread.start()

    def run_dashboard(self):
        try:
            from battery_dashboard import Dashboard, dashboard_dpi
            with dashboard_dpi():
                Dashboard(self, DEVICE_TYPES, connection_label, status, transport_mark, transport_accent,
                          make_device_glyph).run()
        except Exception:
            LOG.exception("BatteryTray window could not be opened")
            if not self.stop.is_set():
                configuration_error("Не вдалося відкрити налаштування BatteryTray.")

    def menu(self, devices=None):
        rows = []
        for device in devices or ():
            if device.connected:
                level = f"{device.level}%" if device.level is not None else "—"
                name = device.name if len(device.name) <= 24 else device.name[:23] + "…"
                rows.append(pystray.MenuItem(f"{name}  {level}", self.open_dashboard))
        return pystray.Menu(
            pystray.MenuItem("Відкрити", self.open_dashboard, default=True, visible=False),
            *rows,
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Автозапуск із Windows", self.toggle_startup, checked=self.startup_enabled),
            pystray.MenuItem("Вихід", self.quit),
        )

    def setup(self, icon):
        icon.visible = True
        while not self.stop.is_set():
            self.wake.clear()
            devices = snapshot()
            if self.stop.is_set():
                break
            with self.lock:
                ink = tray_ink()
                self.detected = devices
                devices = self.display_devices()
                if devices != self.devices or ink != self.ink:
                    self.devices = devices
                    self.ink = ink
                    self.update_indicator(icon, devices)
                    icon.menu = self.menu(devices)
                elif icon.device_icons.keys() != icon.registered.keys():
                    self.update_indicator(icon, devices)
                notifications = self.alerts.observe(devices)
            if notifications:
                shown = notifications[:3]
                if len(notifications) > len(shown):
                    shown.append(f"Ще пристроїв: {len(notifications) - len(shown)}")
                message = "\n".join(text[:65] for text in shown)
                message = message.encode("utf-16-le")[:510].decode("utf-16-le", errors="ignore")
                try:
                    icon.notify(message, APP)
                except OSError:
                    LOG.debug("Windows notification unavailable", exc_info=True)
            deadline = time.monotonic() + POLL_SECONDS
            while not self.stop.is_set() and not self.wake.wait(min(1, max(0, deadline-time.monotonic()))):
                if time.monotonic() >= deadline:
                    break
                self.refresh_theme()

    def update_indicator(self, icon, devices):
        connected = [device for device in devices if device.connected]
        primary = next((device for device in connected if device.identity == self.selected), None)
        if primary is None and connected:
            primary = connected[0]
        if primary is None:
            icon.icon = make_icon(ink=self.ink)
            icon.title = APP if devices else "Заряд пристроїв · пристроїв не знайдено"
        else:
            icon.icon = make_icon(primary.level, primary.kind, primary.usb_receiver, self.ink,
                                  primary.connection, self.digits, self.get_alerts(primary.identity))
            icon.title = tray_title(describe(primary))
        icon.set_device_icons((device for device in connected if device is not primary), self.ink, self.digits, self.alerts)

    def quit(self):
        self.stop.set()
        self.wake.set()
        self.icon.stop()

    def run(self):
        try:
            self.icon.run(setup=self.setup)
        finally:
            self.stop.set()
            self.wake.set()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--diag-to":
        with Path(sys.argv[2]).open("w", encoding="utf-8") as output:
            logging.basicConfig(level=logging.DEBUG, stream=output)
            for device in snapshot():
                suffix = f" · {device.detail}" if device.level is not None and device.detail else ""
                print(describe(device) + suffix, file=output)
        return
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ct.c_void_p, ct.c_int, ct.c_wchar_p]
    kernel.CreateMutexW.restype = ct.c_void_p
    kernel.CloseHandle.argtypes = [ct.c_void_p]
    mutex = kernel.CreateMutexW(None, False, r"Local\WirelessDeviceBatteryTray")
    already_running = ct.get_last_error() == 183
    try:
        if not already_running:
            app = App()
            app.run()
    finally:
        if mutex:
            kernel.CloseHandle(mutex)


if __name__ == "__main__":
    main()

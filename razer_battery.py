"""Battery reader for the Razer Basilisk V3 X HyperSpeed."""

import json
import os
import re
import subprocess
import sys
import time

import hid

VID = 0x1532
PID = 0x00B9                 # Basilisk V3 X HyperSpeed, донгл
TRANSACTION_IDS = (0x1F, 0xFF, 0x3F)   # 0x1F — за OpenRazer; решта — запасні
WAIT_S = 0.06                # OpenRazer чекає 31 мс між запитом і відповіддю
TRIES = 8                    # спроб на одну колекцію

STATUS_NAMES = {0x00: "new", 0x01: "busy", 0x02: "ok", 0x03: "failure",
                0x04: "no response (sleep?)", 0x05: "not supported"}

DIAG = "--diag" in sys.argv

DEVICE_NAME = "basilisk v3 x"          # як миша називається в логах Synapse (без регістру)
SYNAPSE_PROCESSES = ("razerappengine.exe",        # Synapse 4
                     "razer synapse 3.exe",       # Synapse 3
                     "razer synapse service.exe")
LOCAL = os.environ.get("LOCALAPPDATA", "")
SYNAPSE4_LOG_DIR = os.path.join(LOCAL, "Razer", "RazerAppEngine", "User Data", "Logs")
SYNAPSE3_LOG = os.path.join(LOCAL, "Razer", "Synapse3", "Log", "Razer Synapse 3.log")
TAIL_BYTES = 4 * 1024 * 1024                 # читаємо лише кінець логу


def log(*args):
    if DIAG:
        print(*args, flush=True)


def build_battery_request(tid: int) -> bytes:
    r = bytearray(90)
    r[1] = tid
    r[5] = 0x02              # data_size
    r[6] = 0x07              # command_class: misc
    r[7] = 0x80              # command_id: get battery level
    crc = 0
    for b in r[2:88]:
        crc ^= b
    r[88] = crc
    return bytes(r)


def candidates():
    """Усі HID-колекції донгла; спершу interface 0 і колекція «миша» (1/2)."""
    devs = list(hid.enumerate(VID, PID))
    devs.sort(key=lambda d: (d.get("interface_number") != 0,
                             (d.get("usage_page"), d.get("usage")) != (0x0001, 0x0002)))
    return devs


def query(dev, tid: int):
    """Один обмін. Повертає (status, raw_level) або None, якщо відповідь не на наш запит."""
    sent = dev.send_feature_report(b"\x00" + build_battery_request(tid))
    if sent < 0:
        raise OSError(f"send: {dev.error()}")
    time.sleep(WAIT_S)
    data = bytes(dev.get_feature_report(0, 91))
    if len(data) == 91:      # перший байт — report id
        data = data[1:]
    log(f"      tid={tid:#04x} відповідь[{len(data)}]: {data[:12].hex(' ')} ...")
    if len(data) != 90 or data[6] != 0x07 or data[7] != 0x80:
        return None
    return data[0], data[9]


def read_battery() -> tuple[int | None, str]:
    devs = candidates()
    if not devs:
        return None, "донгл не знайдено"
    notes = []              # причини невдач, найінформативніша обирається в кінці
    last = ""
    for d in devs:
        log(f"  колекція: interface={d.get('interface_number')} "
            f"usage={d.get('usage_page', 0):#06x}/{d.get('usage', 0):#06x} path={d['path']!r}")
        dev = hid.device()
        try:
            dev.open_path(d["path"])
        except OSError as e:
            log(f"    open: помилка {e}")
            notes.append("не відкривається")
            continue
        last = ""
        try:
            for tid in TRANSACTION_IDS:
                for _ in range(TRIES):
                    try:
                        res = query(dev, tid)
                    except OSError as e:
                        log(f"    {e}")
                        last = str(e)[:60]
                        notes.append(last)
                        break
                    if res is None:
                        notes.append("чужа відповідь (Synapse?)")
                        time.sleep(0.1)
                        continue
                    status, raw = res
                    log(f"    статус: {STATUS_NAMES.get(status, hex(status))}, raw={raw}")
                    if status == 0x02:
                        return round(raw / 255 * 100), ""
                    if status in (0x01, 0x04):
                        notes.append("миша спить або зайнята — поворушіть")
                        time.sleep(0.2)
                        continue
                    last = STATUS_NAMES.get(status, hex(status))
                    notes.append(f"миша відповіла: {last}")
                    break    # failure / not supported — пробуємо інший tid
                else:
                    continue
                if last.startswith("send") or last.startswith("read"):
                    break    # ця колекція не приймає звіти — наступна
        finally:
            dev.close()
    for key in ("спить", "відповіла", "чужа", "send", "read", "не відкривається"):
        for n in notes:
            if key in n:
                return None, n
    return None, "не вдалося прочитати"


# ---------------- Synapse ----------------

def synapse_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                             timeout=10, creationflags=0x08000000).stdout   # без вікна консолі
    except Exception:
        return False
    names = out.decode("latin-1").lower()
    return any(f'"{p}"' in names for p in SYNAPSE_PROCESSES)


def _tail(path: str) -> str:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        return f.read().decode("utf-8", errors="ignore")


def _level_from_power(ps) -> int | None:
    if not isinstance(ps, dict):
        return None
    for key in ("level", "batteryLevel", "percent", "percentage"):
        v = ps.get(key)
        if isinstance(v, (int, float)):
            return max(0, min(100, round(v)))
        if isinstance(v, str) and v.strip().rstrip("%").isdigit():
            return max(0, min(100, int(v.strip().rstrip("%"))))
    return None


def parse_synapse4(text: str) -> int | None:
    """Рядки виду: [час] ... connectingDeviceData: [ {name:{en:...}, powerStatus:{level:..}} ]"""
    for m in reversed(list(re.finditer(r"^\[.+?\].*connectingDeviceData: (.+)$", text, re.M))):
        try:
            devices = json.loads(m.group(1))
        except ValueError:
            continue
        for d in devices if isinstance(devices, list) else [devices]:
            if not isinstance(d, dict):
                continue
            name = d.get("name")
            if isinstance(name, dict):
                name = name.get("en") or name.get("en_US") or next(iter(name.values()), "")
            if DEVICE_NAME in str(name).lower():
                level = _level_from_power(d.get("powerStatus"))
                if level is not None:
                    return level
    return None


def parse_synapse3(text: str) -> int | None:
    """Блоки _OnBatteryLevelChanged ... Name: <назва> ... level N state M"""
    events = []
    for m in re.finditer(r"_OnBatteryLevelChanged", text):
        chunk = text[m.end():m.end() + 1500]
        nxt = chunk.find("_OnBatteryLevelChanged")
        if nxt != -1:
            chunk = chunk[:nxt]
        name = re.search(r"Name:\s*([^\r\n]+)", chunk)
        level = re.search(r"level\s*(\d+)", chunk)
        if name and level and DEVICE_NAME in name.group(1).lower():
            events.append((m.start(), int(level.group(1))))
    if not events:
        return None
    # Synapse іноді пише хибний 0% одразу після нормального значення
    if len(events) >= 2 and events[-1][1] == 0 and events[-2][1] >= 12 \
            and events[-1][0] - events[-2][0] < 12000:
        return events[-2][1]
    return min(100, events[-1][1])


def read_from_synapse_logs() -> int | None:
    files = []
    if os.path.isdir(SYNAPSE4_LOG_DIR):
        for n in os.listdir(SYNAPSE4_LOG_DIR):
            if re.fullmatch(r"systray_systrayv\d+\.log", n):
                p = os.path.join(SYNAPSE4_LOG_DIR, n)
                files.append((os.path.getmtime(p), p, parse_synapse4))
    if os.path.isfile(SYNAPSE3_LOG):
        files.append((os.path.getmtime(SYNAPSE3_LOG), SYNAPSE3_LOG, parse_synapse3))
    for _, path, parser in sorted(files, reverse=True):      # найсвіжіший файл першим
        try:
            level = parser(_tail(path))
        except OSError as e:
            log(f"  {path}: {e}")
            continue
        log(f"  {path}: {level}")
        if level is not None:
            return level
    return None


def get_level() -> tuple[int | None, str]:
    if synapse_running():
        level = read_from_synapse_logs()
        if level is not None:
            return level, "з Synapse"
        log("  у логах Synapse миші не знайдено — питаю мишу напряму")
    level, note = read_battery()
    return level, (note or "напряму")

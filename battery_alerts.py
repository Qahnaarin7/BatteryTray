"""Per-device low and critical battery notifications."""

import json


DEFAULT_THRESHOLDS = (20, 10)
REARM_MARGIN = 5


def valid_thresholds(values):
    return (
        isinstance(values, (tuple, list)) and len(values) == 2
        and all(type(value) is int and 0 <= value <= 99 for value in values)
        and (not all(values) or values[1] < values[0])
    )


class BatteryAlerts:
    def __init__(self, setting):
        try:
            stored = json.loads(setting) if setting else {}
        except ValueError:
            stored = {}
        self.settings = {
            key: tuple(values) for key, values in stored.items() if valid_thresholds(values)
        } if isinstance(stored, dict) else {}
        self.triggered = set()

    def thresholds(self, identity):
        return self.settings.get(identity, DEFAULT_THRESHOLDS)

    def set_thresholds(self, identity, thresholds, save):
        updated = dict(self.settings)
        previous = self.thresholds(identity)
        if thresholds == DEFAULT_THRESHOLDS:
            updated.pop(identity, None)
        else:
            updated[identity] = thresholds
        save(json.dumps(updated) if updated else "")
        self.settings = updated
        for index, (old, new) in enumerate(zip(previous, thresholds)):
            if old != new:
                self.triggered.discard((identity, index))

    def observe(self, devices):
        messages = []
        for device in devices:
            if not device.connected or device.level is None:
                continue
            charging = "заряджається" in device.detail or any(
                level == device.level and active for _, level, active in device.batteries
            )
            reached = []
            for index, threshold in enumerate(self.thresholds(device.identity)):
                if not threshold:
                    continue
                key = (device.identity, index)
                if device.level >= min(100, threshold + REARM_MARGIN):
                    self.triggered.discard(key)
                elif not charging and device.level <= threshold and key not in self.triggered:
                    self.triggered.add(key)
                    reached.append(index)
            if reached:
                severity = "критичний заряд" if 1 in reached else "низький заряд"
                messages.append(f"{device.level}% · {severity} · {device.name}")
        return messages


def charge_color(level, ink, thresholds):
    low, critical = thresholds
    dark = ink != "#161616"
    if level is None:
        return ink
    if critical and level <= critical:
        return "#ff8585" if dark else "#bb2136"
    if low and level <= low:
        return "#ffca72" if dark else "#925000"
    return "#78e1cc" if dark else "#007567"



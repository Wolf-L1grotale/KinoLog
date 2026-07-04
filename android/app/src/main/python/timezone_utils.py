import os
import json
import time as _time
from datetime import datetime, timezone, timedelta


CONFIG_FILE = "timezone_config.json"


def _get_config_path():
    app_path = os.environ.get("KINOLOG_APP_PATH") or os.getcwd()
    return os.path.join(app_path, CONFIG_FILE)


def _get_default_tz_offset():
    try:
        return -_time.timezone
    except Exception:
        return 0


def load_timezone_config():
    path = _get_config_path()
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                cfg = json.load(f)
                return cfg.get("offset_seconds", _get_default_tz_offset())
        except Exception:
            pass
    return _get_default_tz_offset()


def save_timezone_config(offset_seconds):
    path = _get_config_path()
    try:
        with open(path, "w") as f:
            json.dump({"offset_seconds": offset_seconds}, f)
    except Exception:
        pass


def get_tz_offset():
    return load_timezone_config()


def get_current_time():
    offset = get_tz_offset()
    tz = timezone(timedelta(seconds=offset))
    return datetime.now(tz)


def now_iso():
    return get_current_time().isoformat()


def offset_to_string(offset_seconds):
    sign = "+" if offset_seconds >= 0 else "-"
    hours = int(abs(offset_seconds) // 3600)
    minutes = int((abs(offset_seconds) % 3600) // 60)
    if minutes == 0:
        return f"UTC{sign}{hours}"
    return f"UTC{sign}{hours}:{minutes:02d}"


def string_to_offset(tz_string):
    tz_string = tz_string.strip().upper()
    if tz_string == "UTC":
        return 0
    sign = 1 if tz_string.startswith("+") or tz_string.startswith("UTC+") else -1
    clean = tz_string.replace("UTC", "").replace("+", "").replace("-", "")
    parts = clean.split(":")
    hours = int(parts[0])
    minutes = int(parts[1]) if len(parts) > 1 else 0
    return sign * (hours * 3600 + minutes * 60)


TIMEZONE_OPTIONS = [
    ("UTC-12:00", -43200), ("UTC-11:00", -39600), ("UTC-10:00", -36000),
    ("UTC-09:00", -32400), ("UTC-08:00", -28800), ("UTC-07:00", -25200),
    ("UTC-06:00", -21600), ("UTC-05:00", -18000), ("UTC-04:00", -14400),
    ("UTC-03:00", -10800), ("UTC-02:00", -7200), ("UTC-01:00", -3600),
    ("UTC+00:00", 0), ("UTC+01:00", 3600), ("UTC+02:00", 7200),
    ("UTC+03:00", 10800), ("UTC+04:00", 14400), ("UTC+05:00", 18000),
    ("UTC+05:30", 19800), ("UTC+06:00", 21600), ("UTC+07:00", 25200),
    ("UTC+08:00", 28800), ("UTC+09:00", 32400), ("UTC+10:00", 36000),
    ("UTC+11:00", 39600), ("UTC+12:00", 43200),
]

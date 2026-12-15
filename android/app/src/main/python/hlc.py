import os
import json
import time
import uuid

STATE_FILE = "hlc_state.json"

_last_hlc_time = 0
_last_counter = 0


def _state_path():
    app_path = os.environ.get("KINOLOG_APP_PATH") or os.path.dirname(os.path.abspath("filmograf.db"))
    return os.path.join(app_path, STATE_FILE)


def get_device_id():
    path = _state_path()
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f).get("device_id", "")
    device_id = uuid.uuid4().hex[:12]
    _save({"device_id": device_id})
    return device_id


def _save(state):
    path = _state_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    existing = {}
    if os.path.exists(path):
        with open(path, "r") as f:
            existing = json.load(f)
    existing.update(state)
    with open(path, "w") as f:
        json.dump(existing, f)


def _load_state():
    global _last_hlc_time, _last_counter
    path = _state_path()
    if os.path.exists(path):
        with open(path, "r") as f:
            data = json.load(f)
        _last_hlc_time = data.get("last_hlc_time", 0)
        _last_counter = data.get("last_counter", 0)


_state_loaded = False

def tick():
    global _last_hlc_time, _last_counter, _state_loaded
    if not _state_loaded:
        _load_state()
        _state_loaded = True
    now = int(time.time() * 1000)
    if now > _last_hlc_time:
        _last_hlc_time = now
        _last_counter = 0
    else:
        _last_counter += 1
    _save({"last_hlc_time": _last_hlc_time, "last_counter": _last_counter})
    return _last_hlc_time, _last_counter, get_device_id()


def update_from(remote_hlc_time, remote_counter):
    global _last_hlc_time, _last_counter, _state_loaded
    if not _state_loaded:
        _load_state()
        _state_loaded = True
    now = int(time.time() * 1000)
    candidate = max(now, _last_hlc_time, remote_hlc_time)
    if candidate == _last_hlc_time and candidate == remote_hlc_time:
        _last_counter = max(_last_counter, remote_counter) + 1
    elif candidate == _last_hlc_time:
        _last_counter += 1
    else:
        _last_counter = 0
    _last_hlc_time = candidate
    _save({"last_hlc_time": _last_hlc_time, "last_counter": _last_counter})


def compare(a, b):
    a_time, a_counter, a_device = a
    b_time, b_counter, b_device = b
    if a_time != b_time:
        return 1 if a_time > b_time else -1
    if a_counter != b_counter:
        return 1 if a_counter > b_counter else -1
    return 1 if a_device > b_device else (-1 if a_device < b_device else 0)

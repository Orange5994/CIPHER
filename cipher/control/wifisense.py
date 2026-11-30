from __future__ import annotations

import re
import statistics
import subprocess
import time

STILL_VARIANCE = 0.3
ACTIVE_STEP = 1.5


def _read_dbm() -> float | None:
    r = subprocess.run(["netsh", "wlan", "show", "interfaces"],
                       capture_output=True, text=True, timeout=5)
    out = r.stdout
    if "location permission" in out.lower():
        raise PermissionError(
            "Windows won't share WiFi signal readings until Location is on: "
            "Settings > Privacy & security > Location, then 'Let desktop apps "
            "access your location'.")
    m = re.search(r"^\s*Rssi\s*:\s*(-?\d+)", out, re.M | re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"^\s*Signal\s*:\s*(\d+)\s*%", out, re.M | re.I)
    if m:
        return int(m.group(1)) / 2 - 100
    return None


def classify(samples: list[float]) -> str:
    if len(samples) < 4:
        return "too few readings to judge"
    var = statistics.pvariance(samples)
    step = statistics.mean(abs(b - a) for a, b in zip(samples, samples[1:]))
    if var < STILL_VARIANCE:
        return "no movement"
    return "active movement" if step >= ACTIVE_STEP else "slight movement"


def room_scan(seconds: float = 15.0) -> str:
    try:
        samples: list[float] = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            v = _read_dbm()
            if v is None:
                return "Not connected to WiFi, so there's no signal to read."
            samples.append(v)
            time.sleep(0.3)
    except PermissionError as e:
        return str(e)
    except Exception as e:
        return f"Couldn't read the WiFi signal: {e}"
    verdict = classify(samples)
    return (f"Area scan ({seconds:.0f}s, {len(samples)} readings): {verdict}. "
            f"Signal {min(samples):.0f} to {max(samples):.0f} dBm. "
            "WiFi signal only - it sees movement between me and the router, "
            "not who or how many.")


if __name__ == "__main__":
    assert classify([-40.0] * 20) == "no movement"
    assert classify([-40, -40, -42, -42] * 5) == "slight movement"
    assert classify([-38, -44, -37, -45, -39, -43] * 3) == "active movement"
    assert classify([-40.0]) == "too few readings to judge"
    print("ok")

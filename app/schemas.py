"""Validation rules (pure Python, no pydantic). Rejects impossible / spam readings."""
import math

OPERATORS = ["Jio", "Airtel", "Vi", "BSNL"]
NETWORK_TYPES = ["4G", "5G", "Wi-Fi"]

# Maximum believable (download, upload) in Mbps for each network type
MAX_SPEED = {
    "4G": (300.0, 150.0),
    "5G": (2000.0, 600.0),
    "Wi-Fi": (1000.0, 1000.0),
}


def _num(value):
    """Return value as a finite float, or None if it is not a real number."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def validate_reading(data):
    """
    Check a submitted reading.
    Returns (clean_dict, None) when OK, or (None, "error text") when rejected.
    """
    if not isinstance(data, dict):
        return None, "Body must be a JSON object."

    errors = []

    operator = data.get("operator")
    if operator not in OPERATORS:
        errors.append("operator: must be one of " + ", ".join(OPERATORS))

    network_type = data.get("network_type")
    if network_type not in NETWORK_TYPES:
        errors.append("network_type: must be one of " + ", ".join(NETWORK_TYPES))

    def ranged(name, lo, hi):
        v = _num(data.get(name))
        if v is None:
            errors.append(f"{name}: must be a number")
        elif v < lo or v > hi:
            errors.append(f"{name}: must be between {lo:g} and {hi:g}")
        return v

    download = ranged("download_mbps", 0.01, 2000)
    upload = ranged("upload_mbps", 0.01, 1000)
    ping = ranged("ping_ms", 1, 5000)
    # India's bounding box blocks 0,0 and fake places
    lat = ranged("latitude", 6.0, 37.5)
    lng = ranged("longitude", 68.0, 98.0)

    signal = data.get("signal_dbm")
    if signal is not None:
        s = _num(signal)
        if s is None or s != int(s) or s < -140 or s > -30:
            errors.append("signal_dbm: must be a whole number between -140 and -30")
        else:
            signal = int(s)

    if errors:
        return None, "\n".join(errors)

    # ---- cross-field "is this realistic?" checks ----
    max_dl, max_ul = MAX_SPEED[network_type]
    if download > max_dl:
        return None, f"Download {download:g} Mbps is impossible for {network_type} (max {max_dl:g})."
    if upload > max_ul:
        return None, f"Upload {upload:g} Mbps is impossible for {network_type} (max {max_ul:g})."
    if network_type != "Wi-Fi" and ping < 10:
        return None, "Ping below 10 ms is not realistic on mobile data."
    if upload > 5 * download and upload > 20:
        return None, "Upload is more than 5x the download, which looks like a fake reading."

    return {
        "operator": operator,
        "network_type": network_type,
        "download_mbps": download,
        "upload_mbps": upload,
        "ping_ms": ping,
        "signal_dbm": signal,
        "latitude": lat,
        "longitude": lng,
    }, None


def validate_status(data):
    """For the admin flag/restore call. Returns 'valid' / 'flagged' or None."""
    if isinstance(data, dict) and data.get("status") in ("valid", "flagged"):
        return data["status"]
    return None

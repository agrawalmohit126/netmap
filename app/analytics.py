"""Analytics + geography helpers (pure Python: statistics, math, collections)."""
import math
import statistics
from collections import Counter, defaultdict

from .database import db

# ---- Speed categories used for the map colours -------------------------------
FAST_MBPS = 25.0      # >= 25 Mbps  -> green
DEAD_MBPS = 5.0       # <  5 Mbps   -> red (dead zone); in between -> yellow


def categorize(download_mbps):
    if download_mbps >= FAST_MBPS:
        return "fast"
    if download_mbps >= DEAD_MBPS:
        return "average"
    return "dead"


# ---- Named areas of Nanded (approximate centres, used for "area-wise" stats) --
AREAS = {
    "MGM Campus / Airport": (19.1835, 77.3170),
    "Railway Station": (19.1560, 77.3115),
    "Gurudwara / Hazur Sahib": (19.1480, 77.3270),
    "Shivaji Nagar": (19.1500, 77.3010),
    "Vazirabad": (19.1280, 77.3180),
    "Taroda": (19.1750, 77.3380),
    "CIDCO / New Nanded": (19.1930, 77.3330),
    "Vishnupuri": (19.1100, 77.3000),
}

# ---- Time of day buckets (hour 0-23) -----------------------------------------
TIME_BUCKETS = {
    "morning": list(range(6, 12)),      # 6 AM - 11:59 AM
    "afternoon": list(range(12, 17)),   # 12 PM - 4:59 PM
    "evening": list(range(17, 21)),     # 5 PM - 8:59 PM
    "night": [21, 22, 23, 0, 1, 2, 3, 4, 5],
}


def bucket_of_hour(hour):
    for name, hours in TIME_BUCKETS.items():
        if int(hour) in hours:
            return name
    return "night"


def haversine_km(lat1, lng1, lat2, lng2):
    """Distance in km between two points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = p2 - p1
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def nearest_area(lat, lng, max_km=4.0):
    best_name, best_dist = "Outside Nanded", None
    for name, (alat, alng) in AREAS.items():
        d = haversine_km(lat, lng, alat, alng)
        if best_dist is None or d < best_dist:
            best_name, best_dist = name, d
    if best_dist is None or best_dist > max_km:
        return "Outside Nanded"
    return best_name


def avg(values, digits=2):
    return round(statistics.fmean(values), digits) if values else 0


def group_by(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[r[key]].append(r)
    return groups


# ---- Loading data --------------------------------------------------------------
def load_rows():
    """All VALID readings as a list of dicts, plus extra keys: area, category, bucket."""
    with db() as conn:
        raw = conn.execute("SELECT * FROM readings WHERE status = 'valid' ORDER BY id").fetchall()
    rows = []
    for r in raw:
        d = dict(r)
        d["area"] = nearest_area(d["latitude"], d["longitude"])
        d["category"] = categorize(d["download_mbps"])
        d["bucket"] = bucket_of_hour(d["hour"])
        rows.append(d)
    return rows


# ---- Analytics -------------------------------------------------------------------
def overview(rows):
    if not rows:
        return {"total": 0, "avg_download": 0, "avg_upload": 0, "avg_ping": 0, "dead_zone_pct": 0}
    dead = sum(1 for r in rows if r["download_mbps"] < DEAD_MBPS)
    return {
        "total": len(rows),
        "avg_download": avg([r["download_mbps"] for r in rows]),
        "avg_upload": avg([r["upload_mbps"] for r in rows]),
        "avg_ping": avg([r["ping_ms"] for r in rows], 1),
        "dead_zone_pct": round(dead * 100 / len(rows), 1),
    }


def operator_stats(rows):
    out = []
    for op, grp in group_by(rows, "operator").items():
        dead = sum(1 for r in grp if r["download_mbps"] < DEAD_MBPS)
        out.append(
            {
                "operator": op,
                "count": len(grp),
                "avg_download": avg([r["download_mbps"] for r in grp]),
                "avg_upload": avg([r["upload_mbps"] for r in grp]),
                "avg_ping": avg([r["ping_ms"] for r in grp], 1),
                "dead_zone_pct": round(dead * 100 / len(grp), 1),
            }
        )
    out.sort(key=lambda r: r["avg_download"], reverse=True)
    return out


def area_best(rows, min_readings=2):
    """For every area: which operator has the highest average download speed."""
    out = []
    for area, grp in group_by(rows, "area").items():
        per_op = {}
        for op, g in group_by(grp, "operator").items():
            if len(g) >= min_readings:
                per_op[op] = avg([r["download_mbps"] for r in g])
        if not per_op:
            continue
        best = max(per_op, key=per_op.get)
        out.append(
            {
                "area": area,
                "best_operator": best,
                "best_avg_download": per_op[best],
                "readings": len(grp),
                "operators": per_op,
            }
        )
    out.sort(key=lambda r: r["area"])
    return out


def time_of_day_stats(rows):
    out = {}
    for bucket in TIME_BUCKETS:
        sub = [r for r in rows if r["bucket"] == bucket]
        out[bucket] = {op: avg([r["download_mbps"] for r in g]) for op, g in group_by(sub, "operator").items()}
    return out


def network_type_counts(rows):
    return dict(Counter(r["network_type"] for r in rows))


def best_nearby(rows, lat, lng, radius_km):
    area = nearest_area(lat, lng)
    near = [r for r in rows if haversine_km(lat, lng, r["latitude"], r["longitude"]) <= radius_km]
    if not near:
        return {"found": False, "radius_km": radius_km, "area": area, "operators": []}
    ops = []
    for op, g in group_by(near, "operator").items():
        ops.append(
            {
                "operator": op,
                "count": len(g),
                "avg_download": avg([r["download_mbps"] for r in g]),
                "avg_upload": avg([r["upload_mbps"] for r in g]),
                "avg_ping": avg([r["ping_ms"] for r in g], 1),
            }
        )
    ops.sort(key=lambda r: r["avg_download"], reverse=True)
    return {"found": True, "radius_km": radius_km, "area": area, "best": ops[0]["operator"], "operators": ops}


# ---- Admin: detect suspicious rows ---------------------------------------------
def find_suspects(rows):
    """Returns (duplicate_ids, outlier_ids) among the given valid readings."""
    seen = set()
    dup_ids = []
    for r in rows:  # rows are ordered by id, so the first copy is kept
        key = (
            r["operator"], r["network_type"],
            round(r["latitude"], 4), round(r["longitude"], 4),   # ~11 metres
            r["download_mbps"], r["upload_mbps"], r["ping_ms"],
        )
        if key in seen:
            dup_ids.append(r["id"])
        else:
            seen.add(key)

    dup_set = set(dup_ids)
    outlier_ids = []
    for _, grp in group_by_pair(rows).items():
        if len(grp) < 8:
            continue
        speeds = [r["download_mbps"] for r in grp]
        q1, _, q3 = statistics.quantiles(speeds, n=4, method="inclusive")
        upper = q3 + 3 * (q3 - q1)          # "extreme high" fence (IQR method)
        outlier_ids += [r["id"] for r in grp if r["download_mbps"] > upper and r["id"] not in dup_set]
    return dup_ids, outlier_ids


def group_by_pair(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["operator"], r["network_type"])].append(r)
    return groups

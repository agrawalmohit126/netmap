"""
Fills the database with realistic DUMMY readings around Nanded, Maharashtra
so the map and dashboard look populated for your college demo.

Run from the project root (the folder that contains seed_data.py):
    python seed_data.py                 -> adds 150 readings
    python seed_data.py --reset         -> deletes old readings first, then adds 150
    python seed_data.py --count 300     -> adds 300 readings
"""
import argparse
import random
from datetime import datetime, timedelta

from app.analytics import AREAS
from app.database import db, init_db

random.seed(42)  # same data every time

# Typical 4G download speed (Mbps) for each operator in Nanded (made-up but realistic)
OPERATOR_BASE = {"Jio": 28, "Airtel": 25, "Vi": 15, "BSNL": 11}

# How good the network generally is in each area (1.0 = city average, lower = outskirts)
AREA_QUALITY = {
    "MGM Campus / Airport": 1.0,
    "Railway Station": 1.25,
    "Gurudwara / Hazur Sahib": 1.15,
    "Shivaji Nagar": 0.9,
    "Vazirabad": 0.8,
    "Taroda": 0.7,
    "CIDCO / New Nanded": 0.95,
    "Vishnupuri": 0.55,
}
# Chance of a dead-zone reading in each area
AREA_DEAD_CHANCE = {
    "MGM Campus / Airport": 0.05,
    "Railway Station": 0.03,
    "Gurudwara / Hazur Sahib": 0.04,
    "Shivaji Nagar": 0.08,
    "Vazirabad": 0.12,
    "Taroda": 0.18,
    "CIDCO / New Nanded": 0.08,
    "Vishnupuri": 0.30,
}
# Busy evening = slower, quiet night = faster
TIME_FACTOR = {"morning": 1.05, "afternoon": 0.95, "evening": 0.75, "night": 1.1}
HOUR_WEIGHTS = {h: 1 for h in range(24)}
for h in range(7, 12):
    HOUR_WEIGHTS[h] = 3
for h in range(12, 17):
    HOUR_WEIGHTS[h] = 3
for h in range(17, 22):
    HOUR_WEIGHTS[h] = 5
HOURS = list(HOUR_WEIGHTS)
WEIGHTS = list(HOUR_WEIGHTS.values())

# Each (area, operator) pair gets its own fixed "luck" so areas have different winners
LUCK = {(a, o): random.uniform(0.6, 1.5) for a in AREAS for o in OPERATOR_BASE}


def bucket(hour):
    if 6 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 21:
        return "evening"
    return "night"


def make_reading():
    area = random.choice(list(AREAS))
    operator = random.choices(list(OPERATOR_BASE), weights=[35, 30, 20, 15])[0]
    hour = random.choices(HOURS, weights=WEIGHTS)[0]

    # Location: area centre + small random scatter (about 300-500 m)
    clat, clng = AREAS[area]
    lat = round(random.gauss(clat, 0.004), 6)
    lng = round(random.gauss(clng, 0.004), 6)

    # Network type
    r = random.random()
    if r < 0.12:
        net = "Wi-Fi"
    elif operator in ("Jio", "Airtel") and AREA_QUALITY[area] >= 0.9 and r < 0.40:
        net = "5G"
    else:
        net = "4G"

    dead = random.random() < AREA_DEAD_CHANCE[area] and net != "Wi-Fi"

    if net == "Wi-Fi":
        down = random.uniform(15, 110)
        up = down * random.uniform(0.7, 1.0)
        ping = random.uniform(8, 30)
        signal = None
    elif dead:
        down = random.uniform(0.1, 1.8)
        up = down * random.uniform(0.2, 0.5)
        ping = random.uniform(150, 900)
        signal = random.randint(-120, -105)
    else:
        base = OPERATOR_BASE[operator] * AREA_QUALITY[area] * LUCK[(area, operator)]
        base *= TIME_FACTOR[bucket(hour)]
        down = max(1.5, random.gauss(base, base * 0.25))
        if net == "5G":
            down *= random.uniform(2.5, 4.0)
            ping = random.uniform(14, 35)
            signal = random.randint(-100, -70)
        else:
            ping = random.uniform(25, 75) + (30 if down < 8 else 0)
            signal = random.randint(-105, -72)
        up = down * random.uniform(0.25, 0.5)

    # Keep values inside the same limits the API enforces
    caps = {"4G": (300, 150), "5G": (2000, 600), "Wi-Fi": (1000, 1000)}[net]
    down = min(down, caps[0])
    up = min(up, caps[1])
    if net != "Wi-Fi":
        ping = max(ping, 10)

    day = datetime.now() - timedelta(days=random.randint(0, 30))
    created = day.replace(hour=hour, minute=random.randint(0, 59), second=random.randint(0, 59))

    return {
        "operator": operator,
        "network_type": net,
        "download_mbps": round(down, 2),
        "upload_mbps": round(max(up, 0.05), 2),
        "ping_ms": round(ping, 1),
        "signal_dbm": signal,
        "latitude": lat,
        "longitude": lng,
        "hour": hour,
        "created_at": created.strftime("%Y-%m-%d %H:%M:%S"),
    }


def insert(conn, r):
    conn.execute(
        """INSERT INTO readings
           (operator, network_type, download_mbps, upload_mbps, ping_ms, signal_dbm,
            latitude, longitude, hour, created_at, status)
           VALUES (:operator, :network_type, :download_mbps, :upload_mbps, :ping_ms, :signal_dbm,
                   :latitude, :longitude, :hour, :created_at, 'valid')""",
        r,
    )


def seed(count=150, reset=False, bad_rows=True):
    """Insert dummy readings. Returns (normal_rows_added, suspicious_rows_added, total_in_db)."""
    init_db()
    with db() as conn:
        if reset:
            conn.execute("DELETE FROM readings")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'readings'")

        rows = [make_reading() for _ in range(count)]
        for r in rows:
            insert(conn, r)

        bad = 0
        if bad_rows:
            # 3 fake "too good to be true" BSNL 4G readings + 2 exact duplicates,
            # so you can demo Admin > "Auto-clean" in front of your teacher.
            for _ in range(3):
                r = make_reading()
                r.update(operator="BSNL", network_type="4G", download_mbps=random.choice([240.5, 262.0, 288.3]),
                         upload_mbps=60.0, ping_ms=22.0, signal_dbm=-70)
                insert(conn, r)
                bad += 1
            for r in random.sample(rows, 2):
                insert(conn, r)  # exact copy = duplicate
                bad += 1

        total = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    return count, bad, total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=150, help="how many normal readings to add")
    parser.add_argument("--reset", action="store_true", help="delete existing readings first")
    parser.add_argument("--no-bad-rows", action="store_true", help="skip demo outlier/duplicate rows")
    args = parser.parse_args()

    added, bad, total = seed(args.count, args.reset, not args.no_bad_rows)
    print(f"Added {added} readings" + (f" + {bad} suspicious demo rows." if bad else "."))
    print(f"Database now has {total} readings.")
    if bad:
        print("Tip: open the Admin tab (PIN: admin123) and tap 'Auto-clean' to flag the suspicious rows.")


if __name__ == "__main__":
    main()

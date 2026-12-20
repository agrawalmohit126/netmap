# NetMap - Network Speed & Signal Crowdsourced Map (Termux-friendly)

Pure Python standard library backend + SQLite + Leaflet.js. Nothing to pip install.

## Run on Android (Termux)
    pkg update && pkg install python -y
    cd netmap
    python seed_data.py --reset
    python -m app.main

Open  http://localhost:8000  in Chrome on the same phone.
Other devices on the same Wi-Fi/hotspot: use the http://<ip>:8000 address printed in the terminal.

Admin PIN: admin123   (change:  ADMIN_KEY=mysecret python -m app.main)

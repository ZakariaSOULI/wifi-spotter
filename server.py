"""Tiny realtime Wi-Fi spot finder.

Run:  python server.py   ->  opens http://127.0.0.1:8765
Polls `netsh wlan show interfaces` and lets the page chart signal in real time.
"""
import json
import re
import subprocess
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8765
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def parse_interfaces(text):
    fields = {}
    for line in text.splitlines():
        if ":" in line:
            key, val = line.split(":", 1)
            key, val = key.strip().lower(), val.strip()
            if key and val and key not in fields:
                fields[key] = val

    def num(key):
        m = re.search(r"-?\d+", fields.get(key, ""))
        return int(m.group()) if m else None

    signal = num("signal")
    # netsh's own "Rssi" line barely moves (stuck at the association value);
    # Windows' signal % is the fresher value: dBm = quality/2 - 100.
    rssi = int(round(signal / 2)) - 100 if signal is not None else num("rssi")
    return {
        "connected": fields.get("state", "").lower() == "connected",
        "ssid": fields.get("ssid", ""),
        "signal": signal,
        "rssi": rssi,
        "rx": num("receive rate (mbps)"),
        "tx": num("transmit rate (mbps)"),
        "channel": num("channel"),
        "band": fields.get("band", ""),
        "radio": fields.get("radio type", ""),
    }


def read_now():
    out = subprocess.run(
        ["netsh", "wlan", "show", "interfaces"],
        capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW,
    ).stdout
    return parse_interfaces(out)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/stat":
            body = json.dumps(read_now()).encode()
            ctype = "application/json"
        elif self.path in ("/", "/index.html"):
            body = (ROOT / "index.html").read_bytes()
            ctype = "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _selfcheck():
    sample = """\
    Name                   : WiFi
    State                  : connected
    SSID                   : ADSL_inwi_2.4G_2622
    Band                   : 2.4 GHz
    Channel                : 11
    Receive rate (Mbps)    : 39
    Transmit rate (Mbps)   : 36
    Signal                 : 62%
    RSSI                   : -75
    Radio type             : 802.11n
    """
    got = parse_interfaces(sample)
    assert got == {
        "connected": True, "ssid": "ADSL_inwi_2.4G_2622", "signal": 62, "rssi": -69,
        "rx": 39, "tx": 36, "channel": 11, "band": "2.4 GHz", "radio": "802.11n",
    }, got
    assert parse_interfaces("State : disconnected\n")["connected"] is False
    print("self-check ok")


if __name__ == "__main__":
    if "--test" in sys.argv:
        _selfcheck()
        sys.exit(0)
    print(f"Wi-Fi spotter: http://127.0.0.1:{PORT}  (Ctrl+C to stop)")
    webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass

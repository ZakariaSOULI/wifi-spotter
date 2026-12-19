"""Wi-Fi spotter local helper.

Serves the UI and a live JSON feed of the connected network's SSID and RSSI from
the Windows WLAN API, sampled every 0.2 s.

Run:  python server.py   ->  opens http://127.0.0.1:8765
Build a shareable Windows app:  see README.md
"""
from __future__ import annotations

import ctypes
import json
import sys
import threading
import time
import webbrowser
from ctypes import wintypes as wt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8765
INTERVAL_MS = 200
ROOT = Path(getattr(sys, "_MEIPASS", str(Path(__file__).resolve().parent)))
INDEX_HTML = (ROOT / "index.html").read_bytes()

PHY_NAMES = {
    4: "802.11a",
    5: "802.11b",
    6: "802.11g",
    7: "802.11n",
    8: "802.11ac",
    9: "802.11ad",
    10: "802.11ax",
    11: "802.11be",
}

OPCODE_CURRENT_CONNECTION = 7
OPCODE_CHANNEL = 8
OPCODE_RSSI = 0x10000102
WLAN_INTERFACE_STATE_CONNECTED = 1


def phy_name(code):
    return PHY_NAMES.get(code, f"PHY {code}" if code else "")


def disconnected(error=""):
    return {
        "connected": False,
        "ssid": "",
        "rssi": None,
        "signal": None,
        "rssi_source": "",
        "channel": None,
        "radio": "",
        "adapter": "",
        "error": error,
    }


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", GUID),
        ("strInterfaceDescription", ctypes.c_wchar * 256),
        ("isState", wt.DWORD),
    ]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wt.DWORD),
        ("dwIndex", wt.DWORD),
        ("InterfaceInfo", WLAN_INTERFACE_INFO * 1),
    ]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [("uSSIDLength", wt.ULONG), ("ucSSID", ctypes.c_ubyte * 32)]


class WLAN_ASSOCIATION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", DOT11_SSID),
        ("dot11BssType", wt.DWORD),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11PhyType", wt.DWORD),
        ("uDot11PhyIndex", wt.ULONG),
        ("wlanSignalQuality", wt.ULONG),
        ("ulRxRate", wt.ULONG),
        ("ulTxRate", wt.ULONG),
    ]


class WLAN_SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("bSecurityEnabled", wt.BOOL),
        ("bOneXEnabled", wt.BOOL),
        ("dot11AuthAlgorithm", wt.DWORD),
        ("dot11CipherAlgorithm", wt.DWORD),
    ]


class WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("isState", wt.DWORD),
        ("wlanConnectionMode", wt.DWORD),
        ("strProfileName", ctypes.c_wchar * 256),
        ("wlanAssociationAttributes", WLAN_ASSOCIATION_ATTRIBUTES),
        ("wlanSecurityAttributes", WLAN_SECURITY_ATTRIBUTES),
    ]


_WLAN = None


def _wlan_api():
    global _WLAN
    if _WLAN is not None:
        return _WLAN
    wlan = ctypes.WinDLL("wlanapi")
    wlan.WlanOpenHandle.argtypes = [
        wt.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.HANDLE),
    ]
    wlan.WlanOpenHandle.restype = wt.DWORD
    wlan.WlanCloseHandle.argtypes = [wt.HANDLE, ctypes.c_void_p]
    wlan.WlanCloseHandle.restype = wt.DWORD
    wlan.WlanEnumInterfaces.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)),
    ]
    wlan.WlanEnumInterfaces.restype = wt.DWORD
    wlan.WlanQueryInterface.argtypes = [
        wt.HANDLE,
        ctypes.POINTER(GUID),
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    wlan.WlanQueryInterface.restype = wt.DWORD
    wlan.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    _WLAN = wlan
    return wlan


def _query(wlan, handle, interface_guid, opcode, ctype):
    size = wt.DWORD()
    data = ctypes.c_void_p()
    rc = wlan.WlanQueryInterface(
        handle, ctypes.byref(interface_guid), opcode, None,
        ctypes.byref(size), ctypes.byref(data), None,
    )
    if rc != 0 or not data.value:
        return None
    try:
        return ctypes.cast(data, ctypes.POINTER(ctype)).contents.value
    finally:
        wlan.WlanFreeMemory(data)


def read_wifi():
    """Read the connected WLAN interface once using the native Windows API."""
    if sys.platform != "win32":
        return disconnected("Windows 10/11 is required to read Wi-Fi signal")

    try:
        wlan = _wlan_api()
    except (AttributeError, OSError) as exc:
        return disconnected(f"Windows WLAN API unavailable: {exc}")

    version = wt.DWORD()
    handle = wt.HANDLE()
    rc = wlan.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle))
    if rc != 0:
        return disconnected(f"WLAN service unavailable (error {rc})")

    try:
        info_ptr = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        rc = wlan.WlanEnumInterfaces(handle, None, ctypes.byref(info_ptr))
        if rc != 0 or not info_ptr:
            return disconnected(f"Could not list Wi-Fi adapters (error {rc})")
        try:
            count = info_ptr.contents.dwNumberOfItems
            array = ctypes.cast(
                ctypes.addressof(info_ptr.contents.InterfaceInfo),
                ctypes.POINTER(WLAN_INTERFACE_INFO),
            )
            interfaces = [(array[i].InterfaceGuid, array[i].isState, array[i].strInterfaceDescription) for i in range(count)]
        finally:
            wlan.WlanFreeMemory(info_ptr)

        # Prefer the connected adapter if a machine has more than one Wi-Fi card.
        ordered = sorted(interfaces, key=lambda item: item[1] != WLAN_INTERFACE_STATE_CONNECTED)
        if not ordered:
            return disconnected("No Wi-Fi adapter found")

        for interface_guid, iface_state, adapter in ordered:
            if iface_state != WLAN_INTERFACE_STATE_CONNECTED:
                continue
            size = wt.DWORD()
            conn_ptr = ctypes.c_void_p()
            rc = wlan.WlanQueryInterface(
                handle, ctypes.byref(interface_guid), OPCODE_CURRENT_CONNECTION, None,
                ctypes.byref(size), ctypes.byref(conn_ptr), None,
            )
            if rc != 0 or not conn_ptr.value:
                continue
            try:
                conn = ctypes.cast(conn_ptr, ctypes.POINTER(WLAN_CONNECTION_ATTRIBUTES)).contents
                assoc = conn.wlanAssociationAttributes
                ssid_len = min(32, assoc.dot11Ssid.uSSIDLength)
                ssid = bytes(assoc.dot11Ssid.ucSSID[:ssid_len]).decode("utf-8", "replace").strip("\x00")
                quality = int(assoc.wlanSignalQuality)
                phy = int(assoc.dot11PhyType)
            finally:
                wlan.WlanFreeMemory(conn_ptr)

            rssi = _query(wlan, handle, interface_guid, OPCODE_RSSI, ctypes.c_long)
            source = "native"
            if rssi is None or rssi >= 0 or rssi < -120:
                # Fallback: Microsoft's documented mapping from signal quality.
                rssi = int(round(quality / 2)) - 100
                source = "estimated"
            channel = _query(wlan, handle, interface_guid, OPCODE_CHANNEL, wt.ULONG)

            return {
                "connected": True,
                "ssid": ssid,
                "rssi": int(rssi),
                "signal": max(0, min(100, quality)),
                "rssi_source": source,
                "channel": int(channel) if channel is not None else None,
                "radio": phy_name(phy),
                "adapter": adapter,
                "error": "",
            }

        return disconnected()
    finally:
        wlan.WlanCloseHandle(handle, None)


class Sampler(threading.Thread):
    """Samples the adapter every 0.2 s and keeps the latest reading for the UI."""

    def __init__(self, reader=read_wifi, interval_ms=INTERVAL_MS):
        super().__init__(daemon=True)
        self._reader = reader
        self._interval = interval_ms / 1000
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._reading = disconnected()
        self._sampled_at = 0.0
        self._sequence = 0
        self._sample_once()

    def _sample_once(self):
        try:
            reading = self._reader()
        except Exception as exc:  # keep the page alive if a driver call misbehaves
            reading = disconnected(f"Wi-Fi read failed: {exc}")
        now = time.time()
        with self._lock:
            self._reading = reading
            self._sampled_at = now
            self._sequence += 1

    def run(self):
        next_at = time.monotonic()
        while not self._stop_event.is_set():
            next_at += self._interval
            delay = next_at - time.monotonic()
            if delay < -self._interval:
                next_at = time.monotonic()
                delay = 0.0
            if self._stop_event.wait(max(0.0, delay)):
                break
            self._sample_once()

    def stop(self):
        self._stop_event.set()

    def snapshot(self):
        with self._lock:
            data = dict(self._reading)
            data["sample"] = self._sequence
            data["age_ms"] = max(0, int((time.time() - self._sampled_at) * 1000))
            data["sampled_at"] = int(self._sampled_at * 1000)
            data["interval_ms"] = int(self._interval * 1000)
            return data


def make_handler(sampler):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body=b"", content_type="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_OPTIONS(self):
            self._send(204)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/stat":
                body = json.dumps(sampler.snapshot()).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            elif path in ("/", "/index.html"):
                self._send(200, INDEX_HTML, "text/html; charset=utf-8")
            elif path == "/favicon.ico":
                self._send(204)
            else:
                self._send(404, b"Not found")

        def log_message(self, *args):
            pass

    return Handler


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Browsers drop keep-alive sockets all the time; don't spam the console.
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def make_server(port=PORT, sampler=None):
    sampler = sampler or Sampler()
    server = QuietServer(("127.0.0.1", port), make_handler(sampler))
    return server, sampler


def parse_args(argv):
    port = PORT
    open_browser = True
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])
    if "--no-open" in argv:
        open_browser = False
    return port, open_browser


def _selfcheck():
    import http.client

    assert phy_name(8) == "802.11ac" and phy_name(10) == "802.11ax"
    assert disconnected("x")["rssi"] is None

    class FakeReader:
        n = 0

        def __call__(self):
            self.n += 1
            return {"connected": True, "ssid": "Test Wi-Fi", "rssi": -60 - self.n, "signal": 80}

    sampler = Sampler(FakeReader(), interval_ms=40)
    sampler.start()
    time.sleep(0.16)
    sampler.stop()
    sampler.join(timeout=1)
    snap = sampler.snapshot()
    assert snap["sample"] >= 4, snap
    assert snap["ssid"] == "Test Wi-Fi" and snap["rssi"] == -60 - snap["sample"], snap

    server, sampler = make_server(0, sampler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/api/stat")
        res = conn.getresponse()
        data = json.loads(res.read())
        assert res.status == 200 and res.getheader("Access-Control-Allow-Origin") == "*"
        assert res.getheader("Access-Control-Allow-Private-Network") == "true"
        assert {"ssid", "rssi", "sample", "age_ms", "interval_ms"} <= data.keys()
        conn.request("OPTIONS", "/api/stat")
        res = conn.getresponse()
        res.read()
        assert res.status == 204
        conn.request("GET", "/")
        res = conn.getresponse()
        html = res.read()
        assert res.status == 200 and b"Connected Wi-Fi network" in html
        conn.close()
    finally:
        server.shutdown()
        server.server_close()

    print("self-check ok")


def main():
    if "--test" in sys.argv:
        _selfcheck()
        return
    port, open_browser = parse_args(sys.argv[1:])
    url = f"http://127.0.0.1:{port}"
    sampler = Sampler()
    try:
        server, _ = make_server(port, sampler)
    except OSError:
        # Opening the app twice should just focus a new tab on the running one.
        print(f"Wi-Fi spotter is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return

    sampler.start()
    print(f"Wi-Fi spotter: {url}")
    print("Scanning every 0.2s (RSSI + connected Wi-Fi name). Close this window to stop.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        sampler.stop()
        server.server_close()


if __name__ == "__main__":
    main()

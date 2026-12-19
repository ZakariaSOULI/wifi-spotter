# Wi-Fi spotter

Find where your Wi-Fi is strongest. Shows the **connected Wi-Fi network name (SSID)** and **RSSI in dBm**, sampled every **0.2 seconds (5 Hz)**, with a rolling 60-second chart. It does **not** test internet speed.

**Download for Windows:** <https://github.com/ZakariaSOULI/wifi-spotter/releases/latest/download/WiFiSpotter.exe>  
**Public page:** <https://zakariasouli.github.io/wifi-spotter/>

## Use it (Windows 10/11)

1. Download and open `WiFiSpotter.exe` (single file, no install, no admin).
2. It opens `http://127.0.0.1:8765` in your browser and starts scanning.
3. Walk slowly with the laptop; closer to 0 dBm is stronger (-58 beats -80). Close the console window to stop.

The public GitHub Pages link is the download / setup page. Browsers block an HTTPS page from reading `http://127.0.0.1`, so the helper opens the working scanner directly at `http://127.0.0.1:8765` (the helper page uses same-origin `/api/stat`). If a browser does allow the hosted page to reach the local helper, it switches to the live dashboard automatically; otherwise use the local tab or the "Open the local scanner" link.

## Run from source

Requires Python 3.9+ on Windows (standard library only):

```powershell
python server.py
```

Options: `--no-open` (don't launch the browser), `--port 8766` (different local port). Custom ports work from the helper page, not from the hosted page.

## How it works

- `server.py` calls the native Windows WLAN API (`wlanapi.dll` via `ctypes`) for SSID, RSSI, signal quality, channel and radio type. No `netsh` subprocess and no dependency on Windows display language.
- A background sampler reads the adapter every 200 ms and keeps the latest reading. `/api/stat` returns it as JSON with `ssid`, `rssi`, `channel`, `radio`, `sample`, `age_ms`.
- `index.html` polls `/api/stat` on a 0.2 s schedule and draws the RSSI chart. If the native RSSI query is unavailable, the server falls back to the documented signal-quality conversion (`quality / 2 - 100`) and marks it as estimated.
- Read-only server bound to `127.0.0.1` only, with CORS enabled so the hosted page can read it if the browser allows local requests. No data leaves the machine.
- Windows and the Wi-Fi driver can refresh the raw radio value slower than 200 ms (often around once per second); the helper still samples the adapter every 0.2 s and the page updates at 5 Hz. RSSI is radio signal strength, not internet throughput.

## Test

```powershell
python server.py --test
```

Checks the API, CORS headers, 200 ms sampler and helper page.

## Build the Windows exe

```powershell
python -m pip install pyinstaller
$root = (Get-Location).Path
python -m PyInstaller --noconfirm --onefile --console --name WiFiSpotter --icon "$root\icon.ico" --add-data "$root\index.html;." --distpath "$root\dist" --workpath "$root\build\pyinstaller" --specpath "$root\build" "$root\server.py"
```

Output: `dist/WiFiSpotter.exe`. Upload it to a GitHub Release so `releases/latest/download/WiFiSpotter.exe` keeps working.

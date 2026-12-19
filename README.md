# Wi-Fi spotter

Tiny local web app for finding where your Wi-Fi signal is strongest. Shows live dBm, signal %, link rates, and a rolling 60-second chart.

## Run

```powershell
python server.py
```

Opens http://127.0.0.1:8765. No dependencies — stdlib Python only.

Self-check: `python server.py --test`

Windows only: the server reads `netsh wlan show interfaces`. The page polls every 0.2s; Windows refreshes signal % roughly every 1–3 seconds, and dBm is derived from it (`quality / 2 - 100`).

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Output Manager for locate_v2.

Provides:
  1. SharedDataStore       - thread-safe storage for latest results
  2. StoreUpdatingLogger   - LogWriter wrapper that updates the store
  3. OutputManager         - periodic JSON writer + web server on port 5000
"""
import json
import os
import threading
import time
import http.server
import socket
import sys
from datetime import datetime


class SharedDataStore:
    """Thread-safe shared store for latest mechanism results."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data = {}

    def update(self, name: str, result: dict):
        with self._lock:
            self._data[name] = {
                'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
                **result
            }

    def get_snapshot(self) -> dict:
        with self._lock:
            return dict(self._data)

    def get_output_dict(self, services_cfg: dict) -> dict:
        """
        Build output dict with input + output values.
        Enabled services show real values; disabled show 0.0.
        """
        snapshot = self.get_snapshot()
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]

        out = {
            'timestamp': ts,
            'walk': {
                'enabled': services_cfg.get('walk_enabled', 0),
                'input': {'raw_abs': 0, 'rfid_value': 0},
                'output': {'distance': 0.0, 'angle': 0.0},
            },
            'rotate': {
                'enabled': services_cfg.get('rotate_enabled', 0),
                'input': {'raw_abs': 0, 'signal': 0, 'rfid_value': 0},
                'output': {'range': 0.0},
            },
            'luft': {
                'enabled': services_cfg.get('luft_enabled', 0),
                'input': {'raw_abs': 0, 'signal': 0},
                'output': {'angle': 0.0},
            },
            'chute': {
                'enabled': services_cfg.get('chute_enabled', 0),
                'input': {'raw_abs': 0, 'rfid_value': 0},
                'output': {'position': 0.0},
            },
            'slew': {
                'enabled': services_cfg.get('slew_enabled', 0),
                'input': {'raw_abs': 0},
                'output': {'angle': 0.0},
            },
        }

        # Fill with live data
        if 'walk' in snapshot:
            d = snapshot['walk']
            out['walk']['input'] = {'raw_abs': d.get('raw_abs', 0), 'rfid_value': d.get('rfid_value', 0)}
            out['walk']['output'] = {'distance': d.get('distance', 0), 'angle': d.get('angle', 0)}
        if 'rotate' in snapshot:
            d = snapshot['rotate']
            out['rotate']['input'] = {'raw_abs': d.get('raw_abs', 0), 'signal': d.get('signal', 0), 'rfid_value': d.get('rfid_value', 0)}
            out['rotate']['output'] = {'range': d.get('range', 0)}
        if 'luft' in snapshot:
            d = snapshot['luft']
            out['luft']['input'] = {'raw_abs': d.get('raw_abs', 0), 'signal': d.get('signal', 0)}
            out['luft']['output'] = {'angle': d.get('angle', 0)}
        if 'chute' in snapshot:
            d = snapshot['chute']
            out['chute']['input'] = {'raw_abs': d.get('raw_abs', 0), 'rfid_value': d.get('rfid_value', 0)}
            out['chute']['output'] = {'position': d.get('position', 0)}
        if 'slew' in snapshot:
            d = snapshot['slew']
            out['slew']['input'] = {'raw_abs': d.get('raw_abs', 0)}
            out['slew']['output'] = {'angle': d.get('angle', 0)}

        return out


class StoreUpdatingLogger:
    """Wraps a LogWriter to also push results into SharedDataStore."""

    def __init__(self, name: str, log_writer, store: SharedDataStore):
        self._name = name
        self._log = log_writer
        self._store = store

    def write(self, msg: str, console: bool = True):
        self._log.write(msg, console)

    def write_result(self, result: dict):
        self._log.write_result(result)
        self._store.update(self._name, result)


# =====================================================================
# Web Server
# =====================================================================

_JSON_PATH = ""


class DataHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler serving position data as JSON + HTML dashboard."""

    def do_GET(self):
        if self.path == '/data':
            self._serve_json()
        elif self.path == '/':
            self._serve_html()
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'404 Not Found')

    def _serve_json(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        try:
            with open(_JSON_PATH, 'r', encoding='utf-8') as f:
                self.wfile.write(f.read().encode('utf-8'))
        except FileNotFoundError:
            self.wfile.write(b'{"error": "data not ready"}')

    def _serve_html(self):
        html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="2">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Locate Positioning Data</title>
<style>
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family:-apple-system,'Microsoft YaHei',sans-serif; background:#1a1a2e; color:#eee; padding:20px; }
h1 { color:#e94560; margin-bottom:20px; font-size:24px; }
.card { background:#16213e; border-radius:12px; padding:16px; margin-bottom:12px; }
.card h2 { font-size:16px; color:#0f3460; margin-bottom:10px; }
.card.enabled h2 { color:#4ecca3; }
.row { display:flex; justify-content:space-between; padding:4px 0; font-size:14px; }
.label { color:#888; }
.value { color:#eee; font-family:'Consolas','Courier New',monospace; }
.status-on { color:#4ecca3; } .status-off { color:#e94560; }
.footer { margin-top:20px; color:#555; font-size:12px; text-align:center; }
table { width:100%; border-collapse:collapse; font-size:13px; }
td { padding:6px 8px; border-bottom:1px solid #1a1a2e; }
td:first-child { color:#888; width:120px; }
td:last-child { font-family:'Consolas','Courier New',monospace; }
</style>
</head>
<body>
<h1>Locate Positioning Monitor</h1>
<div id="app">Loading...</div>
<script>
async function load(){try{
const r=await fetch('/data');
const d=await r.json();
let h='';
const mechs=['walk','rotate','luft','chute'];
const labels={'walk':'Walk','rotate':'Rotate','luft':'Luft','chute':'Chute'};
for(const m of mechs){
const s=d[m]||{};
const en=s.enabled;
h+='<div class="card'+(en?' enabled':'')+'">';
h+='<h2>'+(en?'&#9679; ':'&#9675; ')+labels[m]+'</h2>';
h+='<table>';
if(s.input){
h+='<tr><td>Encoder</td><td>'+s.input.raw_abs+'</td></tr>';
if(s.input.rfid_value!=null)h+='<tr><td>RFID</td><td>'+s.input.rfid_value+'</td></tr>';
if(s.input.signal!=null)h+='<tr><td>Signal</td><td>'+s.input.signal+'</td></tr>';
}
if(s.output){
for(const[k,v]of Object.entries(s.output)){
h+='<tr><td>'+k+'</td><td>'+v+'</td></tr>';
}
}
h+='</table></div>';
}
h+='<div class="footer">Last update: '+(d.timestamp||'')+'</div>';
document.getElementById('app').innerHTML=h;
}catch(e){document.getElementById('app').innerHTML='<p style="color:#e94560">Waiting for data...</p>';}}
load();setInterval(load,3000);
</script>
</body>
</html>"""
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(html.encode('utf-8'))

    def log_message(self, format, *args):
        pass  # suppress HTTP log noise


def _get_local_ip() -> str:
    """Get local IP address accessible on LAN."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'


# =====================================================================
# Output Manager
# =====================================================================

class OutputManager:
    """
    Periodically writes shared data to JSON + starts web server on port 5000.
    """

    def __init__(self, store: SharedDataStore, services_cfg: dict,
                 json_path: str = 'output/position_data.json',
                 interval: float = 1.0,
                 web_port: int = 5000):
        self._store = store
        self._services_cfg = services_cfg
        self._json_path = json_path
        self._interval = interval
        self._web_port = web_port
        self._running = False
        self._thread = None
        self._web_thread = None
        self._watchdog_thread = None
        self._http_server = None

        global _JSON_PATH
        _JSON_PATH = json_path

    def start(self):
        self._running = True

        # Ensure output directory exists
        out_dir = os.path.dirname(self._json_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)

        # ── File detection: wait for position_data.json ──────────────
        if not self._wait_for_file():
            print(f"[OUTPUT] JSON file never appeared, fallback to 60s retry")
            self._start_fallback_polling()
        else:
            print(f"[OUTPUT] JSON file ready: {self._json_path}")

        # ── Start periodic write thread ──────────────────────────────
        self._restart_write_thread()

        # ── Start web server ─────────────────────────────────────────
        self._restart_web_server()

        # ── Start watchdog ───────────────────────────────────────────
        self._watchdog_thread = threading.Thread(target=self._watchdog, daemon=True)
        self._watchdog_thread.start()

    def stop(self):
        self._running = False

    # -------- Watchdog: auto-restart dead threads --------

    def _watchdog(self):
        """Periodically check and restart dead threads."""
        while self._running:
            time.sleep(5)
            try:
                if not self._thread or not self._thread.is_alive():
                    print("[OUTPUT] Watchdog: write thread dead, restarting...")
                    self._restart_write_thread()

                if not self._web_thread or not self._web_thread.is_alive():
                    print("[OUTPUT] Watchdog: web server thread dead, restarting...")
                    self._restart_web_server()
            except Exception as e:
                print(f"[OUTPUT] Watchdog error: {e}")

    def _restart_write_thread(self):
        self._thread = threading.Thread(target=self._write_loop, daemon=True)
        self._thread.start()

    def _restart_web_server(self):
        try:
            self._http_server = http.server.HTTPServer(('0.0.0.0', self._web_port), DataHandler)
            self._web_thread = threading.Thread(target=self._http_server.serve_forever, daemon=True)
            self._web_thread.start()
            ip = _get_local_ip()
            print(f"[OUTPUT] Web server restarted:")
            print(f"           LAN: http://{ip}:{self._web_port}")
        except Exception as e:
            print(f"[OUTPUT] Web server restart failed: {e}")

    # -------- File detection --------

    def _wait_for_file(self, max_retries: int = 5, delay: int = 5) -> bool:
        """Wait for the JSON file to exist. Returns True on success."""
        # Write an initial file immediately
        self._write_json()

        for attempt in range(1, max_retries + 1):
            if os.path.exists(self._json_path):
                return True
            print(f"[OUTPUT] Waiting for JSON file (attempt {attempt}/{max_retries})...")
            time.sleep(delay)
            # Keep writing in case it was deleted
            self._write_json()

        return False

    def _start_fallback_polling(self):
        """Fallback: check for file every 60s in a background thread."""
        def poll():
            while self._running:
                self._write_json()
                if os.path.exists(self._json_path):
                    print(f"[OUTPUT] JSON file detected after fallback wait")
                    break
                time.sleep(60)
        t = threading.Thread(target=poll, daemon=True)
        t.start()

    # -------- Periodic write --------

    def _write_loop(self):
        while self._running:
            self._write_json()
            time.sleep(self._interval)

    def _write_json(self):
        data = self._store.get_output_dict(self._services_cfg)
        try:
            with open(self._json_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[OUTPUT] JSON write error: {e}")

    # (web server restart handled by _restart_web_server)

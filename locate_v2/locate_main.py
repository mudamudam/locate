#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
locate_main.py - Unified launcher for walking, rotating, lufting, chute, and slewing services.

Global mode (from locate_v2/config.json):
  debug  : override all services to debug (print only, no DB write)
  write  : override all services to write (print + DB write)
  normal : each service uses its own config's operation_mode

Usage:
  python locate_main.py
  python locate_main.py --mode write
"""

import os
import sys
import json
import signal
import threading
import time

current_dir = os.path.dirname(os.path.abspath(__file__))
comm_dir = os.path.join(current_dir, 'Communication')
sys.path.insert(0, comm_dir)

# ── Load shared config ──────────────────────────────────────────────
shared_config_path = os.path.join(current_dir, 'config.json')
with open(shared_config_path, 'r', encoding='utf-8') as f:
    SHARED_CFG = json.load(f)

GLOBAL_MODE = SHARED_CFG.get('global_mode', 'normal')  # debug | write | normal

# ── Import all modules ──────────────────────────────────────────────
from walking.edge_s7_walking_v2 import (
    WalkConfig, EdgeS7Walk, WalkLocate,
    run_monitor as walk_monitor, LogWriter as BaseLog
)
from rotating.edge_s7_rotating_v2 import (
    RotateConfig, EdgeS7Rotate, RotateLocate,
    run_monitor as rotate_monitor
)
from lufting.edge_s7_lufting_v2 import (
    LuftConfig, EdgeS7Luft, LuftLocate,
    run_monitor as luft_monitor
)
from chuting.edge_s7_chuting_v2 import (
    ChuteConfig, EdgeS7Chute, ChuteLocate,
    run_monitor as chute_monitor
)
from slewing.edge_s7_slewing_v2 import (
    SlewConfig, EdgeS7Slew, SlewLocate,
    run_monitor as slew_monitor
)
from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator

from output_manager import SharedDataStore, StoreUpdatingLogger, OutputManager


RUNNING = True


def signal_handler(signum, frame):
    """Handle Ctrl+C gracefully."""
    global RUNNING
    print("\n[MAIN] Shutting down all services...")
    RUNNING = False


def check_plc_connection(plc_cfg: dict, retries: int = 3, delay: int = 2):
    """
    Pre-startup PLC connection test.
    Tries 'retries' times, exits the whole program if all fail.
    """
    ip = plc_cfg.get('ip', '')
    rack = plc_cfg.get('rack', 0)
    slot = plc_cfg.get('slot', 1)

    if not ip:
        print("[MAIN] No PLC IP configured, skipping connection test.")
        return

    print(f"[MAIN] Testing PLC connection to {ip} ...")
    for attempt in range(1, retries + 1):
        s7 = EdgeS7Comm(ip_address=ip, rack=rack, slot=slot)
        ok = s7.connect()
        s7.disconnect()

        if ok:
            print(f"[MAIN] PLC connection test PASSED ({ip})")
            return

        if attempt < retries:
            print(f"[MAIN] Connection attempt {attempt}/{retries} failed, retrying in {delay}s...")
            time.sleep(delay)
        else:
            print(f"[MAIN] PLC connection test FAILED after {retries} attempts ({ip})")
            print(f"[MAIN] Aborting startup. Check PLC availability and config.json.")
            sys.exit(1)


def start_service(name, config_cls, edge_cls, locate_cls,
                  monitor_fn, config_rel_path, interval, data_store):
    """
    Start a single positioning service in its own thread.

    Loads the module's config, applies global_mode override,
    connects to PLC, then hands off to the module's run_monitor().
    """
    config_file = os.path.join(current_dir, config_rel_path)

    try:
        config = config_cls(config_file)
    except Exception as e:
        print(f"[{name}] Config load failed: {e}")
        return

    # Apply global mode override
    local_mode = config.get_operation_mode()
    if GLOBAL_MODE in ('debug', 'write'):
        config.config['operation_mode'] = GLOBAL_MODE
        print(f"[{name}] mode: {local_mode} -> {GLOBAL_MODE} (global)")
    else:
        print(f"[{name}] mode: {local_mode} (local)")

    # Connect to PLC
    plc = config.get_plc_config()
    s7_comm = EdgeS7Comm(
        ip_address=plc.get('ip', ''),
        rack=plc.get('rack', 0),
        slot=plc.get('slot', 1)
    )

    if not s7_comm.connect():
        print(f"[{name}] PLC connection to {plc.get('ip', '')} failed")
        return

    print(f"[{name}] Connected to {plc.get('ip', '')}")

    # Build instances
    com = EdgeS7Communicator(s7_comm)
    edge_inst = edge_cls(com, config)
    locate_inst = locate_cls(config)
    log_dir = os.path.join(os.path.dirname(config_file), 'logs')
    log_writer = StoreUpdatingLogger(name, BaseLog(log_dir), data_store)

    # Delegate to the module's own run_monitor (has its own while loop)
    monitor_fn(edge_inst, locate_inst, log_writer, interval)

    # Cleanup on monitor exit
    try:
        s7_comm.disconnect()
    except Exception:
        pass
    print(f"[{name}] Stopped")


def main():
    global GLOBAL_MODE
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Allow CLI override
    if '--mode' in sys.argv:
        idx = sys.argv.index('--mode')
        if idx + 1 < len(sys.argv):
            val = sys.argv[idx + 1]
            if val in ('debug', 'write', 'normal'):
                GLOBAL_MODE = val
                print(f"[MAIN] CLI override: global_mode = {val}")

    print(f"{'='*50}")
    print(f"  Locate Services Launcher")
    print(f"  Global mode: {GLOBAL_MODE}")
    print(f"  Stop all services with Ctrl+C or kill locate_main.py")
    print(f"{'='*50}")

    # Pre-startup: test PLC connection (3 retries, exit if all fail)
    plc_cfg = SHARED_CFG.get('plc', {})
    check_plc_connection(plc_cfg, retries=3, delay=2)

    # Service definitions: (name, enable_key, config_cls, edge_cls, locate_cls,
    #                       monitor_fn, config_rel_path, interval)
    services = [
        ("WALK",   "walk_enabled",   WalkConfig,   EdgeS7Walk,   WalkLocate,
         walk_monitor,    "walking/config/s7_walk_config_v2.json",   0.05),
        ("ROTATE", "rotate_enabled", RotateConfig, EdgeS7Rotate, RotateLocate,
         rotate_monitor,  "rotating/config/s7_rotate_config_v2.json", 0.5),
        ("LUFT",   "luft_enabled",   LuftConfig,   EdgeS7Luft,   LuftLocate,
         luft_monitor,    "lufting/config/s7_luft_config_v2.json",   0.5),
        ("CHUTE",  "chute_enabled",  ChuteConfig,  EdgeS7Chute,  ChuteLocate,
         chute_monitor,   "chuting/config/s7_chute_config_v2.json",  0.5),
        ("SLEW",   "slew_enabled",   SlewConfig,   EdgeS7Slew,   SlewLocate,
         slew_monitor,    "slewing/config/s7_slew_config_v2.json",   0.05),
    ]

    # Read service enable flags
    svc_cfg = SHARED_CFG.get('services', {})

    # ── Shared data store & output manager ────────────────────────────
    data_store = SharedDataStore()
    out_cfg = SHARED_CFG.get('output', {})
    if out_cfg.get('enabled', False):
        json_path = os.path.join(current_dir, out_cfg.get('json_path', 'output/position_data.json'))
        out_mgr = OutputManager(data_store, svc_cfg,
                                json_path=json_path,
                                interval=out_cfg.get('interval', 1.0))
        out_mgr.start()

    threads = []
    for svc in services:
        name, enable_key = svc[0], svc[1]
        enabled = svc_cfg.get(enable_key, 1)
        if not enabled:
            print(f"[MAIN] {name} disabled (skip)")
            continue
        t = threading.Thread(target=start_service, args=(*svc[2:], data_store), daemon=True)
        t.start()
        threads.append(t)

    # Keep main thread alive until interrupted
    try:
        while RUNNING:
            time.sleep(1)
    except KeyboardInterrupt:
        signal_handler(None, None)

    print("[MAIN] All services stopped.")


if __name__ == "__main__":
    main()

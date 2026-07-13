#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 Communication Test Tool for locate_v2
Test DB block, I area, Q area, M area read/write.
Reads PLC IP from locate_v2/config.json by default.

Usage:
  python test_s7_rw.py              # interactive mode
  python test_s7_rw.py --ip 10.20.164.16 --db 1 --byte 0 --dtype real
  python test_s7_rw.py --ip 10.20.164.16 --db 1 --byte 0 --dtype int --value 100 --write
"""
import argparse
import json
import os
import sys
import struct

# Ensure Communication module is in path
current_dir = os.path.dirname(os.path.abspath(__file__))
comm_dir = os.path.join(current_dir, 'Communication')
sys.path.insert(0, comm_dir)

from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator, parse_s7_address

try:
    import snap7
    SNAP7_AVAILABLE = True
except ImportError:
    SNAP7_AVAILABLE = False
    snap7 = None


def load_shared_plc():
    """Load PLC config from locate_v2/config.json"""
    shared_path = os.path.join(current_dir, 'config.json')
    if os.path.exists(shared_path):
        with open(shared_path, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        return cfg.get('plc', {})
    return {}


def get_user_choice(prompt, options):
    while True:
        print(f"\n{prompt}")
        for i, opt in enumerate(options, 1):
            print(f"  {i}. {opt}")
        try:
            ch = int(input("\nEnter option number: "))
            if 1 <= ch <= len(options):
                return ch - 1
            print(f"Invalid, enter 1-{len(options)}")
        except ValueError:
            print("Invalid input")


def get_int(prompt, default=None):
    while True:
        v = input(prompt)
        if not v and default is not None:
            return default
        try:
            return int(v)
        except ValueError:
            print("Invalid integer")


def get_float(prompt, default=None):
    while True:
        v = input(prompt)
        if not v and default is not None:
            return default
        try:
            return float(v)
        except ValueError:
            print("Invalid number")


def interactive():
    if not SNAP7_AVAILABLE:
        print("Error: snap7 not installed. Run: pip install python-snap7")
        return

    plc_cfg = load_shared_plc()
    ip = plc_cfg.get('ip', '192.168.1.100')
    rack = plc_cfg.get('rack', 0)
    slot = plc_cfg.get('slot', 1)

    print("=" * 60)
    print("S7 Communication Test Tool (locate_v2)")
    print("=" * 60)
    print(f"Default PLC: {ip}  Rack:{rack}  Slot:{slot}")

    while True:
        ip = get_string(f"PLC IP [{ip}]: ", ip)
        rack = get_int(f"Rack [{rack}]: ", rack)
        slot = get_int(f"Slot [{slot}]: ", slot)
        timeout = get_int(f"Timeout (s) [5]: ", 5)

        s7 = EdgeS7Comm(ip, rack, slot, timeout)
        if not s7.connect():
            print(f"Failed to connect to {ip}")
            if input("Retry? (y/n): ").lower() != 'y':
                break
            continue

        try:
            op = get_user_choice("Operation:", ["Read Data", "Write Data", "Quick Address Test"])

            if op == 0:  # Read
                area_map = {0: "DB", 1: "I", 2: "Q", 3: "M"}
                area = area_map[get_user_choice("Area:", ["DB Block", "I (Inputs)", "Q (Outputs)", "M (Markers)"])]
                db = get_int("DB number [1]: ", 1) if area == "DB" else 1
                byte_addr = get_int("Byte address [0]: ", 0)

                dtype_map = {0: "bit", 1: "byte", 2: "int", 3: "uint", 4: "dint", 5: "real", 6: "dword", 7: "bytes"}
                dtype = dtype_map[get_user_choice("Data type:", [
                    "Bit (Bool)", "Byte (UInt8)", "Int (16-bit)", "UInt (16-bit)",
                    "DInt (32-bit)", "Real (float)", "DWord (32-bit)", "Multiple bytes"
                ])]

                bo = "big" if get_user_choice("Byte order:", ["Big-endian (S7)", "Little-endian"]) == 0 else "little"
                print(f"\nReading: {area}{db}.{byte_addr}")

                result = None
                if dtype == "bit":
                    bit = get_int("Bit (0-7) [0]: ", 0)
                    result = s7.read_bit(area, db, byte_addr, bit)
                elif dtype == "byte":
                    result = s7.read_byte(area, db, byte_addr)
                elif dtype == "int":
                    result = s7.read_int(area, db, byte_addr, bo)
                elif dtype == "uint":
                    result = s7.read_uint(area, db, byte_addr, bo)
                elif dtype == "dint":
                    result = s7.read_dint(area, db, byte_addr, bo)
                elif dtype == "real":
                    result = s7.read_real(area, db, byte_addr, bo)
                elif dtype == "dword":
                    result = s7.read_dword(area, db, byte_addr, bo)
                elif dtype == "bytes":
                    count = get_int("Bytes to read [10]: ", 10)
                    result = s7.read_bytes(area, db, byte_addr, count)
                    if result:
                        print(f"Hex: {' '.join(f'{b:02X}' for b in result)}")

                print(f"Result: {result}" if result is not None else "Read failed!")

            elif op == 1:  # Write
                area_map = {0: "DB", 1: "I", 2: "Q", 3: "M"}
                area = area_map[get_user_choice("Area:", ["DB Block", "I (Inputs)", "Q (Outputs)", "M (Markers)"])]
                db = get_int("DB number [1]: ", 1) if area == "DB" else 1
                byte_addr = get_int("Byte address [0]: ", 0)

                dtype_map = {0: "bit", 1: "byte", 2: "int", 3: "uint", 4: "dint", 5: "real", 6: "dword"}
                dtype = dtype_map[get_user_choice("Data type to write:", [
                    "Bit (Bool)", "Byte (UInt8)", "Int (16-bit)", "UInt (16-bit)",
                    "DInt (32-bit)", "Real (float)", "DWord (32-bit)"
                ])]

                bo = "big" if get_user_choice("Byte order:", ["Big-endian (S7)", "Little-endian"]) == 0 else "little"
                ok = False

                if dtype == "bit":
                    bit = get_int("Bit (0-7) [0]: ", 0)
                    val = input("Value (true/false): ").lower() in ('true', '1', 'yes')
                    ok = s7.write_bit(area, db, byte_addr, bit, val)
                elif dtype == "byte":
                    val = get_int("Value (0-255): ")
                    ok = s7.write_byte(area, db, byte_addr, val)
                elif dtype == "int":
                    val = get_int("Value: ")
                    ok = s7.write_int(area, db, byte_addr, val, bo)
                elif dtype == "uint":
                    val = get_int("Value: ")
                    ok = s7.write_uint(area, db, byte_addr, val, bo)
                elif dtype == "dint":
                    val = get_int("Value: ")
                    ok = s7.write_dint(area, db, byte_addr, val, bo)
                elif dtype == "real":
                    val = get_float("Value: ")
                    ok = s7.write_real(area, db, byte_addr, val, bo)
                elif dtype == "dword":
                    val = get_int("Value: ")
                    ok = s7.write_dword(area, db, byte_addr, val, bo)

                print("Write success!" if ok else "Write failed!")

            else:  # Quick test
                addr_str = input("Enter S7 address (e.g. DB1.DBW0, DB1.DBX0.0, M0.0): ")
                try:
                    parsed = parse_s7_address(addr_str.upper())
                    area, db_num, byte_addr = parsed[0], parsed[1], parsed[2]
                    if len(parsed) > 3:
                        bit = parsed[3]
                        val = s7.read_bit(area, db_num, byte_addr, bit)
                        print(f"Value: {val}")
                    else:
                        b = s7.read_byte(area, db_num, byte_addr)
                        i = s7.read_int(area, db_num, byte_addr, 'big')
                        r = s7.read_real(area, db_num, byte_addr, 'big')
                        print(f"Byte: {b}   Int: {i}   Real: {r}")
                except Exception as e:
                    print(f"Error: {e}")

        except Exception as e:
            print(f"Error: {e}")
            import traceback
            traceback.print_exc()
        finally:
            s7.disconnect()

        if input("\nContinue? (y/n): ").lower() != 'y':
            break

    print("Exited.")


def get_string(prompt, default=None):
    v = input(prompt)
    return v if v else default


def run_cli():
    parser = argparse.ArgumentParser(description='S7 Communication Test Tool')
    parser.add_argument('--ip', '-i', help='PLC IP address')
    parser.add_argument('--rack', '-r', type=int, default=0)
    parser.add_argument('--slot', '-s', type=int, default=1)
    parser.add_argument('--db', '-d', type=int, default=1)
    parser.add_argument('--area', '-a', default='DB', choices=['DB', 'I', 'Q', 'M'])
    parser.add_argument('--byte', '-b', type=int, default=0)
    parser.add_argument('--bit', '-t', type=int, default=0)
    parser.add_argument('--dtype', default='bit', choices=['bit', 'byte', 'int', 'uint', 'dint', 'real', 'dword'])
    parser.add_argument('--value', '-v', help='Value to write')
    parser.add_argument('--write', '-w', action='store_true', help='Write mode')
    args = parser.parse_args()

    if not SNAP7_AVAILABLE:
        print("Error: snap7 not installed")
        return

    # If no IP given, try shared config
    if not args.ip:
        plc_cfg = load_shared_plc()
        args.ip = plc_cfg.get('ip', '192.168.1.100')

    s7 = EdgeS7Comm(args.ip, args.rack, args.slot)
    if not s7.connect():
        print(f"Failed to connect to {args.ip}")
        return

    try:
        if args.write and args.value:
            dtype_map = {
                'bit': lambda: s7.write_bit(args.area, args.db, args.byte, args.bit, args.value.lower() in ['true', '1', 'yes']),
                'byte': lambda: s7.write_byte(args.area, args.db, args.byte, int(args.value)),
                'int': lambda: s7.write_int(args.area, args.db, args.byte, int(args.value)),
                'uint': lambda: s7.write_uint(args.area, args.db, args.byte, int(args.value)),
                'dint': lambda: s7.write_dint(args.area, args.db, args.byte, int(args.value)),
                'real': lambda: s7.write_real(args.area, args.db, args.byte, float(args.value)),
                'dword': lambda: s7.write_dword(args.area, args.db, args.byte, int(args.value)),
            }
            ok = dtype_map.get(args.dtype, lambda: False)()
            print(f"Write {'success' if ok else 'failed'}")
        else:
            dtype_map = {
                'bit': lambda: s7.read_bit(args.area, args.db, args.byte, args.bit),
                'byte': lambda: s7.read_byte(args.area, args.db, args.byte),
                'int': lambda: s7.read_int(args.area, args.db, args.byte),
                'uint': lambda: s7.read_uint(args.area, args.db, args.byte),
                'dint': lambda: s7.read_dint(args.area, args.db, args.byte),
                'real': lambda: s7.read_real(args.area, args.db, args.byte),
                'dword': lambda: s7.read_dword(args.area, args.db, args.byte),
            }
            result = dtype_map.get(args.dtype, lambda: None)()
            print(f"Result: {result}")
    finally:
        s7.disconnect()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_cli()
    else:
        interactive()

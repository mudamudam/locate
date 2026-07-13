#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 溜筒 (Chute) 定位计算模块 v2
利用绝对值编码器测量溜筒伸缩距离

公式:
  position = (chute_abs - abs0) / single_rev * lead + rfid_distance + position_offset

RFID磁钉校准（可选）:
  - 配置了 RFID 且读到非0值时自动触发校准
  - 经过磁钉时更新 abs0 并用磁钉精确位置修正 rfid_distance
  - 无 RFID 时直接使用编码器推算

操作模式:
  debug : 只打印，不写入DB
  write : 打印 + 写入对应DB地址
"""
import json
import math
import os
import sys
import time
from datetime import datetime
from typing import Optional, Tuple

current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
comm_dir = os.path.join(project_root, 'Communication')
sys.path.insert(0, comm_dir)

try:
    from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    EdgeS7Comm = None
    EdgeS7Communicator = None


# =====================================================================
# Config
# =====================================================================

class ChuteConfig:
    """溜筒机构配置类"""

    def __init__(self, config_path: str):
        self.config_path = config_path
        self.config = self._load_config()
        self._validate_config()

    def _load_config(self) -> dict:
        if os.path.exists(self.config_path):
            with open(self.config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        raise FileNotFoundError(f"Config not found: {self.config_path}")

    def _validate_config(self):
        op = self.get_operation_mode()
        if op not in ['debug', 'write']:
            raise ValueError(f"Invalid operation_mode: {op}")

    def get_plc_config(self) -> dict:
        shared_path = os.path.join(
            os.path.dirname(os.path.dirname(self.config_path)), 'config.json'
        )
        if os.path.exists(shared_path):
            with open(shared_path, 'r', encoding='utf-8') as f:
                shared = json.load(f)
            return shared.get('plc', self.config.get('plc', {}))
        return self.config.get('plc', {})

    def get_db_number(self) -> int:
        return self.config.get('db_number', 20)

    def get_operation_mode(self) -> str:
        return self.config.get('operation_mode', 'debug')

    def get_chute_address(self) -> dict:
        return self.config.get('chute', {})

    def get_output_config(self) -> dict:
        return self.config.get('output', {})

    def get_rfid_config(self) -> dict:
        return self.config.get('rfid', {})

    def get_calculation_config(self) -> dict:
        return self.config.get('calculation', {})

    def has_rfid(self) -> bool:
        rfid = self.config.get('rfid', {})
        return rfid.get('enabled', False) and 'mapping' in rfid


# =====================================================================
# S7 Communication
# =====================================================================

class EdgeS7Chute:
    """S7 溜筒通信类"""

    _READ_DISPATCH = {
        'dword': lambda c, db, a, bit: c.read_db_dword(db, a),
        'int':   lambda c, db, a, bit: c.read_db_int(db, a),
        'uint':  lambda c, db, a, bit: c.read_db_uint(db, a),
        'dint':  lambda c, db, a, bit: c.read_db_dint(db, a),
        'real':  lambda c, db, a, bit: c.read_db_real(db, a),
        'byte':  lambda c, db, a, bit: c.read_db_byte(db, a),
    }

    _WRITE_DISPATCH = {
        'dword': lambda c, db, a, v, bit: c.write_db_dword(db, a, v),
        'int':   lambda c, db, a, v, bit: c.write_db_int(db, a, v),
        'uint':  lambda c, db, a, v, bit: c.write_db_uint(db, a, v),
        'dint':  lambda c, db, a, v, bit: c.write_db_dint(db, a, v),
        'real':  lambda c, db, a, v, bit: c.write_db_real(db, a, v),
        'byte':  lambda c, db, a, v, bit: c.write_db_byte(db, a, v),
    }

    @staticmethod
    def _resolve_addr(addr_def, default_dtype='dword'):
        if isinstance(addr_def, (int, float)):
            return int(addr_def), default_dtype
        return int(addr_def['address']), addr_def.get('dtype', default_dtype)

    def __init__(self, edge_comm: EdgeS7Communicator, config: ChuteConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.get_db_number()
        addr = config.get_chute_address()

        raw_abs = addr.get('abs', 324)
        self.abs_addr, self.abs_dtype = self._resolve_addr(raw_abs, 'dword')

        rfid_cfg = config.get_rfid_config()
        self.rfid_db = rfid_cfg.get('db_number', self.db_number)
        raw_rfid = rfid_cfg.get('byte_addr', None)
        self.rfid_addr, self.rfid_dtype = \
            self._resolve_addr(raw_rfid, 'int') if raw_rfid else (None, None)

        out_cfg = config.get_output_config()
        self.output_db = out_cfg.get('db_number', 30)
        raw_pos = out_cfg.get('position', 144)
        self.pos_addr, self.pos_dtype = self._resolve_addr(raw_pos, 'int')

    def _read_typed(self, db: int, addr: int, dtype: str) -> Optional:
        func = self._READ_DISPATCH.get(dtype)
        return func(self.edge.client, db, addr, 0) if func else None

    def _write_typed(self, db: int, addr: int, dtype: str, value) -> bool:
        func = self._WRITE_DISPATCH.get(dtype)
        return func(self.edge.client, db, addr, value, 0) if func else False

    def read_abs(self) -> Optional[int]:
        return self._read_typed(self.db_number, self.abs_addr, self.abs_dtype)

    def read_rfid(self) -> Optional[int]:
        if self.rfid_addr is None:
            return None
        return self._read_typed(self.rfid_db, self.rfid_addr, self.rfid_dtype)

    def read_all(self) -> Tuple[Optional[int], Optional[int]]:
        return self.read_abs(), self.read_rfid()

    def write_position(self, value) -> bool:
        try:
            return self._write_typed(self.output_db, self.pos_addr, self.pos_dtype, value)
        except Exception as e:
            print(f"[ERROR] Write position failed DB{self.output_db}.{self.pos_addr}: {e}")
            return False

    def write_results(self, position: float) -> dict:
        val = int(position)
        ok = self.write_position(val)
        return {
            'position': {
                'value': val, 'dtype': self.pos_dtype,
                'addr': f"DB{self.output_db}.{self.pos_addr}",
                'success': ok
            }
        }


# =====================================================================
# Positioning Calculation
# =====================================================================

class ChuteLocate:
    """
    溜筒定位计算类

    公式:
      position = (chute_abs - abs0) / single_rev * lead + rfid_distance + position_offset

    RFID校准（可选）:
      - 读到非0值时更新 abs0 和 rfid_distance
    """

    def __init__(self, config: ChuteConfig):
        self.config = config
        calc = config.get_calculation_config()

        self.single_rev = calc.get('single_rev', 8192)
        self.lead = calc.get('lead', 1.81)
        self.abs0 = calc.get('abs0', 0)
        self.position_offset = calc.get('position_offset', 0)

        rfid_cfg = config.get_rfid_config()
        self.rfid_mapping = rfid_cfg.get('mapping', {})
        self.has_rfid = config.has_rfid()

        self.rfid_distance = 0.0
        self.last_rfid_value = 0
        self.last_rfid_time = 0

    def calculate(self, abs_value: int, rfid_value: int = 0) -> dict:
        """
        主计算入口

        参数:
            abs_value:  绝对值编码器当前值
            rfid_value: RFID磁钉值（0=无）

        返回:
            {'position': 溜筒位置(m), 'calibrated': 是否触发校准, ...}
        """
        calibrated = False
        cal_note = ''

        # RFID校准
        if self.has_rfid and rfid_value != 0:
            now = time.time()
            if self.last_rfid_value == 0 or rfid_value != self.last_rfid_value:
                key = str(rfid_value)
                new_dist = self.rfid_mapping.get(key, None)
                if new_dist is not None:
                    self.abs0 = abs_value
                    self.rfid_distance = new_dist
                    self.last_rfid_value = rfid_value
                    self.last_rfid_time = now
                    calibrated = True
                    cal_note = f"RFID{rfid_value}→校准 rfid_distance={new_dist}m"

        # 核心计算
        position = self._compute_position(abs_value)

        if calibrated:
            position = self.rfid_distance + self.position_offset

        return {
            'position': round(position, 4),
            'raw_abs': abs_value,
            'rfid_value': rfid_value,
            'calibrated': calibrated,
            'cal_note': cal_note,
            'abs0': self.abs0,
            'rfid_distance': round(self.rfid_distance, 4),
        }

    def _compute_position(self, abs_value: int) -> float:
        """position = (abs - abs0) / single_rev * lead + rfid_distance + position_offset"""
        delta = (abs_value - self.abs0) / self.single_rev
        return delta * self.lead + self.rfid_distance + self.position_offset


# =====================================================================
# Convenience
# =====================================================================

def chute_main(edge_chute: EdgeS7Chute, chute_locate: ChuteLocate) -> dict:
    data_abs, data_rfid = edge_chute.read_all()
    if data_abs is None:
        return {'error': 'Failed to read chute_abs'}
    result = chute_locate.calculate(data_abs, data_rfid or 0)
    op_mode = edge_chute.config.get_operation_mode()
    result['operation_mode'] = op_mode
    if op_mode == 'write':
        result['write_log'] = edge_chute.write_results(result['position'])
    return result


# =====================================================================
# Logging & Monitor
# =====================================================================

class LogWriter:
    def __init__(self, log_dir: str):
        self.log_dir = log_dir
        self._ensure_log_dir()

    def _ensure_log_dir(self):
        if not os.path.exists(self.log_dir):
            os.makedirs(self.log_dir)

    def write(self, msg: str, console: bool = True):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        ds = datetime.now().strftime("%Y%m%d")
        log_file = os.path.join(self.log_dir, f"chute_v2_{ds}.log")
        line = f"[{ts}] {msg}\n"
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(line)
        if console:
            print(line.rstrip())

    def write_result(self, result: dict):
        pos = result.get('position', 0)
        raw = result.get('raw_abs', 0)
        cal = result.get('cal_note', '')
        parts = [f"[CHUTE] 位置: {pos:.4f}m", f"编码器: {raw}"]
        if cal:
            parts.append(f"⚡ {cal}")
        self.write("  ".join(parts))


def run_monitor(edge_chute: EdgeS7Chute, chute_locate: ChuteLocate,
                log_writer: LogWriter, interval: float = 0.5):
    op_mode = edge_chute.config.get_operation_mode()
    has_rfid = edge_chute.config.has_rfid()

    print(f"\n{'='*50}")
    print(f"溜筒定位监控 v2")
    print(f"  RFID校准: {'✓' if has_rfid else '✗'}")
    print(f"  操作模式: {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印)")
    else:
        print(f"→ 写入 DB{edge_chute.output_db}")
    print(f"{'='*50}")

    while True:
        try:
            data_abs, data_rfid = edge_chute.read_all()
            if data_abs is None:
                log_writer.write("[ERROR] 读取编码器失败")
                time.sleep(interval)
                continue

            result = chute_locate.calculate(data_abs, data_rfid or 0)
            if op_mode == 'write':
                result['write_log'] = edge_chute.write_results(result['position'])
            result['operation_mode'] = op_mode
            log_writer.write_result(result)

            if op_mode == 'write' and 'write_log' in result:
                wl = result['write_log']
                if wl.get('position', {}).get('success'):
                    log_writer.write(
                        f"  [写入OK] 位置={wl['position']['value']} → {wl['position']['addr']}",
                        console=False)
            time.sleep(interval)

        except KeyboardInterrupt:
            log_writer.write("[程序] 监控已停止")
            break
        except Exception as e:
            log_writer.write(f"[ERROR] {str(e)}")
            time.sleep(interval)


# =====================================================================
# CLI
# =====================================================================

def print_result(result: dict):
    op_mode = result.get('operation_mode', 'debug')
    print(f"\n{'='*40}")
    print(f"操作模式   : {op_mode.upper()}")
    print(f"溜筒位置   : {result.get('position', 'N/A')} m")
    print(f"编码器值   : {result.get('raw_abs', 'N/A')}")
    if result.get('rfid_value'):
        print(f"RFID值     : {result['rfid_value']}")
    print(f"abs0零点   : {result.get('abs0', 'N/A')}")
    print(f"RFID基准   : {result.get('rfid_distance', 'N/A')} m")
    if result.get('calibrated'):
        print(f"⚡ 校准触发: {result.get('cal_note', '')}")
    if op_mode == 'write' and 'write_log' in result:
        wl = result['write_log']
        print(f"\n--- DB写入 ---")
        if 'position' in wl:
            p = wl['position']
            print(f"  {'✓' if p['success'] else '✗'} 位置={p['value']} → {p['addr']}")
    print(f"{'='*40}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description='S7 溜筒定位 v2')
    parser.add_argument('--config', '-c', default=None)
    parser.add_argument('--monitor', '-m', action='store_true')
    parser.add_argument('--interval', '-i', type=float, default=0.5)
    parser.add_argument('--once', '-o', action='store_true')
    parser.add_argument('--mode', choices=['debug', 'write'], default=None)
    args = parser.parse_args()

    if args.config:
        config_path = args.config
    else:
        config_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(config_dir, 'config', 's7_chute_config_v2.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = ChuteConfig(config_path)
    plc = config.get_plc_config()
    if args.mode:
        config.config['operation_mode'] = args.mode
    op_mode = args.mode if args.mode else config.get_operation_mode()
    print(f"操作模式: {op_mode.upper()}")

    s7_comm = EdgeS7Comm(
        ip_address=plc.get('ip', ''),
        rack=plc.get('rack', 0),
        slot=plc.get('slot', 1)
    )

    if args.once or not args.monitor:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        com = EdgeS7Communicator(s7_comm)
        ec = EdgeS7Chute(com, config)
        lc = ChuteLocate(config)
        r = chute_main(ec, lc)
        print_result(r)
        s7_comm.disconnect()

    if args.monitor:
        log_dir = os.path.join(os.path.dirname(config_path), 'logs')
        lw = LogWriter(log_dir)
        lw.write(f"[启动] 溜筒定位监控 v2")
        if not s7_comm.connect():
            lw.write("[ERROR] PLC连接失败")
            sys.exit(1)
        lw.write("[连接] PLC连接成功")
        try:
            com = EdgeS7Communicator(s7_comm)
            ec = EdgeS7Chute(com, config)
            lc = ChuteLocate(config)
            run_monitor(ec, lc, lw, args.interval)
        except Exception as e:
            lw.write(f"[ERROR] {str(e)}")
        finally:
            s7_comm.disconnect()
            lw.write("[连接] PLC已断开")

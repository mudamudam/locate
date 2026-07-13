#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 俯仰机构定位计算模块 v2
利用绝对值编码器计算俯仰角度

公式:
  angle = (luft_abs - angle_0_abs) / single_luft * d_hook * gear_ratio + angle_offset

可选校准:
  - 到位信号（上升/下降）: 信号=1时记录基准
  - RFID（可选）: 读到非0值时触发校准

操作模式:
  debug : 只打印，不写入DB
  write : 打印 + 写入对应DB地址
"""
import json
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
# 配置类
# =====================================================================

class LuftConfig:
    """俯仰机构配置类"""

    def __init__(self, config_path: str):
        self.config_path = config_path
        self.config = self._load_config()
        self._validate_config()

    def _load_config(self) -> dict:
        if os.path.exists(self.config_path):
            with open(self.config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        raise FileNotFoundError(f"Config file not found: {self.config_path}")

    def _validate_config(self):
        op = self.get_operation_mode()
        if op not in ['debug', 'write']:
            raise ValueError(f"Invalid operation_mode: {op}")

    def get_plc_config(self) -> dict:
        """获取PLC配置 - 优先从 locate_v2/config.json 读取"""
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

    def get_luft_address(self) -> dict:
        return self.config.get('luft', {})

    def get_output_config(self) -> dict:
        return self.config.get('output', {})

    def get_rfid_config(self) -> dict:
        return self.config.get('rfid', {})

    def get_calculation_config(self) -> dict:
        return self.config.get('calculation', {})

    def has_signal(self) -> bool:
        addr = self.get_luft_address()
        return 'up_signal' in addr or 'down_signal' in addr

    def has_rfid(self) -> bool:
        rfid = self.config.get('rfid', {})
        return rfid.get('enabled', False) and 'mapping' in rfid


# =====================================================================
# S7 通信类
# =====================================================================

class EdgeS7Luft:
    """S7 俯仰机构通信类 - 支持配置化数据类型"""

    _READ_DISPATCH = {
        'dword': lambda c, db, a, bit: c.read_db_dword(db, a),
        'int':   lambda c, db, a, bit: c.read_db_int(db, a),
        'uint':  lambda c, db, a, bit: c.read_db_uint(db, a),
        'dint':  lambda c, db, a, bit: c.read_db_dint(db, a),
        'real':  lambda c, db, a, bit: c.read_db_real(db, a),
        'byte':  lambda c, db, a, bit: c.read_db_byte(db, a),
        'bit':   lambda c, db, a, bit: c.read_db_bit(db, a, bit),
    }

    _WRITE_DISPATCH = {
        'dword': lambda c, db, a, v, bit: c.write_db_dword(db, a, v),
        'int':   lambda c, db, a, v, bit: c.write_db_int(db, a, v),
        'uint':  lambda c, db, a, v, bit: c.write_db_uint(db, a, v),
        'dint':  lambda c, db, a, v, bit: c.write_db_dint(db, a, v),
        'real':  lambda c, db, a, v, bit: c.write_db_real(db, a, v),
        'byte':  lambda c, db, a, v, bit: c.write_db_byte(db, a, v),
        'bit':   lambda c, db, a, v, bit: c.write_db_bit(db, a, bit, v),
    }

    @staticmethod
    def _resolve_addr(addr_def, default_dtype='dword'):
        if isinstance(addr_def, (int, float)):
            return int(addr_def), 0, default_dtype
        if isinstance(addr_def, dict):
            addr = addr_def.get('address', 0)
            dtype = addr_def.get('dtype', default_dtype)
            bit = 0
            if isinstance(addr, dict):
                bit = addr.get('bit', 0)
                addr = addr.get('byte', 0)
            return int(addr), int(bit), dtype
        return int(addr_def), 0, default_dtype

    def __init__(self, edge_comm: EdgeS7Communicator, config: LuftConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.get_db_number()
        addr = config.get_luft_address()

        # 绝对值编码器
        raw_abs = addr.get('abs', 320)
        self.abs_addr, self.abs_bit, self.abs_dtype = self._resolve_addr(raw_abs, 'dword')

        # 到位信号（可选）
        raw_up = addr.get('up_signal', None)
        self.up_addr, self.up_bit, self.up_dtype = \
            self._resolve_addr(raw_up, 'bit') if raw_up else (None, None, None)
        raw_down = addr.get('down_signal', None)
        self.down_addr, self.down_bit, self.down_dtype = \
            self._resolve_addr(raw_down, 'bit') if raw_down else (None, None, None)
        self.has_sig = self.up_addr is not None

        # RFID（可选）
        rfid_cfg = config.get_rfid_config()
        self.rfid_db = rfid_cfg.get('db_number', self.db_number)
        raw_rfid = rfid_cfg.get('byte_addr', None)
        self.rfid_addr, self.rfid_bit, self.rfid_dtype = \
            self._resolve_addr(raw_rfid, 'int') if raw_rfid else (None, None, None)

        # 输出地址
        out_cfg = config.get_output_config()
        self.output_db = out_cfg.get('db_number', 30)
        raw_angle = out_cfg.get('angle', 142)
        self.angle_addr, self.angle_bit, self.angle_dtype = \
            self._resolve_addr(raw_angle, 'int')

    # -------- 通用读写 --------

    def _read_typed(self, db_number: int, byte_addr: int, dtype: str, bit: int = 0) -> Optional:
        func = self._READ_DISPATCH.get(dtype)
        if func:
            return func(self.edge.client, db_number, byte_addr, bit)
        return None

    def _write_typed(self, db_number: int, byte_addr: int, dtype: str, value, bit: int = 0) -> bool:
        func = self._WRITE_DISPATCH.get(dtype)
        if func:
            return func(self.edge.client, db_number, byte_addr, value, bit)
        return False

    # -------- 读取 --------

    def read_luft_abs(self) -> Optional[int]:
        return self._read_typed(self.db_number, self.abs_addr, self.abs_dtype)

    def read_up_signal(self) -> Optional[bool]:
        if self.up_addr is None:
            return None
        return self._read_typed(self.db_number, self.up_addr, self.up_dtype, self.up_bit)

    def read_down_signal(self) -> Optional[bool]:
        if self.down_addr is None:
            return None
        return self._read_typed(self.db_number, self.down_addr, self.down_dtype, self.down_bit)

    def read_signal(self) -> int:
        up = self.read_up_signal()
        down = self.read_down_signal()
        if up is None and down is None:
            return 0
        return 1 if (up == 1 or down == 1) else 0

    def read_rfid(self) -> Optional[int]:
        if self.rfid_addr is None:
            return None
        return self._read_typed(self.rfid_db, self.rfid_addr, self.rfid_dtype)

    def read_all(self) -> dict:
        result = {'abs': self.read_luft_abs()}
        if self.up_addr is not None or self.down_addr is not None:
            result['signal'] = self.read_signal()
        if self.rfid_addr is not None:
            result['rfid'] = self.read_rfid()
        return result

    # -------- 写入 --------

    def write_angle(self, value) -> bool:
        try:
            return self._write_typed(self.output_db, self.angle_addr,
                                     self.angle_dtype, value)
        except Exception as e:
            print(f"[ERROR] 写入角度失败 DB{self.output_db}.{self.angle_addr}: {e}")
            return False

    def write_results(self, angle_val: float) -> dict:
        angle_int = int(angle_val)
        ok = self.write_angle(angle_int)
        return {
            'angle': {
                'value': angle_int, 'dtype': self.angle_dtype,
                'addr': f"DB{self.output_db}.{self.angle_addr}",
                'success': ok
            }
        }


# =====================================================================
# 定位计算类
# =====================================================================

class LuftLocate:
    """
    俯仰机构定位计算类

    核心公式（始终执行）:
      angle = (luft_abs - angle_0_abs) / single_luft * d_hook * gear_ratio + angle_offset

    可选校准:
      - 到位信号: signal==1 时记录基准
      - RFID: 非0值时触发校准
    """

    def __init__(self, config: LuftConfig):
        self.config = config
        calc = config.get_calculation_config()

        self.single_luft = calc.get('single_luft', 8192)
        self.d_hook = calc.get('d_hook', 0.008)
        self.gear_ratio = 360  # 减速比，硬编码
        self.angle_offset = calc.get('angle_offset', 0)

        self.angle_0_abs = None
        self.angle_0_value = 0.0

        # 到位信号校准状态
        self.last_signal = 0
        self.signal_cooldown = 0
        self.has_signal = config.has_signal()

        # RFID校准状态
        self.last_rfid_value = 0
        self.last_rfid_time = 0
        self.rfid_mapping = config.get_rfid_config().get('mapping', {})
        self.has_rfid = config.has_rfid()

    def calculate(self, abs_value: int, signal: int = 0, rfid_value: int = 0) -> dict:
        """
        主计算入口

        首次到位信号触发时记录 angle_0_abs；
        后续到位信号或RFID触发角度校准。
        """
        calibrated = False
        cal_note = ''

        # 首次到位信号 → 记录基准
        if self.has_signal and signal == 1 and self.angle_0_abs is None:
            self.angle_0_abs = abs_value
            self.angle_0_value = self.angle_offset
            self.last_signal = signal
            calibrated = True
            cal_note = f"首次到位→记录基准 angle_0_abs={abs_value}"

        # 后续到位信号校准（去抖动）
        if self.has_signal and signal == 1 and self.angle_0_abs is not None:
            now = time.time()
            if signal != self.last_signal and now - self.signal_cooldown > 1.0:
                self.angle_0_abs = abs_value
                self.angle_0_value = self.angle_offset
                self.signal_cooldown = now
                calibrated = True
                cal_note = f"到位信号→校准 angle_0_abs={abs_value}"
            self.last_signal = signal

        # RFID校准
        if self.has_rfid and rfid_value != 0:
            now = time.time()
            if rfid_value != self.last_rfid_value:
                key = str(rfid_value)
                new_val = self.rfid_mapping.get(key, None)
                if new_val is not None:
                    self.angle_0_abs = abs_value
                    self.angle_0_value = new_val
                    self.last_rfid_value = rfid_value
                    calibrated = True
                    cal_note = f"RFID{rfid_value}→校准 angle_0_value={new_val}°"

        # 核心计算
        angle = self._compute_angle(abs_value)

        if calibrated and self.angle_0_abs is not None:
            angle = self.angle_0_value

        return {
            'angle': round(angle, 4),
            'raw_abs': abs_value,
            'signal': signal,
            'rfid_value': rfid_value,
            'calibrated': calibrated,
            'cal_note': cal_note,
            'angle_0_abs': self.angle_0_abs,
            'angle_0_value': round(self.angle_0_value, 4),
        }

    def _compute_angle(self, abs_value: int) -> float:
        """核心公式: angle = (abs - angle_0_abs) / single_luft * d_hook * gear_ratio + angle_offset"""
        if self.angle_0_abs is None:
            return 0.0
        return ((abs_value - self.angle_0_abs) / self.single_luft) \
               * self.d_hook * self.gear_ratio + self.angle_0_value


# =====================================================================
# 便捷调用
# =====================================================================

def luft_main(edge_luft: EdgeS7Luft, luft_locate: LuftLocate) -> dict:
    data = edge_luft.read_all()
    if data.get('abs') is None:
        return {'error': 'Failed to read luft_abs'}

    result = luft_locate.calculate(
        abs_value=data['abs'],
        signal=data.get('signal', 0),
        rfid_value=data.get('rfid', 0) or 0,
    )

    op_mode = edge_luft.config.get_operation_mode()
    result['operation_mode'] = op_mode

    if op_mode == 'write':
        result['write_log'] = edge_luft.write_results(result['angle'])

    return result


# =====================================================================
# 日志与监控
# =====================================================================

class LogWriter:
    def __init__(self, log_dir: str):
        self.log_dir = log_dir
        self._ensure_log_dir()

    def _ensure_log_dir(self):
        if not os.path.exists(self.log_dir):
            os.makedirs(self.log_dir)

    def write(self, message: str, console: bool = True):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        date_str = datetime.now().strftime("%Y%m%d")
        log_file = os.path.join(self.log_dir, f"luft_v2_{date_str}.log")
        log_line = f"[{timestamp}] {message}\n"
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(log_line)
        if console:
            print(log_line.rstrip())

    def write_result(self, result: dict):
        ang = result.get('angle', 0)
        raw = result.get('raw_abs', 0)
        sig = result.get('signal', 0)
        cal = result.get('cal_note', '')
        parts = [f"[LUFT] 角度: {ang:.4f}°", f"编码器: {raw}"]
        if sig:
            parts.append(f"信号:{sig}")
        if cal:
            parts.append(f"⚡ {cal}")
        self.write("  ".join(parts))


def run_monitor(edge_luft: EdgeS7Luft, luft_locate: LuftLocate,
                log_writer: LogWriter, interval: float = 0.5):
    op_mode = edge_luft.config.get_operation_mode()
    has_sig = edge_luft.config.has_signal()
    has_rfid = edge_luft.config.has_rfid()

    print(f"\n{'='*50}")
    print(f"俯仰机构定位监控 v2")
    print(f"  信号校准: {'✓' if has_sig else '✗'}")
    if has_rfid:
        print(f"  RFID校准: ✓")
    print(f"  操作模式: {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印，不写入DB)")
    else:
        out_cfg = edge_luft.config.get_output_config()
        print(f"→ 写入 DB{out_cfg.get('db_number', 30)}")
    print(f"{'='*50}")

    while True:
        try:
            data = edge_luft.read_all()
            if data.get('abs') is None:
                log_writer.write("[错误] 读取编码器失败")
                time.sleep(interval)
                continue

            result = luft_locate.calculate(
                abs_value=data['abs'],
                signal=data.get('signal', 0),
                rfid_value=data.get('rfid', 0) or 0,
            )

            if op_mode == 'write':
                result['write_log'] = edge_luft.write_results(result['angle'])
            result['operation_mode'] = op_mode
            log_writer.write_result(result)

            if op_mode == 'write' and 'write_log' in result:
                wl = result['write_log']
                if wl.get('angle', {}).get('success'):
                    log_writer.write(
                        f"  [写入OK] 角度={wl['angle']['value']} → {wl['angle']['addr']}",
                        console=False)
            time.sleep(interval)

        except KeyboardInterrupt:
            log_writer.write("[程序] 监控已停止")
            break
        except Exception as e:
            log_writer.write(f"[错误] {str(e)}")
            time.sleep(interval)


# =====================================================================
# 命令行入口
# =====================================================================

def print_result(result: dict):
    op_mode = result.get('operation_mode', 'debug')
    print(f"\n{'='*40}")
    print(f"操作模式     : {op_mode.upper()}")
    print(f"俯仰角度     : {result.get('angle', 'N/A')}°")
    print(f"编码器原始值 : {result.get('raw_abs', 'N/A')}")
    if result.get('signal'):
        print(f"到位信号     : {result['signal']}")
    if result.get('rfid_value'):
        print(f"RFID值       : {result['rfid_value']}")
    print(f"基准abs      : {result.get('angle_0_abs', 'N/A')}")
    print(f"基准角度     : {result.get('angle_0_value', 'N/A')}°")
    if result.get('calibrated'):
        print(f"⚡ 校准触发  : {result.get('cal_note', '')}")
    if op_mode == 'write' and 'write_log' in result:
        wl = result['write_log']
        print(f"\n--- DB写入结果 ---")
        if 'angle' in wl:
            a = wl['angle']
            print(f"  {'✓' if a['success'] else '✗'} 角度={a['value']} → {a['addr']}")
    print(f"{'='*40}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='S7 俯仰机构定位 v2')
    parser.add_argument('--config', '-c', default=None, help='配置文件路径')
    parser.add_argument('--monitor', '-m', action='store_true', help='持续监控模式')
    parser.add_argument('--interval', '-i', type=float, default=0.5, help='监控间隔(秒)')
    parser.add_argument('--once', '-o', action='store_true', help='单次测试模式')
    parser.add_argument('--mode', choices=['debug', 'write'], default=None,
                        help='覆盖配置文件中的操作模式')
    args = parser.parse_args()

    if args.config:
        config_path = args.config
    else:
        config_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(config_dir, 'config', 's7_luft_config_v2.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = LuftConfig(config_path)
    plc = config.get_plc_config()

    if args.mode:
        config.config['operation_mode'] = args.mode
    op_mode = args.mode if args.mode else config.get_operation_mode()
    print(f"操作模式: {op_mode.upper()}")

    s7_comm = EdgeS7Comm(
        ip_address=plc.get('ip', '191.166.11.10'),
        rack=plc.get('rack', 0),
        slot=plc.get('slot', 1)
    )

    if args.once or not args.monitor:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        edge = EdgeS7Communicator(s7_comm)
        edge_luft = EdgeS7Luft(edge, config)
        luft_locate = LuftLocate(config)
        result = luft_main(edge_luft, luft_locate)
        print_result(result)
        s7_comm.disconnect()

    if args.monitor:
        log_dir = os.path.join(os.path.dirname(config_path), 'logs')
        log_writer = LogWriter(log_dir)
        log_writer.write(f"[启动] 俯仰机构定位监控 v2")

        if not s7_comm.connect():
            log_writer.write("[错误] PLC连接失败")
            sys.exit(1)
        log_writer.write("[连接] PLC连接成功")

        try:
            edge = EdgeS7Communicator(s7_comm)
            edge_luft = EdgeS7Luft(edge, config)
            luft_locate = LuftLocate(config)
            run_monitor(edge_luft, luft_locate, log_writer, args.interval)
        except Exception as e:
            log_writer.write(f"[错误] {str(e)}")
        finally:
            s7_comm.disconnect()
            log_writer.write("[连接] PLC已断开")

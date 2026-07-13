#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 伸缩机构定位计算模块 v2

计算:
  range = ((range_0_abs - rotate_abs) / single_rotate) * lead + range_0_value

RFID磁钉校准（可选）:
  - 如果配置了 RFID 且读到非0值，自动触发校准
  - 经过磁钉时更新 range_0_abs 并用磁钉精确位置修正 range_0_value
  - 无 RFID 信号时跳过，不影响正常计算

到位信号校准（可选）:
  - 如果配置了到位信号地址且信号=1，自动触发校准
  - 有就用，没有就跳过

操作模式 (operation_mode):
  debug : 只打印计算结果到终端，不写入DB
  write : 打印计算结果 + 写入对应DB地址
"""
import json
import os
import sys
import time
from datetime import datetime
from typing import Optional, Tuple

# 导入 S7 通信模块
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
comm_dir = os.path.join(project_root, 'Communication')
sys.path.insert(0, comm_dir)

try:
    from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    print(f"sys.path: {sys.path}")
    EdgeS7Comm = None
    EdgeS7Communicator = None


# =====================================================================
# 配置类
# =====================================================================

class RotateConfig:
    """伸缩机构配置类"""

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
            raise ValueError(f"Invalid operation_mode: {op}. Must be 'debug' or 'write'")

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

    def get_rotate_address(self) -> dict:
        return self.config.get('rotate', {})

    def get_output_config(self) -> dict:
        return self.config.get('output', {})

    def get_rfid_config(self) -> dict:
        return self.config.get('rfid', {})

    def get_calculation_config(self) -> dict:
        return self.config.get('calculation', {})

    def has_rfid(self) -> bool:
        """检查是否启用RFID"""
        rfid = self.config.get('rfid', {})
        return rfid.get('enabled', False) and 'mapping' in rfid

    def has_signal(self) -> bool:
        """检查是否配置了到位信号功能"""
        addr = self.get_rotate_address()
        return 'extend_signal' in addr or 'retract_signal' in addr


# =====================================================================
# S7 通信类（读取编码器、信号、RFID）
# =====================================================================

class EdgeS7Rotate:
    """S7 伸缩机构通信类 - 支持配置化数据类型"""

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
        """
        解析地址定义，兼容三种格式:
          数字: 312                    → (312, 0, 'dword')
          对象: {"address": 312, "dtype": "dword"} → (312, 0, 'dword')
          位:   {"address": {"byte": 21, "bit": 1}, "dtype": "bit"} → (21, 1, 'bit')
        """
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

    def __init__(self, edge_comm: EdgeS7Communicator, config: RotateConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.get_db_number()
        addr = config.get_rotate_address()

        # 绝对值编码器地址
        raw_abs = addr.get('abs', 316)
        self.abs_addr, self.abs_bit, self.abs_dtype = self._resolve_addr(raw_abs, 'dword')

        # 到位信号地址（可选）
        raw_ext = addr.get('extend_signal', None)
        self.ext_addr, self.ext_bit, self.ext_dtype = \
            self._resolve_addr(raw_ext, 'bit') if raw_ext else (None, None, None)
        raw_ret = addr.get('retract_signal', None)
        self.ret_addr, self.ret_bit, self.ret_dtype = \
            self._resolve_addr(raw_ret, 'bit') if raw_ret else (None, None, None)

        # 是否有信号配置
        self.has_sig = self.ext_addr is not None

        # RFID地址（可选）
        rfid_cfg = config.get_rfid_config()
        self.rfid_db = rfid_cfg.get('db_number', self.db_number)
        raw_rfid = rfid_cfg.get('byte_addr', None)
        self.rfid_addr, self.rfid_bit, self.rfid_dtype = \
            self._resolve_addr(raw_rfid, 'int') if raw_rfid else (None, None, None)

        # 输出地址
        out_cfg = config.get_output_config()
        self.output_db = out_cfg.get('db_number', 30)
        raw_range = out_cfg.get('range', 140)
        self.range_addr, self.range_bit, self.range_dtype = \
            self._resolve_addr(raw_range, 'int')

    # -------- 通用读写 --------

    def _read_typed(self, db_number: int, byte_addr: int,
                    dtype: str, bit: int = 0) -> Optional:
        func = self._READ_DISPATCH.get(dtype)
        if func:
            return func(self.edge.client, db_number, byte_addr, bit)
        return None

    def _write_typed(self, db_number: int, byte_addr: int,
                     dtype: str, value, bit: int = 0) -> bool:
        func = self._WRITE_DISPATCH.get(dtype)
        if func:
            return func(self.edge.client, db_number, byte_addr, value, bit)
        return False

    # -------- 读取 --------

    def read_rotate_abs(self) -> Optional[int]:
        return self._read_typed(self.db_number, self.abs_addr, self.abs_dtype)

    def read_extend_signal(self) -> Optional[bool]:
        if self.ext_addr is None:
            return None
        return self._read_typed(self.db_number, self.ext_addr, self.ext_dtype, self.ext_bit)

    def read_retract_signal(self) -> Optional[bool]:
        if self.ret_addr is None:
            return None
        return self._read_typed(self.db_number, self.ret_addr, self.ret_dtype, self.ret_bit)

    def read_signal(self) -> int:
        extend = self.read_extend_signal()
        retract = self.read_retract_signal()
        if extend is None and retract is None:
            return 0
        return 1 if (extend == 1 or retract == 1) else 0

    def read_rfid(self) -> Optional[int]:
        if self.rfid_addr is None:
            return None
        return self._read_typed(self.rfid_db, self.rfid_addr, self.rfid_dtype)

    def read_all(self) -> dict:
        result = {'abs': self.read_rotate_abs()}
        if self.ext_addr is not None or self.ret_addr is not None:
            result['signal'] = self.read_signal()
        if self.rfid_addr is not None:
            result['rfid'] = self.read_rfid()
        return result

    # -------- 写入 --------

    def write_range(self, value) -> bool:
        try:
            return self._write_typed(self.output_db, self.range_addr,
                                     self.range_dtype, value)
        except Exception as e:
            print(f"[ERROR] 写入幅度失败 DB{self.output_db}.{self.range_addr}: {e}")
            return False

    def write_results(self, range_val: float) -> dict:
        range_int = int(range_val)
        ok = self.write_range(range_int)
        return {
            'range': {
                'value': range_int, 'dtype': self.range_dtype,
                'addr': f"DB{self.output_db}.{self.range_addr}",
                'success': ok
            }
        }


# =====================================================================
# 定位计算类
# =====================================================================

class RotateLocate:
    """
    伸缩机构定位计算类

    核心公式（始终执行，不受RFID/信号影响）:
      range = ((range_0_abs - rotate_abs) / single_rotate) * lead + range_0_value

    可选校准（有数据就用，没有就跳过）:
      - RFID: 读到非0值时触发校准
      - 到位信号: signal==1时触发校准
    """

    def __init__(self, config: RotateConfig):
        self.config = config
        calc = config.get_calculation_config()

        # 计算参数
        self.single_rotate = calc.get('single_rotate', 8192)
        self.lead = calc.get('lead', 1.81)
        self.range_offset = calc.get('range_offset', 0)

        # 基准值
        self.range_0_abs = calc.get('range_0_abs', 329047)
        self.range_0_value = 0.0

        # 到位信号校准状态（有配置才启用）
        self.last_signal = 0
        self.signal_cooldown = 0
        self.has_signal = config.has_signal()

        # RFID校准状态（有配置才启用）
        self.last_rfid_value = 0
        self.last_rfid_time = 0
        self.rfid_mapping = config.get_rfid_config().get('mapping', {})
        self.has_rfid = config.has_rfid()

    def calculate(self, abs_value: int, signal: int = 0, rfid_value: int = 0) -> dict:
        """
        主计算入口

        参数:
            abs_value: 绝对值编码器当前值
            signal:    到位信号（0/1），无信号配置时传0即可
            rfid_value: RFID磁钉值（0=无磁钉），无RFID配置时传0即可

        返回:
            {'range': 幅度, 'calibrated': 是否触发校准, 'cal_note': 校准说明}
        """
        calibrated = False
        cal_note = ''

        # ====== 可选校准：到位信号触发 ======
        if self.has_signal and signal == 1:
            cal_ok, note = self._check_signal_calibration(abs_value, signal)
            if cal_ok:
                calibrated = True
                cal_note = note

        # ====== 可选校准：RFID触发 ======
        if self.has_rfid and rfid_value != 0:
            cal_ok, note = self._check_rfid_calibration(abs_value, rfid_value)
            if cal_ok:
                calibrated = True
                cal_note = note

        # ====== 核心计算（始终执行） ======
        range_val = self._compute_range(abs_value)

        # 如果刚校准过，返回校准点的精确值
        if calibrated:
            range_val = self.range_0_value

        return {
            'range': round(range_val, 4),
            'raw_abs': abs_value,
            'signal': signal,
            'rfid_value': rfid_value,
            'calibrated': calibrated,
            'cal_note': cal_note,
            'range_0_abs': self.range_0_abs,
            'range_0_value': round(self.range_0_value, 4),
        }

    def _compute_range(self, abs_value: int) -> float:
        """核心公式：range = ((range_0_abs - rotate_abs) / single_rotate) * lead + range_0_value"""
        return ((self.range_0_abs - abs_value) / self.single_rotate) \
               * self.lead + self.range_0_value

    # -------- 到位信号校准 --------

    def _check_signal_calibration(self, abs_value: int, signal: int) -> Tuple[bool, str]:
        now = time.time()
        if signal == 1 and (self.last_signal == 0 or signal != self.last_signal):
            if now - self.signal_cooldown > 1.0:
                self.range_0_abs = abs_value
                self.range_0_value = self.range_offset
                self.last_signal = signal
                self.signal_cooldown = now
                return True, f"到位信号→校准 range_0_abs={abs_value}"
        self.last_signal = signal
        return False, ''

    # -------- RFID磁钉校准 --------

    def _check_rfid_calibration(self, abs_value: int, rfid_value: int) -> Tuple[bool, str]:
        now = time.time()
        if rfid_value != 0 and (self.last_rfid_value == 0 or rfid_value != self.last_rfid_value):
            rfid_key = str(rfid_value)
            new_range_value = self.rfid_mapping.get(rfid_key, None)
            if new_range_value is not None:
                self.range_0_abs = abs_value
                self.range_0_value = new_range_value
                self.last_rfid_value = rfid_value
                self.last_rfid_time = now
                return True, f"RFID{rfid_value}→校准 range_0_value={new_range_value}m"
        return False, ''

    # -------- 手动校准 --------

    def calibrate_manual(self, abs_value: int, range_value: float):
        """手动设置基准"""
        self.range_0_abs = abs_value
        self.range_0_value = range_value


# =====================================================================
# 便捷调用函数
# =====================================================================

def rotate_main(edge_rotate: EdgeS7Rotate, rotate_locate: RotateLocate) -> dict:
    """单次读取→计算→按操作模式决定是否写入DB"""
    data = edge_rotate.read_all()
    if data.get('abs') is None:
        return {'error': 'Failed to read rotate_abs'}

    result = rotate_locate.calculate(
        abs_value=data['abs'],
        signal=data.get('signal', 0),
        rfid_value=data.get('rfid', 0) or 0,
    )

    op_mode = edge_rotate.config.get_operation_mode()
    result['operation_mode'] = op_mode

    if op_mode == 'write':
        result['write_log'] = edge_rotate.write_results(result['range'])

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
        log_file = os.path.join(self.log_dir, f"rotate_v2_{date_str}.log")
        log_line = f"[{timestamp}] {message}\n"
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(log_line)
        if console:
            print(log_line.rstrip())

    def write_result(self, result: dict):
        rng = result.get('range', 0)
        raw = result.get('raw_abs', 0)
        cal_note = result.get('cal_note', '')
        rfid = result.get('rfid_value', 0)
        sig = result.get('signal', 0)

        parts = [f"[ROTATE] 幅度: {rng:.4f}m", f"编码器: {raw}"]
        if sig:
            parts.append(f"信号:{sig}")
        if rfid:
            parts.append(f"RFID:{rfid}")
        if cal_note:
            parts.append(f"⚡ {cal_note}")
        self.write("  ".join(parts))


def run_monitor(edge_rotate: EdgeS7Rotate, rotate_locate: RotateLocate,
                log_writer: LogWriter, interval: float = 0.5):
    """持续监控模式"""
    op_mode = edge_rotate.config.get_operation_mode()
    has_rfid = edge_rotate.config.has_rfid()
    has_sig = edge_rotate.config.has_signal()

    print(f"\n{'='*50}")
    print(f"伸缩机构定位监控 v2")
    print(f"  RFID校准: {'✓' if has_rfid else '✗'}")
    print(f"  信号校准: {'✓' if has_sig else '✗'}")
    print(f"  操作模式: {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印，不写入DB)")
    else:
        out_cfg = edge_rotate.config.get_output_config()
        print(f"→ 写入 DB{out_cfg.get('db_number', 30)}")
    print(f"{'='*50}")

    while True:
        try:
            data = edge_rotate.read_all()
            if data.get('abs') is None:
                log_writer.write("[错误] 读取编码器失败")
                time.sleep(interval)
                continue

            result = rotate_locate.calculate(
                abs_value=data['abs'],
                signal=data.get('signal', 0),
                rfid_value=data.get('rfid', 0) or 0,
            )

            if op_mode == 'write':
                result['write_log'] = edge_rotate.write_results(result['range'])
            result['operation_mode'] = op_mode

            log_writer.write_result(result)

            if op_mode == 'write' and 'write_log' in result:
                wl = result['write_log']
                if wl.get('range', {}).get('success'):
                    log_writer.write(
                        f"  [写入OK] 幅度={wl['range']['value']} → {wl['range']['addr']}",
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
    print(f"操作模式   : {op_mode.upper()}")
    print(f"伸缩幅度   : {result.get('range', 'N/A')} m")
    print(f"编码器原始值: {result.get('raw_abs', 'N/A')}")
    if result.get('signal'):
        print(f"到位信号   : {result['signal']}")
    if result.get('rfid_value'):
        print(f"RFID值     : {result['rfid_value']}")
    print(f"基准abs    : {result.get('range_0_abs', 'N/A')}")
    print(f"基准幅度   : {result.get('range_0_value', 'N/A')} m")
    if result.get('calibrated'):
        print(f"⚡ 校准触发: {result.get('cal_note', '')}")
    if op_mode == 'write' and 'write_log' in result:
        wl = result['write_log']
        print(f"\n--- DB写入结果 ---")
        if 'range' in wl:
            r = wl['range']
            print(f"  {'✓' if r['success'] else '✗'} 幅度={r['value']} → {r['addr']}")
    print(f"{'='*40}")


# =====================================================================
# Lead 校准功能
# =====================================================================

def calibrate_lead(edge_rotate: EdgeS7Rotate):
    """
    Lead值校准工具
    利用两个已知位置的编码器差值反推 lead 值

    lead = (range₂ - range₁) × single_rotate / (abs₁ - abs₂)
    """
    print(f"\n{'='*50}")
    print(f"Lead 值校准工具")
    print(f"请将伸缩臂移动到两个已知位置，分别记录编码器值")
    print(f"{'='*50}")

    calc = edge_rotate.config.get_calculation_config()
    single_rotate = calc.get('single_rotate', 8192)

    # 位置1
    input(f"\n【步骤1】将伸缩臂移到位置1（如全缩回 0m），然后按 Enter 记录...")
    abs_1 = edge_rotate.read_rotate_abs()
    if abs_1 is None:
        print("[错误] 读取编码器失败")
        return
    print(f"  编码器值: {abs_1}")
    range_1 = float(input("  该位置的实际距离(m): "))

    # 位置2
    input(f"\n【步骤2】将伸缩臂移到位置2（如全伸出），然后按 Enter 记录...")
    abs_2 = edge_rotate.read_rotate_abs()
    if abs_2 is None:
        print("[错误] 读取编码器失败")
        return
    print(f"  编码器值: {abs_2}")
    range_2 = float(input("  该位置的实际距离(m): "))

    # 计算
    delta_abs = abs_1 - abs_2
    delta_range = range_2 - range_1

    if delta_abs == 0:
        print("[错误] 编码器值无变化，请确保两个位置不同")
        return

    lead = delta_range * single_rotate / abs(delta_abs)
    direction = abs_1 > abs_2  # True=正向, False=反向

    print(f"\n{'='*50}")
    print(f"校准结果:")
    print(f"  位置1: 编码器={abs_1}, 距离={range_1}m")
    print(f"  位置2: 编码器={abs_2}, 距离={range_2}m")
    print(f"  编码器变化: {delta_abs} (方向: {'缩回→伸出' if (abs_2 > abs_1) else '伸出→缩回'})")
    print(f"  移动距离: {delta_range}m")
    print(f"  计算 lead = {lead:.6f}")
    print(f"\n建议在配置文件中设置:")
    print(f'    "lead": {lead:.6f},')
    print(f"{'='*50}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='S7 伸缩机构定位 v2')
    parser.add_argument('--config', '-c', default=None, help='配置文件路径')
    parser.add_argument('--monitor', '-m', action='store_true', help='持续监控模式')
    parser.add_argument('--interval', '-i', type=float, default=0.5, help='监控间隔(秒)')
    parser.add_argument('--once', '-o', action='store_true', help='单次测试模式')
    parser.add_argument('--mode', choices=['debug', 'write'], default=None,
                        help='覆盖配置文件中的操作模式')
    parser.add_argument('--calibrate-lead', action='store_true',
                        help='校准 lead 值（需移动到两个已知位置）')
    args = parser.parse_args()

    # 配置文件路径
    if args.config:
        config_path = args.config
    else:
        config_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(config_dir, 'config', 's7_rotate_config_v2.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = RotateConfig(config_path)
    plc = config.get_plc_config()
    if args.mode:
        config.config['operation_mode'] = args.mode

    op_mode = args.mode if args.mode else config.get_operation_mode()
    print(f"操作模式: {op_mode.upper()}")

    s7_comm = EdgeS7Comm(
        ip_address=plc.get('ip', '191.166.13.10'),
        rack=plc.get('rack', 0),
        slot=plc.get('slot', 1)
    )

    # ====== Lead 校准模式 ======
    if args.calibrate_lead:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        edge = EdgeS7Communicator(s7_comm)
        edge_rotate = EdgeS7Rotate(edge, config)
        calibrate_lead(edge_rotate)
        s7_comm.disconnect()
        sys.exit(0)

    if args.once or not args.monitor:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        edge = EdgeS7Communicator(s7_comm)
        edge_rotate = EdgeS7Rotate(edge, config)
        rotate_locate = RotateLocate(config)
        result = rotate_main(edge_rotate, rotate_locate)
        print_result(result)
        s7_comm.disconnect()

    if args.monitor:
        log_dir = os.path.join(os.path.dirname(config_path), 'logs')
        log_writer = LogWriter(log_dir)
        log_writer.write(f"[启动] 伸缩机构定位监控 v2")

        if not s7_comm.connect():
            log_writer.write("[错误] PLC连接失败")
            sys.exit(1)
        log_writer.write("[连接] PLC连接成功")

        try:
            edge = EdgeS7Communicator(s7_comm)
            edge_rotate = EdgeS7Rotate(edge, config)
            rotate_locate = RotateLocate(config)
            run_monitor(edge_rotate, rotate_locate, log_writer, args.interval)
        except Exception as e:
            log_writer.write(f"[错误] {str(e)}")
        finally:
            s7_comm.disconnect()
            log_writer.write("[连接] PLC已断开")

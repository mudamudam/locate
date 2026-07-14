#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 回转机构定位计算模块 v2

通过绝对值编码器测量臂架回转角度（左旋/右旋）。

核心公式：
  angle = ((slew_abs - abs0) / single_slew) * lead_deg + angle_offset

标定 lead_deg（通过两极限位置校准）：
  1. 转到左极限（如 +28°），记录编码器值 abs_left
  2. 转到右极限（如 -110°），记录编码器值 abs_right
  3. lead_deg = 总角度差 × single_slew / |abs_left - abs_right|
               = 138° × single_slew / |abs_left - abs_right|

操作模式:
  debug : 只打印计算结果到终端，不写入DB
  write : 打印计算结果 + 写入对应DB地址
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
    print(f"sys.path: {sys.path}")
    EdgeS7Comm = None
    EdgeS7Communicator = None


# =====================================================================
# 配置类
# =====================================================================

class SlewConfig:
    """回转机构配置类"""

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
        return self.config.get('db_number', 30)

    def get_operation_mode(self) -> str:
        return self.config.get('operation_mode', 'debug')

    def get_slew_address(self) -> dict:
        return self.config.get('slew', {})

    def get_output_config(self) -> dict:
        return self.config.get('output', {})

    def get_calculation_config(self) -> dict:
        return self.config.get('calculation', {})


# =====================================================================
# S7 通信类
# =====================================================================

class EdgeS7Slew:
    """S7 回转机构通信类 - 支持配置化数据类型"""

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

    def __init__(self, edge_comm: EdgeS7Communicator, config: SlewConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.get_db_number()
        addr = config.get_slew_address()

        # 绝对值编码器地址
        raw_abs = addr.get('abs', 320)
        self.abs_addr, self.abs_bit, self.abs_dtype = self._resolve_addr(raw_abs, 'dword')

        # 输出地址
        out_cfg = config.get_output_config()
        self.output_db = out_cfg.get('db_number', 30)
        raw_angle = out_cfg.get('slew_angle', 144)
        self.angle_addr, self.angle_bit, self.angle_dtype = \
            self._resolve_addr(raw_angle, 'int')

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

    def read_slew_abs(self) -> Optional[int]:
        return self._read_typed(self.db_number, self.abs_addr, self.abs_dtype)

    def read_all(self) -> dict:
        return {'abs': self.read_slew_abs()}

    # -------- 写入 --------

    def write_angle(self, value) -> bool:
        try:
            return self._write_typed(self.output_db, self.angle_addr,
                                     self.angle_dtype, value)
        except Exception as e:
            print(f"[ERROR] 写入回转角度失败 DB{self.output_db}.{self.angle_addr}: {e}")
            return False

    def write_results(self, angle_val: float) -> dict:
        angle_int = int(angle_val)
        ok = self.write_angle(angle_int)
        return {
            'slew_angle': {
                'value': angle_int, 'dtype': self.angle_dtype,
                'addr': f"DB{self.output_db}.{self.angle_addr}",
                'success': ok
            }
        }


# =====================================================================
# 定位计算类
# =====================================================================

class SlewLocate:
    """
    回转机构定位计算类

    公式：angle = ((slew_abs - abs0) / single_slew) * lead_deg + angle_offset

    无 RFID / 到位信号校准，纯编码器推算。
    lead_deg 通过两极限位置标定得到。
    """

    def __init__(self, config: SlewConfig):
        self.config = config
        calc = config.get_calculation_config()

        # 编码器一圈脉冲数
        self.single_slew = calc.get('single_slew', 8192)
        # 传动比系数（度/转），通过标定得到
        self.lead_deg = calc.get('lead_deg', 0.05)
        # 角度偏移量
        self.angle_offset = calc.get('angle_offset', 0)
        # 零点基准值
        self.abs0 = calc.get('abs0', 0)

    def calculate(self, abs_value: int) -> dict:
        """
        主计算入口

        参数:
            abs_value: 绝对值编码器当前值

        返回:
            {'angle': 回转角度, 'raw_abs': 原始编码器值, ...}
        """
        # 核心公式：angle = ((slew_abs - abs0) / single_slew) * lead_deg + angle_offset
        revolutions = (abs_value - self.abs0) / self.single_slew
        angle = revolutions * self.lead_deg + self.angle_offset

        return {
            'angle': round(angle, 4),
            'raw_abs': abs_value,
            'revolutions': round(revolutions, 4),
            'lead_deg': self.lead_deg,
            'angle_offset': self.angle_offset,
            'abs0': self.abs0,
        }


# =====================================================================
# 便捷调用函数
# =====================================================================

def slew_main(edge_slew: EdgeS7Slew, slew_locate: SlewLocate) -> dict:
    """单次读取→计算→按操作模式决定是否写入DB"""
    data = edge_slew.read_all()
    if data.get('abs') is None:
        return {'error': 'Failed to read slew_abs'}

    result = slew_locate.calculate(abs_value=data['abs'])

    op_mode = edge_slew.config.get_operation_mode()
    result['operation_mode'] = op_mode

    if op_mode == 'write':
        result['write_log'] = edge_slew.write_results(result['angle'])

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
        log_file = os.path.join(self.log_dir, f"slew_v2_{date_str}.log")
        log_line = f"[{timestamp}] {message}\n"
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(log_line)
        if console:
            print(log_line.rstrip())

    def write_result(self, result: dict):
        angle = result.get('angle', 0)
        raw = result.get('raw_abs', 0)
        rev = result.get('revolutions', 0)

        parts = [f"[SLEW] 角度: {angle:.4f}°", f"编码器: {raw}", f"转数: {rev}"]
        self.write("  ".join(parts))


def run_monitor(edge_slew: EdgeS7Slew, slew_locate: SlewLocate,
                log_writer: LogWriter, interval: float = 0.05):
    """持续监控模式"""
    op_mode = edge_slew.config.get_operation_mode()

    print(f"\n{'='*50}")
    print(f"回转机构定位监控 v2")
    print(f"  操作模式: {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印，不写入DB)")
    else:
        out_cfg = edge_slew.config.get_output_config()
        print(f"→ 写入 DB{out_cfg.get('db_number', 30)}")
    print(f"{'='*50}")

    while True:
        try:
            data = edge_slew.read_all()
            if data.get('abs') is None:
                log_writer.write("[错误] 读取编码器失败")
                time.sleep(interval)
                continue

            result = slew_locate.calculate(abs_value=data['abs'])

            if op_mode == 'write':
                result['write_log'] = edge_slew.write_results(result['angle'])
            result['operation_mode'] = op_mode

            log_writer.write_result(result)

            if op_mode == 'write' and 'write_log' in result:
                wl = result['write_log']
                if wl.get('slew_angle', {}).get('success'):
                    log_writer.write(
                        f"  [写入OK] 角度={wl['slew_angle']['value']}° → {wl['slew_angle']['addr']}",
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
    print(f"回转角度     : {result.get('angle', 'N/A')}°")
    print(f"编码器原始值 : {result.get('raw_abs', 'N/A')}")
    print(f"编码器转数   : {result.get('revolutions', 'N/A')}")
    print(f"lead_deg     : {result.get('lead_deg', 'N/A')}")
    print(f"angle_offset : {result.get('angle_offset', 'N/A')}")
    print(f"abs0         : {result.get('abs0', 'N/A')}")
    if op_mode == 'write' and 'write_log' in result:
        wl = result['write_log']
        print(f"\n--- DB写入结果 ---")
        if 'slew_angle' in wl:
            r = wl['slew_angle']
            print(f"  {'✓' if r['success'] else '✗'} 角度={r['value']}° → {r['addr']}")
    print(f"{'='*40}")


# =====================================================================
# Lead 校准功能（两极限位置标定）
# =====================================================================

def calibrate_lead(edge_slew: EdgeS7Slew):
    """
    Lead_deg 值校准工具

    利用两个极限位置的编码器差值和已知总角度差反推 lead_deg。

    lead_deg = 总角度差 × single_slew / |abs_left - abs_right|

    例如回转范围 -110° ~ +28°（跨度138°）：
      左极限 (+28°) 读取 abs_left
      右极限 (-110°) 读取 abs_right
      lead_deg = 138 × 8192 / |abs_left - abs_right|
    """
    print(f"\n{'='*50}")
    print(f"Lead_deg 值校准工具")
    print(f"请将臂架转动到两个极限位置，分别记录编码器值")
    print(f"{'='*50}")

    calc = edge_slew.config.get_calculation_config()
    single_slew = calc.get('single_slew', 8192)

    # 读取总角度差
    print(f"\n设定总角度跨度（度）：")
    total_angle = input(f"  默认 138°（-110° ~ +28°）直接回车，否则输入实际值: ").strip()
    total_angle = float(total_angle) if total_angle else 138.0

    # 位置1
    input(f"\n【步骤1】将臂架转到第一个极限位置，然后按 Enter 记录...")
    abs_1 = edge_slew.read_slew_abs()
    if abs_1 is None:
        print("[错误] 读取编码器失败")
        return
    print(f"  编码器值: {abs_1}")
    pos_1_name = input(f"  该位置的名称/角度（如 +28°或直接回车）: ").strip()

    # 位置2
    input(f"\n【步骤2】将臂架转到另一个极限位置，然后按 Enter 记录...")
    abs_2 = edge_slew.read_slew_abs()
    if abs_2 is None:
        print("[错误] 读取编码器失败")
        return
    print(f"  编码器值: {abs_2}")
    pos_2_name = input(f"  该位置的名称/角度（如 -110°或直接回车）: ").strip()

    # 计算
    delta_abs = abs(abs_1 - abs_2)
    if delta_abs == 0:
        print("[错误] 编码器值无变化，请确保两个极限位置不同")
        return

    lead_deg = total_angle * single_slew / delta_abs

    print(f"\n{'='*50}")
    print(f"校准结果:")
    if pos_1_name:
        print(f"  位置1 {pos_1_name}: 编码器={abs_1}")
    else:
        print(f"  位置1: 编码器={abs_1}")
    if pos_2_name:
        print(f"  位置2 {pos_2_name}: 编码器={abs_2}")
    else:
        print(f"  位置2: 编码器={abs_2}")
    print(f"  编码器差值: {delta_abs}")
    print(f"  总角度跨度: {total_angle}°")
    print(f"  计算 lead_deg = {lead_deg:.8f} °/转")
    print(f"\n建议在配置文件中设置:")
    print(f'    "lead_deg": {lead_deg:.8f},')
    print(f"{'='*50}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='S7 回转机构定位 v2')
    parser.add_argument('--config', '-c', default=None, help='配置文件路径')
    parser.add_argument('--monitor', '-m', action='store_true', help='持续监控模式')
    parser.add_argument('--interval', '-i', type=float, default=0.05, help='监控间隔(秒)')
    parser.add_argument('--once', '-o', action='store_true', help='单次测试模式')
    parser.add_argument('--mode', choices=['debug', 'write'], default=None,
                        help='覆盖配置文件中的操作模式')
    parser.add_argument('--calibrate-lead', action='store_true',
                        help='校准 lead_deg 值（需移动到两个极限位置）')
    args = parser.parse_args()

    # 配置文件路径
    if args.config:
        config_path = args.config
    else:
        config_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(config_dir, 'config', 's7_slew_config_v2.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = SlewConfig(config_path)
    plc = config.get_plc_config()
    if args.mode:
        config.config['operation_mode'] = args.mode

    op_mode = args.mode if args.mode else config.get_operation_mode()
    print(f"操作模式: {op_mode.upper()}")

    s7_comm = EdgeS7Comm(
        ip_address=plc.get('ip', '191.166.11.2'),
        rack=plc.get('rack', 0),
        slot=plc.get('slot', 1)
    )

    # ====== Lead 校准模式 ======
    if args.calibrate_lead:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        edge = EdgeS7Communicator(s7_comm)
        edge_slew = EdgeS7Slew(edge, config)
        calibrate_lead(edge_slew)
        s7_comm.disconnect()
        sys.exit(0)

    if args.once or not args.monitor:
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)
        edge = EdgeS7Communicator(s7_comm)
        edge_slew = EdgeS7Slew(edge, config)
        slew_locate = SlewLocate(config)
        result = slew_main(edge_slew, slew_locate)
        print_result(result)
        s7_comm.disconnect()

    if args.monitor:
        log_dir = os.path.join(os.path.dirname(config_path), 'logs')
        log_writer = LogWriter(log_dir)
        log_writer.write(f"[启动] 回转机构定位监控 v2")

        if not s7_comm.connect():
            log_writer.write("[错误] PLC连接失败")
            sys.exit(1)
        log_writer.write("[连接] PLC连接成功")

        try:
            edge = EdgeS7Communicator(s7_comm)
            edge_slew = EdgeS7Slew(edge, config)
            slew_locate = SlewLocate(config)
            run_monitor(edge_slew, slew_locate, log_writer, args.interval)
        except Exception as e:
            log_writer.write(f"[错误] {str(e)}")
        finally:
            s7_comm.disconnect()
            log_writer.write("[连接] PLC已断开")

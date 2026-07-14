#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 行走机构定位计算模块 v2
支持两种轨道模式的行走定位计算 + RFID磁钉误差修正

直线轨道模式 (straight):
  - 计算行走距离 + 角度转换
  公式: distance = (abs - abs0) / single_walk * pi * d_wheel + rfid_distance
  角度: angle = -((distance / total_length) * angle_max - angle_min)

圆弧轨道模式 (arc):
  - 编码器弧长测量 → 直接换算为中心角
  公式: arc_length = (abs - abs0) / single_walk * pi * d_wheel + rfid_distance
  角度: angle = arc_length / arc_radius * (180/pi) + arc_start_angle

RFID磁钉校准 (两种模式共用):
  - 经过磁钉时重置 abs0，并用磁钉精确位置更新基准距离
  - 误差分段清零，不跨段累积

操作模式 (operation_mode):
  - debug  : 只打印计算结果到终端，不写入DB
  - write  : 打印计算结果 + 写入对应DB地址
"""
import json
import math
import os
import sys
import time
from datetime import datetime
from typing import Optional, Tuple, Dict, Any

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

class WalkConfig:
    """行走机构配置类 - 支持直线/圆弧轨道模式切换 + debug/write操作模式"""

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
        """校验配置完整性"""
        mode = self.get_track_mode()
        if mode not in ['straight', 'arc']:
            raise ValueError(f"Invalid track_mode: {mode}. Must be 'straight' or 'arc'")
        op_mode = self.get_operation_mode()
        if op_mode not in ['debug', 'write']:
            raise ValueError(f"Invalid operation_mode: {op_mode}. Must be 'debug' or 'write'")
        if 'calculation' not in self.config:
            raise KeyError("Missing 'calculation' section in config")
        calc = self.config['calculation']
        if mode == 'straight' and 'straight' not in calc:
            raise KeyError(f"Missing 'straight' section in calculation config")
        if mode == 'arc' and 'arc' not in calc:
            raise KeyError(f"Missing 'arc' section in calculation config")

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
        """获取操作模式: 'debug' 或 'write'"""
        return self.config.get('operation_mode', 'debug')

    def get_output_config(self) -> dict:
        """获取DB写入地址配置"""
        return self.config.get('output', {})

    def get_track_mode(self) -> str:
        """获取轨道模式: 'straight' 或 'arc'"""
        return self.config.get('track_mode', 'straight')

    def get_walk_address(self) -> dict:
        return self.config.get('walk', {})

    def get_rfid_config(self) -> dict:
        return self.config.get('rfid', {})

    def has_rfid(self) -> bool:
        rfid = self.config.get('rfid', {})
        return rfid.get('enabled', False) and 'mapping' in rfid

    def get_calculation_config(self) -> dict:
        return self.config.get('calculation', {})

    def get_straight_params(self) -> dict:
        return self.config.get('calculation', {}).get('straight', {})

    def get_arc_params(self) -> dict:
        return self.config.get('calculation', {}).get('arc', {})

    def get_common_params(self) -> dict:
        """获取两种模式共用的计算参数"""
        calc = self.get_calculation_config()
        return {
            'single_walk': calc.get('single_walk', 8192),
            'd_wheel': calc.get('d_wheel', 0.56),
            'abs0': calc.get('abs0', 10958),
        }


# =====================================================================
# S7 通信类（读取编码器和RFID）
# =====================================================================

class EdgeS7Walk:
    """S7 行走机构通信类 - 支持配置化数据类型"""

    # 数据类型 → 读取方法映射
    _READ_DISPATCH = {
        'dword': lambda c, db, a: c.read_db_dword(db, a),
        'int':   lambda c, db, a: c.read_db_int(db, a),
        'uint':  lambda c, db, a: c.read_db_uint(db, a),
        'dint':  lambda c, db, a: c.read_db_dint(db, a),
        'real':  lambda c, db, a: c.read_db_real(db, a),
        'byte':  lambda c, db, a: c.read_db_byte(db, a),
    }

    _WRITE_DISPATCH = {
        'dword': lambda c, db, a, v: c.write_db_dword(db, a, v),
        'int':   lambda c, db, a, v: c.write_db_int(db, a, v),
        'uint':  lambda c, db, a, v: c.write_db_uint(db, a, v),
        'dint':  lambda c, db, a, v: c.write_db_dint(db, a, v),
        'real':  lambda c, db, a, v: c.write_db_real(db, a, v),
        'byte':  lambda c, db, a, v: c.write_db_byte(db, a, v),
    }

    @staticmethod
    def _resolve_addr(addr_def, default_dtype='dword'):
        """
        解析地址定义，兼容两种格式:
          数字: 312                          → (312, 'dword')
          对象: {"address": 312, "dtype": "dword"}  → (312, 'dword')
        """
        if isinstance(addr_def, (int, float)):
            return int(addr_def), default_dtype
        return int(addr_def['address']), addr_def.get('dtype', default_dtype)

    def __init__(self, edge_comm: EdgeS7Communicator, config: WalkConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.get_db_number()

        # 绝对值编码器地址定义
        walk_addr = config.get_walk_address()
        self.abs_addr, self.abs_dtype = self._resolve_addr(walk_addr.get('abs', 312), 'dword')

        # RFID地址定义
        rfid_cfg = config.get_rfid_config()
        self.rfid_enabled = config.has_rfid()
        self.rfid_db = rfid_cfg.get('db_number', 30)
        if self.rfid_enabled:
            raw_rfid_addr = rfid_cfg.get('byte_addr', 328)
            self.rfid_addr, self.rfid_dtype = self._resolve_addr(raw_rfid_addr, 'int')
        else:
            self.rfid_addr = None
            self.rfid_dtype = 'int'

        # 输出地址定义
        out_cfg = config.get_output_config()
        self.output_db = out_cfg.get('db_number', 30)
        raw_dist = out_cfg.get('distance', 138)
        self.dist_addr, self.dist_dtype = self._resolve_addr(raw_dist, 'int')
        # 角度输出控制：angle_enabled=true时才写入角度
        self.angle_enabled = out_cfg.get('angle_enabled', False)
        raw_angle = out_cfg.get('angle')
        if raw_angle:
            self.angle_addr, self.angle_dtype = self._resolve_addr(raw_angle, 'int')
        else:
            self.angle_addr = 0
            self.angle_dtype = 'int'

    # -------- 通用读写方法 --------

    def _read_typed(self, area: str, db_number: int,
                    byte_addr: int, dtype: str, bit: int = 0) -> Optional:
        """根据数据类型通用读取"""
        client = self.edge.client
        func = self._READ_DISPATCH.get(dtype)
        if func:
            return func(client, db_number, byte_addr)
        return None

    def _write_typed(self, area: str, db_number: int,
                     byte_addr: int, dtype: str, value, bit: int = 0) -> bool:
        """根据数据类型通用写入"""
        client = self.edge.client
        func = self._WRITE_DISPATCH.get(dtype)
        if func:
            return func(client, db_number, byte_addr, value)
        return False

    # -------- 读取 --------

    def read_walk_abs(self) -> Optional[int]:
        """读取行走绝对值编码器（数据类型由配置决定）"""
        return self._read_typed('DB', self.db_number,
                                self.abs_addr, self.abs_dtype)

    def read_rfid(self) -> Optional[int]:
        """读取RFID磁钉值（数据类型由配置决定，未启用时返回None）"""
        if not self.rfid_enabled or self.rfid_addr is None:
            return None
        return self._read_typed('DB', self.rfid_db,
                                self.rfid_addr, self.rfid_dtype)

    def read_all(self) -> Tuple[Optional[int], Optional[int]]:
        walk_abs = self.read_walk_abs()
        rfid_value = self.read_rfid()
        return walk_abs, rfid_value

    # -------- 写入 --------

    def write_distance(self, value) -> bool:
        """将行走距离写入DB块（数据类型由配置决定）"""
        try:
            ok = self._write_typed('DB', self.output_db,
                                   self.dist_addr, self.dist_dtype, value)
            return ok
        except Exception as e:
            print(f"[ERROR] 写入距离失败 DB{self.output_db}.{self.dist_addr}: {e}")
            return False

    def write_angle(self, value) -> bool:
        """将行走角度写入DB块（仅当 angle_enabled=true 时写入）"""
        if not self.angle_enabled:
            return False
        try:
            ok = self._write_typed('DB', self.output_db,
                                   self.angle_addr, self.angle_dtype, value)
            return ok
        except Exception as e:
            print(f"[ERROR] 写入角度失败 DB{self.output_db}.{self.angle_addr}: {e}")
            return False

    def write_results(self, distance: float, angle: Optional[float] = None) -> dict:
        write_log = {}
        dist_val = int(distance)
        ok = self.write_distance(dist_val)
        write_log['distance'] = {
            'value': dist_val, 'dtype': self.dist_dtype,
            'addr': f"DB{self.output_db}.{self.dist_addr}", 'success': ok
        }
        if angle is not None and self.angle_enabled:
            angle_val = int(angle)
            ok = self.write_angle(angle_val)
            write_log['angle'] = {
                'value': angle_val, 'dtype': self.angle_dtype,
                'addr': f"DB{self.output_db}.{self.angle_addr}", 'success': ok
            }
        return write_log


# =====================================================================
# 定位计算类（核心：RFID校准 + 双模式切换）
# =====================================================================

class WalkLocate:
    """
    行走机构定位计算类

    直线轨道模式:
      distance = (abs - abs0) / single_walk * pi * d_wheel + rfid_distance
      angle    = -((distance / total_length) * angle_max - angle_min)

    圆弧轨道模式:
      arc_length = (abs - abs0) / single_walk * pi * d_wheel + rfid_distance
      angle      = arc_length / arc_radius * (180/pi) + arc_start_angle
    """

    def __init__(self, config: WalkConfig):
        self.config = config
        self.track_mode = config.get_track_mode()
        common = config.get_common_params()

        # 共用参数
        self.single_walk = common['single_walk']    # 编码器一圈脉冲数
        self.d_wheel = common['d_wheel']              # 行走轮直径(米)
        self.abs0 = common['abs0']                    # 起始零点值

        # 根据轨道模式加载对应参数
        if self.track_mode == 'straight':
            sp = config.get_straight_params()
            self.total_length = sp.get('total_length', 20)   # 轨道总长度(米)
            self.angle_max = sp.get('angle_max', 104)         # 角度上限
            self.angle_min = sp.get('angle_min', 57)          # 角度下限
        else:  # arc
            ap = config.get_arc_params()
            self.arc_radius = ap.get('arc_radius', 12.0)      # 圆弧半径(米)
            self.arc_angle_max = ap.get('angle_max', 90)      # 最大角度
            self.arc_angle_min = ap.get('angle_min', 0)       # 最小角度
            self.arc_start_angle = ap.get('arc_start_angle', 0)  # 起始角度偏置

        # RFID 配置
        rfid_cfg = config.get_rfid_config()
        self.rfid_mapping = rfid_cfg.get('mapping', {})

        # RFID 状态（两种模式共用）
        self.last_rfid_value = 0          # 上一次RFID值
        self.last_abs0_abs = 0            # 上一次触发abs0赋值时的abs值
        self.last_abs0_time = 0           # 上一次触发abs0赋值的时间戳
        self.current_rfid_distance = 0.0  # 当前RFID对应的基准位置

    # -------- 公共方法：编码器弧长/距离计算 + RFID校准 --------

    def _compute_arc_length(self, walk_abs: int) -> float:
        """
        编码器脉冲 → 行走弧长/距离（两种模式共用中间步骤）
        公式: arc_length = (abs - abs0) / single_walk * pi * d_wheel
        """
        rotations = (walk_abs - self.abs0) / self.single_walk
        return rotations * math.pi * self.d_wheel

    def calculate(self, walk_abs: int, rfid_value: int = 0) -> dict:
        """
        主计算入口：RFID校准 + 根据轨道模式计算距离/角度
        """
        self._last_abs = walk_abs  # store raw value for output

        """
        参数:
            walk_abs: 绝对值编码器当前值
            rfid_value: RFID磁钉值（0表示未检测到磁钉）

        返回:
            {
                'distance': 行走距离/弧长(米),
                'angle': 角度(°),
                'rfid_distance': 当前RFID基准位置,
                'rfid_value': 当前RFID值,
                'mode': 'straight'|'arc'
            }
        """
        # ====== 阶段一：RFID磁钉检测和校准 ======
        rfid_distance_updated = False

        if rfid_value != 0:
            current_time = time.time()

            # 首次检测到RFID 或 检测到新的RFID值
            if self.last_rfid_value == 0 or rfid_value != self.last_rfid_value:
                rfid_key = str(rfid_value)
                new_rfid_distance = self.rfid_mapping.get(rfid_key, 0.0)

                # 原子更新：abs0和rfid_distance同时更新
                self.abs0 = walk_abs
                self.last_rfid_value = rfid_value
                self.last_abs0_abs = walk_abs
                self.last_abs0_time = current_time
                self.current_rfid_distance = new_rfid_distance
                rfid_distance_updated = True

                # 磁钉处直接返回精确位置
                return self._format_result(new_rfid_distance, rfid_value)

        # ====== 阶段二：计算当前弧长/距离 ======
        arc_length = self._compute_arc_length(walk_abs)
        total_distance = arc_length + self.current_rfid_distance

        # ====== 阶段三：根据轨道模式计算角度 ======
        angle = self._calculate_angle_by_mode(total_distance)

        return self._format_result(total_distance, rfid_value, angle)

    # -------- 模式切换的角度计算 --------

    def _calculate_angle_by_mode(self, distance: float) -> float:
        """
        根据轨道模式计算角度
        """
        if self.track_mode == 'straight':
            return self._calculate_straight_angle(distance)
        else:  # arc
            return self._calculate_arc_angle(distance)

    def _calculate_straight_angle(self, distance: float) -> float:
        """
        直线轨道角度计算
        公式: angle = -((distance / total_length) * angle_max - angle_min)
        """
        if self.total_length == 0:
            return 0.0
        angle = -((distance / self.total_length) * self.angle_max - self.angle_min)
        return angle

    def _calculate_arc_angle(self, arc_length: float) -> float:
        """
        圆弧轨道角度计算
        公式: angle = arc_length / arc_radius * (180/pi) + arc_start_angle

        物理含义：
          - 行走轮沿圆弧轨道滚过的弧长 → 对应的圆心角
          - 再加上起始角度偏置得到最终角度
        """
        if self.arc_radius == 0:
            return 0.0
        angle_rad = arc_length / self.arc_radius
        angle_deg = angle_rad * (180.0 / math.pi) + self.arc_start_angle

        # 限制在有效角度范围内
        angle_deg = max(self.arc_angle_min, min(self.arc_angle_max, angle_deg))
        return angle_deg

    # -------- 辅助方法 --------

    def _format_result(self, distance: float, rfid_value: int,
                       angle: Optional[float] = None) -> dict:
        """统一格式化返回结果"""
        result = {
            'raw_abs': getattr(self, '_last_abs', 0),
            'distance': round(distance, 4),
            'rfid_distance': round(self.current_rfid_distance, 4),
            'rfid_value': rfid_value,
            'mode': self.track_mode,
            'abs0': self.abs0,
        }
        if angle is not None:
            result['angle'] = round(angle, 2)
        return result


# =====================================================================
# 便捷调用函数
# =====================================================================

def walk_main(edge_walk: EdgeS7Walk, walk_locate: WalkLocate) -> dict:
    """
    单次读取→计算→按操作模式决定是否写入DB
    返回: 计算结果字典（含write_log字段，write模式时）
    """
    walk_abs, rfid_value = edge_walk.read_all()
    if walk_abs is None:
        return {'error': 'Failed to read walk_abs'}
    result = walk_locate.calculate(walk_abs, rfid_value or 0)

    # 根据操作模式决定是否写入DB
    op_mode = edge_walk.config.get_operation_mode()
    if op_mode == 'write':
        write_log = edge_walk.write_results(
            distance=result['distance'],
            angle=result.get('angle')
        )
        result['write_log'] = write_log
        result['operation_mode'] = 'write'
    else:
        result['operation_mode'] = 'debug'

    return result


# =====================================================================
# 日志写入类
# =====================================================================

class LogWriter:
    """日志写入类"""

    def __init__(self, log_dir: str):
        self.log_dir = log_dir
        self._ensure_log_dir()

    def _ensure_log_dir(self):
        if not os.path.exists(self.log_dir):
            os.makedirs(self.log_dir)

    def write(self, message: str, console: bool = True):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        date_str = datetime.now().strftime("%Y%m%d")
        log_file = os.path.join(self.log_dir, f"walk_v2_{date_str}.log")
        log_line = f"[{timestamp}] {message}\n"

        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(log_line)
        if console:
            print(log_line.rstrip())

    def write_result(self, result: dict, rfid_raw: int = 0):
        mode = result.get('mode', 'unknown')
        dist = result.get('distance', 0)
        angle = result.get('angle', None)
        rfid = result.get('rfid_value', 0)
        abs0 = result.get('abs0', 0)

        parts = [f"[{mode.upper()}] 距离: {dist:.4f}m"]
        if angle is not None:
            parts.append(f"角度: {angle:.2f}°")
        parts.append(f"RFID: {rfid}(raw:{rfid_raw})")
        parts.append(f"abs0: {abs0}")
        self.write("  ".join(parts))


def run_monitor(edge_walk: EdgeS7Walk, walk_locate: WalkLocate,
                log_writer: LogWriter, interval: float = 0.5):
    """持续监控模式"""
    previous_rfid = 0
    op_mode = edge_walk.config.get_operation_mode()

    print(f"\n{'='*50}")
    print(f"行走机构定位监控 v2")
    print(f"  轨道模式: {walk_locate.track_mode}")
    print(f"  操作模式: {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印，不写入DB)")
    else:
        out_cfg = edge_walk.config.get_output_config()
        print(f"→ 写入 DB{out_cfg.get('db_number', 30)}")
    print(f"{'='*50}")

    while True:
        try:
            walk_abs, rfid_raw = edge_walk.read_all()
            if walk_abs is None:
                log_writer.write("[错误] 读取编码器失败")
                time.sleep(interval)
                continue

            rfid_value = rfid_raw or 0
            result = walk_locate.calculate(walk_abs, rfid_value)

            # ====== write模式：写入DB ======
            if op_mode == 'write':
                write_log = edge_walk.write_results(
                    distance=result['distance'],
                    angle=result.get('angle')
                )
                result['write_log'] = write_log
            result['operation_mode'] = op_mode

            # 检测RFID变化
            if rfid_value != 0 and rfid_value != previous_rfid:
                log_writer.write(
                    f"[RFID磁钉] 序号: {rfid_value}, "
                    f"位置: {result['distance']:.4f}m"
                )
                previous_rfid = rfid_value

            log_writer.write_result(result, rfid_raw or 0)

            # write模式额外打印写入详情
            if op_mode == 'write' and 'write_log' in result:
                wl = result['write_log']
                if wl.get('distance', {}).get('success'):
                    log_writer.write(f"  [写入OK] 距离={wl['distance']['value']} → {wl['distance']['addr']}", console=False)
                if wl.get('angle', {}).get('success'):
                    log_writer.write(f"  [写入OK] 角度={wl['angle']['value']} → {wl['angle']['addr']}", console=False)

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
    """格式化打印计算结果"""
    op_mode = result.get('operation_mode', 'debug')

    print(f"\n{'='*40}")
    print(f"操作模式 : {op_mode.upper()}")
    print(f"轨道模式 : {result.get('mode', 'N/A')}")
    print(f"行走距离 : {result.get('distance', 'N/A')} m")
    if 'angle' in result:
        print(f"计算角度 : {result['angle']}°")
    print(f"RFID值   : {result.get('rfid_value', 0)}")
    print(f"RFID基准 : {result.get('rfid_distance', 0)} m")
    print(f"abs0零点 : {result.get('abs0', 0)}")

    if op_mode == 'write' and 'write_log' in result:
        wl = result['write_log']
        print(f"\n--- DB写入结果 ---")
        if 'distance' in wl:
            d = wl['distance']
            status = "✓" if d['success'] else "✗"
            print(f"  {status} 距离={d['value']} → {d['addr']}")
        if 'angle' in wl:
            a = wl['angle']
            status = "✓" if a['success'] else "✗"
            print(f"  {status} 角度={a['value']} → {a['addr']}")

    print(f"{'='*40}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description='S7 行走机构定位 v2')
    parser.add_argument('--config', '-c', default=None,
                        help='配置文件路径')
    parser.add_argument('--monitor', '-m', action='store_true',
                        help='持续监控模式')
    parser.add_argument('--interval', '-i', type=float, default=0.5,
                        help='监控间隔(秒)')
    parser.add_argument('--once', '-o', action='store_true',
                        help='单次测试模式')
    parser.add_argument('--mode', choices=['debug', 'write'], default=None,
                        help='覆盖配置文件中的操作模式')
    args = parser.parse_args()

    # 配置文件路径
    if args.config:
        config_path = args.config
    else:
        config_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(config_dir, 'config', 's7_walk_config_v2.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    # 加载配置
    config = WalkConfig(config_path)
    plc = config.get_plc_config()
    mode = config.get_track_mode()
    op_mode = args.mode if args.mode else config.get_operation_mode()

    # 如果命令行指定了--mode，临时覆盖
    if args.mode:
        config.config['operation_mode'] = args.mode

    print(f"轨道模式 : {mode}")
    print(f"操作模式 : {op_mode.upper()} ", end='')
    if op_mode == 'debug':
        print("(仅打印，不写入DB)")
    else:
        out_cfg = config.get_output_config()
        print(f"→ 写入 DB{out_cfg.get('db_number', 30)}")

    if args.once or not args.monitor:
        # 单次模式
        s7_comm = EdgeS7Comm(
            ip_address=plc.get('ip', '191.166.13.10'),
            rack=plc.get('rack', 0),
            slot=plc.get('slot', 1)
        )
        if not s7_comm.connect():
            print("PLC连接失败")
            sys.exit(1)

        edge = EdgeS7Communicator(s7_comm)
        edge_walk = EdgeS7Walk(edge, config)
        walk_locate = WalkLocate(config)

        result = walk_main(edge_walk, walk_locate)
        print_result(result)
        s7_comm.disconnect()

    if args.monitor:
        # 监控模式
        log_dir = os.path.join(os.path.dirname(config_path), 'logs')
        log_writer = LogWriter(log_dir)
        log_writer.write(f"[启动] 行走机构定位监控 v2, 轨道模式: {mode}")

        s7_comm = EdgeS7Comm(
            ip_address=plc.get('ip', '191.166.13.10'),
            rack=plc.get('rack', 0),
            slot=plc.get('slot', 1)
        )
        if not s7_comm.connect():
            log_writer.write("[错误] PLC连接失败")
            sys.exit(1)

        log_writer.write("[连接] PLC连接成功")
        try:
            edge = EdgeS7Communicator(s7_comm)
            edge_walk = EdgeS7Walk(edge, config)
            walk_locate = WalkLocate(config)
            run_monitor(edge_walk, walk_locate, log_writer, args.interval)
        except Exception as e:
            log_writer.write(f"[错误] {str(e)}")
        finally:
            s7_comm.disconnect()
            log_writer.write("[连接] PLC已断开")

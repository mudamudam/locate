#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 伸缩机构通信模块
使用 S7_edge_communication.py 的基础接口
"""
import json
import os
import sys

# 获取父目录路径
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
comm_dir = os.path.join(project_root, 'Communication')
sys.path.insert(0, comm_dir)

try:
    from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    sys.exit(1)


class RotateConfig:
    """伸缩机构配置类"""

    def __init__(self, config_path):
        self.config_path = config_path
        self.config = self.load_config()

    def load_config(self):
        if os.path.exists(self.config_path):
            with open(self.config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        raise FileNotFoundError(f"Config file not found: {self.config_path}")

    def get_plc_config(self):
        return self.config.get('plc', {})

    def get_rotate_address(self):
        return self.config.get('rotate', {})

    def get_calculation_config(self):
        return self.config.get('calculation', {})


class EdgeS7Rotate:
    """S7 伸缩机构通信类"""

    def __init__(self, edge_comm: EdgeS7Communicator, config: RotateConfig, db_number: int = 20):
        self.edge = edge_comm
        self.config = config
        self.db_number = db_number

    def read_rotate_abs(self) -> int:
        """读取伸缩绝对值编码器"""
        addr = self.config.get_rotate_address()
        byte_addr = addr.get('abs', 4)
        return self.edge.client.read_db_dword(self.db_number, byte_addr)

    def read_rotate_extend(self) -> bool:
        """读取伸缩伸出信号"""
        addr = self.config.get_rotate_address()
        byte_addr = addr.get('extend_signal', {}).get('byte', 18)
        bit_addr = addr.get('extend_signal', {}).get('bit', 0)
        return self.edge.client.read_db_bit(self.db_number, byte_addr, bit_addr)

    def read_rotate_retract(self) -> bool:
        """读取伸缩缩回信号"""
        addr = self.config.get_rotate_address()
        byte_addr = addr.get('retract_signal', {}).get('byte', 18)
        bit_addr = addr.get('retract_signal', {}).get('bit', 1)
        return self.edge.client.read_db_bit(self.db_number, byte_addr, bit_addr)

    def read_rotate_signal(self) -> int:
        """读取伸缩到位信号"""
        extend = self.read_rotate_extend()
        retract = self.read_rotate_retract()
        return 1 if (extend == 1 or retract == 1) else 0

    def read_all(self):
        """读取所有伸缩数据"""
        return (self.read_rotate_abs(), self.read_rotate_signal())


class RotateLocate:
    """伸缩机构定位计算类"""

    def __init__(self, config: RotateConfig):
        self.config = config
        calc = config.get_calculation_config()

        self.single_rotate = calc.get('single_rotate', 4096)
        self.lead = calc.get('lead', 1.81)
        self.range_offset = calc.get('range_offset', 0)
        self.range_0_abs = calc.get('range_0_abs', 329047)

    def save_base_range(self, range_0_abs):
        """保存基准幅度"""
        self.range_0_abs = range_0_abs

    def calculate_range(self, rotate_abs: int):
        """计算伸缩距离"""
        return ((self.range_0_abs - rotate_abs) / self.single_rotate ) * self.lead + self.range_offset


def rotate_main(edge_rotate: EdgeS7Rotate, rotate_locate: RotateLocate):
    """伸缩机构主逻辑"""
    rotate_abs, rotate_signal = edge_rotate.read_all()

    range_val = rotate_locate.calculate_range(rotate_abs)
    return range_val


# ==================== 测试代码 ====================

if __name__ == "__main__":
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(config_dir, 's7_rotate_config.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = RotateConfig(config_path)
    plc = config.get_plc_config()
    db_num = config.config.get('db_number', 20)

    s7_comm = EdgeS7Comm(ip_address=plc.get('ip', '191.166.11.10'),
                         rack=plc.get('rack', 0), slot=plc.get('slot', 1))

    if s7_comm.connect():
        print("Connected!")
        edge = EdgeS7Communicator(s7_comm)
        edge_rotate = EdgeS7Rotate(edge, config, db_number=db_num)
        rotate_locate = RotateLocate(config)

        print("\n=== Rotate Data ===")
        data = edge_rotate.read_all()
        print(f"rotate_abs: {data[0]}")
        print(f"rotate_signal: {data[1]}")

        print("\n=== Range Calculation ===")
        range_val = rotate_main(edge_rotate, rotate_locate)
        print(f"range: {range_val}")

        s7_comm.disconnect()
    else:
        print("Connection failed")
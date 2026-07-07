#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 俯仰机构通信模块
使用 S7_edge_communication.py 的基础接口
"""
import json
import os
import sys

# 获取父目录路径
current_dir = os.path.dirname(os.path.abspath(__file__))
# 从 Lufting 目录向上一级是 S7-locate，再向上一级是 locate
project_root = os.path.dirname(os.path.dirname(os.path.dirname(current_dir)))
comm_dir = os.path.join(project_root, 'Communication')
sys.path.insert(0, comm_dir)

try:
    from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    sys.exit(1)


class LuftConfig:
    """俯仰机构配置类"""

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

    def get_luft_address(self):
        return self.config.get('luft', {})

    def get_calculation_config(self):
        return self.config.get('calculation', {})


class EdgeS7Luft:
    """S7 俯仰机构通信类"""

    def __init__(self, edge_comm: EdgeS7Communicator, config: LuftConfig, db_number: int = 20):
        self.edge = edge_comm
        self.config = config
        self.db_number = db_number

    def read_luft_abs(self) -> int:
        """读取俯仰绝对值编码器"""
        addr = self.config.get_luft_address()
        byte_addr = addr.get('abs', 8)
        result = self.edge.client.read_db_dword(self.db_number, byte_addr)
        if result is None:
            return 0
        return result

    def read_luft_up(self) -> bool:
        """读取俯仰上升信号"""
        addr = self.config.get_luft_address()
        byte_addr = addr.get('up_signal', {}).get('byte', 18)
        bit_addr = addr.get('up_signal', {}).get('bit', 2)
        return self.edge.client.read_db_bit(self.db_number, byte_addr, bit_addr)

    def read_luft_down(self) -> bool:
        """读取俯仰下降信号"""
        addr = self.config.get_luft_address()
        byte_addr = addr.get('down_signal', {}).get('byte', 18)
        bit_addr = addr.get('down_signal', {}).get('bit', 3)
        return self.edge.client.read_db_bit(self.db_number, byte_addr, bit_addr)

    def read_luft_signal(self) -> int:
        """读取俯仰到位信号"""
        up = self.read_luft_up()
        down = self.read_luft_down()
        return 1 if (up == 1 or down == 1) else 0

    def read_all(self):
        """读取所有俯仰数据"""
        return (self.read_luft_abs(), self.read_luft_signal())


class LuftLocate:
    """俯仰机构定位计算类"""

    def __init__(self, config: LuftConfig):
        self.config = config
        calc = config.get_calculation_config()

        self.single_luft = calc.get('single_luft', 4096)
        self.height_offset = calc.get('height_offset', 0)
        self.d_hook = calc.get('d_hook', 0.008)

        self.height_0_abs = None

    def save_base_height(self, height_0_abs):
        """保存基准高度"""
        self.height_0_abs = height_0_abs

    def calculate_height(self, luft_abs: int):
        """计算高度"""
        if self.height_0_abs is None:
            return None
        return (luft_abs - self.height_0_abs) / self.single_luft * self.d_hook * 360 + self.height_offset


def luft_main(edge_luft: EdgeS7Luft, luft_locate: LuftLocate):
    """俯仰机构主逻辑"""
    luft_abs, luft_signal = edge_luft.read_all()

    if luft_signal == 1 and luft_locate.height_0_abs is None:
        luft_locate.save_base_height(luft_abs)

    height = luft_locate.calculate_height(luft_abs)
    return height


# ==================== 测试代码 ====================

if __name__ == "__main__":
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(config_dir, 's7_luft_config.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = LuftConfig(config_path)
    plc = config.get_plc_config()
    db_num = config.config.get('db_number', 20)

    s7_comm = EdgeS7Comm(ip_address=plc.get('ip', '191.166.11.10'),
                         rack=plc.get('rack', 0), slot=plc.get('slot', 1))

    if s7_comm.connect():
        print("Connected!")
        edge = EdgeS7Communicator(s7_comm)
        edge_luft = EdgeS7Luft(edge, config, db_number=db_num)

        print("\n=== Luft Data ===")
        data = edge_luft.read_all()
        print(f"luft_abs: {data[0]}")
        print(f"luft_signal: {data[1]}")

        s7_comm.disconnect()
    else:
        print("Connection failed")
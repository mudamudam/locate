#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 行走机构通信模块 - RFID版本
支持RFID磁钉校准功能
公式：distance = (abs - abs0) / 8192 * pi * d_wheel + rfid_distance
"""
import json
import os
import sys
import math
import time

# 获取父目录路径 (Walking -> S7-locate -> locate)
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
comm_dir = os.path.join(project_root, 'Communication')
sys.path.insert(0, comm_dir)

try:
    from S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    sys.exit(1)


class WalkConfig:
    """行走机构配置类"""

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

    def get_walk_address(self):
        return self.config.get('walk', {})

    def get_rfid_config(self):
        return self.config.get('rfid', {})

    def get_calculation_config(self):
        return self.config.get('calculation', {})


class EdgeS7Walk:
    """S7 行走机构通信类"""

    def __init__(self, edge_comm: EdgeS7Communicator, config: WalkConfig, db_number: int = 20):
        self.edge = edge_comm
        self.config = config
        self.db_number = db_number

        # 获取RFID配置
        rfid_cfg = config.get_rfid_config()
        self.rfid_db_number = rfid_cfg.get('db_number', 27)
        self.rfid_byte_addr = rfid_cfg.get('byte_addr', 8)
        self.rfid_mapping = rfid_cfg.get('mapping', {})

    def read_walk_abs(self) -> int:
        """读取行走绝对值编码器"""
        addr = self.config.get_walk_address()
        byte_addr = addr.get('abs', 114)
        return self.edge.client.read_db_dword(self.db_number, byte_addr)

    def read_rfid(self) -> int:
        """读取RFID磁钉值"""
        return self.edge.client.read_db_int(self.rfid_db_number, self.rfid_byte_addr)

    def read_all(self):
        """读取绝对值编码器和RFID"""
        walk_abs = self.read_walk_abs()
        rfid_value = self.read_rfid()
        return walk_abs, rfid_value


class WalkLocate:
    """行走机构定位计算类 - RFID版本
    公式：distance = (abs - abs0) / 8192 * pi * d_wheel + rfid_distance

    RFID值对应：
    1->2.25, 2->4.66, 3->7.05, 4->9.45, 5->11.87, 6->14.25, 7->16.58, 8->19.02

    逻辑：
    1. 实时监测DB27.8的RFID值
    2. 当RFID值不为0时，设置abs0=abs，并将RFID对应的距离值加到公式中
    3. 1秒内不重复触发abs0=abs
    """

    def __init__(self, config: WalkConfig):
        self.config = config
        calc = config.get_calculation_config()

        # 绝对值编码器一圈脉冲数
        self.single_walk = calc.get('single_walk', 8192)
        # 行走轮直径(米)
        self.d_wheel = calc.get('d_wheel', 0.55)
        # 起始零点值（最右侧起点）
        self.abs0 = calc.get('abs0', 10958)
        # 总长度（米）
        self.total_length = calc.get('total_length', 20)
        # 角度参数
        self.angle_max = calc.get('angle_max', 104)
        self.angle_min = calc.get('angle_min', 57)

        # RFID配置
        rfid_cfg = config.get_rfid_config()
        self.rfid_mapping = rfid_cfg.get('mapping', {})

        # RFID状态
        self.last_rfid_value = 0       # 上一次RFID值(非0)
        self.last_abs0_abs = 0          # 上一次触发abs0赋值时的abs值
        self.last_abs0_time = 0         # 上一次触发abs0赋值的时间戳
        self.current_rfid_distance = 0.0  # 当前RFID对应的距离（保持直到检测到新磁钉）

    def calculate_distance(self, walk_abs: int, rfid_value: int = 0) -> float:
        """
        计算行走距离
        公式：distance = (abs - abs0) / single_walk * pi * d_wheel + rfid_distance

        防御机制：确保abs0和rfid_distance同时更新
        """
        # 如果检测到RFID值（不为0）
        if rfid_value != 0:
            current_time = time.time()
            time_since_last = current_time - self.last_abs0_time

            # 首次检测到RFID 或者 检测到新的RFID值（去掉1秒限制，只要值变化就更新）
            if self.last_rfid_value == 0 or rfid_value != self.last_rfid_value:
                # 防御机制：先获取rfid_distance备用
                rfid_key = str(rfid_value)
                new_rfid_distance = self.rfid_mapping.get(rfid_key, 0.0)

                # 同时更新abs0和rfid_distance（原子操作，不可分割）
                self.abs0 = walk_abs
                self.last_rfid_value = rfid_value
                self.last_abs0_abs = walk_abs
                self.last_abs0_time = current_time
                self.current_rfid_distance = new_rfid_distance

                # 检测到磁钉时，距离直接等于rfid_distance（因为那正是磁钉的位置）
                return self.current_rfid_distance

        # 计算基础距离：(abs - abs0) / 8192 * pi * d_wheel
        rotations = (walk_abs - self.abs0) / self.single_walk
        base_distance = rotations * math.pi * self.d_wheel

        # 加上RFID距离（使用保存的值）
        distance = base_distance + self.current_rfid_distance

        return distance

    def calculate_angle(self, distance: float) -> float:
        """
        计算角度
        公式：angle = -((distance / total_length) * angle_max - angle_min)
        参数:
            distance: 当前行走距离
        返回:
            角度（度）
        """
        if self.total_length == 0:
            return 0.0
        angle = -((distance / self.total_length) * self.angle_max - self.angle_min)
        return angle


def walk_main(edge_walk: EdgeS7Walk, walk_locate: WalkLocate):
    """行走机构主逻辑"""
    walk_abs, rfid_value = edge_walk.read_all()

    # 计算当前距离（传入rfid_value用于校准）
    distance = walk_locate.calculate_distance(walk_abs, rfid_value)
    return distance


# ==================== 测试代码 ====================

if __name__ == "__main__":
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(config_dir, 's7_walk_config.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        sys.exit(1)

    config = WalkConfig(config_path)
    plc = config.get_plc_config()
    db_num = config.config.get('db_number', 20)

    s7_comm = EdgeS7Comm(ip_address=plc.get('ip', '191.166.11.10'),
                         rack=plc.get('rack', 0), slot=plc.get('slot', 1))

    if s7_comm.connect():
        print("Connected!")
        edge = EdgeS7Communicator(s7_comm)
        edge_walk = EdgeS7Walk(edge, config, db_number=db_num)
        walk_locate = WalkLocate(config)

        print("\n=== Walk Data ===")
        walk_abs, rfid_value = edge_walk.read_all()
        print(f"walk_abs: {walk_abs}")
        print(f"rfid_value: {rfid_value}")

        # 计算距离
        distance = walk_locate.calculate_distance(walk_abs, rfid_value)
        print(f"distance: {distance:.4f} m")

        # 计算角度
        angle = walk_locate.calculate_angle(distance)
        print(f"angle: {angle:.2f} deg")

        s7_comm.disconnect()
    else:
        print("Connection failed")
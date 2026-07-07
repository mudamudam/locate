#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 俯仰机构 - 倾角仪通信模块
使用倾角仪数据进行角度计算
读取地址: DB27.DI0 (X轴), DB27.DI2 (Y轴)
"""
import json
import logging
import os
import sys

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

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


class RotateSensorConfig:
    """俯仰机构（倾角仪）配置类"""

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

    def get_sensor_address(self):
        return self.config.get('sensor', {})

    def get_calculation_config(self):
        return self.config.get('calculation', {})


class EdgeS7RotateSensor:
    """S7 俯仰机构（倾角仪）通信类"""

    def __init__(self, edge_comm: EdgeS7Communicator, config: RotateSensorConfig):
        self.edge = edge_comm
        self.config = config
        self.db_number = config.config.get('db_number', 27)

    def read_inclinometer_x(self) -> int:
        """读取倾角仪X轴数据 (DB27.DI0)"""
        addr = self.config.get_sensor_address()
        byte_addr = addr.get('inclinometer_x', 0)
        result = self.edge.client.read_db_int(self.db_number, byte_addr)
        if result is None:
            return 0  # 返回0而不是None，避免计算错误
        return result

    def read_inclinometer_y(self) -> int:
        """读取倾角仪Y轴数据 (DB27.DI2)"""
        addr = self.config.get_sensor_address()
        byte_addr = addr.get('inclinometer_y', 2)
        result = self.edge.client.read_db_int(self.db_number, byte_addr)
        if result is None:
            return 0
        return result

    def read_all(self):
        """读取所有倾角仪数据"""
        return (self.read_inclinometer_x(), self.read_inclinometer_y())


class RotateLocateSensor:
    """俯仰机构（倾角仪）定位计算类"""

    def __init__(self, config: RotateSensorConfig):
        self.config = config
        calc = config.get_calculation_config()

        self.angle_offset = calc.get('angle_offset', 0)

    def calculate_angle(self, n: int) -> float:
        """
        计算角度
        公式: angle = (n - 20000) / 100 + angle_offset
        """
        if n is None:
            return None
        angle = n * (-0.011) + self.angle_offset
        return angle


def rotate_sensor_main(edge_rotate: EdgeS7RotateSensor, rotate_locate: RotateLocateSensor):
    """俯仰机构（倾角仪）主逻辑"""
    n_x, n_y = edge_rotate.read_all()
    angle_abs = rotate_locate.calculate_angle(n_x)

    # 输出日志
    logger.info(f"倾角仪原始数据 - X轴: {n_x}, Y轴: {n_y}")
    logger.info(f"计算后角度: {angle_abs}°")

    return angle_abs


# ==================== 测试代码 ====================

if __name__ == "__main__":
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(config_dir, 's7_lufting_sensor_config.json')

    if not os.path.exists(config_path):
        print(f"Config not found: {config_path}")
        config_data = {
            "plc": {"ip": "191.166.13.10", "rack": 0, "slot": 1},
            "sensor": {"inclinometer_x": 200, "inclinometer_y": 202},
            "calculation": {"angle_offset": 0}
        }
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config_data, f, indent=4, ensure_ascii=False)
        print(f"Created default config: {config_path}")

    config = RotateSensorConfig(config_path)
    plc = config.get_plc_config()
    db_num = config.config.get('db_number', 27)

    s7_comm = EdgeS7Comm(ip_address=plc.get('ip', '191.166.11.10'),
                         rack=plc.get('rack', 0), slot=plc.get('slot', 1))

    if s7_comm.connect():
        logger.info("PLC连接成功")
        edge = EdgeS7Communicator(s7_comm)
        edge_rotate = EdgeS7RotateSensor(edge, config)

        # 读取倾角仪数据
        n_x, n_y = edge_rotate.read_all()
        logger.info(f"倾角仪原始数据 - X轴: {n_x}, Y轴: {n_y}")

        # 计算角度
        rotate_locate = RotateLocateSensor(config)
        angle = rotate_locate.calculate_angle(n_x)
        logger.info(f"计算后角度: {angle}°")

        print(f"\n=== 倾角仪数据 ===")
        print(f"X轴原始值: {n_x}")
        print(f"Y轴原始值: {n_y}")
        print(f"计算角度: {angle}°")

        s7_comm.disconnect()
    else:
        logger.error("PLC连接失败")
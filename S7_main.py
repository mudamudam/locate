#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 四机构整合定位主程序
整合俯仰、伸缩、倾角仪、行走四个机构的计算和通信
"""
import json
import logging
from logging.handlers import TimedRotatingFileHandler
import os
import sys
import gc
import time
import importlib.util

# 配置日志
loglevel = logging.INFO

# 创建logs文件夹
current_dir = os.path.dirname(os.path.abspath(__file__))
logs_dir = os.path.join(current_dir, 'logs')
try:
    os.makedirs(logs_dir, exist_ok=True)
except Exception as e:
    # 使用 /tmp 作为备用
    logs_dir = '/tmp/s7_logs'
    os.makedirs(logs_dir, exist_ok=True)

# 立即输出诊断信息
print(f"Current dir: {current_dir}")
print(f"Logs dir: {logs_dir}")

# 配置日志文件 - 带时间戳，10分钟滚动一次
log_file = os.path.join(logs_dir, 's7_main.log')
file_handler = TimedRotatingFileHandler(
    log_file,
    when='M',       # 按分钟滚动
    interval=10,     # 10分钟
    backupCount=10,   # 最多保留10个文件
    encoding='utf-8'
)
file_handler.setLevel(loglevel)
file_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
file_handler.setFormatter(file_formatter)

# 配置控制台输出
console_handler = logging.StreamHandler()
console_handler.setLevel(loglevel)
console_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
console_handler.setFormatter(console_formatter)

# 使用root logger
logger = logging.getLogger()
logger.setLevel(loglevel)
logger.addHandler(file_handler)
logger.addHandler(console_handler)

# 添加路径
current_dir = os.path.dirname(os.path.abspath(__file__))
comm_dir = os.path.join(current_dir, 'Communication')
sys.path.insert(0, comm_dir)
sys.path.insert(0, current_dir)

# 存储路径供子模块使用
import sys
sys.S7_LOCATE_DIR = current_dir
sys.S7_COMM_DIR = comm_dir

try:
    from Communication.S7_edge_communication import EdgeS7Comm, EdgeS7Communicator
except ImportError as e:
    print(f"Import error: {e}")
    sys.exit(1)

# 静态导入四个子模块
try:
    from Lufting import edge_s7_lufting_sensor as LuftSensor
    from Lufting import edge_s7_lufting as Luft
    from Rotating import edge_s7_rotating as Rotate
    from Walking import edge_s7_walking as Walk
except Exception as e:
    print(f"Module import error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

LuftSensorConfig = LuftSensor.RotateSensorConfig
EdgeS7LuftSensor = LuftSensor.EdgeS7RotateSensor
LuftSensorLocate = LuftSensor.RotateLocateSensor

LuftConfig = Luft.LuftConfig
EdgeS7Luft = Luft.EdgeS7Luft
LuftLocate = Luft.LuftLocate

RotateConfig = Rotate.RotateConfig
EdgeS7Rotate = Rotate.EdgeS7Rotate
RotateLocate = Rotate.RotateLocate

WalkConfig = Walk.WalkConfig
EdgeS7Walk = Walk.EdgeS7Walk
WalkLocate = Walk.WalkLocate


class ConfigManager:
    """配置管理器"""

    def __init__(self, config_dir):
        self.config_dir = config_dir

        # 俯仰机构配置（Lufting目录）
        luft_config_path = os.path.join(config_dir, 'Lufting', 's7_luft_config.json')
        self.luft_config = LuftConfig(luft_config_path)

        # 倾角仪配置（Lufting目录）
        luft_sensor_config_path = os.path.join(config_dir, 'Lufting', 's7_lufting_sensor_config.json')
        self.luft_sensor_config = LuftSensorConfig(luft_sensor_config_path)

        # 伸缩机构配置（Rotating目录）
        rotate_config_path = os.path.join(config_dir, 'Rotating', 's7_rotate_config.json')
        self.rotate_config = RotateConfig(rotate_config_path)

        # 行走机构配置（Walking目录）
        walk_config_path = os.path.join(config_dir, 'Walking', 's7_walk_config.json')
        self.walk_config = WalkConfig(walk_config_path)

        # 输出配置
        output_config_path = os.path.join(config_dir, 's7_output_config.json')
        with open(output_config_path, 'r', encoding='utf-8') as f:
            self.output_config = json.load(f)

    def get_plc_config(self):
        """获取PLC配置"""
        return self.luft_config.get_plc_config()

    def get_output_config(self):
        """获取输出配置"""
        return self.output_config


class S7LocateMain:
    """S7 四机构整合定位主类"""

    def __init__(self, config_manager: ConfigManager):
        self.cfg_mgr = config_manager

        # 获取输出配置（软编码）
        output_cfg = config_manager.get_output_config()
        self.output_cfg = output_cfg.get('output', {})
        self.db_number = self.output_cfg.get('db_number', 20)

        # 创建通信类
        plc = config_manager.get_plc_config()
        self.s7_comm = EdgeS7Comm(
            ip_address=plc.get('ip', ''),
            rack=plc.get('rack', 0),
            slot=plc.get('slot', 1)
        )
        self.edge = EdgeS7Communicator(self.s7_comm)

        # 创建四个机构的通信和计算类
        # 从配置文件读取DB号
        luft_db = config_manager.luft_config.config.get('db_number', 20)
        rotate_db = config_manager.rotate_config.config.get('db_number', 20)
        walk_db = config_manager.walk_config.config.get('db_number', 20)
        luft_sensor_db = config_manager.luft_sensor_config.config.get('db_number', 27)

        # 俯仰机构
        self.edge_luft = EdgeS7Luft(self.edge, config_manager.luft_config, db_number=luft_db)
        self.luft_locate = LuftLocate(config_manager.luft_config)

        # 倾角仪
        self.edge_luft_sensor = EdgeS7LuftSensor(self.edge, config_manager.luft_sensor_config)
        self.luft_sensor_locate = LuftSensorLocate(config_manager.luft_sensor_config)

        # 伸缩机构
        self.edge_rotate = EdgeS7Rotate(self.edge, config_manager.rotate_config, db_number=rotate_db)
        self.rotate_locate = RotateLocate(config_manager.rotate_config)

        # 行走机构
        self.edge_walk = EdgeS7Walk(self.edge, config_manager.walk_config, db_number=walk_db)
        self.walk_locate = WalkLocate(config_manager.walk_config)

        # 状态记录
        self.loop_count = 0

    def connect(self):
        """连接PLC"""
        return self.s7_comm.connect()

    def disconnect(self):
        """断开PLC连接"""
        self.s7_comm.disconnect()

    def run_once(self):
        """执行一次采集-计算-写入"""
        logger.info("========== 开始采集 ==========")

        # ========== 1. 读取数据 ==========
        # 俯仰机构
        try:
            luft_abs, luft_signal = self.edge_luft.read_all()
            logger.info(f"俯仰机构 - 原始值: {luft_abs}, 信号: {luft_signal}")
        except Exception as e:
            logger.error(f"俯仰机构读取失败: {e}")
            luft_abs, luft_signal = 0, 0

        # 倾角仪
        try:
            n_x, n_y = self.edge_luft_sensor.read_all()
            logger.info(f"倾角仪 - X轴: {n_x}, Y轴: {n_y}")
        except Exception as e:
            logger.error(f"倾角仪读取失败: {e}")
            n_x, n_y = 0, 0

        # 伸缩机构
        try:
            rotate_abs, rotate_signal = self.edge_rotate.read_all()
            logger.info(f"伸缩机构 - 原始值: {rotate_abs}, 信号: {rotate_signal}")
        except Exception as e:
            logger.error(f"伸缩机构读取失败: {e}")
            rotate_abs, rotate_signal = 0, 0

        # 行走机构
        try:
            walk_abs, rfid_value = self.edge_walk.read_all()
            logger.info(f"行走机构 - 编码器: {walk_abs}, RFID: {rfid_value}")
        except Exception as e:
            logger.error(f"行走机构读取失败: {e}")
            walk_abs, rfid_value = 0, 0

        # ========== 2. 计算 ==========
        # 倾角仪 - 计算角度
        angle_extend = self.luft_sensor_locate.calculate_angle(n_x)
        logger.info(f"倾角仪 - 计算角度: {angle_extend}")

        # 伸缩 - 计算幅度
        if rotate_signal == 1 and self.rotate_locate.range_0_abs is None:
            self.rotate_locate.save_base_range(rotate_abs)
            logger.info(f"伸缩机构 - 记录基准幅度: {rotate_abs}")
        extend_range = self.rotate_locate.calculate_range(rotate_abs)
        logger.info(f"伸缩机构 - 计算幅度: {extend_range}")

        # 行走 - 计算距离
        distance = self.walk_locate.calculate_distance(walk_abs, rfid_value)
        logger.info(f"行走机构 - 计算距离: {distance}")

        # 行走 - 计算角度
        if distance is not None:
            angle = self.walk_locate.calculate_angle(distance)
            logger.info(f"行走机构 - 计算角度: {angle}")

        # ========== 3. 写入 ==========
        # 获取输出地址配置
        output_cfg = self.output_cfg
        walk_addr = output_cfg.get('walk_angle', 138)
        extend_addr = output_cfg.get('extend_distance', 140)
        tilt_addr = output_cfg.get('tilt_angle', 142)

        logger.info("========== 开始写入 ==========")
        # 行走角度 -> DB20.DBW138
        if angle is not None and angle != 0:
            write_val = int(angle)  # Int有符号整数，直接取整
            try:
                self.s7_comm.write_db_int(self.db_number, walk_addr, write_val)
                logger.info(f"写入行走角度 -> DB20.DBW{walk_addr}: {write_val}")
            except Exception as e:
                logger.error(f"写入行走角度失败: {e}")
        else:
            logger.info(f"行走角度为0，跳过写入")

        # 伸缩距离 -> DB20.DBW140
        if extend_range is not None and extend_range != 0:
            write_val = int(extend_range)  # Int有符号整数，直接取整
            try:
                self.s7_comm.write_db_int(self.db_number, extend_addr, write_val)
                logger.info(f"写入伸缩距离 -> DB20.DBW{extend_addr}: {write_val}")
            except Exception as e:
                logger.error(f"写入伸缩幅度失败: {e}")
        else:
            logger.info(f"伸缩幅度为0，跳过写入")

        # 倾角仪角度 -> DB20.DBD142
        if angle_extend is not None and angle_extend != 0:
            write_val = int(angle_extend)
            try:
                self.s7_comm.write_db_int(self.db_number, tilt_addr, write_val)
                logger.info(f"写入倾角仪角度 -> DB20.DBW{tilt_addr}: {write_val}")
            except Exception as e:
                logger.error(f"写入倾角仪角度失败: {e}")
        else:
            logger.info(f"倾角仪角度为0，跳过写入")

        logger.info("========== 完成 ==========")

        return {
            'extend_range': extend_range,
            'angle_extend': angle_extend,
            'distance': distance
        }

    def run_loop(self, interval=0.05):
        """主循环"""
        print("Starting main loop...")
        print(f"DB Number: {self.db_number}")
        print(f"Output addresses:")
        print(f"  - DB20.DBW{self.output_cfg.get('walk_angle', 138)}: 行走距离")
        print(f"  - DB20.DBW{self.output_cfg.get('extend_distance', 140)}: 伸缩距离")
        print(f"  - DB20.DBW{self.output_cfg.get('tilt_angle', 142)}: 倾角仪角度")

        while True:
            loop_start = time.time()

            try:
                result = self.run_once()
                self.loop_count += 1

                # 定期垃圾回收
                if self.loop_count >= 1000:
                    gc.collect()
                    self.loop_count = 0

                # 延时控制
                elapsed = time.time() - loop_start
                sleep_time = interval - elapsed
                if sleep_time > 0:
                    time.sleep(sleep_time)
                else:
                    time.sleep(0.005)

            except Exception as e:
                print(f"Loop Error: {e}")
                self.disconnect()
                time.sleep(1)
                self.connect()


def check_connection(s7_comm):
    """检查连接"""
    if s7_comm.connect():
        return True
    print("Connection failed, retrying...")
    return False


# ==================== 主程序入口 ====================

if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))

    try:
        # 加载配置
        config_mgr = ConfigManager(script_dir)

        # 创建主类
        main = S7LocateMain(config_mgr)

        # 连接PLC
        print(f"Connecting to PLC...")
        if check_connection(main.s7_comm):
            print("Connected!")

            try:
                # 执行主循环
                main.run_loop(interval=0.05)

            except KeyboardInterrupt:
                print("\nStopping...")

            finally:
                main.disconnect()
                print("Disconnected")
        else:
            print("Connection failed")

    except Exception as e:
        print(f"System Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 通信模块 - 支持 DB块、I区、Q区、M区的读写
基于 python3 snap7 库实现 (Linux 版本, Python 3.8)
"""
import json
import os
import struct
import threading
from typing import Union, List, Tuple, Optional
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

# snap7 类型定义 - 使用兼容的方式
try:
    import snap7
    from snap7 import types as snap7_types
    SNMP7_AVAILABLE = True
except ImportError:
    SNMP7_AVAILABLE = False
    snap7 = None
    snap7_types = None
    print("Warning: snap7 library not available.")


def get_bool(data: bytes, byte_index: int, bit_index: int) -> bool:
    """从字节数据中读取布尔值"""
    return (data[byte_index] & (1 << bit_index)) != 0


def set_bool(data: bytearray, byte_index: int, bit_index: int, value: bool):
    """设置字节数据中的布尔值"""
    if value:
        data[byte_index] |= (1 << bit_index)
    else:
        data[byte_index] &= ~(1 << bit_index)


def get_int(data: bytes, byte_index: int) -> int:
    """读取16位整数 (大端序 - S7标准)"""
    return struct.unpack('>h', data[byte_index:byte_index+2])[0]


def set_int(data: bytearray, byte_index: int, value: int):
    """写入16位整数 (大端序 - S7标准)"""
    struct.pack_into('>h', data, byte_index, value)


def get_word(data: bytes, byte_index: int) -> int:
    """读取16位无符号整数 (大端序 - S7标准)"""
    return struct.unpack('>H', data[byte_index:byte_index+2])[0]


def set_word(data: bytearray, byte_index: int, value: int):
    """写入16位无符号整数 (大端序 - S7标准)"""
    struct.pack_into('>H', data, byte_index, value & 0xFFFF)


def get_dint(data: bytes, byte_index: int) -> int:
    """读取32位整数 (大端序 - S7标准)"""
    return struct.unpack('>i', data[byte_index:byte_index+4])[0]


def set_dint(data: bytearray, byte_index: int, value: int):
    """写入32位整数 (大端序 - S7标准)"""
    struct.pack_into('>i', data, byte_index, value)


def get_real(data: bytes, byte_index: int) -> float:
    """读取32位浮点数 (大端序 - S7标准)"""
    return struct.unpack('>f', data[byte_index:byte_index+4])[0]


def set_real(data: bytearray, byte_index: int, value: float):
    """写入32位浮点数 (大端序 - S7标准)"""
    struct.pack_into('>f', data, byte_index, value)


def get_dword(data: bytes, byte_index: int) -> int:
    """读取32位无符号整数 (大端序 - S7标准)"""
    return struct.unpack('>I', data[byte_index:byte_index+4])[0]


def set_dword(data: bytearray, byte_index: int, value: int):
    """写入32位无符号整数 (大端序 - S7标准)"""
    struct.pack_into('>I', data, byte_index, value & 0xFFFFFFFF)


class ConfigLoader:
    """配置加载器"""
    _instance = None

    @classmethod
    def get_instance(cls, config_file):
        if cls._instance is None:
            cls._instance = cls(config_file)
        return cls._instance

    def __init__(self, config_file):
        self.config = self.load_config(config_file)

    def load_config(self, config_file):
        if os.path.exists(config_file):
            with open(config_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        base_path = os.path.dirname(os.path.dirname(__file__))
        config_path = os.path.join(base_path, config_file)
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        raise FileNotFoundError(f"Config file {config_file} not found.")


class EdgeS7Comm:
    """西门子 S7 通信客户端"""

    # Shared thread pool for timed operations
    _executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix='s7io')

    def __init__(self, ip_address: str, rack: int = 0, slot: int = 1, timeout: int = 5):
        if not SNMP7_AVAILABLE:
            raise ImportError("snap7 library is not available. Please install python-snap7.")

        self.ip_address = ip_address
        self.rack = rack
        self.slot = slot
        self.timeout = timeout
        self.client = None
        self._is_connected = False
        self.lock = threading.Lock()

    def connect(self) -> bool:
        with self.lock:
            if self._is_connected and self.client:
                return True

            try:
                if self.client:
                    try:
                        self.client.disconnect()
                    except Exception:
                        pass
                    try:
                        self.client.destroy()
                    except Exception:
                        pass

                self.client = snap7.client.Client()
                self.client.set_connection_params(self.ip_address, self.rack, self.slot)
                # Set timeout params on the snap7 client (milliseconds)
                try:
                    self.client.set_param(snap7.types.Params.PingTimeout, max(5000, self.timeout * 1000))
                    self.client.set_param(snap7.types.Params.SendTimeout, max(2000, self.timeout * 1000))
                    self.client.set_param(snap7.types.Params.RecvTimeout, max(2000, self.timeout * 1000))
                except Exception:
                    pass  # some snap7 versions may not support these params
                self.client.connect(self.ip_address, self.rack, self.slot)
                self._is_connected = True
                print(f"[S7] Connected to {self.ip_address} (Rack:{self.rack}, Slot:{self.slot})")
                return True
            except Exception as e:
                print(f"[S7] Connection failed: {e}")
                self.client = None
                self._is_connected = False
                return False

    def disconnect(self):
        with self.lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
                try:
                    self.client.destroy()
                except Exception:
                    pass
            self.client = None
            self._is_connected = False
            print("[S7] Disconnected")

    def is_connected(self) -> bool:
        if not self._is_connected or self.client is None:
            return False
        try:
            return self.client.get_connected()
        except Exception:
            return False

    def _check_connection(self) -> bool:
        if not self.is_connected():
            return self.connect()
        return True

    def read_area(self, area: str, db_number: int, start: int, size: int) -> Optional[bytes]:
        if not self._check_connection():
            return None

        area_map = {
            'DB': snap7_types.Areas.DB,
            'I': snap7_types.Areas.PE,
            'Q': snap7_types.Areas.PA,
            'M': snap7_types.Areas.MK,
            'PE': snap7_types.Areas.PE,
            'PA': snap7_types.Areas.PA,
            'MK': snap7_types.Areas.MK,
            'CT': snap7_types.Areas.CT,
            'TM': snap7_types.Areas.TM,
        }

        try:
            area_type = area_map.get(area.upper(), snap7_types.Areas.DB)
            future = self._executor.submit(self.client.read_area, area_type, db_number, start, size)
            data = future.result(timeout=max(3, self.timeout))
            return data
        except FutureTimeout:
            print(f"[S7] Read area timed out (>{max(3, self.timeout)}s)")
            self._is_connected = False
            return None
        except Exception as e:
            print(f"[S7] Read area failed: {e}")
            self._is_connected = False
            return None

    def write_area(self, area: str, db_number: int, start: int, data: bytes) -> bool:
        if not self._check_connection():
            return False

        area_map = {
            'DB': snap7_types.Areas.DB,
            'I': snap7_types.Areas.PE,
            'Q': snap7_types.Areas.PA,
            'M': snap7_types.Areas.MK,
            'PE': snap7_types.Areas.PE,
            'PA': snap7_types.Areas.PA,
            'MK': snap7_types.Areas.MK,
        }

        try:
            area_type = area_map.get(area.upper(), snap7_types.Areas.DB)
            future = self._executor.submit(self.client.write_area, area_type, db_number, start, data)
            future.result(timeout=max(3, self.timeout))
            return True
        except FutureTimeout:
            print(f"[S7] Write area timed out (>{max(3, self.timeout)}s)")
            self._is_connected = False
            return False
        except Exception as e:
            print(f"[S7] Write area failed: {e}")
            self._is_connected = False
            return False
            area_type = area_map.get(area.upper(), snap7_types.Areas.DB)
            self.client.write_area(area_type, db_number, start, data)
            return True
        except Exception as e:
            print(f"[S7] Write area failed: {e}")
            self._is_connected = False
            return False

    # ==================== DB 块读写 ====================

    def db_read(self, db_number: int, start: int, size: int) -> Optional[bytes]:
        return self.read_area('DB', db_number, start, size)

    def db_write(self, db_number: int, start: int, data: bytes) -> bool:
        return self.write_area('DB', db_number, start, data)

    # ==================== I 区读写 ====================

    def read_inputs(self, start: int, size: int) -> Optional[bytes]:
        return self.read_area('I', 0, start, size)

    def write_inputs(self, start: int, data: bytes) -> bool:
        return self.write_area('I', 0, start, data)

    # ==================== Q 区读写 ====================

    def read_outputs(self, start: int, size: int) -> Optional[bytes]:
        return self.read_area('Q', 0, start, size)

    def write_outputs(self, start: int, data: bytes) -> bool:
        return self.write_area('Q', 0, start, data)

    # ==================== M 区读写 ====================

    def read_markers(self, start: int, size: int) -> Optional[bytes]:
        return self.read_area('M', 0, start, size)

    def write_markers(self, start: int, data: bytes) -> bool:
        return self.write_area('M', 0, start, data)

    # ==================== 数据类型读写 ====================

    def read_bit(self, area: str, db_number: int, byte_addr: int, bit_addr: int) -> Optional[bool]:
        data = self.read_area(area, db_number, byte_addr, 1)
        if data is None:
            return None
        try:
            return get_bool(data, 0, bit_addr)
        except Exception as e:
            print(f"[S7] Read bit failed: {e}")
            return None

    def write_bit(self, area: str, db_number: int, byte_addr: int, bit_addr: int, value: bool) -> bool:
        data = self.read_area(area, db_number, byte_addr, 1)
        if data is None:
            data = bytearray(1)
        else:
            data = bytearray(data)
        try:
            set_bool(data, 0, bit_addr, value)
            return self.write_area(area, db_number, byte_addr, bytes(data))
        except Exception as e:
            print(f"[S7] Write bit failed: {e}")
            return False

    def read_byte(self, area: str, db_number: int, byte_addr: int) -> Optional[int]:
        data = self.read_area(area, db_number, byte_addr, 1)
        if data is None:
            return None
        return struct.unpack('B', data)[0]

    def write_byte(self, area: str, db_number: int, byte_addr: int, value: int) -> bool:
        data = struct.pack('B', value & 0xFF)
        return self.write_area(area, db_number, byte_addr, data)

    def read_int(self, area: str, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        data = self.read_area(area, db_number, byte_addr, 2)
        if data is None:
            return None
        if byte_order == 'big':
            return get_int(data, 0)
        else:
            return struct.unpack('<h', data)[0]

    def write_int(self, area: str, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        if byte_order == 'big':
            data = bytearray(2)
            set_int(data, 0, value)
            data = bytes(data)
        else:
            data = struct.pack('<h', value)
        return self.write_area(area, db_number, byte_addr, data)

    def read_uint(self, area: str, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        data = self.read_area(area, db_number, byte_addr, 2)
        if data is None:
            return None
        if byte_order == 'big':
            return get_word(data, 0)
        else:
            return struct.unpack('<H', data)[0]

    def write_uint(self, area: str, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        if byte_order == 'big':
            data = bytearray(2)
            set_word(data, 0, value & 0xFFFF)
            data = bytes(data)
        else:
            data = struct.pack('<H', value & 0xFFFF)
        return self.write_area(area, db_number, byte_addr, data)

    def read_dint(self, area: str, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        data = self.read_area(area, db_number, byte_addr, 4)
        if data is None:
            return None
        if byte_order == 'big':
            return get_dint(data, 0)
        else:
            return struct.unpack('<i', data)[0]

    def write_dint(self, area: str, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        if byte_order == 'big':
            data = bytearray(4)
            set_dint(data, 0, value)
            data = bytes(data)
        else:
            data = struct.pack('<i', value)
        return self.write_area(area, db_number, byte_addr, data)

    def read_real(self, area: str, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[float]:
        data = self.read_area(area, db_number, byte_addr, 4)
        if data is None:
            return None
        if byte_order == 'big':
            return get_real(data, 0)
        else:
            return struct.unpack('<f', data)[0]

    def write_real(self, area: str, db_number: int, byte_addr: int, value: float, byte_order: str = 'big') -> bool:
        if byte_order == 'big':
            data = bytearray(4)
            set_real(data, 0, value)
            data = bytes(data)
        else:
            data = struct.pack('<f', value)
        return self.write_area(area, db_number, byte_addr, data)

    def read_dword(self, area: str, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        data = self.read_area(area, db_number, byte_addr, 4)
        if data is None:
            return None
        if byte_order == 'big':
            return get_dword(data, 0)
        else:
            return struct.unpack('<I', data)[0]

    def write_dword(self, area: str, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        if byte_order == 'big':
            data = bytearray(4)
            set_dword(data, 0, value & 0xFFFFFFFF)
            data = bytes(data)
        else:
            data = struct.pack('<I', value & 0xFFFFFFFF)
        return self.write_area(area, db_number, byte_addr, data)

    def read_string(self, area: str, db_number: int, byte_addr: int, length: int = 254) -> Optional[str]:
        data = self.read_area(area, db_number, byte_addr, length + 2)
        if data is None:
            return None
        try:
            str_len = data[1] if length <= 254 else struct.unpack('H', data[0:2])[0]
            if str_len > length:
                str_len = length
            return data[2:2 + str_len].decode('utf-8')
        except Exception:
            return None

    def write_string(self, area: str, db_number: int, byte_addr: int, value: str, max_length: int = 254) -> bool:
        if len(value) > max_length:
            value = value[:max_length]
        data = bytearray(max_length + 2)
        data[0] = max_length
        data[1] = len(value)
        data[2:2 + len(value)] = value.encode('utf-8')
        return self.write_area(area, db_number, byte_addr, bytes(data))

    def read_bytes(self, area: str, db_number: int, start: int, count: int) -> Optional[List[int]]:
        data = self.read_area(area, db_number, start, count)
        if data is None:
            return None
        return list(data)

    def write_bytes(self, area: str, db_number: int, start: int, values: List[int]) -> bool:
        data = bytes([v & 0xFF for v in values])
        return self.write_area(area, db_number, start, data)

    def read_bits(self, area: str, db_number: int, byte_addr: int, bit_count: int) -> Optional[List[bool]]:
        if bit_count < 1 or bit_count > 8:
            return None
        data = self.read_area(area, db_number, byte_addr, 1)
        if data is None:
            return None
        bits = []
        for i in range(bit_count):
            try:
                bits.append(get_bool(data, 0, i))
            except Exception:
                bits.append(False)
        return bits

    def write_bits(self, area: str, db_number: int, byte_addr: int, bit_values: List[bool]) -> bool:
        if len(bit_values) > 8:
            return False
        data = bytearray(1)
        for i, val in enumerate(bit_values):
            set_bool(data, 0, i, bool(val))
        return self.write_area(area, db_number, byte_addr, bytes(data))

    # ==================== 快捷方法 ====================

    def read_db_bit(self, db_number: int, byte_addr: int, bit_addr: int) -> Optional[bool]:
        return self.read_bit('DB', db_number, byte_addr, bit_addr)

    def write_db_bit(self, db_number: int, byte_addr: int, bit_addr: int, value: bool) -> bool:
        return self.write_bit('DB', db_number, byte_addr, bit_addr, value)

    def read_db_int(self, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        return self.read_int('DB', db_number, byte_addr, byte_order)

    def write_db_int(self, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        return self.write_int('DB', db_number, byte_addr, value, byte_order)

    def read_db_real(self, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[float]:
        return self.read_real('DB', db_number, byte_addr, byte_order)

    def write_db_real(self, db_number: int, byte_addr: int, value: float, byte_order: str = 'big') -> bool:
        return self.write_real('DB', db_number, byte_addr, value, byte_order)

    def read_db_dword(self, db_number: int, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        return self.read_dword('DB', db_number, byte_addr, byte_order)

    def write_db_dword(self, db_number: int, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        return self.write_dword('DB', db_number, byte_addr, value, byte_order)

    def read_db_bool(self, db_number: int, byte_addr: int, bit_addr: int) -> Optional[bool]:
        return self.read_bit('DB', db_number, byte_addr, bit_addr)

    def read_m_bit(self, byte_addr: int, bit_addr: int) -> Optional[bool]:
        return self.read_bit('M', 0, byte_addr, bit_addr)

    def write_m_bit(self, byte_addr: int, bit_addr: int, value: bool) -> bool:
        return self.write_bit('M', 0, byte_addr, bit_addr, value)

    def read_m_int(self, byte_addr: int, byte_order: str = 'big') -> Optional[int]:
        return self.read_int('M', 0, byte_addr, byte_order)

    def write_m_int(self, byte_addr: int, value: int, byte_order: str = 'big') -> bool:
        return self.write_int('M', 0, byte_addr, value, byte_order)

    def read_m_real(self, byte_addr: int, byte_order: str = 'big') -> Optional[float]:
        return self.read_real('M', 0, byte_addr, byte_order)

    def write_m_real(self, byte_addr: int, value: float, byte_order: str = 'big') -> bool:
        return self.write_real('M', 0, byte_addr, value, byte_order)

    def read_i_bit(self, byte_addr: int, bit_addr: int) -> Optional[bool]:
        return self.read_bit('I', 0, byte_addr, bit_addr)

    def read_i_real(self, byte_addr: int, byte_order: str = 'big') -> Optional[float]:
        return self.read_real('I', 0, byte_addr, byte_order)

    def read_q_bit(self, byte_addr: int, bit_addr: int) -> Optional[bool]:
        return self.read_bit('Q', 0, byte_addr, bit_addr)

    def write_q_bit(self, byte_addr: int, bit_addr: int, value: bool) -> bool:
        return self.write_bit('Q', 0, byte_addr, bit_addr, value)

    def read_q_real(self, byte_addr: int, byte_order: str = 'big') -> Optional[float]:
        return self.read_real('Q', 0, byte_addr, byte_order)

    def write_q_real(self, byte_addr: int, value: float, byte_order: str = 'big') -> bool:
        return self.write_real('Q', 0, byte_addr, value, byte_order)


class EdgeS7Communicator:
    """S7 通信封装类"""

    def __init__(self, s7_client: EdgeS7Comm, config_file=None):
        self.client = s7_client
        self.config_file = config_file
        self.addresses = None
        if config_file:
            self._load_addresses()

    def _load_addresses(self):
        if self.config_file:
            try:
                self.addresses = ConfigLoader.get_instance(self.config_file).config
            except Exception:
                self.addresses = {}

    def read_db_value(self, db_number: int, byte_addr: int, dtype: str, byte_order: str = 'big'):
        dtype_map = {
            'bit': lambda: self.client.read_bit('DB', db_number, byte_addr, 0),
            'byte': lambda: self.client.read_byte('DB', db_number, byte_addr),
            'int': lambda: self.client.read_int('DB', db_number, byte_addr, byte_order),
            'uint': lambda: self.client.read_uint('DB', db_number, byte_addr, byte_order),
            'dint': lambda: self.client.read_dint('DB', db_number, byte_addr, byte_order),
            'real': lambda: self.client.read_real('DB', db_number, byte_addr, byte_order),
            'dword': lambda: self.client.read_dword('DB', db_number, byte_addr, byte_order),
        }
        func = dtype_map.get(dtype)
        if func:
            return func()
        return None

    def write_db_value(self, db_number: int, byte_addr: int, value, dtype: str, byte_order: str = 'big') -> bool:
        if dtype == 'bit':
            return self.client.write_bit('DB', db_number, byte_addr, 0, bool(value))
        elif dtype == 'byte':
            return self.client.write_byte('DB', db_number, byte_addr, int(value))
        elif dtype == 'int':
            return self.client.write_int('DB', db_number, byte_addr, int(value), byte_order)
        elif dtype == 'uint':
            return self.client.write_uint('DB', db_number, byte_addr, int(value), byte_order)
        elif dtype == 'dint':
            return self.client.write_dint('DB', db_number, int(value), byte_order)
        elif dtype == 'real':
            return self.client.write_real('DB', db_number, byte_addr, float(value), byte_order)
        elif dtype == 'dword':
            return self.client.write_dword('DB', db_number, int(value), byte_order)
        return False


def parse_s7_address(address: str) -> Tuple[str, int, int]:
    """解析 S7 地址字符串"""
    address = address.upper().strip()

    if address.startswith('DB'):
        parts = address[2:].split('.')
        db_num = int(parts[0])
        if len(parts) > 1:
            byte_addr = int(parts[1][2:]) if parts[1].startswith('DBX') else int(parts[1])
            if len(parts) > 2 and parts[2].isdigit():
                return ('DB', db_num, byte_addr, int(parts[2]))
            return ('DB', db_num, byte_addr)
        return ('DB', db_num, 0)

    elif address.startswith('M'):
        parts = address[1:].split('.')
        byte_addr = int(parts[0])
        if len(parts) > 1:
            return ('M', 0, byte_addr, int(parts[1]))
        return ('M', 0, byte_addr)

    elif address.startswith('I') or address.startswith('E'):
        parts = address[1:].split('.')
        byte_addr = int(parts[0])
        if len(parts) > 1:
            return ('I', 0, byte_addr, int(parts[1]))
        return ('I', 0, byte_addr)

    elif address.startswith('Q') or address.startswith('A'):
        parts = address[1:].split('.')
        byte_addr = int(parts[0])
        if len(parts) > 1:
            return ('Q', 0, byte_addr, int(parts[1]))
        return ('Q', 0, byte_addr)

    raise ValueError(f"Invalid S7 address format: {address}")


if __name__ == "__main__":
    if not SNMP7_AVAILABLE:
        print("snap7 not available, cannot run test")
    else:
        plc = EdgeS7Comm('192.168.1.100', rack=0, slot=1)
        if plc.connect():
            print("Connected!")
            val = plc.read_db_int(1, 0)
            print(f"DB1.DBW0 = {val}")
            plc.disconnect()
        else:
            print("Connection failed")
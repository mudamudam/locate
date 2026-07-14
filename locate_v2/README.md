# Locate v2 - 门式起重机四机构定位系统

基于 Firefly ARM Linux 和 S7 PLC（snap7）的模块化定位系统，支持行走、伸缩、俯仰、溜筒、回转五个机构的实时定位计算。

---

## 目录结构

```
locate_v2/
├── config.json                          # 全局配置（PLC IP、全局模式、服务开关）
├── locate_main.py                       # 统一启动入口（启动所有服务）
├── output_manager.py                    # JSON 持久化 + Web 仪表盘（端口5000）
├── test_s7_rw.py                        # S7 通信测试工具
│
├── Communication/
│   └── S7_edge_communication.py         # S7 PLC 读写（支持可配置数据类型 + 超时）
│
├── walking/                             # 行走机构
│   ├── edge_s7_walking_v2.py
│   └── config/s7_walk_config_v2.json
│
├── rotating/                            # 伸缩机构
│   ├── edge_s7_rotating_v2.py
│   ├── lead_calculator.py               # lead 值校准工具
│   └── config/s7_rotate_config_v2.json
│
├── lufting/                             # 俯仰机构
│   ├── edge_s7_lufting_v2.py
│   ├── d_hook_calculator.py             # d_hook 值校准工具
│   └── config/s7_luft_config_v2.json
│
├── chuting/                             # 溜筒机构
│   ├── edge_s7_chuting_v2.py
│   └── config/s7_chute_config_v2.json
│
└── slewing/                             # 回转机构
    ├── edge_s7_slewing_v2.py
    └── config/s7_slew_config_v2.json
```

---

## 快速启动

### 1. 安装依赖

```bash
pip install python-snap7
```

### 2. 配置 PLC 连接

编辑 `locate_v2/config.json`：

```json
{
    "global_mode": "normal",
    "plc": {
        "ip": "191.166.11.2",
        "rack": 0,
        "slot": 1
    },
    "services": {
        "walk_enabled": 1,
        "rotate_enabled": 1,
        "luft_enabled": 1,
        "chute_enabled": 1,
        "slew_enabled": 0
    },
    "output": {
        "enabled": true,
        "json_path": "output/position_data.json",
        "interval": 1.0
    }
}
```

### 3. 启动所有服务

```bash
cd /home/firefly/sgzn/locate_v2
python locate_main.py
```

### 4. 访问 Web 仪表盘

浏览器打开 `http://<firefly-ip>:5000`（同局域网可访问）。

---

## 全局配置 (config.json)

### `global_mode` — 全局操作模式

| 值 | 效果 |
|-------|--------|
| `"normal"` | 各服务使用各自的 `operation_mode` |
| `"debug"` | 强制全部调试（只打印、不写DB、写JSON） |
| `"write"` | 强制全部写入（打印 + 写DB + 写JSON） |

可通过命令行临时覆盖： `python locate_main.py --mode write`

### `services` — 服务开关

控制各机构是否启用。`1`=启用，`0`=禁用。禁用的服务被直接跳过，输出 JSON 中显示 0。

### `output` — 输出配置

```json
"output": {
    "enabled": true,
    "json_path": "output/position_data.json",
    "interval": 1.0
}
```

输出 JSON 结构：

```json
{
  "timestamp": "2026-07-14 09:30:00.123",
  "walk":     { "enabled": 1, "input": {"raw_abs": 12345, "rfid_value": 0}, "output": {"distance": 12.34, "angle": 0.0} },
  "rotate":   { "enabled": 1, "input": {"raw_abs": 54321, "signal": 0, "rfid_value": 0}, "output": {"range": 5.67} },
  "luft":     { "enabled": 1, "input": {"raw_abs": 98765, "signal": 0}, "output": {"angle": 23.45} },
  "chute":    { "enabled": 0, "input": {"raw_abs": 0, "rfid_value": 0}, "output": {"position": 0.0} },
  "slew":     { "enabled": 0, "input": {"raw_abs": 0}, "output": {"angle": 0.0} }
}
```

---

## DB 地址布局 (DB30)

| 字节 | 长度 | 类型 | 机构 | 用途 |
|:----:|:----:|:----:|:----:|------|
| 214 | 4 | DWord | 俯仰 | 绝对值编码器 |
| 218 | 4 | DWord | 溜筒 | 绝对值编码器 |
| 222 | 4 | DWord | 伸缩 | 绝对值编码器 |
| 226 | 4 | DWord | 回转 | 绝对值编码器 |
| 230 | 4 | DWord | 行走 | 绝对值编码器 |
| 328 | 2 | Int | 共享 | RFID 磁钉值 |
| 0 | 2 | Int | 俯仰 | 输出角度 |
| 2 | 2 | Int | 溜筒 | 输出位置 |
| 4 | 2 | Int | 伸缩 | 输出幅度 |
| 6 | 2 | Int | 回转 | 输出角度 |
| 8 | 2 | Int | 行走 | 输出距离 |
| 100 | 2 | Int | 行走 | 输出角度（angle_enabled 控制） |
| 154.2 | 1 | Bit | 俯仰 | 上升到位信号 |
| 154.3 | 1 | Bit | 俯仰 | 下降到位信号 |
| 154.4 | 1 | Bit | 伸缩 | 伸出到位信号 |
| 154.5 | 1 | Bit | 伸缩 | 缩回到位信号 |

---

## 各机构配置项说明

### 通用配置结构

```json
{
    "plc": { "ip": "...", "rack": 0, "slot": 1 },
    "db_number": 30,
    "operation_mode": "debug",           // "debug" | "write"
    "<机构名>": {
        "abs": {"address": 312, "dtype": "dword"}
    },
    "output": {
        "db_number": 30,
        "<字段>": {"address": N, "dtype": "int"}
    },
    "rfid": {
        "enabled": true,
        "db_number": 30,
        "byte_addr": {"address": 328, "dtype": "int"},
        "mapping": { "<RFID编码>": <位置> }
    },
    "calculation": { ... }
}
```

### 支持的数据类型

| dtype | 说明 | 长度 |
|-------|------|:----:|
| `dword` | 32位无符号整数 | 4 字节 |
| `int` | 16位有符号整数 | 2 字节 |
| `uint` | 16位无符号整数 | 2 字节 |
| `dint` | 32位有符号整数 | 4 字节 |
| `real` | 32位浮点数 | 4 字节 |
| `byte` | 8位无符号整数 | 1 字节 |
| `bit` | 布尔位 | 1 位 |

### PLC 配置优先级

各机构的 `plc` 段在运行时**被忽略**，所有服务统一从 `locate_v2/config.json` 读取 PLC IP。本地的 `plc` 段仅作为回退。

---

## 各机构计算公式

### 1. 行走机构 (Walking)

**用途：** 测量大车沿轨道的行走距离（直线/圆弧轨道），支持RFID磁钉校准。

**公式：**
```
distance = (walk_abs - abs0) / single_walk × π × d_wheel + rfid_distance

直线轨道角度:  angle = -((distance / total_length) × angle_max - angle_min)
圆弧轨道角度:  angle = arc_length / arc_radius × (180/π) + arc_start_angle
```

**配置示例：**
```json
{
    "track_mode": "straight",
    "calculation": {
        "single_walk": 8192,
        "d_wheel": 0.62,
        "abs0": 10958
    },
    "output": {
        "distance": {"address": 138, "dtype": "int"},
        "angle_enabled": false
    }
}
```

**RFID 校准：** 检测到RFID磁钉（非0值）时，更新 `abs0` 为当前编码器值，并将 `current_rfid_distance` 设为磁钉的已知位置，分段消除累积误差。

| 配置项 | 说明 |
|--------|------|
| `single_walk` | 编码器一圈脉冲数 |
| `d_wheel` | 行走轮直径（米） |
| `abs0` | 零点基准编码器值 |
| `total_length` | 轨道总长度（米，直线模式） |
| `angle_max` / `angle_min` | 角度范围（直线/圆弧模式） |
| `arc_radius` | 圆弧半径（米，圆弧模式） |

---

### 2. 伸缩机构 (Rotating)

**用途：** 测量臂架伸缩距离。

**公式：**
```
range = ((range_0_abs - rotate_abs) / single_rotate) × lead + range_0_value
```

**配置示例：**
```json
{
    "calculation": {
        "single_rotate": 8192,
        "lead": 1.81,
        "range_offset": 0,
        "range_0_abs": 329047
    }
}
```

**校准方式：** 利用伸出/缩回到位信号（DBX21.1 / DBX21.2）作为位置参考点。信号=1时记录当前编码器为基准。也可选择RFID校准。

**Lead 值校准工具：**
```bash
cd rotating
python lead_calculator.py
```

| 配置项 | 说明 |
|--------|------|
| `single_rotate` | 编码器一圈脉冲数 |
| `lead` | 编码器每转一圈移动距离（米） |
| `range_offset` | 零位偏移修正 |
| `range_0_abs` | 零点基准编码器值 |

---

### 3. 俯仰机构 (Lufting)

**用途：** 测量臂架俯仰角度（使用绝对值编码器，非倾角仪）。

**公式：**
```
angle = (luft_abs - angle_0_abs) / single_luft × d_hook × 360 + angle_offset
```

**配置示例：**
```json
{
    "calculation": {
        "single_luft": 8192,
        "d_hook": 0.008,
        "angle_offset": 0
    }
}
```

**校准方式：** 利用上升/下降到位信号（DBX30.6 / DBX30.7）。首次信号=1时记录 `angle_0_abs`，后续再次到位时重新校准。

**d_hook 校准工具：**
```bash
cd lufting
python d_hook_calculator.py
```

| 配置项 | 说明 |
|--------|------|
| `single_luft` | 编码器一圈脉冲数 |
| `d_hook` | 传动比例因子 |
| `× 360` | 硬编码减速比（编码器圈数→角度） |
| `angle_offset` | 角度零位偏移 |

---

### 4. 溜筒机构 (Chute)

**用途：** 测量溜筒伸缩距离。

**公式：**
```
position = (chute_abs - abs0) / single_rev × lead + rfid_distance + position_offset
```

**配置示例：**
```json
{
    "calculation": {
        "single_rev": 8192,
        "lead": 1.81,
        "abs0": 0,
        "position_offset": 0
    }
}
```

**RFID 校准：** 与行走机构相同，经过RFID磁钉时自动修正基准。

| 配置项 | 说明 |
|--------|------|
| `single_rev` | 编码器一圈脉冲数 |
| `lead` | 编码器每转一圈移动距离（米） |
| `abs0` | 零点基准编码器值 |
| `position_offset` | 位置零位偏移 |

---

### 5. 回转机构 (Slewing)

**用途：** 测量臂架回转角度。

**公式：**
```
angle = ((slew_abs - abs0) / single_slew) × lead_deg + angle_offset
```

**配置示例：**
```json
{
    "calculation": {
        "single_slew": 8192,
        "lead_deg": 0.05,
        "angle_offset": 0,
        "abs0": 0
    }
}
```

**无校准信号，** 纯编码器推算。`lead_deg` 需通过内置校准工具标定：

```bash
cd slewing
python edge_s7_slewing_v2.py --calibrate-lead
```

**校准方法（两极限位置）：**
1. 转到左极限（如 +28°），记录编码器值
2. 转到右极限（如 -110°），记录编码器值
3. `lead_deg = 总角度差 × single_slew / |左编码器 - 右编码器|`

| 配置项 | 说明 |
|--------|------|
| `single_slew` | 编码器一圈脉冲数 |
| `lead_deg` | 每圈对应角度（度/转） |
| `angle_offset` | 角度零位偏移 |
| `abs0` | 零点基准编码器值 |

---

## 公式汇总

| 机构 | 公式 | 单位 |
|:----:|------|:---:|
| 行走 | `(Δabs/8192) × π × d_wheel + rfid` | m |
| 伸缩 | `-(Δabs/8192) × lead + range_0` | m |
| 俯仰 | `(Δabs/8192) × d_hook × 360` | ° |
| 溜筒 | `(Δabs/8192) × lead + rfid` | m |
| 回转 | `(Δabs/8192) × lead_deg` | ° |

---

## 校准工具

### Lead 校准（伸缩机构）

```bash
python rotating/lead_calculator.py
```

交互输入两个已知位置的编码器值和实际距离，计算 `lead` 值。

### d_hook 校准（俯仰机构）

```bash
python lufting/d_hook_calculator.py
```

交互输入两个已知位置的编码器值和实际角度，计算 `d_hook` 值。

### lead_deg 校准（回转机构，内置）

```bash
python slewing/edge_s7_slewing_v2.py --calibrate-lead
```

臂架转到两个极限位置后自动计算 `lead_deg`。

---

## 操作模式

每个服务支持两种模式，由各自配置中的 `operation_mode` 控制：

| 模式 | 控制台输出 | 写 DB | 写 JSON 文件 |
|:----:|:---------:|:-----:|:-----------:|
| `debug` | ✔ | ✘ | ✔ |
| `write` | ✔ | ✔ | ✔ |

可通过 `global_mode` 统一覆盖：

```bash
python locate_main.py                # 各服务用自己的模式
python locate_main.py --mode debug   # 强制全部 debug
python locate_main.py --mode write   # 强制全部 write
```

---

## 错误处理

### 连接重试

启动时 `locate_main.py` 先测试 PLC 连接，失败后重试 3 次（间隔 2 秒）。全部失败则退出（exit code 1）。

### S7 超时

所有 snap7 读写操作均有超时限制（默认 5 秒）。如果 PLC 操作卡住超过 `max(3s, timeout)`，自动中断并标记断连。

### 输出管理器看护

JSON 写入线程和 Web 服务线程由内部看门狗监控。线程异常退出后 5 秒内自动重启。

### 线程安全

所有服务线程均为 daemon 线程。杀掉 `locate_main.py` 进程即可停止全部服务。

---

## Web 仪表盘

Web 服务运行在 **5000 端口**：

- `http://<firefly-ip>:5000` — HTML 仪表盘，实时显示各机构数值
- `http://<firefly-ip>:5000/data` — 原始 JSON 数据（支持跨域请求）

仪表盘每 3 秒自动刷新，显示各机构的输入值（编码器、RFID、到位信号）和输出值（距离、角度、位置）。

---

## 服务开关

在 `config.json` 中独立控制各机构启停：

```json
"services": {
    "walk_enabled": 1,
    "rotate_enabled": 0,
    "luft_enabled": 0,
    "chute_enabled": 1,
    "slew_enabled": 0
}
```

禁用的服务被完全跳过——不连 PLC、不创建线程、输出 JSON 中显示 0。

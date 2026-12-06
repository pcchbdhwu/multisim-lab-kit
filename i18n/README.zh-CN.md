# `multisim-lab-kit` 中文说明

[English Root Specification (`README.md`)](../README.md) | [机器全量上下文 (`llms-full.txt`)](../llms-full.txt)

面向 **NI Multisim 14.0–14.3** 的虚拟示波器像素级闭环核验、`93→3` 零死锁 MCP 检索壳与防抢焦 Win32 桌面租约实验套件（基于 MIT 协议的 [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) 构建，零复制上游源码与 NI 专有文件）。

## 解决的五大真实痛点

1. **`93→3` 工具降噪与单线程 COM 防死锁（`multisim_serve_experiment.py`）**：通过 `com_serialized=False` + 独立 `ms-call-bridge` 协程桥接线程，仅暴露 `ms_search_tools`、`ms_describe_tool`、`ms_call_tool` 三个工具，减少 **96%** 上下文 Schema 消耗且避免 COM 线程自锁。
2. **原生 `#32770` 虚拟示波器（`XSC1`）黑屏/削顶/双红线聚类核验（`instrument_probe.py`）**：自适应暗像素定位绘图区 + 颜色无关行聚类（解决恢复态面板双通道同绘红色缺陷），校验波形占屏高度处于 `30%–85%` 且无削顶。
3. **双迹法（`Y/T`）与李萨如法（`A/B`）交叉验算（`osc_analyze.py`）**：实测 8 组 RC 策动点阻抗工作点，阻抗模最大相对误差 **`0.024%`**，阻抗角最大绝对误差 **`0.012°`**（见 [`examples/driving_point_impedance_sample.md`](../examples/driving_point_impedance_sample.md)）。
4. **Fail-Closed Win32 焦点租约（`desktop_lease.py`）**：每步核验 `hwnd + PID + 进程创建时间`、Windows D3D 全屏独占状态与 `GetLastInputInfo()`，人类一动键鼠立即切换 `PAUSED`（退出码 `3`），绝不抢回焦点。
5. **Multisim 14.0 向下兼容（`make_manifest_140.py`）与原理图连线门禁（`layout_gate.py`）**。

## 一键安装

```powershell
# 1. 安装 Agent 技能（Claude Code / Codex / Cursor / Antigravity 通用）
npx skills add pcchbdhwu/multisim-lab-kit

# 2. Windows 32 位 Python 环境安装完整 MCP 与 CLI
py -3.12-32 -m venv .venv32
.\.venv32\Scripts\pip install "multisim-lab-kit[mcp] @ git+https://github.com/pcchbdhwu/multisim-lab-kit.git"
```

## 离线测试验证

```powershell
python -B tests/test_p2_acceptance.py
python -B -m unittest tests/test_core_unit.py -v
```

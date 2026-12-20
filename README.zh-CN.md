# DeathAdder V2 Pro (007D/007C) 固件解放工具

- 传感器平台：PAW3399 (Focus+ 20K)
- 官方基线固件：v2.05.01_r1
- 解锁能力：通过 0B:86 钩子开放 PAW3399 Bank 0x0D Reg 0x48（Motion Sync）读写，配合 RazerConfig 的 DEV_SPI_PAW3399 隔离保护使用。
- 实机验证状态：physical_confirmation = false（已完成离线 Unicorn 10/10 仿真验收与输出 EXE 二次读回校验，待实机验证）。

## 离线复现与校验

1. 离线 Unicorn 仿真测试：
   python test_dav2pro_dispatch.py
2. 从官方原版升级包离线生成解锁包与回滚包：
   python build_dav2pro_exe_offline.py

## 产物校验和（SHA-256）

- 解锁包：DeathAdderV2Pro_007D007C_Unlock_v2.99.00.exe
  SHA-256: 37541eebf8fe1bb5b1e3d5df25ddaeedbbd709a69169f077bd53d0e3dc7aa3a2
- 回滚包：DeathAdderV2Pro_007D007C_Rollback_v2.05.01.exe
  SHA-256: 3631c1baf42d691ba9e85b42d3362709242bc63d580297cf55045defcd37bed6

本仓库仅包含开源补丁源码、仿真测试与离线构建脚本，不包含官方原版升级程序二进制。

> **RazerConfig v1.0.7 能力同步（DeathAdder V2 Pro (007C/007D) · DEV_SPI_PAW3399）**：已解锁 移动同步 (0D:48 bit 0) + 防休眠 (00:40 bit 7) + PAW3399 原生帧率档 (07:42: 0x2F 高速 vs 0x32 标准)。已挂钩模式切换尾部 3 处重放；独立休眠唤醒路径需真机复测。（全部结论基于离线反汇编与仿真，未做真机实测。）

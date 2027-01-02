# DeathAdderV2ProFirmwareTools

> [!WARNING]
> **使用前必读 · 非官方 · 本批仅离线验证**　实验性固件研究工具，不是官方更新器。错刷可能造成鼠标或接收器永久失效，回滚不保证成功。普通调参无需刷固件。
> [完整风险和责任边界 / Read before use](DISCLAIMER.md) · [许可 / License](LICENSE) · [反馈 / Issues](https://github.com/qimosakuyu/DeathAdderV2ProFirmwareTools/issues)
> Experimental firmware tools. The mouse or receiver can become permanently unusable. Recovery is not guaranteed. Offline checks only; no hardware validation.

> **2026-12-30 · 离线校验 / Offline only** · [本批文件与验证范围](OFFLINE.md) · [SHA-256](SHA256SUMS_OFFLINE.txt) · [JSON](offline-bundle.json)
> 未做真机刷写、掉电或恢复验收。仓库不分发厂商二进制。 / No device or recovery test; no vendor binaries.


> [!CAUTION]
> **刷写安全红线 / Flashing Safety Redline**：刷写前务必关闭 Synapse 与所有鼠标驱动，并用有线直连主板 USB 接口——**严禁点击左侧「接收器 / Dongle」页签更新，仅允许点击右侧「鼠标 / Mouse」页签更新**（本仓库仅修改鼠标本体固件，误刷接收器极易导致无线接收器变砖）。进度到达 100% 后直接关闭更新器即可。

> **下载前必看 / Before Downloading**：本仓库遵守零厂商专有分发原则，**Releases 中只放 SHA-256 校验文件，不提供现成 EXE**。请先从[雷蛇官方支持页](https://mysupport.razer.com)下载对应型号的原版升级器，再按下方命令在自己电脑上离线合成解锁包与回滚包。

**DeathAdderV2ProFirmwareTools 炼狱蝰蛇 V2 Pro 固件解放工具箱**  
**DeathAdderV2ProFirmwareTools — Razer DeathAdder V2 Pro Firmware Unlock Toolkit**

> **完整中英使用说明与功能详解（含开/关对比 + 专业术语 + 大白话）**: 请阅读 [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)  
> **Full Bilingual Usage & Feature Guide (ON/OFF + Technical + Plain Language)**: See [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)

## 硬件与固件信息 / Hardware & Firmware Info

- **Model / 型号**: Razer DeathAdder V2 Pro（炼狱蝰蛇 V2 Pro，USB 0x007C / 无线 0x007D）
- **Sensor / 传感器**: PAW3399 (Focus+ 20K)
- **Stock Base / 官方基线**: v2.05.01_r1
- **Companion Driver / 配套驱动**: https://github.com/qimosakuyu/RazerConfig
- **License / 协议**: 自定义非商用与实质二次开发协议（可自用、可改 UI/优化底层，严禁商用与原样搬运换皮，详见 [LICENSE](./LICENSE)）

## 核心解锁功能速览

- **传感器高速扫描帧率**：无线模式下也能强切到高速有线同款帧率档，突破原厂无线省电降帧限制。
- **解锁隐藏硬件移动同步（Motion Sync）**：原厂驱动从未给这款鼠标开放该开关，开启后跟枪更平滑均匀，关闭延迟最低，按习惯自由切换。
- **禁用传感器休眠**：阻止传感器静止降频休眠，架枪秒拉零唤醒延迟（代价是无线续航缩短）。
- **真实版本号同步更新**：刷完重启后升级器直接识别新版本并完成流程，不再卡在“继续更新”，也不会与原厂混淆；需要还原时刷回滚包即可退回官方原厂。
- **可选满血无线发射功率（`--txpower8`）**：原厂接收器已是满功率，鼠标端为了省电被压低了一档；构建时加上 `--txpower8` 可将鼠标端也拉满，高干扰环境抗丢包更稳（不加参数默认省电功率）。

详细寄存器实值、大白话手感说明、断电边界及中英刷写/回滚步骤，请直接查看 [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)。

## 技术摘要与验证状态 / Technical Summary & Verification

- 官方基线固件：v2.05.01_r1
- 解锁能力：通过 0B:86 钩子 + RAM 16 槽重放，配合 RazerConfig 的 DEV_SPI_PAW3399 隔离保护，开放 PAW3399 扫描帧率 2 档（07:42：0x2F/0x32）、Motion Sync（0D:48 bit0）与禁用休眠（00:40 bit7）。
- 实机验证状态：physical_confirmation = false（已完成离线 Unicorn 11/11 仿真验收与输出 EXE 二次读回校验，待实机验证）。

## 离线复现与校验（3 步本地合成） / 3-Step Offline Build

- **前置环境**：Windows + Python 3.10+ + `zig`（用于从 C 源码编译 Thumb 补丁，加入 `PATH` 或设 `ZIG_EXE`）+ `unicorn`（`pip install unicorn`，离线构建与仿真测试必需）。
- **步骤 1（自备官方原版）**：前往[雷蛇官方支持页](https://mysupport.razer.com)搜索并下载 `DeathAdder V2 Pro` 官方原版升级器 `v2.05.01_r1`。
- **步骤 2（本地合成解锁包与回滚包）**：
```powershell
python build_dav2pro_exe_offline.py --official ".\DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe" --out-dir ".\out"
# （可选）运行离线 Unicorn 仿真测试：
python test_dav2pro_dispatch.py --official ".\DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe"
```
- **步骤 3（核对 SHA-256）**：
```powershell
Get-FileHash ".\out\*.exe" -Algorithm SHA256
```

## 产物校验和（SHA-256）

- 解锁包：DeathAdderV2Pro_007D007C_Unlock_v2.99.00.exe
  SHA-256: b2f9c7d330eaa12fab9b41ef1857d90d0cb0e4a2be7f1cf2e827183ba074faed
- 回滚包：DeathAdderV2Pro_007D007C_Rollback_v2.05.01.exe
  SHA-256: 3631c1baf42d691ba9e85b42d3362709242bc63d580297cf55045defcd37bed6

本仓库仅包含开源补丁源码、仿真测试与离线构建脚本，不包含官方原版升级程序二进制。

> **RazerConfig v1.0.7 能力同步（DeathAdder V2 Pro (007C/007D) · DEV_SPI_PAW3399）**：已解锁 移动同步 (0D:48 bit 0) + 防休眠 (00:40 bit 7) + PAW3399 原生帧率档 (07:42: 0x2F 高速 vs 0x32 标准)。已挂钩模式切换尾部 3 处重放；独立休眠唤醒路径需真机复测。（全部结论基于离线反汇编与仿真，未做真机实测。）

## 刷完怎么用 & 新手避坑 / Quick FAQ After Flashing

1. **怎么确认刷成功了？** 打开配套驱动（[RazerConfig](https://github.com/qimosakuyu/RazerConfig)；毒蝰 V4 Pro 用 [ViperV4ProConfig](https://github.com/qimosakuyu/ViperV4ProConfig)）点击**刷新**，原本灰色的「高级传感器」底层选项亮起并可正常读回，即表示固件钩子已生效。
2. **刷完还能开雷云（Razer Synapse）吗？** 刷机过程与用开源驱动调参时**必须完全退出雷云**，避免雷云后台抢占 HID 接口或把刚写好的寄存器覆盖回原厂值。
3. **风险底线**：离线仿真与字节校验通过**不等于真机实测通过**，请务必同时生成并保留官方回滚包，切勿拿唯一主力鼠标盲刷未经真机验证的实验固件。


> **PAW3399 硬件边界说明 / SPI_BUSY Boundary**：当前 PAW3399 固件尚未隔离确认独立的 `SPI_BUSY` 标志地址（且 544 B INIT 代码洞剩余空间 0 B / exact fit）；请严格离线校验后自担风险，切勿在高频轮询剧烈操作期间并发写入寄存器。

<!-- LEGAL-NOTICE:START -->
## 安全红线与免责声明 / Safety Redline & Disclaimer
- **刷前四项自检**：① 核对精确型号与 USB PID（严禁跨型号混刷）；② 校验文件 SHA-256；③ 备好原厂回滚包；④ 知晓刷写可能导致保修失效或设备变砖，风险自担。
- **非官方与零原厂二进制 / Non-Affiliation & No Binaries**：独立社区研究项目，与 Razer Inc. 及 PixArt Imaging 无隶属关系，不含亦不分发任何受版权保护的原厂固件镜像；依据本仓 [LICENSE](LICENSE)（非商用许可）按原样（AS-IS）提供，反作弊与赛事合规由用户自负。
- **免费防骗 / Free & Anti-Scam**：完整源码与脚本均在 GitHub 免费获取，严禁商用与二手平台付费倒卖；作者不提供付费售后，请警惕二次打包篡改。
- **权利人通道与完整条款 / Contact & Full Terms**：权利人如有异议请通过 [GitHub Issues](https://github.com/qimosakuyu/DeathAdderV2ProFirmwareTools/issues) 联系核实处理；完整条款见 [DISCLAIMER.md](https://github.com/qimosakuyu/qimosakuyu/blob/main/DISCLAIMER.md)。
<!-- LEGAL-NOTICE:END -->

## 有线帧同步晚读预览 / Wired SOF Late-Read (Experimental Preview)

- **功能说明**：新增有线 USB 帧同步晚读实验补丁（源码：`wired_lateread_dav2pro.c / .ld`），在有线模式下对齐 USB 主机轮询/取数节拍进行晚读以降低传输抖动；不修改无线接收器（Dev1）及配对区，不影响原有 `0B:86` 通道。
- **离线构包与自检**：将环境变量 `RAZER_OFFICIAL_DIR` 指向你本地存放雷蛇官方升级包的目录后运行：
  ```powershell
  $env:RAZER_OFFICIAL_DIR = "<你的官方升级包目录>"
  python test_dav2pro_tail_wired.py
  python build_dav2pro_tail_wired.py
  ```
- **验证边界（未真机实刷）**：离线回归测试已全部通过（`8/8 PASS`），但当前状态为 **`physical_flash_verified = false`**（仅完成离线模拟与构包校验，**尚未经过真机刷写验证**）。请勿用于唯一主力鼠标，刷写风险自担。

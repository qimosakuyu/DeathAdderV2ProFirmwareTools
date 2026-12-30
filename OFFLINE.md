# DeathAdderV2Pro · 2026-12-30 离线批次 / Offline inventory

未做真机验证。以下仅核对本批本地文件，不代表所有历史版本或其他构建环境。非官方项目，不提供厂商固件下载。

| 文件 / File | Bytes | SHA-256 | 证据 / Evidence |
|---|---:|---|---|
| `DeathAdderV2Pro_007D007C_Rollback_v2.05.01.exe` | 4198814 | `3631c1baf42d691ba9e85b42d3362709242bc63d580297cf55045defcd37bed6` | reference-match |
| `DeathAdderV2Pro_007D007C_Unlock_MaxRF8dBm_v2.99.00.exe` | 4199025 | `5df3092d0fa7631e01584ce7cee1263b248a14c3bf3b677b3280792aebd6f20c` | double-build |
| `DeathAdderV2Pro_007D007C_Unlock_v2.99.00.exe` | 4199022 | `b2f9c7d330eaa12fab9b41ef1857d90d0cb0e4a2be7f1cf2e827183ba074faed` | double-build |

仅校验同名、同批次文件。PowerShell：`Get-FileHash -Algorithm SHA256 -LiteralPath 文件路径`。校验失败请停止使用。

**double-build**：核对原厂输入后，同一台 Windows 主机、两份干净源码、分离的输出与缓存，逐字节一致。不是跨平台或两种编译器复现。 / Two isolated builds on one host, byte-identical.

构建入口：`build_dav2pro_exe_offline.py`。原厂输入：`DeathAdderV2Pro_007D007C_FirmwareUpdater_v2.05.01_r1.exe`，SHA-256 `945ea29e37e2b5a14550d12766b84dce73490427bb48800d1ba696d9d8182ab5`。

本批双构建项与 12 月 27 日对应文件逐字节一致。旧参考记录保留在 Git 历史中。

**reference-match**：对应仓库既有 SHA-256，未在本轮重新构建。 / Matched the existing reference, not rebuilt in this round.

[本批清单](SHA256SUMS_OFFLINE.txt) · [机器可读记录](offline-bundle.json) · [仓库说明](README.md)

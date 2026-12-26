# 从源码构建：GitHub Actions 方案与当前缺失项

本文件说明 [fork `Xran66/legion-y700-gen4-macos`](https://github.com/Xran66/legion-y700-gen4-macos) 的新源码构建入口。它**没有**使用 `elden-assemble-macos.py`、`elden-pack-prebuilt.py`、`elden-prebuilt-*.tar.zst` 或旧 `elden-pack-boot.sh` 中的预构建回退。**除所有者明确批准的单个打包输入例外外，其余按源码构建**：`erhai-abl.dtb` 仍来自锁定的一加 `erhai` setup-boot 镜像，并未从源码生成。普通静态审计可在 GitHub 托管运行器上执行；完整镜像只能在**你自己的、符合条件的 Linux 自托管运行器**上执行。

## 当前结论（先看这里）

- 上游固定在 `yzddmr6/onepluspad-2pro-macos@c5dee36fa8637bc6b558168fc0609f5ae8750547`。新流程从该提交的源码归档开始，校验归档 SHA-256，把八份 elden 补丁复制到临时目录**只做 LF 规范化**后逐份 `git apply`，再复制 `boards/elden` 和 `config/elden_config.toml`。原补丁与原始源码不会被改写。
- 两份额外的构建补丁会让 ErhaiStatus 从固定源码提交编译；检查 `elden` profile 的模块与音频策略、合并该 profile 的 `extra_boot_args`、自动选择屏幕方向；容器镜像只在本次私有构建中从锁定的 Dockerfile 构建一次（`--pull --no-cache`），禁止拉取预构建工具链镜像；缺少专用私有 recipe 时拒绝运行。
- **没有从上游编译出 `erhai-abl.dtb` 的代码。** 上游把它取自 `ubuntu-pad2pro-v1.0.2-setup-boot.img`，固定 SHA-256 为 `15ddb7e3c7615cafed99f76894657b677ddb45bd6de913894af14be742d2725d`；其中的 DTB 固定 SHA-256 为 `589c53702c3e15bef08a018f46ac177aa5f84331dab1a917c2d285a52f7c4668`。上游另有一个 `build-erhai-abl-symbols.py`，但它需要本机原厂的 `vendor_boot.img`、`dtbo.img` 和主线的 `sm8750-erhai.dtb`，不是这个仓库已有的纯源码步骤。**所有者已明确决定继续使用这个一加打包 DTB**，所以本 fork 的手动构建默认输入为 `allow_pinned_abl_dtb=yes`；其执行前检查仍拒绝 `no`，保留了严格的运行时 guard。这个选项只放行锁定 setup-boot 镜像里的 `erhai-abl.dtb`，不会跳过其它输入/哈希/安全门禁，也不应宣传为全部源码构建。Linux Image/initramfs 不参与这个例外。
  - 这个例外还有**设备适配风险**：setup 包属于一加 `erhai`，仓库没有证明它内含的启动设备树可安全用于联想 TB322FC。选择这个例外后，产物仍不能视为已通过实机启动验证，也不能提供可直接刷写的成品保证；若进一步尝试实机使用，需要自行确认恢复路径并承担风险。
- ErhaiStatus 的发布 zip 已从编译路径移除；改为在宿主机按 `scripts/source_build/erhaistatus-source.lock.toml` 的固定 commit 获取源码，再由与其它工具相同的交叉编译器编译、签名。
- 三个可复用的 Adreno 文件（`gen80000_gmu.bin`、`gen80000_sqe.fw`、`gen80000_aqe.fw`）留在上游源码中，本次不再从平板提取。它们在上游与目标引脚相符。
- **尚未在具备 Docker、KVM、75 GiB 输出空间与私有 Apple 输入的机器上执行完整构建，也尚未在设备上刷写。** 已执行的检查见文末。

所有者已接受上述 DTB 例外的风险，不需要再把“严格源码路径”当成当前构建的硬阻塞。将来若要把该 DTB 也变成源码输出，仍需补一个可复现、可审计的 `erhai-abl.dtb` 构建链：给出它依赖的开源输入、生成步骤、期望哈希，并确认为什么该产物适用于 TB322FC。此例外只涉及 DTB，不会修改源码引脚、不会放宽其它输入，也不会改用 OnePlus 的原厂运行时固件。

## 从头编译缺什么

### A. 运行时固件（10 个，只应由设备所有者提供）

清单：`scripts/source_build/requirements.json`。目标是上游修补后的 `elden` 构建实际读取的路径。它们**要么上游没有，要么上游同名文件是一加 C.34 物料的另一份内容**；所以只有“名字相同”并不代表可以复用。前三个 Adreno 文件不在表里，是因为上游内容已可用且无需取自设备。

| 文件 | 放入目标（相对源码树） | 字节 | 期望 SHA-256 |
|---|---|---:|---|
| `gen80000_zap.mbn` | `firmware/vendor/erhai/Adreno830/gen80000_zap.mbn` | 12088 | `fe464b2249e03fbe9a60e14e5cc7f3747cabcec34d166bda22972678c7c2db47` |
| `vpu35_4v.mbn` | `firmware/vendor/erhai/Sm8750Video-elden/vpu35_4v.mbn` | 2392776 | `a4ffc2ce4d35e0a7d3af8a5047a240ea2e00631dc933decc92037df14ecd1d3e` |
| `novatek_ts_csot_3k_fw.bin` | `firmware/vendor/erhai/novatek/novatek_ts_csot_3k_fw.bin` | 253952 | `413216d0e8738078414fa681262439ab6d1c181f02974215e0394f102fcc08dc` |
| `aw882xx_acf.bin` | `firmware/vendor/elden/audio/aw882xx_acf.bin` | 1792 | `9f2a14b4148c7dc4bc54f3a38d859a4939101e0e32387a626d62237b88074bb4` |
| `amss20.bin` | `firmware/vendor/erhai/WCN7860/amss20.bin` | 6959168 | `848a2f049ccfcdf4831a3983b19e2956830d094cf62c0e257f5ded4ed31120c1` |
| `phy_ucode20.elf` | `firmware/vendor/erhai/WCN7860/phy_ucode20.elf` | 290816 | `092f97c96cec23892f32d5f0db0858ba49312c0592f35bb2e60299e30055d452` |
| `aux_ucode20.elf` | `firmware/vendor/erhai/WCN7860/aux_ucode20.elf` | 61440 | `7b9bbb9bb6d1df0fb39d8067d9829f5ec096f06c9af9d7d6e2e6d28b194f1206` |
| `bdwlan.elf` | `firmware/vendor/erhai/WCN7860/bdwlan.elf` | 125420 | `c6f861550a711335e682df1c8be4a0384ba361d560225c06da23e32de014a19e` |
| `regdb.bin` | `firmware/vendor/erhai/WCN7860/regdb.bin` | 24278 | `84b55a5691d02b78b96face90b2ba69718a2e617434ffb888a4943b9d2ada5a5` |
| `qdss_trace_config_v2.cfg` | `firmware/vendor/erhai/WCN7860/qdss_trace_config_v2.cfg` | 6237 | `94251904525f36f69092db8abde1f5198bd32c8c5fa482448e7076e0e3bc0eab` |

上表的 ZAP、VPU 和 touch 哈希还分别编译进 `StockFirmware.h`、由 `video-pin.py` 从 lock 生成的头文件、`ErhaiBoard.h` 的 digest 表；不能只替换 `firmware/vendor` 文件。`scripts/source_build/apply_pins.py` 会用**你明确选定的实际哈希**同时更新这些相关引脚、Wi-Fi 板级清单/`pins/vendor-firmware.lock.toml`/`pins/audio.lock.toml`，并按 AMSS 的前 512 KiB 重新计算 `sbl_sha256`。它不会自动放宽检查，也不会写入 OnePlus 的禁用引脚。

**版本与槽位的已知事实：** 早先只读检查看到设备处于 TWRP、活动启动槽报告为 `_b`，但比较 ZAP、VPU 时读的是 `vendor_a` 的内容：十个目标里八个匹配，这两个不匹配。因此不能再断言“你设备的 ZAP/VPU 一定陈旧”或直接改仓库基准。新取证工具会用只读挂载逐个列出 `vendor_a`、`vendor_b` 的 ZAP、VPU、touch、ACF 哈希，由你在交互终端选择；Wi-Fi 的 `/firmware/image/peach` 由当前挂载的 modem 镜像提供。**上次会话已经确认无临时只读挂载残留，没有继续拉取固件。** 是否进一步读取由你决定。

可疑版本差异不能只用“哈希不同”就绕过校验：VPU、ZAP 是运行时固件，可能与此机启动链/系统版本相关。没有源码和硬件的匹配验证时，本仓库保留原基准并让你显式选择；它不会偷偷采用另一版本。

### B. Apple 输入（私有；不能提交、贴出或上传）

这些是编译本身需要的苹果开发资源，不属于普通运行时固件；需要所有者从 Apple Developer 获得，版权与许可由你负责。构建机上的 `--inputs` 目录不是仓库的一部分。

- Xcode 26.5 的 `iPhoneOS26.5.sdk/`：`SDKSettings.json` SHA-256 为 `6d01ffc01efe09ccb1bbaf5e90a96a34b07bfe049ee77e7352303984193f83f0`。
- Xcode 26.1 的 `MacOSX26.1.sdk/`：`SDKSettings.json` SHA-256 为 `5129596158c8ed65953feb9f40eac98e74c8e4fcf5acb5629a0642f3f65663ff`。
- `Kernel_Debug_Kit_26.5.2_build_25F84.dmg`：SHA-256 为 `faef4393becf65c88a2791770904909babf1826d23d2ea478bf878a6417851ab`。
- macOS 27.3 `26C62` 恢复 IPSW 中构建实际用到的成员。上游 `tools/fetch-inputs.py fetch --cache <inputs>` 会按 `pins/apple.lock.toml` 做 HTTP range 下载、校验和解密，首次约 13 GiB；IPSW 的 URL、大小和 SHA-256 在锁文件中。必要时可使用你自己的 `apple/26C62` 成员缓存，不要放进本仓库。
- 用 `tools/apple-sdk --inputs <inputs> Xcode_26.5_Apple_silicon.xip Xcode_26.1_Apple_silicon.xip` 提取 SDK。下文的构建会用上游 `preflight` 检查这些路径，不提供跳过检查的开关。

### C. 构建机与源码依赖

- **专用自托管 x86_64 Linux 运行器**，标签 `self-hosted`, `linux`, `x64`, `elden-source`。需要可读写 `/dev/kvm`、可用的 Docker（当前用户可访问）、**75 GiB 空闲输出空间**，Docker 存储另约需 8 GiB，Apple 输入空间另计。标准 `ubuntu-latest` 托管运行器不具备且不应假设有这些条件；该 job 也不会调度到它们。
- 工具：Python 3.12+、Docker；宿主依赖 `git, patch, tar, xz-utils, cpio, dpkg, zstd, file, make, gcc, libc6-dev, gcc-13, busybox-static, qemu-system-x86, mtools, libelf1t64, liblzfse1, python3-cryptography, docker.io`（上游 `preflight` 会逐项报告）。Dockerfile 会在构建容器内编译锁定的开源 Apple 交叉工具链、IPv6 等源码；镜像构建会从锁定 Ubuntu 摘要及快照下载基础层和包，**这不是从空磁盘编译操作系统与编译器**。
- 允许的锁文件下载：上游 `pins/*.lock.toml` 指定的源码/工具源码包，以及显式例外下的 setup-boot 镜像。工作流删除 `products/`、`compile-cache/`、`prebuilt/`、`git/` 的复用副本；不会下载上游预编译安装包。Dockerfile 相关的源码工具链编译与“不得用仓库已有预编译三件套”是两件事。
- 完整构建输出目录必须在源码树之外。工作流在 `$RUNNER_TEMP/elden-private-<run-id>-<attempt>` 中暂存**不清洗的临时源码、Apple 输入副本和每次生成的私有 recipe**；这些文件无论成功失败都会删除。实际的几百 GiB 构建输出则写到运行器所有者指定的持久目录 `ELDEN_PRIVATE_OUTPUT_ROOT/elden-source-<run-id>-<attempt>`，这样不会在任务结束时连产物一起删掉：**只有完整硬门禁通过（job 成功）才保留**；构建失败时清理未验证的输出，避免被误当作可用产物。输出里可能含账号信息、Apple 与设备私有材料，只能留在你的机器。

## GitHub Actions 与服务端设置

1. 把代码推到 fork 的 `main` 后，[source build readiness audit](../../actions/workflows/source-audit.yml) 在标准 Ubuntu 运行器上执行：Python 合成测试 → 下载固定上游源码归档 → 应用八份补丁及新补丁 → 对真实暂存源码执行静态审计。它把 DTB 例外与仍需提供的前提分开报告；不访问设备，不读取 Apple 输入，不声明镜像编译成功。
2. [Elden full-source image build (private qualified runner)](../../actions/workflows/source-build.yml) 只能手动 `workflow_dispatch`（必须在 fork 的 `main`），需要输入 `PRIVATE-FULL-SOURCE`，且只有 `Xran66` 的 dispatch 才通过身份检查。若你转交 repo ownership，请同步改这两个限定与 runner 权限。
3. 在这台私有运行器上设置 **Repository variables**（不是 GitHub secrets）：`ELDEN_PRIVATE_INPUTS` 指向本地 Apple 输入目录；`ELDEN_PRIVATE_VAULT` 指向本地 age 密文库目录；`ELDEN_PRIVATE_OUTPUT_ROOT` 指向可写且位于 checkout 之外的持久输出根目录（实际产物在其每个 run 的独立子目录）。三者必须是构建机绝对路径、位于 checkout 之外，输入/密文库和输出根不可互相嵌套。可另建 `elden-private-builder` environment 并开启 required reviewers；运行器账户必须具备读取两处输入与写输出的权限。输出根所在文件系统必须满足上游 75 GiB 可用空间要求；`$RUNNER_TEMP` 还要放得下源码、暂存 Apple 输入副本（建议另留显著空间）。
4. 工作流把 Apple 输入复制到每 run 的新目录后删除其中旧的 `products`、`compile-cache`、`prebuilt`、`git` 缓存，避免已构建的 XNU/图形/辅助工具混入本次结果。Apple 输入绝不进入 checkout。每次 run 生成仅存在于这台机器的私有账号 recipe，密码随机且不打印。
5. **按所有者授权，`allow_pinned_abl_dtb` 的默认选择是 `yes`**：手动执行入口会明确记录这个“仅打包 DTB”例外；选择 `no` 会被拒绝。仍需显式选择 `disk_gib`：`256` 对应 macOS 盘 214422 MiB，`512` 对应 458486 MiB；只按**平板 UFS 容量**选，不是 RAM 容量。不需要也不要在 GitHub Secrets 里放平板密码、Apple 密钥、固件密钥或固件明文；本流程不会 `upload-artifact`，也不创建 GitHub Release。
6. 不要把公共 fork 的 PR 直接路由到能读取私有 Apple 材料的 runner。仅在受信任 `main` 上手动运行；分支保护只允许你自己合并。自托管 runner 上的 Docker daemon、构建脚本和输出由你掌控；永久删除旧 Docker 镜像、临时目录、旧运行日志需按你的运行器策略管理。
7. 镜像构建只把锁定的 Dockerfile 经标准输入交给 `docker build --file -`，上下文是空目录；此前把 Dockerfile 文本放在 `docker build -` 的位置参数上，Docker CLI 会把它当**构建上下文归档**而不是 Dockerfile，因此已修正。镜像构建需要能拉取锁定 Ubuntu 基础层及快照包；这项网络访问只发生在构建镜像时，之后的编译容器 `docker run` 均断网。镜像回执 `$ELDEN_WORK/image-receipt` 是 JSON，绑定 Dockerfile SHA-256 和刚构建出的实际 image ID；运行器上同名的预存 Docker 镜像 tag **会在没有匹配回执时被拒绝**，回执中的 image ID 或 Dockerfile 哈希不符也同样拒绝。重新运行前要由运维移除测试镜像，或换成干净 runner。这样避免先前的构建产物被误记为这次从源码生成。成功线是上游 preflight 通过、内核/驱动/固件/系统盘/BOOT.BIN 全生成，最后调用仓库现有 `scripts/verify_release.py --boot-bin ... --project-img ...` 语义的发布检查（不禁止当前 profile 有意启用的 5 个 caution 模块，否则会误报失败）。未签名 `boot_a`、未做 Stage 2B 打包及实机启动，所以即使通过也只说明构建产物满足当前静态门禁，不等于可刷机或已验证启动。该检查只对输出目录里的 `BOOT.BIN`、`erhai-esp.fd`、项目/数据种子计算 SHA-256，不会耗时读取完整的 448 GiB 稀疏 `disk.img`。目前此线尚未跑通，不作为成功承诺。

## 私有运行时输入：仅本机加密流程

`scripts/source_build/fwvault.py` 只在你自己的电脑上运行；依赖 `requirements-vault.txt`（`cryptography`、`pyrage`）。在安装 `adb` 且平板处于 TWRP root ADB 的机器上，用一独立的 Python venv（不与系统 Python 混装）：

```sh
python -m venv .venv-fwvault
. .venv-fwvault/bin/activate
python -m pip install -r scripts/source_build/requirements-vault.txt
python scripts/source_build/fwvault.py init --vault ../elden-private
python scripts/source_build/fwvault.py probe --vault ../elden-private
python scripts/source_build/fwvault.py collect --vault ../elden-private
python scripts/source_build/fwvault.py verify --vault ../elden-private --private
```

- 默认密文库在仓库 checkout 的**旁边**（`../elden-private`）；仓库的 `.gitignore` 也排除 `*.age`、`*.agessh`、`.private/`，但即使误放仓库，也不要 `git add -f`。
- `init` 只新建空库；生成 `firmware-identity.txt`（X25519 身份）和公开 recipient。**身份文件是长期私钥，离线保管，绝不提交、粘贴、放 Actions secrets 或传给构建容器**。复制私钥到另一台机器等同于授予解密权。
- `probe` 只读并打印候选哈希，不选择、不读固件字节；它只检查 TB322FC TWRP root ADB、挂载 vendor 两个槽只读、查指定 10 个文件名。`collect` 对每个文件在交互终端逐项选择并核对尺寸/实际哈希后，才在内存中用 age 加密并写密文；**明文固件不写临时文件、不打印内容、不写进仓库**。输出库包含 `inputs/*.age`、`firmware-manifest.json`（哈希、版本元数据，无序列号、无固件字节）、`firmware-recipient.txt`（公开）和 `firmware-identity.txt`（私密）。`firmware-manifest.json` 不含账户密码；仍应作为私有输入管理。
- 所选候选不被强制等于仓库默认哈希，但要求确为设备上该路径、尺寸正确、每次读取一致，并记录选择；这允许系统版本差异时 ACF/VID 等确有不同。它不证明候选在硬件上可用。不要把“读到了不同文件”变成“已验证能启动”。不要选择 OnePlus 固件；不可靠设备不建议用于构建。
- 绝不要把 `firmware/vendor/...` 下 10 个替换文件提交到 fork，也不要把整份 `inputs/`、`products/`、`out/` 或 `elden-private` 落到 Actions artifact。工作流只在私有 runner 的临时源码树里解密；构建脚本、日志只打印文件名/哈希/状态，不打印字节。
- TWRP 可能有临时 mount；`probe`/`collect` 正常退出时卸载并删除它创建的临时目录。若 USB 中断或设备重启，手动确认挂载点不残留；本流程不刷写任何分区、不重启、不启用 MTP。只搜索清单里十个文件名，不读取无关分区。

## 已执行与未执行

- 已执行（Windows 开发机，Python 3.12）：固定上游归档重新进入新暂存目录并应用两份新增补丁、编译检查、静态审计通过（现在报告一个已批准的一加 DTB 例外和三个仍需用户提供的条件，不再把已授权项当作尚未解决的阻塞）；13 个 Python 合成测试通过，包括模拟 TWRP 的 14 个候选解析、按项交互选择、两次读取哈希/字节核对、age 加解密、卸载清理、本地 vault 明文校验与圆整；用合成哈希验证 `apply_pins` 只更新十个引脚及两个编译进入的 digest，不碰 OnePlus 禁用禁值；Docker 命令参数与回执校验只做了源码/文档级断言，**当前 Windows 开发环境没有 Docker daemon，未实际运行容器**。
- 未执行：没有在 x86_64 Linux/KVM 上实际运行 Docker 镜像构建或上游 preflight；无 Linux/KVM 编译 XNU、UEFI、图形驱动、系统盘或 BOOT.BIN；没有最终镜像验证、没有刷机、没有测试启动；没有连接平板或生产真实 vault。上述静态检查和合成测试通过不能替代编译与实机验证。

## 相关文件

- [上游准备脚本](../scripts/source_build/prepare_source.py)、[私有引脚应用](../scripts/source_build/apply_pins.py)、[静态审计](../scripts/source_build/source_audit.py)
- [加密固件库](../scripts/source_build/fwvault.py)、[缺失清单](../scripts/source_build/requirements.json)
- [公共静态审计工作流](../.github/workflows/source-audit.yml)、[私有构建工作流](../.github/workflows/source-build.yml)

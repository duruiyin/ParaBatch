# SIFT100K 四组冒烟复现

本流程用一台独立 FEMU 客体依次运行 baseline、channel-only、die-only 和两级 multilevel。每组取 SIFT100K 查询文件前 20 条，使用 L=200、W=8、K=50，逻辑页和 NAND 页均为 4 KiB。结果用于检查构建、选择规则、映射和计数。

## 准备

- x86-64 Linux 主机支持 KVM，安装 Git、GCC、Ninja、QEMU 镜像工具、FEMU 的 Linux 构建依赖及 Python 3 与 Paramiko。现有宿主机使用 GCC 12.3、Ninja 1.10.1、Python 3.10、Meson 1.8.1、GLib 2.72.4、libslirp 4.6.1、pixman 0.40.0。
- FEMU Git 仓库需包含 `2aabb37c64229287fb5f6744a8ed856b8e91bce4`。脚本从该提交导出源码后应用归档补丁。预置的 `keycodemapdb`、`berkeley-softfloat-3`、`berkeley-testfloat-3` 子项目分别记录为 `f5772a62ec52591ff6870b7e8ef32482371f22c6`、`b64af41c3276f97f0e181920400ee056b9c88037`、`e7af9751d9f9fd3b47911f51a5cfd08af256a9ab`。构建记录会保留实际版本。
- 客体基础镜像为带编译依赖的 Linux qcow2，内含 `femu` 账号、SSH、sudo、CMake、C++ 编译器、Intel MKL、libaio、tcmalloc、nvme-cli 和 ext4 工具。脚本从基础镜像创建新 overlay，并在新建的模拟 NVMe 上放置索引。
- 本测试使用已有的 SIFT100K 4 KiB 索引包。目录需含 `inputs/`、`DiskANN/layout/` 。脚本用随附的 `sift100k-inputs.json` 核对这套输入与索引的 SHA-256。

## 构建与执行

在本归档根目录下执行以下命令。变量由操作者提供，输出目录应为新目录：

```sh
bash reproduce/build-femu.sh "$FEMU_GIT" "$FEMU_BUILD"

git -C "$DISKANN_GIT" archive --format=tar.gz --prefix=source/ \
  78256bbab4685e1774e78d331e081a153be26823 > diskann-upstream.tar.gz

python3 reproduce/smoke.py \
  --qemu "$FEMU_BUILD/build/qemu-system-x86_64" \
  --image "$GUEST_QCOW2" \
  --index "$SIFT100K_4K_INDEX" \
  --upstream-archive diskann-upstream.tar.gz \
  --output "$SMOKE_OUTPUT"
```

FEMU 构建支持通过 `FEMU_PYTHON` 指定已装适配版本 Meson 的 Python，通过 `JOBS` 调整编译并行度。冒烟入口提示输入宿主机 sudo 和客体凭据。默认使用本机回环端口 19438，可用 `--port` 修改。共用测量服务器时，可用该环境通用的实验锁串行调度。脚本的 `--credentials-stdin` 接收安全管道传来的两行凭据，凭据无需存入文件。

DiskANN 的三个补丁从同一固定提交独立构建，baseline 使用 channel 变体的关闭避冲突分支。诊断分别验证物理落点和批次 I/O、NAND 页数、逐 slot 重试与两级选择轨迹。只有 multilevel 启用 scope=20。单级的 slot try 为实际 slot 加替代候选检查数，multilevel 为选择器实际扫描数。

验收结果写入 `acceptance.json`。同一目录树保存构建及二进制哈希、索引挂载证据、每组轨迹和物理映射。整个测试通过后，验收记录会标记映射稳定及独立 FEMU 已关闭。

## 已通过的运行

[2026-12-01 验收记录](acceptance-20261201.json)保存了四组结果、输入哈希、三个 DiskANN 构建的哈希，以及重建 FEMU 的哈希。各组完成 20 条查询。独立复核从逐批数据重算 slot try，并检查了 NAND 页数、只在 multilevel 设置 scope=20、plane 阶段为零、映射前后哈希一致和客体关机。首次启动遇到索引清单格式差异，随后改为随附的固定哈希清单并通过验收。

## Starling 和 MARGO

使用算法对应的上游 checkout 和客体镜像。先在 checkout 中初始化固定提交的 `graph_partition` 与嵌套的 `oneTBB`。源码归档脚本用 Git 对象导出固定提交及两个子模块，忽略本地工作树改动。编译阶段为三个策略各自应用补丁，并应用相应的 `graph-partition.patch`，保留历史构建中对图分区依赖的改动。编译参数固定为 `-DDISKANN_SECTOR_LEN=4096`。

```sh
# ALGORITHM 取 Starling 或 MARGO，每次使用独立的 SMOKE_OUTPUT。
bash reproduce/archive-upstream.sh "$ALGORITHM" "$ANN_GIT" "$ANN_ARCHIVE"
ARCHIVE_SHA256=$(sha256sum "$ANN_ARCHIVE" | cut -d ' ' -f 1)
python3 reproduce/smoke.py \
  --algorithm "$ALGORITHM" \
  --qemu "$FEMU_BUILD/build/qemu-system-x86_64" \
  --image "$GUEST_QCOW2" \
  --index "$SIFT100K_4K_INDEX" \
  --upstream-archive "$ANN_ARCHIVE" \
  --archive-sha256 "$ARCHIVE_SHA256" \
  --output "$SMOKE_OUTPUT"
```

索引包需有对应的 `Starling/layout/` 或 `MARGO/layout/`。固定索引和输入哈希在 `legacy/<算法>/manifest.json`。沿用各算法的实验运行器，四个策略在同一个独立客体中执行。Starling 和 MARGO 使用按逻辑页去重后的候选轨迹，DiskANN 使用候选节点轨迹。核验均根据实际候选扫描终点重算 multilevel 的 slot try。

两套验收记录分别包含四组的构建哈希和验证结果。[Starling](acceptance-starling-20261201.json) · [MARGO](acceptance-margo-20261201.json)

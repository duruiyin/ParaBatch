# ParaBatch

ParaBatch 在磁盘驻留的近似最近邻搜索中，根据 FEMU 提供的物理拓扑选择 I/O 批次。这个 GitHub 候选仓库包含 DiskANN、Starling 和 MARGO 的 channel-only、die-only 与 channel + die 两级策略，以及 FEMU 映射和计数支持。

## 复现

[SIFT100K 四组冒烟复现](reproduce/README.md)包含源码版本、依赖、输入索引和运行命令。此前在 Linux/FEMU 上验证了 三个算法共 12 组冒烟测试，每组 20 条查询。验收记录包含逐策略计数和构建哈希。[DiskANN 验收](reproduce/acceptance-20261201.json) · [Starling 验收](reproduce/acceptance-starling-20261201.json) · [MARGO 验收](reproduce/acceptance-margo-20261201.json)

| 目录或文件 | 内容 |
|---|---|
| `patches/` | 策略补丁、Starling 和 MARGO 共用依赖的图分区补丁、FEMU 补丁 |
| `reproduce/` | 构建命令、查询入口、I/O 和计数验收 |
| `mapping.py` | 文件页映射到 FEMU 物理拓扑 |
| `provenance.json` | 上游版本、历史源码归档和文件哈希 |
| `upstream-notices/` | 上游许可证和版权通知 |

## 发布范围

这是包含三个算法的本地审阅版。MARGO 上游与 Starling、MARGO 共同依赖的 `graph_partition` 的公共分发授权仍待权利人确认。请参阅[发布授权核对记录](RELEASE-RIGHTS.md)。

本候选仓库仍需在干净目录用 README 完整复跑一次 Linux/FEMU 验收。冒烟依赖现有的 SIFT100K 4 KiB 索引包和准备好的客体镜像，相关哈希见复现记录。

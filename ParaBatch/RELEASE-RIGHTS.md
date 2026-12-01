# 发布授权核对记录

核对日期为 2026-12-02。目标范围为 ParaBatch 对 DiskANN、Starling 和 MARGO 的三种避冲突策略、FEMU 支持与复现脚本。候选仓库仅在本地供审阅。

| 组件 | 核对结果 | 公开发布所需确认 |
|---|---|---|
| MARGO `7e24023b950c1a31d993476a40f444dd69617ba7` | 固定提交树和本地已有分支历史未见项目级许可证。GitHub 仓库 API 返回 `license: null`，固定提交许可证查询返回 404。部分继承自 DiskANN 的文件保留 Microsoft MIT 声明，核心接入文件 `src/page_search.cpp` 的文件头没有同类声明。 | 由权利人提供覆盖所用 MARGO 改动的许可证或书面许可，明确允许公开分发包含少量上游上下文的补丁。 |
| 共用图分区器 `ee8c04d2dbca4306636578f37992ee5c4c8f429f` | Starling 和 MARGO 的 `.gitmodules` 均指向独立的 `SonglinLife/SSD_BASED_PLAN`。该固定提交未见项目级许可证，GitHub 仓库 API 返回 `license: null`，固定提交许可证查询返回 404。Starling 主仓库的 MIT 声明及嵌套 oneTBB 的许可证分别对应各自组件。 | 由图分区代码权利人确认允许发布 Starling 和 MARGO 的 `graph-partition.patch`，包括相关上游上下文，或给出适用的许可声明。 |
| ParaBatch 自研代码和实验脚本 | 等待作者或单位确认拟采用的许可。 | 确认可公开的范围与适用许可证。 |
| DiskANN、Starling 主仓库、FEMU/QEMU、oneTBB | 已保留归档时收集的上游许可证及通知。 | 按实际发布文件保留各组件的声明和适用条款。 |

GitHub 的许可证字段和错误码说明未找到 GitHub 可识别的仓库级许可，仍需结合代码来源和权利人的声明核对授权。

[MARGO 固定提交](https://github.com/CodenameYZY/MARGO/tree/7e24023b950c1a31d993476a40f444dd69617ba7) · [Starling 固定提交](https://github.com/zilliztech/starling/tree/17dc3e8a011533a62374445f53963e951b72883a) · [图分区器固定提交](https://github.com/SonglinLife/SSD_BASED_PLAN/tree/ee8c04d2dbca4306636578f37992ee5c4c8f429f)

## 可发给对应权利人的确认文字

我们准备在公开的 GitHub 仓库 `duruiyin/ParaBatch` 发布论文复现代码，引用贵项目的固定提交，并提供用于复现的修改补丁。补丁会包含少量上游代码上下文。请确认是否允许公开发布和分发这些补丁，并告知应沿用的许可证、版权声明或其他要求。我们会记录原仓库和提交，并保留应随附的声明。

联系 MARGO 权利人时附上 MARGO 固定提交和 `patches/MARGO` 中三份策略补丁的范围。联系图分区权利人时附上图分区固定提交和两个 `graph-partition.patch` 的范围。

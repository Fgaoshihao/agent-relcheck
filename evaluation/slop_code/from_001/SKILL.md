---
name: relcheck
description: 记录代码片段之间的设计前提。需求或实现变化时，复核原决定是否还成立。
---

# relcheck

在 Git 根目录用任务给出的 CLI 路径替换 `relcheck`。只运行可信检查。

## 留下决定的理由

改动前用 `relcheck list` 看已有问题和位置。优先复用。能直接断言的行为交给测试。对可能变化的业务含义或例外，简记 **现在为什么这样做、哪一处依赖它、什么变化会让这个决定失效**。

选择能分别改变这个前提的两个已有片段，可在同一文件。若例外范围由外层入口决定，把入口作为端点，或用 `--watch` 补上。无需记录所有调用方。

首次用图才初始化。图 ID 自动分配。

```sh
relcheck init --no-hook --no-discover --no-llm
relcheck create catalog.py::publish catalog.py::retire '离线读者仍使用旧目录，所以保留上一版。读者何时都能接收新版？' --type review --watch catalog.py::sync
```

## 先检查，再改关系

修改后运行 `relcheck check`。REVIEW 只取回原问题。对照新要求和相关实现，区分明确要求与原假设。共用逻辑改动时，用受影响的旧入口核实可见行为。保留仍成立的决定。若需点名复核一条未显示的问题，用 `relcheck verify --edge graph:e1 --brief`，替换为实际 ID。

前提变了用 `relcheck update graph:e1 --check '新依据及问题'`。端点迁移用 `--from` 或 `--to`。更新 `--watch` 时列全要保留的监视项。约定失效才用 `relcheck delete graph:e1`。

已有 TOML 清单用 `relcheck verify --brief`。未获授权不暂存、不提交、不装钩子、不调用外部模型。

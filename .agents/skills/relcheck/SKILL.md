---
name: relcheck
description: 保存易丢失的设计前提，改动后复核。
---

# relcheck

在仓库根目录用指定 CLI。已有图先 `relcheck list --outline`，按行取片段。首次用图才初始化。

选两个已有片段，可同文件。写下易丢的旧行为和能验证它的例子。图 ID 自动分配。

```sh
relcheck init --no-hook --no-discover --no-llm
relcheck create app.py::publish app.py::cleanup '发布 B 后清理，仍能回滚到 A 吗？' --type review
```

合并修改后验证，用 `&& relcheck check` 接续。点名加 `--review graph:e1`。无改动不重跑。

REVIEW 只提醒。用最小实例串起新旧操作，核对旧入口的实际输出和状态。意外变化先修代码。迁移用 `relcheck update graph:e1 --to app.py::new`，`--watch` 须列全。失效用 `relcheck delete graph:e1`。含 TOML 用 `relcheck verify --brief`。仅运行可信检查，未经许可不提交、不装钩子、不调用外部模型。

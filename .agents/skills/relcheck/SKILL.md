---
name: relcheck
description: 为已有 relations.toml 的项目维护跨文件约定，或在用户明确要求用 relcheck 时登记首条关系。适用于文档、代码、配置和产物间容易漏改的行为，以及提交前验收、失败定位和按预算控制检查数量。
---

# relcheck

在清单目录运行 `python3 -m relcheck`，下文用 `relcheck` 简写。只对可信项目执行检查脚本。遵守用户限定的改动范围和测试要求。

1. 从当前需求与差异找独立可改、错了会影响用户的约定。先查现有 ID、脚本和触发范围。避免枚举文件对。常量引用优先交给静态分析，动态依赖补 `watch`。只有新增独立行为才建边。
2. 需要取舍时，按可用余量运行 `relcheck plan --tokens N --seconds S --limit 1 --candidate ID high`。静默错结果列高风险，普通新行为用 medium，低风险措辞用 low。用 `--dependency ID NODE` 检查是否需要补监视。已有义务优先，预算紧就暂缓可选工作。无实测预算时复用已有关系，不虚构 token。
3. 检查预期来自需求、调用方或固定样例。脚本从标准输入 JSON 取 `source` 和 `target` 的 `spec`、`text`，调用真实入口，打印预期与实际。成立返回 0，违反返回 1，执行错误返回 2，约定不明确返回 3。用 `relcheck create SOURCE TARGET CHECK --id ID` 登记，路径相对清单。文档优先用稳定标题 ID，代码用 `::py=函数名` 或 `::const=常量名`。
4. 获准测试时用 `relcheck verify --edge ID --brief`。需要增强时用 `relcheck calibrate --edge ID --cases PATH`，依据漏检调整断言。不要通过删除关系、放宽预期或绕过钩子消除失败。
5. 执行提交任务时先确认暂存范围，`relcheck verify --staged --brief` 只看待提交内容。未提交的交付用全量 `relcheck verify --brief`。失败时读取具体证据并汇报未解决项。未获授权不暂存、不提交、不安装钩子。
6. 有可归因的实测开销再用 `relcheck record --action ACTION --report PATH` 记账。实际用量可用 `--tokens` 或单个动作的 `--codex-jsonl`，缺失则省略。重新规划时扣除本轮已花费的预算。

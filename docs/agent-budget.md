# 让 Agent 在维护成本和漏检风险之间取舍

同样一项“导出时不要拿错页”的需求，可能只需要复用已有检查，也可能需要新增检查并校准。先决定要花多少工作，再让 Agent 写脚本。把成功报告压短，也能减少下一轮需要读的上下文。

## 一轮任务怎么做

1. **先留出完成开发任务的资源。** 只把愿意投入到关系管理上的剩余 token 和秒数交给 `plan`。候选来自当前工单、改动和已经看到的失败。没有新发现时直接验证，避免每轮都重新分析全仓库。
2. **给每个独立行为一个稳定 ID。** 用 `--candidate ID 风险`，同一 ID 会合并并取最高风险。`high` 适用于静默错页等高影响问题，`medium` 适用于普通可观察回归，`low` 适用于轻微、易修复的差异。风险由 Agent 或人判断。同 ID 表示同一行为，工具无法证明两个不同 ID 语义等价。
3. **优先利用现有关系。** 如果已有脚本能发现错误，只缺触发路径，用 `--dependency 已有ID 节点`。工具会检查已登记的端点、`watch` 和可静态解析的同模块及跨模块依赖。已经覆盖就复用，否则建议增加监视项。若脚本本身漏检，优先增强原脚本。
4. **执行一项，重算一次。** 规划结果只读。Agent 用 `create` 新建关系、补 `watch` 或增强原脚本。在执行必验检查前，可以扣掉已完成的可选工作，更新余量和候选后重新调用。规划会预留维护开销，别手动重复扣减。已有必验关系仍由 `verify --staged` 和 CI 验证。
5. **记录证据。** 使用 `--brief --json 文件名` 在对话中只保留短输出，需要定位时再读取文件。用 `record` 把实际开销交给下一轮，确认漏检时把报告传回 `plan`。持续通过本身不足以证明一条关系值得删除。

```bash
# 当前项目有三条已登记关系。最多再新增一条，本轮最多处理两项工作。
python3 -m relcheck plan --tokens 950 --seconds 65 --max-edges 4 --limit 2 \
  --candidate export-page high --candidate toolbar-wording low \
  --dependency page-number 'examples/pages/pages.py::const=FIRST'

# plan 加 --staged 读取暂存区。plan 加 --json 可读取全部决策、成本来源和待复核项。
python3 -m relcheck verify --brief --json relcheck-report.json
python3 -m relcheck record --action maintain --report relcheck-report.json

# 只在需要校准时运行，正常验收不需要每次注入故障。
python3 -m relcheck calibrate --edge page-number --cases examples/pages/faults.toml \
  --brief --json relcheck-calibration.json
python3 -m relcheck plan --tokens 600 --seconds 40 --report relcheck-calibration.json
```

使用 `plan --report relcheck-report.json` 传入上一次普通验证结果时，工具会预留已登记关系的实测运行时间。加 `--staged` 时只匹配本次需验的 ID。实测秒数向上取整，与历史维护时间取较大值，避免重复计费。校准报告不会当成日常运行成本。

当前健康示例能抓住三个故障，最后一条不会建议重复加强。换用漏检的校准报告后，`plan` 才会建议 `strengthen`。普通验收失败提示先排查实现和约定。传入报告应来自同一项目、同一关系版本，避免旧结果误导新决策。

## 预算怎么算

先为已有关系预留本轮维护成本。余量同时满足 token 和时间限制，才建议可选动作。默认最多三项。优先顺序为有漏检证据的增强、缺失的触发路径、高风险新约定、普通新约定，同优先级按输入顺序。高风险优先选带校准的检查，预算不足时退到基础检查。普通风险最多建基础检查。低风险暂缓。按优先级贪心分配，可能偏向单条高风险关系。

| 动作 | 含义 | 示例 token | 示例秒数 |
|---|---|---:|---:|
| `maintain` | 本轮维护已有关系的总开销 | 未知，暂按 0 | 未知，暂按 0 |
| `watch` | 在已有关系补触发点 | 80 | 5 |
| `basic` | 新建最小行为断言并验证 | 300 | 20 |
| `calibrated` | 新建检查并用反例校准，含基础检查 | 900 | 60 |
| `strengthen` | 修补已证实的漏检并重跑故障集 | 600 | 40 |

这些数字是原型的初始假设。`plan` 给出的预算约束只针对估计值，没有强制终止 Agent 的能力。加 `--max-edges N` 后达到总量上限就暂停新增，保留补监视项和增强的机会。选项只约束本次建议，不修改清单。

### 用实际成本调整

`record` 每次记录一个动作，默认追加到 `relations.toml` 旁的 `relcheck-costs.jsonl`。下一次 `plan` 自动读取。两个命令都可以用 `--config 清单路径` 切换项目，或用相同的 `--history 路径` 指定历史。工具只在本地读写，无需模型 API。

`maintain` 每轮最多记一条，包含维护原有脚本、阅读报告、处理误触发等成本。其他动作每次完成后记一条。为新检查编写反例并校准属于一次 `calibrated`，避免再记一条 `basic`。单独用旧脚本做演示时无需记账。

```bash
# 在新建并校准一条关系后，合并命令报告与 Agent 运行环境实际提供的用量。
# AGENT_TOKENS 和 ACTION_SECONDS 是调用方变量，缺少哪项就去掉对应参数。
python3 -m relcheck record --action calibrated --report relcheck-calibration.json \
  --tokens "$AGENT_TOKENS" --seconds "$ACTION_SECONDS" --json

# 没有报告时，使用调用方为本次动作分配的唯一 ID。
python3 -m relcheck record --action watch --run-id "$ACTION_ID" --seconds "$ACTION_SECONDS"

# 观察 prices 中各动作的估价、来源与观测数。
python3 -m relcheck plan --candidate export-page high --tokens 950 --seconds 65 --json
```

| 数据来源 | 历史中的字段 | 估价方法 |
|---|---|---|
| Agent 统计的实际输入和输出 token 总量 | `tokens` | 缺失就省略，无法从命令耗时推算 |
| 整个动作的实际耗时，包含命令执行 | `seconds` | 有观测时替代示例秒数 |
| 同一项目、同一动作的报告顶层 `elapsed_ms` | `tool_seconds` | 换算为秒，作为动作耗时下限，与总耗时估价取较大值 |

每种动作按每个字段最近 9 次有效观测的中位数向上取整。工具耗时不包含 Agent 阅读、思考和改代码的时间，因此一次很快的校准不会把编写检查的估价降到 1 秒。校准报告只能用于 `calibrated` 和 `strengthen`。存在运行错误的报告需先排查。旧历史中只有 `action` 以及 `tokens` 或 `seconds` 的记录仍可用，缺失或为 `null` 的字段不计入样本。

每条新记录的 `sources` 标出各字段来自 `agent`、`codex`、`worktree`、`staged` 或 `calibrate`。`plan --json` 的 `prices` 中，`*_samples` 是各字段观测数，`tokens_source` 和 `seconds_source` 分别标记生效的来源。取值 `history`、`default`、`tool` 对应历史总量、示例值和工具耗时下限。

**重试时复用同一组参数。** `record --json` 首次写入返回 `recorded=true`，完全相同的重试返回 `recorded=false`，两者均退出 0。重复使用运行 ID 或报告却改变动作或开销时，命令拒绝写入。请收齐已有用量后一次提交。报告自带 `run_id`，旧报告按 JSON 内容摘要识别，内容完全相同的旧报告会合并。没有报告时必须指定 `--run-id`，并至少提供一种实测开销。macOS 和 Linux 上使用文件锁，在其他系统上请串行记账。

## 可复现实验

```bash
python3 -m evaluation.compare_budget
```

在临时目录里从没有页码关系开始，用两份预写的脚本模拟 Agent 的工作。基础版只查第一页，增强版检查连续三页。每次独立评分都回放相同的三个故障。

| 模拟预算 | 决策 | 实际检出 |
|---|---|---|
| 100 token / 10 秒 | 暂缓新建 | 没有检查 |
| 350 token / 25 秒 | 建基础检查 | 1/3 |
| 上一行出现漏检后，下一轮 600 token / 40 秒 | 增强原关系 | 3/3 |
| 从头分配 950 token / 65 秒 | 新建并校准 | 3/3 |

这验证了反馈能改变决策。要检验真实收益，需要在相同的连续工单上对照固定全建、固定轻量和预算自适应三种方式。用独立测试评价回归，累计整个过程的输入输出 token、墙钟时间和关系数量，包含提候选、规划、维护与复核的开销。

## 从 Codex 导入一次动作的 token

`record --action basic --run-id action-01 --codex-jsonl /path/to/events.jsonl` 读取一份单独动作的 `codex exec --json` 日志，也可与 `--report` 和 `--seconds` 同用。使用稳定且唯一的运行 ID，重复导入沿用同一 ID。不能同时使用 `--tokens`。仅统计已完成回合的输入与输出，不另加缓存输入或推理输出，不把 token 数当作金额。缺少用量或发现失败事件时停止导入。只记录计数，不复制对话、工具输出和原始日志。

如果一轮 Agent 同时改业务代码、修错并维护关系，把整段日志留给实验总量统计。缺少独立动作的计数时可以仅用验收报告提供工具时间。不要伪造建边成本。

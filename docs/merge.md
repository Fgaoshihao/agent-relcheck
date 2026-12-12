# 试合并说明

[远端仓库](https://github.com/Fgaoshihao/agent-relcheck) 的 `main` 只有项目介绍与协作说明。`dev` 已包含 `main`、`samir` 的设计文档和各工作包汇总实现。`relcheck-mvp` 有单独的 PDF 样例。试合并保留这三部分，也保留本地 0.4.0 的脚本关系、模板探针、预算和 [ChainSWE 评测方案](benchmark.md)。

| 来源 | 合并位置 | 注意事项 |
|---|---|---|
| [dev @ 232c3ce](https://github.com/Fgaoshihao/agent-relcheck/tree/232c3cee2134e53d3f35d43287438d917e47d9cf) | [持久关系图](graph.md) 与 [引擎](../relcheck/engine.py) | 使用上次检查时的工作区基线 |
| [relcheck-mvp @ fa3cbb2](https://github.com/Fgaoshihao/agent-relcheck/tree/fa3cbb2ab3c6aa6992b5d618bd89ae084eaa2d7d) | [独立 PDF 示例](../examples/pdf/README.md) | 使用自己的 `relcheck.json` 与检查协议，需要独立 Git 根目录 |
| 本地快照 `snapshot/local-0.4.0` | [TOML 清单](../relations.toml)、[暂存区选边](../relcheck/staged.py)、[预算规划](agent-budget.md) | 用 `verify --staged` 验收拟提交内容，`verify` 全量复验 |

## 这次如何合并

两边的 Python 包都叫 `relcheck`。如果直接保留根目录包和 `src/relcheck`，从源码运行和安装后运行可能进入不同程序。合并版统一使用根目录包，包装元数据以 [pyproject.toml](../pyproject.toml) 为准，`relcheck` 与 `python -m relcheck` 使用[同一命令入口](../relcheck/cli.py)。原有 `from relcheck import create` 和文本、JSON 报告接口继续可用。图模式的报告保留在 `relcheck.report.agent` 和 `relcheck.report.human`。

当前合并到命令层。`link` 写入的关系不会自动出现在 `relations.toml` 中，`create` 登记的脚本也不会同步到图中。`plan` 的预算只影响 TOML 工作流的建议。两边的脚本输入、退出码、触发策略和复核含义有差异，未强行转换。

## 最值得复用的三个设计

1. **跟踪片段为什么变化。** [差异映射](../relcheck/diff.py)区分未变、移位、编辑、删除。给文件开头加一段话时，后面的片段可以只更新行号。如果片段位置失效，[显式关系的修复器](../relcheck/repair/code.py)先在原文件内找唯一 Python 符号或旧文本。定位不到再按配置尝试模型，最终可由人 `relink`。同一小节一拆为二仍需人工判断，不能自动保证两段都被覆盖。
2. **失败也要跨轮保留。** 图模式每轮都会推进基线，未通过的必验边会保持 `STALE`，下次没有新改动也会重跑。纯位移可跳过，但上次已知的失败不能因本轮只改了其他文件就消失。这适合跨会话交接。
3. **把能计算的关系交给程序。** [Python 扫描器](../relcheck/discovery/python_ast.py)找调用和路径引用，[Office 扫描器](../relcheck/discovery/office_xml.py)找 XML 引用。签名没有变化时，静态检查无法识别“页码从 0 开始改到从 1 开始”。这类语义约定值得保留真正运行预览、导出的行为检查。

## 合并后仍须区分的边界

- 远端 `hook` 运行工作区 `check`，而本地 `setup` 安装的钩子运行 `verify --staged`。只暂存坏版本、在工作区修好时，两者可能得到相反结果。建议在启用 TOML 检查的仓库用 `setup`，试图模式时用 `init --no-hook --no-llm`。合并本身不安装任何钩子。
- 远端图的手工 `link` 默认建立已同步边。紧接着运行 `check` 可能显示零项，单改检查脚本本身也未必触发该边。不能把零项当作已验收。TOML 模式可用 `verify --edge ID` 或全量 `verify` 核对新检查。
- `--no-llm` 在图初始化时只控制发现步骤。后续图检查若配置了模型，仍可能调用它修复片段或判断关系。要控制额度，可保留空提供方并选择静态或可执行检查。远端的文本候选筛选默认最多选 20 对，关键词表达式主要识别拉丁字母和标识符，纯中文段落可能被漏掉。

## 下一步取舍

若继续做深度整合，建议让自动发现的依赖先作为 `plan` 的候选。已经有行为检查时只补触发路径，存在独立风险且预算允许时再建立检查。提交前仍对暂存快照执行必验项。当前尚未把自动发现直接接入预算策略，也未开展模型对照实验。

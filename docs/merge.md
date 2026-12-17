# 0.5.0 兼容说明

[远端仓库](https://github.com/Fgaoshihao/agent-relcheck) 的 `main` 只有项目介绍与协作说明。`dev` 已包含 `main`、`samir` 的设计文档和各工作包汇总实现。`relcheck-mvp` 有单独的 PDF 样例。试合并保留这三部分，也保留本地 0.4.0 的脚本关系、模板探针和 [ChainSWE 评测方案](benchmark.md)。

| 来源 | 合并位置 | 注意事项 |
|---|---|---|
| [dev @ f10707e](https://github.com/Fgaoshihao/agent-relcheck/tree/f10707e21c5471945821f28af1b1187566f4da7f) | [持久关系图](graph.md) 与 [引擎](../relcheck/engine.py) | 工作区与上次检查比较，提交时对比 HEAD 与暂存区 |
| [relcheck-mvp @ fa3cbb2](https://github.com/Fgaoshihao/agent-relcheck/tree/fa3cbb2ab3c6aa6992b5d618bd89ae084eaa2d7d) | [独立 PDF 示例](../examples/pdf/README.md) | 使用自己的 `relcheck.json` 与检查协议，需要独立 Git 根目录 |
| 本地快照 `snapshot/local-0.4.0` | [TOML 清单](../relations.toml)、[暂存区选边](../relcheck/staged.py) | 用 `verify --staged` 验收拟提交内容，`verify` 全量复验 |

## 这次如何合并

两边的 Python 包都叫 `relcheck`。如果直接保留根目录包和 `src/relcheck`，从源码运行和安装后运行可能进入不同程序。合并版统一使用根目录包，包装元数据以 [pyproject.toml](../pyproject.toml) 为准，`relcheck` 与 `python -m relcheck` 使用[同一命令入口](../relcheck/cli.py)。原有 `from relcheck import create` 和文本、JSON 报告接口继续可用。图模式的报告保留在 `relcheck.report.agent` 和 `relcheck.report.human`。

## 两种存储共用一个入口

`list`、`create`、`update`、`delete` 和 `verify` 可以同时处理两种来源。每条关系只有一份定义，既有项目无需转换文件。两种来源的同名 ID 用前缀区分。命令输出与 Python API 都能接受带前缀的 ID。

| 来源 | 创建选项 | 更新 | 验证 |
|---|---|---|---|
| `relations.toml` | 默认 Python 检查，支持 `--id` 和 `--watch` | `--from`、`--to`、`--check`、重复 `--watch` 替换全部监视项或 `--clear-watch` 清除 | 片段与依赖分析，脚本接收 JSON 标准输入 |
| `.relcheck/graph.json` | 先 `init`，再指定 `--type static`、`executable` 或 `llm` | 可改端点和规则，保留检查类型及 ID | [图模式](graph.md)支持行范围、符号与片段修复，命令在项目根目录执行 |

`verify` 全量复验两种来源，`verify --edge graph:ID` 会强制复跑指定边，并保留其他被触发的边以供下次处理。`verify --staged` 使用 Git 快照。已纳入 Git 的图会额外检查新增、定义变更和直接脚本变更。图规则中的任意命令可能读取其他文件，不能保证识别所有间接依赖。旧的 `check` 仍按上次图基线增量执行，JSON 数组格式不变。

TOML 的 Python 脚本支持静态依赖推断和 `watch`。可执行图关系也可用 `--watch` 指定额外触发片段，使用图端点语法。模板探针可列出、复验和删除，修改复杂的模板场景需编辑原清单。

删除关系只移除登记，保留文件。只剩最后一条时清单会保留 `edges = []`，可继续登记。为防止意外取消验收，纯清单模式的空清单不能作为成功验收，删除已提交的必验脚本仍触发复核。修改需求时优先更新原有关系。

## 最值得复用的三个设计

1. **跟踪片段为什么变化。** [差异映射](../relcheck/diff.py)区分未变、移位、编辑、删除。给文件开头加一段话时，后面的片段可以只更新行号。如果片段位置失效，[片段修复器](../relcheck/repair/code.py)先在原文件内找唯一 Python 符号或旧文本。定位不到再按配置尝试模型，最终可由人 `relink`。同一小节一拆为二仍需人工判断，不能自动保证两段都被覆盖。
2. **失败也要跨轮保留。** 普通 `check` 每轮都会推进工作区基线，未通过的必验边会保持 `STALE`，下次没有新改动也会重跑。纯位移可跳过，但上次已知的失败不能因本轮只改了其他文件就消失。这适合跨会话交接。
3. **把能计算的关系交给程序。** [Office 扫描器](../relcheck/discovery/office_xml.py)识别指向项目内其他文件的链接。图模式移除了批量生成 Python 调用关系的扫描器。TOML 在已有关系内分析[常量和跨文件依赖](../relcheck/imports.py)，这些依赖仅用于触发原有脚本，不会增加独立检查。

## 运行边界

- 推荐在 Git 根目录安装一个钩子。原有 `setup` 或图钩子可继续使用，子目录中的自定义清单不自动关联仓库根目录的图。独立 PDF 示例仍按自己的协议运行。
- `init --no-llm` 只禁用初始化的模型发现。后续显式配置模型的图可能调用模型判定或修复。要控制开销，使用无模型配置及脚本、命令或静态检查。
- 用 `create` 新建的图关系会在下一次 `check` 首验。兼容命令 `link` 仍只登记，可用 `verify --edge ID` 确认检查可运行。空检查返回 `[]`，文本输出会说明本轮未运行关系检查。

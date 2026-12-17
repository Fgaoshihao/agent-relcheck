# 下一组对照选哪个任务

**优先选 scikit-learn 1.5.2 → 1.6.0，完整 12 关。** 在相同的筛选条件下，12 关中有 9 关可能用到早期检查，占比在 7 个项目里最高。Nushell 是第二选择。两者的强依赖路径较多。未使用任何组的成绩来筛选项目。

scikit-learn 的[公开任务目录](https://huggingface.co/datasets/DeepCommit-ai/SWE-Milestone-data/blob/main/scikit-learn_scikit-learn_1.5.2_1.6.0/milestones.csv)包含估计器类型标签迁移、数据校验接口公开化、大量基础设施改动。某个公共接口的修改可以影响许多调用方。只跑当前模块的测试时，这些调用方是否还满足之前的行为要求，是值得观察的问题。实验中不把这些选题理由或任何具体关系提示发给做题 Agent。

## 从全部项目统一筛选

使用 [SWE-Milestone 官方数据](https://huggingface.co/datasets/DeepCommit-ai/SWE-Milestone-data) v1.0.2 和[固定版本的运行器](https://github.com/DeepCommit-ai/SWE-Milestone/tree/17a8f1593e172e26b36cea15e2b30fb9536c93f5)。核对 7 个项目、98 个计分里程碑、110 条依赖。纳入官方附加依赖和未计分的中间节点。只有两端都计分、且从前一关沿依赖路径能到达后一关的有序对进入分母。同一对只计一次。

一对任务需同时满足以下条件。

1. 官方元数据中，后一关再次涉及前一关修改过的部分源文件，至少一个早期源文件这次没有再改。
2. 前一关至少一个新增或待修复的测试标识，出现在后一关的回归要求中。优先使用稳定分类，剔除各自对应的[官方豁免项](https://github.com/DeepCommit-ai/SWE-Milestone/blob/main/docs/versioning.md)，跨关仅按完整标识匹配。

| 项目 | 符合条件的后续关卡 / 全部计分关卡 | 符合条件的任务对 / 全部有序对 | 其中存在全强依赖路径 | 其中有早期目录未再改动 |
|---|---:|---:|---:|---:|
| scikit-learn | **9/12** | 24/39 | 18 | 22 |
| Nushell | **9/13** | 26/67 | 20 | 23 |
| go-zero | 13/23 | 33/101 | 4 | 32 |
| Element Web | 9/18 | 18/27 | 4 | 18 |
| ripgrep | 5/11 | 8/24 | 4 | 6 |
| Navidrome | 3/9 | 3/26 | 3 | 3 |
| Dubbo | 1/12 | 1/6 | 1 | 1 |

按有机会复验的后续关卡占比排序，避免长任务因组合数多而天然靠前。最后两列分别是第三列分子中的子集，可能重叠。若只看项目中满足条件的任务对总数，go-zero 最多。若只看全程强依赖的任务对数量，Nushell 最多。

**这些数量只能描述机会。** 同一关涉及的文件可能没有语义关系，重复出现的测试也可能与重叠文件无关。测试标识可能改名，实际评测可能缺失。Agent 还可能走出与历史修改完全不同的实现路径。24 对任务不等于 24 次回归或 24 条应建关系。这里使用分类和历史文件集合做离线选题，属于有针对性的案例研究，结果不能代表整个基准。

## 不同目的的备选

| 任务 | 适合观察什么 | 限制 |
|---|---|---|
| SWE-Milestone · Nushell 0.106.0 → 0.108.0 | 强依赖路径上的连续演化，13 关里有 9 关符合条件 | 变更规模较大，部分接口错误会被 Rust 编译器先发现 |
| SWE-Milestone · Element Web v1.11.95 → v1.11.97 | 房间列表的数据、视图模型和界面变化。18 对机会中有 11 对直接相依 | 完整任务有 18 关，只有 4 对具备全强依赖路径 |
| [LoopsBench 数据集](https://huggingface.co/datasets/LoopsBench/LoopsBench) 的 `task_mlsys_autodiff_pa1` | 自动微分框架的算子、计算图和梯度组合。20 个单元均有测试，34 条模块依赖边，9 层 | 属于分单元实现任务，和真实项目发版维护的证据分开报告 |
| 同一数据集的 `task_mlir_circuit_ir` | 三层 Python 工具链中间表示、改写和电路语义能否保持一致。3 个单元均有测试 | 适合作为短验证，不能替代完整长程任务 |

[LoopsBench 运行器](https://github.com/microsoft/Loopsbench)有 Codex 适配器。上述两个任务仅核对了公开目录和结构，未在本机运行。[SWE-CI](https://github.com/SKYLENAGE-AI/SWE-CI)在测试与程序员之间加入架构 Agent，额外的反馈过程会改变当前的实验条件。

## 下一轮如何判断是否有用

- A、B 各从原始起点跑满 12 关，保持同一模型、推理强度、预算和保护策略。工具组仅获得通用 Skill、CLI 和首次提示。零使用照实报告，任何一组正式出分后都不按成绩换题。
- 主结果看官方得分、完整通过数和每关成绩。另报 token、时间、调用次数、关系维护量、空检查和实际增量复验。观察新增或已修复行为的保留时，把缺失和明确失败分开。
- 有关系复验失败、随后出现相关代码修复且原检查转为通过，才能记录一条可能的修复证据。若相同的常规测试已先报错，单独标为重复发现。无法确认因果时只报告观察。若只建边和首验，或完全没用，不能据此证明维护有效。
- 如有明确复验但没有报错，仅在相近覆盖下比较验证成本。开发轨迹的先后关系不能替代官方评分。

## 已核对的准备状态

两组配置均以 `gpt-6-luna`、`medium`、18,000 秒、Codex CLI 0.177.4 做了无模型的计划验证。每组均加载 scikit-learn 的完整 12 关、14 条依赖。官方清单包含 1 个隔离基础镜像和 12 个评测镜像。本机 OCI 缓存没有这 13 个镜像的清单。尚未下载或验证新镜像、容器网络和实际评分，也没有新的 A/B 成绩。原有 Navidrome 运行记录保持不变。

在项目根目录使用下列命令可重新生成[聚合数据](screen.json)。[筛选脚本](screen.py)不输出测试标识、文件列表、答案或题面，位于做题容器安装包之外。

```sh
../.relcheck-milestone/venv/bin/python -B -m evaluation.swe_milestone.screen
```

以下 macOS 命令会启动本地虚拟机、按官方摘要拉取缺少的镜像，并验证隔离环境。保留 `--preflight-only` 时不会调用做题模型。**直接双击原脚本仍会按原设置启动 Navidrome，不能用于选择 scikit-learn。**

```sh
./evaluation/swe_milestone/start-macos.command --project scikit-learn --preflight-only
```

正式实验才移除 `--preflight-only`。本轮按用户指定的顺序先运行工具组，再串行运行普通组。脚本为 scikit-learn 使用独立的 `sklearn_luna_selective` 前缀和 `rc-sklearn` 实例。Navidrome 保留原实例和普通组优先的顺序。通用入口可以用 `--first-arm relcheck` 指定顺序。两组运行前都会先验证配置。

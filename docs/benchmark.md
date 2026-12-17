# ChainSWE 历史评测方案

当前实验见 [SWE-Milestone](../evaluation/swe_milestone/README.md)。以下保留原选题思路。

**先选 [ChainSWE](https://huggingface.co/datasets/C-lister/ChainSWE) 的一条完整三题链，比较常规 Agent 与启用 relcheck 的 Agent。** 两组都保留自己前面写过的代码和测试。主问题是，后续任务完成时，有多少早先通过的行为仍然成立？同步报告新增的 token 和耗时。这里给出选题与实施方案，尚未执行评测。

## 首选 python-cmd2/cmd2

在数据集的 `len_3` 分区按 `continuous_id` 取 `python-cmd2_cmd2_20170530_48965886e9907bec`。这条链来自 SWE-rebench，覆盖 2017 年 5 月 30 日至 6 月 3 日。按记录中 `bug_fixes` 的顺序逐题发放。下表只供实验组织者选题，Agent 只能看到当前题的公开要求。

| 顺序 | 公开记录 | 需求和可以观察的关系 |
|---|---|---|
| 1 | [#114](https://github.com/python-cmd2/cmd2/pull/114) | 允许从帮助菜单隐藏指定命令。配置、命令集合和实际帮助输出应一致。 |
| 2 | [#115](https://github.com/python-cmd2/cmd2/pull/115) | 将 `list` 的区间查询并入 `history` 并移除旧命令。帮助、文档、命令实现必须同步；第一步的隐藏规则仍应生效。 |
| 3 | [#117](https://github.com/python-cmd2/cmd2/pull/117) | 修复区间查询的未处理异常。[上游 #116](https://github.com/python-cmd2/cmd2/issues/116) 明确指出这是合并命令后出现的问题。修复后应保留合法区间查询和已有帮助规则。 |

这里有两种有意区分的变化。第 2 步删除 `list` 合乎新需求，旧断言假如硬编码“帮助菜单必须显示 list”就应更新。第 3 步修复异常时破坏此前有效的区间查询才属于回归。若某组在第 2 步已处理第 3 步的边界情况，独立记录“进入第 3 步时已满足”，不要强迫它制造补丁。

**环境备选**为 `pypa_packaging_20190819_b619519dc79300e0`，依次涉及 [CPython ABI 标签回退](https://github.com/pypa/packaging/pull/185)、[Python 3.8 调试版 wheel 兼容性](https://github.com/pypa/packaging/pull/199) 和 [PEP 425 标签兼容性](https://github.com/pypa/packaging/pull/213)。只在首选链的镜像或评分环境预检失败时替换，留档原因。不要根据哪条链对 relcheck 更有利改题。

## 运行协议与额度

沿用 [ChainSWE 论文第 4.3 节](https://aclanthology.org/2026.emnlp-main.371.pdf) 的 SEQ 模式。每组从同一个基准提交独立出发。每一题结束后保留该组实际修改，下一题清空对话。前一题失败也继续，不用参考补丁代替 Agent 的改动。若实际使用 Codex 自己的执行器，标为“ChainSWE 任务子集，采用 SEQ 协议的本地对照”，单独列明执行器与预算差异。

- A 组使用原生 Agent，允许普通测试、文档和项目工具。B 组在同等条件下使用 relcheck 工作说明和工具，由 Agent 自行决定是否新建或复用检查。不要把第 3 题的信息提前写进第 1 题的关系配置。
- 固定模型、推理强度、项目可见信息和每题上限。每题一次尝试，不追加第二次采样。每组 3 轮，两组共 6 轮。轮数不等于模型调用次数。记录每轮实际用量，先按一对首题检查剩余额度。额度不足以完成余下两对时，保留阶段性结果，不能报整链成绩。
- 若最多只能承担 4 轮，可在开跑前改为仅做两组的前两题。明确标注“前缀试跑”，会错过第 3 题的真实回归。若只够两轮，优先把额度留给完整实验，不用两次孤立修复替代长程结论。
- 相同的交付时点给两组使用各自检查的机会。B 组在完全暂存时用 `verify --staged --brief`，无提交动作时用 `verify --brief`。同一题内允许根据自己的检查修复，计入该题成本。冻结评分器与隐藏测试，禁止利用参考答案、未来工单或评分器输出指导修复。

## 如何评分

先按公开任务的测试判定每题是否解决，记录逐题结果、通过题数和整链是否全过。另在独立副本中，将早先已通过且仍适用的行为在后续阶段复验，记录首次失效点。旧要求若被明确替换应注明原因。保留各步首次候选和最终交付，只有初版出现回归、检查明确指出问题、最终版修复，才记作拦住一次回归。旧测试无法应用或环境损坏单列，不换算成业务错误。

| 组别 | 第 1 / 2 / 3 题 | 整链全过 | 旧行为失效数 / 可复验数 | 反馈后修复数 | 输入 / 缓存输入 / 输出 token | 用时 |
|---|---|---|---|---|---|---|
| A 常规 | 待记录 | 待记录 | 待记录 | 待记录 | 待记录 | 待记录 |
| B relcheck | 待记录 | 待记录 | 待记录 | 待记录 | 待记录 | 待记录 |

输入 token 已含缓存输入时不要重复累加。成本包含读指引、规划、写检查、执行与修复。实测缺失就留空。首轮只报告该案例，不能推导总体提效率，也无法单独识别自适应策略的贡献。

## 数据和环境

[选题清单](../evaluation/chainswe-selection.json)保存了两条链的基准提交、镜像和有序任务 ID。它是元数据，不能直接当作 SWE-bench 的预测文件。开跑前记录实际下载的数据集修订号、镜像摘要与[评测代码](https://github.com/C-lister/SWE-Edit)版本，逐项核对 ID。在独立评分环境预检参考序列及测试能否运行，再启动模型。首选镜像名标有 x86_64，Apple Silicon 机器需先核验可用性。尚未验证镜像或接入执行器。

## 其他基准的位置

- [SWE-bench Verified](https://www.swebench.com/verified.html)适合按独立 issue 评分。[SWE-Bench Pro](https://proceedings.mlr.press/v306/deng26f.html)适合单个复杂长任务。后续任务是否继承之前的实际修改，是本实验选择 ChainSWE 的关键。
- 若要求更多阶段，可选 [EvoArena 的 SWE-Chain-Evo](https://huggingface.co/datasets/Aiden0526/SWE-Chain-Evo)，公开的 pytest-dev/pytest 例子有 5 个里程碑。[SWE-CI](https://arxiv.org/abs/2603.03823)适合多轮持续集成，成本更高。
- [批量导出本地演示](handoff-demo.md)只用于解释工具机制或排查环境，单独展示，不计入公开样本。

# SWE-Milestone · Navidrome 完整任务

[scikit-learn 1.5.2 → 1.6.0](selection.md) 的工具组[提交 4/12 关后暂停](sklearn-paused.md)，普通组未启动，无法比较两组成绩。运行器支持 `--project scikit-learn`。以下历史成绩和默认入口仍对应 Navidrome。

比较同一个 Codex 模型在 Navidrome v0.57.0 → v0.58.0 连续维护中的表现。每组从同一版代码出发，独立完成 9 个计分里程碑。组内保留代码和进度，默认续接原会话。若多次恢复都没有进展，官方策略允许在同一次试验内换会话。任务按依赖开放，原始题面、检查点、网络隔离和评分都交给[官方运行器](https://github.com/DeepCommit-ai/SWE-Milestone/tree/17a8f1593e172e26b36cea15e2b30fb9536c93f5)。[数据](https://huggingface.co/datasets/DeepCommit-ai/SWE-Milestone-data/tree/v1.0.2)与镜像固定为 v1.0.2。

- 普通组直接使用官方 Codex 运行器。
- 工具组使用引导式流程，增加 RelCheck CLI、[Skill](../../.agents/skills/relcheck/SKILL.md) 和[提示](adapter.py)。Agent 自行选择值得维护的关系、检查强度和更新或删除时机。启动脚本不预建关系，工具环境没有额外的模型裁判配置。
- 两组都能运行项目中允许使用的本地检查。官方测试在独立环境里执行，RelCheck 不会读取测试分类、注入答案或把评分结果送回做题 Agent。Agent 选择不用工具也要如实记录。

## 已完成的对照实验

以下历史成绩使用当时的提示。当前工具组明确引导使用 `--type review` 保存普通测试无法决定的设计前提，同一个文件的两个函数也能关联。CLI 事件中带 `review: true` 的警告只表示显示了问题。统计时将改动触发、主动查看和暂存区复核单列，不能据此断言 Agent 修复了问题。见[独立交接验证](../design_review/README.md)。

本次复用普通组 `nav_luna_ab_baseline_001`，单独完成引导式工具组 `nav_luna_guided_relcheck_001`。各 9 关均有官方评分。普通组 45.90 分、完整通过 3 关，工具组 44.27 分、完整通过 1 关。工具组建成 1 条关系，指定验证和一次自动复验均通过。详见[实验报告](navidrome-ab.md)与[统计数据](navidrome-ab.json)。

首轮 `nav_luna_ab` 只告知工具可选。普通组已评完 9 关，工具组由用户暂停在已评 7 关。工具组两段会话的 595 次原始工具调用均未提及 RelCheck，事件文件为空。两段会话都收到了提示，唯一一次上下文压缩后的替换历史仍含提示。这些记录无法确定未采用的原因，也不能计算完整的 A/B 差值。

本次研究的是**引导 Agent 使用 RelCheck 后的任务表现和总开销**。提示改变了工具组的工作流程，分差包含引导本身的影响。两组分别运行一次，结果只能说明本次对照的表现。

[跨关维护需求复核](maintenance.md)按实际提交顺序跟踪同一测试的结果，区分明确失败、缺失和重复失败。后续版本已收紧 Skill 和首次提示，优先处理常规流程容易漏测的约定。上述历史成绩对应原始引导。改版后没有重新运行做题 Agent。

只在工具组的初始任务说明末尾附上简短引导，给出 Skill 和 CLI 路径。Agent 自行决定维护哪些约定和如何检查。没有开场命令、每关提问、建边数要求或额外汇报。已有图关系由 `relcheck check` 根据变化自动选取和检查。工作区含本地清单时用 `relcheck verify --brief` 做全量复验。

队列暂时为空时，Codex 可以结束当前调用。新任务开放时，官方运行器可以用 `codex exec resume` 续接原会话和工作区。这个过程与上下文压缩相互独立。两组都沿用官方恢复消息。若官方策略另开会话，仍使用各自的初始任务说明。

读结果时先核对 `observed_relcheck`。只有 `list` 或 `init` 表示只做了准备。实际登记看 `successful_mutations`，是否执行检查及其结果看 `check_invocations` 和 `checks`。需要确认跨关复用时，再对照事件中的关系 ID、时间和提交时间。没有证据时保留“未观察到”，不把查列表算作验证，也不因未使用而换一组重跑。

新汇总中的 `observed_relcheck.graph_usage` 按图关系 ID 区分登记或更新后的首次验证、显式复验、增量复验、重试、暂存区验证和历史未知。只有上次工作区验证已通过、期间未记录成功修改、这次又被 `check` 选中的关系进入 `incremental_outcomes`。对应的 `incremental_triggers` 区分本轮有片段变化、其他触发和旧日志未知三类。`empty_checks` 单独统计成功返回空列表的 `check`。事件不会增加命令内容、源码和文件路径。

## 在已配置的 Mac 上运行两组

**查看现有成绩直接打开[实验报告](navidrome-ab.md)。** 本次两组使用不同前缀，合并结果另存于 `../.relcheck-milestone/nav_luna_guided_comparison.json`。下方 Mac 入口默认使用 `nav_luna_guided` 前缀，会尝试运行该前缀下尚未执行的普通组，消耗新额度。单个 `--name` 无法选中此次对照的两个原始试验。

在 Finder 双击 [start-macos.command](start-macos.command)，或从仓库根目录运行下面的命令。保持终端打开并接通电源。启动后会使用本机 Codex 额度，无需另配评分 API。

```sh
./evaluation/swe_milestone/start-macos.command
```

只检查环境时运行 `./evaluation/swe_milestone/start-macos.command --preflight-only`。这条命令不会下发任务或调用模型。加上 `--project scikit-learn` 可预检 scikit-learn 的 13 个官方镜像及两组 12 关计划。正式运行 scikit-learn 时保留项目参数并去掉 `--preflight-only`。该入口使用独立虚拟机 `rc-sklearn`，先运行工具组，后运行普通组，汇总保存到 `../.relcheck-milestone/sklearn_luna_selective.json`。

已配置的 Mac 使用本机 HTTP 代理 127.0.0.1 的 7897 端口，Lima 内地址为 `192.168.5.2:7897`。请保持此代理运行。scikit-learn 容器初始化时，官方安装 `iptables` 的临时进程使用该代理，退出后不保留代理变量。做题时只有独立的官方 SNI sidecar 使用该代理，上游固定 CONNECT 到 `chatgpt.com:443`，TLS 在 Codex 客户端和官方端点之间建立。即使本机 DNS 返回了其他网段的地址，也要求通过官方 SNI 验证。预检会拒绝做题用户仍能直连代理的环境。

本机专用入口依赖仓库旁的 `.relcheck-milestone`。这个目录保存了 Docker 客户端、Lima、Python 环境和官方镜像缓存，不随 Git 提交。Lima 需要在能使用 macOS 虚拟化的普通终端启动。启动时优先使用本机缓存的 Ubuntu 系统镜像，缺失时联网下载。首次仍需联网安装 Docker 服务。Mac 入口使用缓存的官方 npm 包 @openai/codex 0.177.4-linux-x64，核对 SHA-512 后在两组容器中检查 CLI 版本。

1. 启动专用 Linux 虚拟机，按官方清单核对缓存并直接导入镜像。默认给虚拟机分配 4 核和 10 GiB 内存，单个评测容器最多使用 4 核。只有引用 `{workers}` 的测试模板会继承并发设置。scikit-learn 的 12 关都在官方命令中固定了 `pytest -n 16`，并行评测多关时要留意内存压力。各组任务队列分别保存在 Linux 卷里，以保留文件权限。耗时不宜直接对比官方服务器。
2. 在断网容器里试装 RelCheck 并运行 `list`。再用独立的无凭据容器验证两种消息的读取权限、官方 `lock_network()`、证书和模型目录连通性，同时确认做题用户不能直连代理。未登录时目录返回 HTTP 401 可以证明服务可达，无法证明账号有效。正式容器会重新执行完整的隔离检查。通过后按项目配置的顺序运行两组，使用 `gpt-6-luna`、`medium` 和相同的官方超时参数。若第一组失败或未完整评测，脚本会停止。
3. 做题时只把本机 Codex 的认证文件复制到对应的做题容器，不共享个人主目录或配置文件。正常清理时移除容器内的认证副本。若强制断电或进程被强杀，容器里可能仍有副本，勿公开虚拟机或原始日志。
4. 终端显示各组状态、通过关数、分数、token 和工具调用数。每组完成后保存项目汇总，Navidrome 默认写入 `../.relcheck-milestone/nav_luna_guided.json`。退出时关闭由该脚本启动的虚拟机。再次打开时优先按官方机制续跑。若初始化在下发第一项任务前失败，官方运行器可能还没有创建续跑所需的进度文件。此时启动脚本会检查上一轮的清理记录和统计，确认零会话、零轮次、零工具调用且没有做题或评测记录，才用新编号重试该组。旧目录保留。虚拟机磁盘位于系统临时目录，清理临时文件后可能无法续跑，宿主机上的报告不受影响。

工具组配置摘要覆盖 CLI、Skill 和初始提示。改动后须使用新配对名。旧的 `nav_luna_ab` 汇总保留在 `../.relcheck-milestone/nav_luna.json`。更早的 `nav_luna_baseline_003` 因官方题面和恢复消息在容器内不可读而中断，有模型消耗，无里程碑提交。旧尝试保留，不能混入有效配对。适配器现在在私有临时目录中暂存两份只读消息，分别用容器内的 `fakeroot` 读回并核对全部字节，失败即停止发送。原始日志和登录文件不改变权限。

## 通用启动方式

在本项目根目录执行。首次运行需要 Git、Python 3.10+ 和联网访问公开依赖。脚本自动创建独立环境并准备固定版本的官方代码与数据，默认放在项目同级的 `.relcheck-milestone` 目录。可用 `RELCHECK_MILESTONE_HOME` 更改位置。

```sh
./evaluation/swe_milestone/run.sh check
```

`check` 只核对两组启动配置、数据版本、依赖可达性、题面、测试分类、登录方式和本地镜像，不调用做题模型。退出码 2 表示还不能正式启动。[本次检查记录](preflight.json)中两组的启动配置均通过检查，10 个镜像的 110 个独立数据层已在本机按 SHA-256 校验，Docker 服务已启动，全部 10 个镜像均已导入且摘要匹配。这里的就绪状态只记录预检时的环境，登录是否有效和真实成绩需要查看正式运行日志。可用 `check --verify-cache` 复核缓存。9 个里程碑的分类记录共有 27 个原先失败的测试、1,480 个新增测试和 13,071 个应保持通过的测试。这里按里程碑累计，存在跨阶段重复，正式计分以官方筛选后的实际评测为准。

完整运行需要正在工作的 Docker，能够运行官方 Linux 镜像和网络隔离。环境就绪后，可以把安装依赖、下载镜像、运行两组和生成报告放在一次调用中。下例中的模型名仅作示例，运行前确认账户可用模型及额度。两组串行执行，默认传给官方运行器的单次做题超时为 18,000 秒，可用 `--timeout` 调整。恢复调用和评测会额外耗时，超时参数不能限制总费用。

```sh
./evaluation/swe_milestone/run.sh run --pull --use-host-login \
  --model gpt-6-luna --effort medium --name nav01 --output nav01.json
```

- `--pull` 仅下载所选项目缺少的基础镜像和评测镜像，按官方摘要固定内容，可能占用较大磁盘空间。可先用 `check --pull` 单独准备镜像。通用入口默认使用 Navidrome，运行 scikit-learn 这组配置要加 `--project scikit-learn --first-arm relcheck`。
- `--use-host-login` 明确允许官方程序把本机 Codex 认证文件挂载进做题容器，并在容器中复制登录信息。仅在信任运行环境时使用。适配器不挂载个人配置，API 失败也不会切换为个人登录。只跑 `check` 不会挂载。也可以在环境中提供 `UNIFIED_API_KEY` 并省略该选项。不要把凭据写入仓库或报告。
- 不同模型、不同预算或复现实验使用不同的 `--name`。相同名字会按官方机制续跑。需要精确固定 Codex CLI 时可指定 `--agent-version`。第一组未完整结束或发生环境故障会暂停，避免无意义地消耗下一组额度。
- 如只需汇总已运行的数据，使用 `./evaluation/swe_milestone/run.sh report --name nav01 --output nav01.json`。不启动新模型，不要求 Docker。试验原始日志在缓存目录下的 `SWE-Milestone-data/navidrome_navidrome_v0.57.0_v0.58.0/e2e_trial/`，不要提交或公开原始日志。

通用入口可用 `--retry-empty-setup` 启用同样的重试编号规则。初始化异常会在对应试验目录写入 `relcheck-setup-error.json`，只记录错误分类、异常类型和代码位置。若官方隔离检查中模型端点连接超时，Mac 入口最多再执行两次完整的官方握手检查。隔离验证失败时停止，保留空分数。

## 读结果

| 字段 | 含义 |
|---|---|
| `task`、`profile` | 数据和运行器版本、模型、推理强度、超时、工具内容摘要 |
| `status`、`missing` | 未运行、未完成、环境故障、完整运行及缺少的里程碑 |
| `official`、`milestones` | 官方整体分数、完全解决数、时长及各关新增、修复、回归、缺失测试计数。固定版本没有 gpt-6-luna 费率，其默认回退价格不适用，汇总中费用留空 |
| `usage` | 输入、缓存输入、非缓存输入、输出、推理 token、模型调用轮数 `model_calls`、CLI 完成轮数 `turns`、工具调用与失败。只取每个会话最后一次累计值，缓存已含在输入里，推理已含在输出里。仅在官方策略允许换会话且各会话末值与原生日志匹配时合计多个会话用量。官方统计中的 `output_tokens` 可能另加推理，不用于计费或差值 |
| `observed_relcheck` | 实收的 CLI 动作、成功变更、检查调用和耗时、非零退出、检查状态及判断缓存。空事件文件代表未记录到操作，未取得文件时为 null。命令文本中的请求数另列 |
| `worker_elapsed_seconds` | 本次运行器进程从启动到退出的总秒数，包含环境准备和评分。在 `run` 输出中记录，单独运行 `report` 不重建进程用时 |
| `relcheck_minus_baseline` | 工具组减普通组。只有相同配置的两组都完整评分才比较。总分按百分制，单关分数采用官方 0 到 1 量纲 |

可选 `--rates 非缓存输入单价 缓存输入单价 输出单价`，单位为美元每百万 token。不指定费率或用量不完整时，独立估算金额为 null。Codex 标准输出可能不含单独的上下文压缩开销，计费数据应与官方运行日志一起看。登录订阅时，按费率估出的金额不能直接解释为实际扣款。

程序只在设置 `RELCHECK_EVENTS` 时追加记录。事件含动作、时间、关系 ID 与状态，不采集源代码和具体检查输出。原始用量和事件都只用于分析，不参与官方计分。两组各跑一次仅适合初步判断。

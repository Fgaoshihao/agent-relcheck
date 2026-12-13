# relcheck · 关系验证器试合并版

这个分支把本地的行为检查和远端的持久关系图放进同一个 Python 包。保留两套数据格式，当前不会互相改写。安装和使用细节见[试合并说明](docs/merge.md)。

| 用途 | 入口 | 状态来源 |
|---|---|---|
| 围绕已有约定复验、校准和控制成本 | `create`、`verify`、`calibrate`、`plan`、`record`、`setup` | `relations.toml` 与 Git 暂存快照 |
| 自动发现、定位和修复关系 | `init`、`link`、`check`、`relink`、`unlink`、`hook`、`report` | [关系图](docs/graph.md)、上次检查的工作区基线或 Git 暂存快照 |
| 观察预览和导出各自读到哪一页 | [真实 PDF 演示](examples/pdf/README.md) | 独立示例仓库中的 `relcheck.json` |

推荐使用 Python 3.11 或更高版本。图命令需要 Python 3.10+。从源码根目录可以直接运行以下只读帮助命令。

```bash
python3 -m relcheck --help
python3 -m relcheck verify --help
python3 -m relcheck check --help
```

需要在其他项目中使用时，可在本项目的虚拟环境里安装 `python3 -m pip install -e ".[pdf]"`。在目标 Git 仓库运行 `relcheck init --no-hook --no-llm` 可以建立关系图，自动识别 Office 文档指向项目内其他文件的链接。图模式已移除 Python 调用关系的批量发现。TOML 仍会跟踪已登记函数读取的常量及其依赖。

**不配置模型也能使用。** `--no-llm` 只关闭初始化时的模型发现。后续使用脚本检查无需模型。若一条关系需要模型评判，未配置提供方时会提示人工复核并阻止提交。

**提交前按关系来源选钩子。** 图模式的 `init` 默认安装 `check --staged` 钩子，TOML 的 `setup` 安装 `verify --staged` 钩子。两者都检查即将提交的内容，共用一个 Git 钩子位置，请选其一。普通 `check` 仍检查工作区。

## 用行为检查捕获错页

文档说第一页编号是 `1`。有人只把常量 `FIRST` 从 `1` 改成 `0`，读取函数一行没改，调用 `read_page(pages, 1)` 却返回了第二页。下一位 Agent 即使没读过之前的对话，也能在提交前看到这次错页。

relcheck 把约定和检查脚本一起保存在项目里。人或 Agent 写明要验证什么，工具找出这次需要重跑的检查。启用 Git Hook 后，每次提交都会自动验证。

| 角色 | 在页码例子中做什么 |
|---|---|
| Skill | 给 Agent 一套工作说明，指导它识别文档和程序之间的约定，写出能暴露错页的样例 |
| 人或 Agent | 用 `create(文档小节, 读取函数, 检查脚本)` 登记关系，提交清单和脚本 |
| relcheck | 按预算规划新增关系，跟踪 `read_page` 用到的 `FIRST`，在临时副本中调用脚本，报告预期与实际 |
| Git Hook 和 CI | Hook 检查拟提交的快照，CI 在干净检出上复跑全部关系 |

项目自带仓库级 Skill，放在 `.agents/skills/relcheck/`。在项目根目录打开 Codex，可用 `$relcheck` 指定这套流程。迁移到别的仓库时，把这个目录连同下级文件复制到目标仓库的相同位置，并在 Python 环境安装本工具。CLI、Git Hook 和 CI 各自都能独立运行，不需要大模型 API。

## 先看效果

在项目根目录运行。页码示例用三项列表模拟三页内容，不需要 PDF 库或 Git。需要 Python 3.9+，推荐 3.11+。旧版 Python 需安装 `tomli` 或使用带有该模块的 pip。

```bash
# 查看关系、自动发现的依赖和每一页的实际结果
python3 -m relcheck verify --edge page-number

# 故意制造三种错页，验证检查脚本能否发现它们
python3 -m relcheck calibrate --edge page-number --cases examples/pages/faults.toml

# 全量检查页码和中英文报告。构建报告样例还需要 pip、setuptools、wheel
python3 -m relcheck verify --json relcheck-report.json
```

如需安装 `relcheck` 命令行入口，可在虚拟环境里执行 `python3 -m pip install "setuptools>=64" wheel` 和 `python3 -m pip install --no-build-isolation .`。使用源码时直接运行 `python3 -m relcheck` 即可。

## 常量、函数和哈希分别做什么

[文档](examples/pages/README.md)约定页码从 1 开始，[实现](examples/pages/pages.py)负责把页码转成列表下标。

```python
FIRST = 1

def read_page(pages, number):
    return pages[number - FIRST]
```

这里有两种关系。

- **行为约定**由人或 Agent 登记。文档说第一页是 1，[检查脚本](examples/pages/checks/page_number.py)就用 `["A", "B", "C"]` 测试 1、2、3 分别读到 A、B、C。预期来自文档和已知内容，不能再读实现里的 `FIRST` 当标准，否则两边可能一起错。
- **代码依赖**由工具从 Python 语法树和作用域推断。`read_page → FIRST` 表示函数读取了这个常量。常量变化时要重跑页码检查，无需为这一次读取再写一个断言。

```mermaid
flowchart TD
    Doc["文档中的页码约定"] -->|决定期望| Check["检查脚本比较每一页"]
    Func["read_page"] -->|提供实际结果| Check
    Const["FIRST"] -->|影响下标| Func
    Const -->|改动触发复验| Check
    Check -->|相符| OK["通过"]
    Check -->|不符| Fail["报告具体错页并阻止提交"]
```

**哈希可以看作一段文字的指纹。** Git 先列出变更文件，relcheck 分别定位 HEAD 与暂存区中的小节、函数及其依赖，再比较各自的 SHA-256。哈希回答“这段内容变了吗”。是否违反约定，要靠脚本运行后判断。

| 暂存的修改 | 如何选边 | 验收结果 |
|---|---|---|
| 只改 `toolbar` | 函数和依赖的指纹都没变 | 跳过页码检查 |
| 只把 `FIRST` 改为 0 | `read_page` 文本没变，`FIRST` 变了 | 失败，`read_page(1)` 预期 A，实际 B |
| 文档和 `FIRST` 同时改为从 0 开始 | 两处都变了，同一关系只跑一次 | 通过，`read_page(0)` 返回 A |

暂存区选边时，relcheck 直接比较 Git 保存的两版原文。片段内的空格和换行改动会改变指纹，Git 检出时自动把 LF 转成 CRLF 则不会触发检查。只移动片段且原文不变时，片段指纹保持不变。`verify` 全量运行，只有 `verify --staged` 使用增量选边。

## 什么时候值得建立关系

Agent 先报本次改动里已经发现的候选约定，`plan` 在写检查脚本**之前**决定值得投入多少工作。无需枚举文件对，已登记的验收也不会因为剩余预算少而停跑。

```bash
python3 -m relcheck plan --tokens 350 --seconds 25 \
  --candidate export-page high --candidate toolbar-wording low \
  --dependency page-number 'examples/pages/pages.py::const=FIRST'
```

使用内置示例成本时，`FIRST` 已被页码检查自动跟踪，工具栏措辞可以暂缓。导出错页会悄悄给用户错误结果，优先给它建基础检查。把预算调到 950 token、65 秒，会建议一并用反例校准。若以后旧关系的维护开销增加，同一预算下会减少可选工作。

`plan` 只提建议。Agent 负责判断候选风险、落实检查和回填真实成本。`--limit` 限制每轮动作数量，`--max-edges` 限制关系总数，`--report` 可以用已有漏检证据触发增强。详见[预算与反馈](docs/agent-budget.md)。

### 怎样根据实际开销调整投入

`verify` 和 `calibrate` 的 JSON 报告含 `run_id` 和耗时。运行 `python3 -m relcheck record --action maintain --report relcheck-report.json` 可把一次验收的工具耗时写入本地历史。`plan` 随后用近期同类动作的成本估计剩余预算。Agent 没有提供实测 token 时，继续用默认估价。

只有当一份 Codex JSONL 对应一次完整动作时才用 `record --action basic --run-id task-01 --codex-jsonl /path/to/events.jsonl` 记账。把日志保存在仓库外，避免将整个开发任务的 token 算成写一条检查的成本。详见[评测设计](docs/benchmark.md)。

## 给 Agent 的工作说明

1. **找约定。** 当两处内容可能分别修改，且漏改一端会导致用户看到错误结果时，写下一句可验证的预期。普通内部变量引用优先交给静态依赖跟踪。
2. **先定投入。** 没有新约定时复用已登记的检查。需要取舍时，给 `plan` 传入剩余时间和 token，仅落实选中的工作。完成一项后按实际余量重算。
3. **找独立依据。** 从文档、调用方或固定样例取得预期，用实际入口观察结果。准备一个正常样例和几个能区分常见错误实现的反例。
4. **登记并校准。** 把检查脚本和关系放入项目。先跑 `verify --edge ID --brief`，需要校准时再用 `calibrate` 看哪些错误仍会通过。解析不到的跨文件或动态依赖用 `watch` 补充。
5. **处理改动。** 提交前跑 `verify --staged --brief`。从报告中的触发理由、期望与实际定位问题。有意改变约定时同步更新文档、实现与故障样例中的替换点，列出需要复核的变化。没有提交动作时跑一次全量验收。

### 怎样登记一条关系

[根清单](relations.toml)已含 `page-number` 和两条报告模板关系。以下命令把页码关系写到新清单，方便试用 `create`。所有节点与脚本路径都相对清单所在目录，Windows 也用 `/` 分隔目录，不带盘符。

```bash
tmp=$(mktemp -d)
cp -R examples/pages "$tmp/pages"
python3 -m relcheck create 'README.md::md=#page-number' 'pages.py::py=read_page' \
  checks/page_number.py --id page-number --config "$tmp/pages/trial.toml"
python3 -m relcheck verify --config "$tmp/pages/trial.toml"
```

Python API 为 `from relcheck import create`，然后调用 `create(filea, fileb, checkab)`。第三个参数是 Python 脚本路径。可选参数有 `id`、`config` 和 `watch`。脚本在副本根目录运行，从标准输入 JSON 的 `source` 和 `target` 读取各自的 `spec` 和 `text`，打印预期和实际。

| 节点写法 | 定位范围 |
|---|---|
| `README.md` | 整个 UTF-8 文件 |
| `README.md::md=页码约定` | 唯一的 Markdown 标题及其子节，匹配以 `#` 开头的标题，忽略围栏代码 |
| `README.md::md=#page-number` | 标题后显式标注 `{#page-number}`，改名保留 ID 后仍能定位 |
| `pages.py::py=read_page` 或 `pages.py::py=Book.read_page` | 模块函数或类方法，含装饰器 |
| `settings.py::const=FIRST` | 模块顶层的单个简单赋值或带值的类型标注赋值 |

**如果把常量移到另一个文件呢？** 当 `pages.py` 从 `settings.py` 导入 `FIRST`，可静态解析的 `read_page → settings.FIRST` 仍会触发同一条检查。改动同文件的其他独立常量通常可以跳过。动态导入或运行时选择的配置无法确定时，用 `watch = ["settings.py::const=FIRST"]` 明确补充，必要时监视整个文件。详见[依赖范围](docs/python-dependencies.md)。

**文档拆段后怎么办？** 子节仍包含在父节中。同级新节不再属于原片段，保留旧 ID 的片段变短会触发复验。页码脚本读不到唯一约定时会请求复核。若两段都重要，可给新节独立 ID，加入 `watch` 或为新的行为另建关系。找不到节点或匹配多处时会待复核，工具不会猜测拆分后的归属。

## 长程评测用什么样例

主实验选 [ChainSWE 公开三题链](docs/benchmark.md)，让两组 Agent 在同一个 cmd2 项目上连续维护帮助菜单和历史命令。每组保留自己前面的修改，每题重开会话。已选好[任务 ID 与环境信息](evaluation/chainswe-selection.json)，尚未运行。原有[批量导出交接实验](docs/handoff-demo.md)保留为教学演示。以下本地回放不计入公开基准成绩。

## 怎样判断关系检查够不够强

分开测两个问题。该运行的检查有没有被选中？选中后能不能发现错误？

**选边实验**用来衡量触发范围。运行 `python3 -m evaluation.compare_selection`，在临时 Git 仓库中对同样的 8 组改动复用同一脚本。

| 监视范围 | 选中次数 | 跳过的异常 |
|---|---:|---:|
| 两个完整文件 | 8 | 0 |
| 只看文档小节和函数原文 | 5 | 1 |
| 片段加整个代码文件 | 7 | 0 |
| 片段加自动追踪的依赖（默认） | 6 | 0 |

**脚本校准**用来衡量检查对已知故障的检出能力。`calibrate` 先确认原版通过，再在临时副本中逐个注入[已知故障](examples/pages/faults.toml)。每次从相同原版出发，强制运行这条检查，绕开增量选边。

| 故障 | 只检查第一页 | 依次检查三页 |
|---|---|---|
| 页码偏移一位 | 检出 | 检出 |
| 无论输入什么都返回第一页 | 漏检 | 检出 |
| 第三页又绕回第一页 | 漏检 | 检出 |

只有故障版本触发脚本显式退出 `1` 才计为检出。脚本崩溃、替换点不唯一或待复核都不能算检出。故障集采用 `[[faults]]`，每项有 `id`、`file`、`before`、`after`，文件路径相对故障集目录。以上结果只说明这些具体样例，无法证明所有依赖和错误都已覆盖。

## Hook、CI 与报告

在已有 Git 仓库中运行 `python3 -m relcheck setup` 启用提交前验收。`setup --status` 可查询，`setup --remove` 只移除由本工具安装且未被修改的钩子。新克隆需要单独启用，已有自定义钩子会保留。详见[Git 与 CI 接入](docs/integration.md)。

- 提交时比较 HEAD 与暂存两版 `relations.toml`，用 `git checkout-index` 导出快照。未暂存的修复不会掩盖坏提交。relcheck 自身由当前 Python 环境提供。
- 新增或修改关系、修改检查脚本、修改监视项都会触发检查。删除必验边、移除脚本边的显式依赖、替换验证器或改变模板计数预期会提示复核。未映射改动和共用验证器改动回退全量。
- [CI 示例](.github/workflows/verify.yml)在干净检出上全量验收，保存带提交 SHA 的报告，校准页码检查并运行回归测试。可在本地用 `python3 -m unittest discover -s tests -v` 复现测试。
- `verify` 和 `calibrate` 可加 `--brief`，成功只显示汇总，失败保留定位证据。加 `--json 文件名` 仍可保存完整报告和耗时。
- `--json` 只向标准输出写 JSON，`--json 文件名` 同时打印文本和保存报告。标准输出和报告文件都使用 UTF-8。报告含命中理由、依赖路径、预期与实际、复跑命令。模板边另有 wheel 成员、标题、标记计数与产物摘要，见[六个报告样例与故障复现](docs/report-demo.md)。

| 退出码 | 检查脚本 | relcheck 命令 |
|---|---|---|
| `0` | 约定成立 | 所选检查通过，或未命中任何关系 |
| `1` | 明确发现行为违反约定 | 有失败、漏检或待复核 |
| `2` | 运行错误 | 配置、执行或校准出错 |
| `3` | 请求人工复核 | 转为待复核并返回 `1` |

## 适用边界

静态分析支持同模块和项目内可解析的 Python 导入。动态导入、属性分派、反射和运行时改写仍可能漏掉，需要显式监视和 CI 全量复验。临时副本用于隔离日常文件改动，构建和检查脚本可执行任意项目代码，请仅对可信项目运行。单条命令限时 90 秒，暂存快照暂不支持符号链接和子模块。

清单模式提供 Python 脚本检查和安装后 HTML 标题探针。`calibrate` 目前仅支持 `python-check`。清单模式不调用模型裁决。图模式可选模型判断。尚未执行公开基准或正式 Agent A/B 实验。

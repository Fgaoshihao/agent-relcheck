# relcheck · 关系验证器 0.5.0

Agent 在修改代码时可以把容易漏掉的约定保存到仓库。下次修改涉及这些约定时，一条命令就能复验。Agent 决定建立哪些关系、怎样验证、何时更新或删除。工具负责定位片段、选取需要运行的检查并返回证据。

## 课程汇报与实验数据

[下载 PowerPoint（20 页，含讲者备注）](docs/RelCheck.pptx) · [云端实验总结](evaluation/cloud-skill-2026-12-17-summary.md) · [配对数据](evaluation/cloud-skill-2026-12-17/metrics/skill-vs-none-backup-paired-aggregate.json) · [本地五关用量](evaluation/slop_code/database_migration.md) · [离线图表](evaluation/cloud-skill-2026-12-17-summary.html)

### 课堂演示 · 第 10 天还能恢复备份吗？

假设中文手册写着“默认保留 30 天”，英文手册却写着 7 天。在项目根目录用 Python 3.11 或更高版本和 Git 运行[双语演示](examples/bilingual/demo.py)。

```sh
python -m examples.bilingual.demo
```

演示在临时仓库中运行，不联网、不安装钩子。第二步会出现预期中的 `FAIL`，因为[天数检查脚本](examples/bilingual/days.py)读到了两个不同的值。同步英文之后检查通过。只改联系方式不会触发检查。最后，中文新增“免费版除外”，天数仍相同，工具会展示预先登记的复核问题。两份说明是否完整一致需要维护者确认，能否找回文件还要通过实际恢复测试验证。

### 有了测试，为什么还要登记关系？

第 3、7 页对比了测试和触发方式。能否发现错误取决于断言。RelCheck 让 Agent 记录哪些片段或依赖变化时需要重跑这条测试，也能留下需要人判断的问题。在[同一份错误改动的回放](evaluation/cloud-skill-2026-12-17/reports/RelCheck-旧行为回归案例.md)中，手动补跑能复现错误，登记关系并启用提交钩子后，同一个脚本在提交前拦住了错误。已有 CI 也能配置这些规则。如果全量测试足够快、覆盖也充分，就可以直接沿用。

### 片段变化与故障检测

双语演示的 `relcheck check` 先比对 Git 文件哈希，再定位改动行。第 8 页的[页码示例](examples/pages/)使用 `relcheck verify --staged`，它会比对函数、依赖常量和文档小节的 SHA-256。单独修改工具栏时会跳过页码检查。只改起始页码 `FIRST` 时，函数原文没变，依赖变化仍会触发[读页检查](examples/pages/checks/page_number.py)。检查按文档读取第一页，发现实际读到 B，预期是 A。

运行 `python -m evaluation.compare_selection` 可在[同一组 8 次改动](evaluation/compare_selection.py)上比较触发范围。整文件运行 8 次，纯片段运行 5 次但漏掉常量变化，片段加自动依赖运行 6 次且未漏掉这组中的异常。这里统计检查次数，实际耗时还取决于检查内容和选择开销。

第 10 页的[六个场景](tests/test_examples.py)实际打包安装报告程序，在中文模板中插入唯一标记，检查中英文标题。四个预设故障均检出，原版与同步更名两个正常对照均通过。这个结果只适用于这些预设场景。安装开发依赖后可执行 `python -m pytest -q tests/test_examples.py tests/test_staged.py` 复核。

### 为什么选 SlopCodeBench？

第 11 页说明选题依据。[SlopCodeBench](https://github.com/SprocketLab/slop-code-bench) 让 Agent 在已有实现上逐关增加功能，适合分别观察新功能和旧行为。我们选取已知有兼容风险的备份调度器，观察新旧命令共用入口时能否保留旧用法。另选完整五关的数据库迁移，跟踪跨会话复核和用量。做题时 Agent 可以根据公开需求和样例自写测试，看不到评分用例。提交后用[固定版本题库](https://github.com/gabeorlanski/scb-problems/tree/9cd9ca3a51c3d3e2a99d2488a25baf73a2204451)的上游 pytest 用例离线评分。两项对照分别报告，不据此估计整个题库的平均收益。

### SlopCodeBench 云端备份调度实验

在 SlopCodeBench 备份调度任务中，新增真实备份时仍须兼容旧的模拟运行。我们从两个独立的第 2 关实现出发，各做一对有无 Skill 的对照。两组都能使用 RelCheck，提交后统一用第 3 关的用例离线评分。两对结果相同，表中列出每对的成绩。

| 第 3 关 | 普通组 | RelCheck 指引组 |
|---|---:|---:|
| 原先通过、修改后仍通过 | 5/38 | 38/38 |
| 其中跨关评分规则未变的子集 | 4/5 | 5/5 |
| 新增用例 | 13/18 | 12/18 |
| 全部用例 | 18/68 | 50/68 |

指引组在修改前留下了可复跑的检查。多保留的 33 项中有 32 项涉及同一类地址处理。四次运行均未登记自动关系，因此这次对照只支持 Skill 引导下的旧行为检查。自动触发的作用见[独立回放](evaluation/cloud-skill-2026-12-17/reports/RelCheck-旧行为回归案例.md)。[归档](evaluation/cloud-skill-2026-12-17/README.md)中的候选指引和补丁仅用于追溯实验，日常使用以[当前仓库的 Skill](.agents/skills/relcheck/SKILL.md) 为准。

云端四次运行采用相同的默认模型和推理设置。归档没有具体模型名及逐会话 token，无法据此估计成本。

### SlopCodeBench 本地数据库迁移实验

第 15 至 17 页使用[首轮完整五关对照](evaluation/slop_code/database_migration.json)。普通组与强制复核组均使用 Codex CLI 0.177.4、`gpt-6-luna`、`medium`，每关开新会话。末关分别通过 103/136 和 114/136，严格全过均为 1/5。总 token 分别为 667,355 和 1,368,183，做题时间分别为 432.235 和 649.962 秒。每会话只取最终累计值，缓存输入与推理输出不重复相加。

[后续三个版本](evaluation/slop_code/database_migration_comparison.html)均未超过同一普通组。两项实验的任务与使用要求不同，不能把本地用量套到云端成绩上。

## Agent 常用命令

| 操作 | 命令 |
|---|---|
| 看关系 ID、位置和设计问题 | `relcheck list`，程序读取用 `relcheck list --json` |
| 定位设计问题涉及的 Python 源码 | `relcheck list --outline` 附上函数名和行号，便于按需阅读 |
| 保留测试无法决定的设计前提 | `relcheck create app.py::select app.py::retire '切换完成后，是否仍需保留上个版本以支持回滚？' --type review` |
| 建立脚本关系 | `relcheck create README.md app.py checks/rule.py --id rule` |
| 初始化本地关系图 | 在 Git 根目录执行一次 `relcheck init --no-hook --no-discover --no-llm` |
| 登记有针对性的项目测试 | `relcheck create codec/write.go:18-24 codec/read.go:36-44 'go test ./codec -run ^(TestRoundTripNonDefault\|TestRejectInvalid)$' --type executable`，替换为项目实际片段和测试 |
| 首验并增量复验图关系 | `relcheck check` 一次运行新建、更新、待重试及改动触发的图关系 |
| 增量检查时同时复核一个问题 | `relcheck check --review graph:e1`，图中仅有一条设计复核时可省略 ID |
| 修改端点或规则，保留 ID | `relcheck update toml:rule --to app.py::py=read`，图关系可用 `relcheck update graph:e1 --check exists:app.py` |
| 只删除关系，保留代码和脚本 | `relcheck delete toml:rule` 或 `relcheck delete graph:e1` |
| 全量、单条与提交前复验 | `relcheck verify --brief`、`relcheck verify --edge toml:rule`、`relcheck verify --staged --brief` |

图 ID 由程序分配，请以 `list` 的返回为准。同名关系需要指定 `toml:` 或 `graph:` 前缀。Python 入口提供 `create`、`list_relations`、`update` 和 `delete`。现有清单和图按原格式保存，无需迁移。详见[兼容说明](docs/merge.md)。

推荐使用 Python 3.11 或更高版本。图命令需要 Python 3.10+。从源码根目录可以直接运行以下只读帮助命令。

```bash
python3 -m relcheck --help
python3 -m relcheck verify --help
python3 -m relcheck check --help
```

需要在其他项目中使用时，可在本项目的虚拟环境里安装 `python3 -m pip install -e ".[pdf]"`。在目标 Git 仓库运行 `relcheck init --no-hook --no-llm` 可以建立关系图，自动识别 Office 文档指向项目内其他文件的链接。图模式已移除 Python 调用关系的批量发现。TOML 仍会跟踪已登记函数读取的常量及其依赖。

**不配置模型也能使用。** `--no-llm` 只关闭初始化时的模型发现。后续使用脚本检查无需模型。若一条关系需要模型评判，未配置提供方时会提示人工复核并阻止提交。

**同一份证据只评一次。** 图模式在本机缓存模型判定。两个端点的新旧片段、规则、提示词和模型配置完全相同，重复检查可直接复用结果。失败仍会阻止提交。用 `relcheck check --json` 查看 `judge_cache`，用 `relcheck check --refresh-judgments` 刷新本次触发的判定。详见[缓存范围](docs/graph.md#评判缓存)和[八题离线回放](evaluation/long_chain/README.md)。

**同一仓库只需一个提交钩子。** 在仓库根目录执行 `relcheck setup`。同目录下的清单和图都会进入暂存区检查。已有图钩子也能识别新加入的清单。旧命令 `check` 仍只做图的增量检查。纯脚本或静态关系不需要模型。

## 当测试全过，仍有设计问题需要决定

同一文件内的两个函数也能建立关系。比如发布系统可以测到读写成功，但仅凭读写结果无法决定业务承诺的回滚期是否已经结束。可以把决策依据留给后续维护者。

```sh
relcheck init --no-hook --no-discover --no-llm
relcheck create rollout.py::choose_writer rollout.py::retire_reader '保留旧读取逻辑是为了支持回滚。关闭旧写入端后，回滚窗口也已经结束了吗？' --type review
relcheck check
```

登记时保存片段。之后运行 `check` 时，相关片段实际改变才显示 `REVIEW`、位置和原问题。提醒不执行文字、不请求模型、不阻止提交，也不表示存在错误。按新需求作出决定后，可用 `update` 修订问题，或用 `delete` 取消已失效的约定。明确的输入输出仍由普通测试覆盖。[触发与报告规则](docs/graph.md#设计前提复核)

同一 Python 文件中新增函数，若它重复了已登记函数的多处调用，终端也会提示比较两条实现路径。这类线索单独显示，不算关系命中。适合检查新增功能与旧入口组合使用时，原先的约定是否仍成立。

若已登记的 Python 函数把取数逻辑移到新函数，原来的筛选条件可能在重构中消失。`check` 会在能匹配同名结果和相同字段时，提示旧筛选条件和新位置，方便确认新函数是否仍收到正确的数据范围。[适用范围与限制](docs/graph.md#设计前提复核)

当一个新入口复用旧函数，写在共用函数里的新输出也可能出现在旧入口。`relcheck check` 会在已有 Python 复核关系附近提示 `Shared output`，列出输出语句和两个调用位置。可以先从旧入口验证可见行为。工具不会执行代码、替你登记新关系或判定接口已经破坏。

## 用行为检查捕获错页

文档说第一页编号是 `1`。有人只把常量 `FIRST` 从 `1` 改成 `0`，读取函数一行没改，调用 `read_page(pages, 1)` 却返回了第二页。下一位 Agent 即使没读过之前的对话，也能在提交前看到这次错页。

relcheck 把约定和检查脚本一起保存在项目里。人或 Agent 写明要验证什么，工具找出这次需要重跑的检查。启用 Git Hook 后，每次提交都会自动验证。

| 角色 | 在页码例子中做什么 |
|---|---|
| Skill | 给 Agent 一套工作说明，指导它识别文档和程序之间的约定，写出能暴露错页的样例 |
| 人或 Agent | 用 `create(文档小节, 读取函数, 检查脚本)` 登记关系，提交清单和脚本 |
| relcheck | 跟踪 `read_page` 用到的 `FIRST`，在临时副本中调用脚本，报告预期与实际 |
| Git Hook 和 CI | Hook 检查拟提交的快照，CI 在干净检出上复跑全部关系 |

项目自带仓库级 Skill，放在 `.agents/skills/relcheck/`。在项目根目录打开 Codex，可用 `$relcheck` 指定这套流程。迁移到别的仓库时，把这个目录连同下级文件复制到目标仓库的相同位置，并在 Python 环境安装本工具。使用脚本、静态或本地命令验证时，CLI、Git Hook 和 CI 都可以离线运行。

## 先看效果

在项目根目录运行。页码示例用三项列表模拟三页内容，不需要 PDF 库或 Git。需要 Python 3.9+，推荐 3.11+。旧版 Python 需安装 `tomli` 或使用带有该模块的 pip。

```bash
# 查看关系、自动发现的依赖和每一页的实际结果
python3 -m relcheck verify --edge page-number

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

## 给 Agent 的工作说明

1. 优先登记容易漏跑的跨文件测试，或从耗时很长的全套测试中选出关键用例。编译器或必跑的快速测试已经覆盖的约定通常无需额外维护。选择能独立改动的两个端点，用尽量少的测试覆盖约定中的独立要求，例如非默认值往返和非法输入拒绝。同一约定需额外触发时，用 `--watch` 补充监视片段。
2. 图关系可指定文件行段、Python 函数或整个文件，支持直接登记 `.proto` 和初始化后新增的受支持文本文件。多个 `create` 后只需一次 `check`，同一测试无需手动重复。只看一条关系用 `verify --edge ID --brief`。
3. 图检查提示 `No graph checks ran` 时，本轮没有执行任何图关系验证。输出最多显示三个变更位置，无需逐项建关系。工作区含本地清单时用 `verify --brief` 全量复验。静态分析无法解析的清单依赖可用 `--watch` 补充。验收拟提交快照时用 `verify --staged --brief`。
4. 根据报告中的触发理由、预期与实际定位问题。约定变化时同步更新检查，只有约定确已废弃时才删除关系。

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

[项目筛选](evaluation/swe_milestone/selection.md)覆盖 SWE-Milestone 的全部 98 个计分里程碑。scikit-learn 1.5.2 → 1.6.0 的工具组[提交 4/12 关后暂停](evaluation/swe_milestone/sklearn-paused.md)，普通组未启动，没有完整 A/B 成绩。

另有一次[小型独立 Agent 验证和离线回放](evaluation/parcel-pilot/README.md)。三个连续需求中 Agent 自主建立 4 条关系，更新 2 条。事后在副本里注入的 6 个业务错误中，原始关系检出 4 个，项目全套测试检出 6 个。这个小项目用于分析关系选得是否有效，单独记账。

两组已完成 [SWE-Milestone 的 Navidrome 长程任务](evaluation/swe_milestone/README.md)，各 9 个计分里程碑。普通组得 45.90 分，完整通过 3 关。工具组得 44.27 分，完整通过 1 关。Agent 自行建立并跨关复验了 1 条关系，本次未观察到正确性提升。详见[逐关结果与开销分析](evaluation/swe_milestone/navidrome-ab.md)和[统计数据](evaluation/swe_milestone/navidrome-ab.json)。

[跨关复核](evaluation/swe_milestone/maintenance.md)发现两组都有相同的 4 个测试先通过后失败。两个项目中都没有观察到已有关系复验失败后带来的修复。Parcel 的全套测试只需约 24 毫秒，直接跑完更省时。

两组使用同一模型、相同预算和官方独立测试，只有工具组获得 RelCheck 和使用引导。运行 `./evaluation/swe_milestone/run.sh check` 可核对任务和环境，不会调用模型。保留[旧 ChainSWE 方案](docs/benchmark.md)和[交接演示](docs/handoff-demo.md)供对照。

## 怎样验证增量检查的触发范围

运行 `python3 -m evaluation.compare_selection`，在临时 Git 仓库中对同样的 8 组改动复用同一脚本。

| 监视范围 | 选中次数 | 跳过的异常 |
|---|---:|---:|
| 两个完整文件 | 8 | 0 |
| 只看文档小节和函数原文 | 5 | 1 |
| 片段加整个代码文件 | 7 | 0 |
| 片段加自动追踪的依赖（默认） | 6 | 0 |

页码检查对错误实现的检出能力由[回归测试](tests/test_verification.py)覆盖，包括页码偏移、始终返回第一页和第三页绕回第一页。

## Hook、CI 与报告

在已有 Git 仓库中运行 `python3 -m relcheck setup` 启用提交前验收。`setup --status` 可查询，`setup --remove` 只移除由本工具安装且未被修改的钩子。新克隆需要单独启用，已有自定义钩子会保留。详见[Git 与 CI 接入](docs/integration.md)。

- 提交时比较 HEAD 与暂存两版 `relations.toml`，用 `git checkout-index` 导出快照。未暂存的修复不会掩盖坏提交。relcheck 自身由当前 Python 环境提供。
- 新增或修改关系、修改检查脚本、修改监视项都会触发检查。删除必验边、移除脚本边的显式依赖、替换验证器或改变模板计数预期会提示复核。未映射改动和共用验证器改动回退全量。
- [CI 示例](.github/workflows/verify.yml)在干净检出上全量验收，保存带提交 SHA 的报告，并运行回归测试。安装开发依赖后，可在本地用 `python3 -m pytest -q tests evaluation/slop_code` 复现测试。
- `verify` 可加 `--brief`，成功只显示汇总，失败保留定位证据。加 `--json 文件名` 仍可保存完整报告和耗时。
- `--json` 只向标准输出写 JSON，`--json 文件名` 同时打印文本和保存报告。标准输出和报告文件都使用 UTF-8。报告含命中理由、依赖路径、预期与实际、复跑命令。模板边另有 wheel 成员、标题、标记计数与产物摘要，见[六个报告样例与故障复现](docs/report-demo.md)。

| 退出码 | 检查脚本 | relcheck 命令 |
|---|---|---|
| `0` | 约定成立 | 所选检查通过，或未命中任何关系 |
| `1` | 明确发现行为违反约定 | 有失败或待复核 |
| `2` | 运行错误 | 配置或执行出错 |
| `3` | 请求人工复核 | 转为待复核并返回 `1` |

## 适用边界

静态分析支持同模块和项目内可解析的 Python 导入。动态导入、属性分派、反射和运行时改写仍可能漏掉，需要显式监视和 CI 全量复验。临时副本用于隔离日常文件改动，构建和检查脚本可执行任意项目代码，请仅对可信项目运行。单条命令限时 90 秒，暂存快照暂不支持符号链接和子模块。

清单模式提供 Python 脚本检查和安装后 HTML 标题探针。清单模式不调用模型裁决。图模式可选模型判断。图关系需要复核时退出码为 2。

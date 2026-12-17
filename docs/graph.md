# 持久关系图与片段定位

我们想做一个小工具，帮写代码的 Agent 在改动后发现漏改的地方。比如，读页接口把 PDF 页码从 0 开始改成从 1 开始，导出代码如果还在减 1，就会成功导出错误的那一页。

我们用一张关系图记录哪些文件、文档小节或代码片段需要保持一致，并给每条关系挂一个检查。改动涉及其中一端时，工具自动运行对应检查。失败时，它会告诉 Agent 哪条关系出了问题、预期是什么、实际发生了什么。

## 设计文档

完整的设计与计划见 [plan.zh.md](../plan.zh.md)（English: [plan.en.md](../plan.en.md)）。

本页说明远端图模式。上游设计文档沿用合并前的 `src/relcheck/` 路径。合并版直接使用根目录下的 `relcheck/`。

## 代码结构

```
agent-relcheck/
  pyproject.toml           # entry point: relcheck = relcheck.cli:main
  relcheck/
    __main__.py            # python -m relcheck
    cli.py                 # init, check, link, unlink, relink, hook, report
    engine.py              # pipeline: views -> diff -> actions -> repair -> checks -> report
    model.py               # File, Section, Edge, Check, Result (dataclasses)
    store.py               # read/write .relcheck/graph.json + index.json
    git.py                 # git blobs, git diff -U0, hunk parsing
    diff.py                # hunks -> per-section action (same/shifted/edited/deleted)
    adapters/              # file -> diffable view
      text.py  markup.py  office.py  pdf.py  binary.py
    discovery/             # finding edges
      office_xml.py  llm.py
    repair/                # fixing orphans
      code.py  llm.py
    checks/                # running edge checks
      static.py  executable.py  llm_judge.py
    llm/
      client.py            # one small interface, providers plug in
    report/
      agent.py  human.py   # terminal/JSON and Markdown reports
    hook.py                # installs the pre-commit shim
  tests/
    fixtures/              # tiny sample repos, incl. a .docx
```

被检查项目中的数据与可执行检查：

```
.relcheck/
  graph.json
  index.json
  checks/                 # committed, one file per edge
    e2_export_page.py
  mirror/                 # generated, gitignored
  state/                  # baselines, gitignored
  reports/                # gitignored
```

## 配置

Relcheck 从被检查项目的 `.relcheck/config.json` 读取配置：

```json
{
  "llm": {
    "provider": "deepseek",
    "mode": "api",
    "model": "deepseek-chat",
    "confidence_threshold": 0.8
  }
}
```

| 键 | 含义 | 默认值 |
| --- | --- | --- |
| `llm.provider` | 使用的 LLM：`deepseek`、`claude` 或 `openai`（每套环境只用一个） | 仅模型功能需要设置 |
| `llm.mode` | `api` 调用 HTTP API；`cli` 调用 Agent 命令行（`claude -p`、`codex exec`） | `api` |
| `llm.model` | 模型名称 | 提供方的默认模型 |
| `llm.confidence_threshold` | LLM 置信度达到该值时，失败的检查才阻止提交，LLM 修复孤立边的结果才被采纳；低于该值只警告 | `0.8` |
| `llm.api_key_env` | 存放 API 密钥的环境变量名（api 模式） | `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` |
| `llm.base_url` | 覆盖 API 地址（api 模式） | 提供方默认地址 |
| `llm.command` | 覆盖命令行程序（cli 模式；`deepseek` 无 cli 模式） | `claude` / `codex` |
| `llm.timeout` | 单次调用超时（秒） | `120` |
| `llm.judge_cache` | 复用相同请求的模型判定，设为 `false` 停止读写 | `true` |

### 评判缓存

`check`、`check --staged` 和图模式提交钩子共用当前工作树的本地缓存。工作区与暂存区仍分别取证。未解决的失败会再次出现在结果里，阻断规则不变。脚本检查、模型发现、孤立边修复均不使用此缓存。

- 以 SHA-256 比较模型身份、系统提示、规则和发给模型的完整证据，包括两个端点的新旧文本。工作区基线前移后，前一次的「旧 → 新」和这一次的「新 → 新」是不同请求，可能需要再评一次。
- 缓存保留判定、置信度与解释，每次按当前阈值和是否阻断重新算结果。超时、解析失败和执行错误不入缓存。未配置提供方时仍要求人工核对。API 模式使用实际配置或默认模型，CLI 模式须显式设置 `llm.model`。自定义客户端需实现 `judge_cache_identity()`，返回能区分模型和请求设置的非敏感字符串元组。
- `relcheck check --json` 的 `judge_cache` 可为 `hit`、`miss`、`refresh`、`disabled`。普通文本报告显示命中数。模型别名指向新版本，或希望重试已有判定时，用 `relcheck check --refresh-judgments`，也可加 `--staged`。这只影响本次已触发的关系。
- 数据保存在当前工作树 Git 元数据目录下的 `relcheck-judgments.sqlite3`，最多 256 条，不随提交传输。库中不保存请求原文或密钥，解释中可能引用代码。删除该文件可清空缓存。缓存不可用时回退到实际评判。

## 使用

### 日常登记与复验

#### 设计前提复核

已有测试能够直接判断的约定无需重复登记。对需要结合后续需求再做决定的事项，保存具体的前提及其影响范围。两个片段可以在同一个文件。

```sh
relcheck create publish.py::route publish.py::cleanup '当前仍承诺可回滚。流量切换后，能否移除旧版本？' --type review --watch policy.md:7-9
```

创建只保存基线。一次增量 `check` 会对发生变化的关系输出原问题、两个位置及变动位置。纯行号平移和正文不变的相邻编辑不触发。未解决的端点删除会标明缺失，应重新定位或删除该关系。已显示的提醒会推进本地基线，下一次没有新改动就不再提示。这代表提醒已经送达，无法证明读者已经解决问题。

用 `list` 查阅保存的前提，用 `verify --edge graph:e1 --brief` 主动复核一条。全量核验和明确指定关系时也会显示问题。JSON 标为 `status: warn` 和 `review: true`，只提供复核线索。规则以文本保存，不运行命令、不借助额外模型，也不把复核当作测试通过或失败。

接手已有关系时，可先用 `relcheck list --outline` 查看复核涉及的 Python 文件中的函数、方法和行号，再按需读取片段。它只尝试前 3 个相关 Python 文件，每个最多 256 KiB，附加内容约限 1,800 个字符。遇到符号链接、超限或解析失败时跳过该文件，保留原来的关系列表。此选项不执行项目代码，不推进检查基线，与 `--json` 互斥。

需要同时增量检查和复核原问题时，用 `relcheck check --review graph:e1`。若只有一条设计复核，可用 `relcheck check --review`。指定多个问题可重复传 `--review graph:ID`。同一问题只显示一次，原本会触发的其他检查仍会运行。指定的 ID 必须指向图中的设计复核，不能和 `--staged` 合用。错误 ID 不推进基线。仅点名查看的提醒不会记作片段变动。纯复核结果省去重复的警告汇总与报告路径，完整人读报告仍可从 `relcheck report` 读取。

只有点名复核返回结果、没有关系因变动触发时，终端也会列出尚未触发关系的改动位置。新建关系使用登记时的源码作为首次比较起点。登记前的编辑不算新变化，登记后到第一次检查之间的改动仍可产生线索。

在同一个 Python 文件新增函数或方法时，旧函数可能一行没改，但两条实现路径需要遵守同一项决定。普通 `relcheck check` 的终端输出会为未触发的具名复核片段提供一条线索。若新增函数与旧函数有至少三个不同的相同调用表达式，输出 `Possible parallel path`、两处位置、关系 ID 和旧问题摘要。只比较参数非空的直接调用、赋值或返回语句中的调用，按语法树匹配，缩进和换行差异不影响匹配。单文件新旧文本分别限约 26 万字符，每轮最多提示三处。语法不完整、跨文件、改名或改写调用可能没有提示。

这条线索不会自动建边或改变判定，不进入 `--json` 的检查结果。结合需求比较两个路径，能确定预期时把新旧操作连起来验证。确认二者承担同一约定后，可选择统一实现，或用 `relcheck update graph:e1 --watch module.py::new_path` 把新路径加入监视范围。更新时要一并保留已有监视项。

**重构中的筛选条件。** 已登记的具名函数发生变化且直接调用同文件新增的函数时，`check` 还会比较两处推导式。例如旧代码先按组织筛选成员，再生成 `names`。新函数直接从传入的所有成员生成 `names` 时，终端会提示 `Possible filter loss`、原条件或原行号、新函数和行号。此时要确认调用方是否已经限定了成员范围。若筛选转移到其他层，现有行为可能仍然正确。

这项提示仅检查同名局部结果、相同属性或常量下标，支持单层推导式、生成器和一步中间筛选。复杂表达式及含字符串的条件只显示原行号。跨文件、输出改名、动态分派、复杂控制流都可能漏报。提示与并行实现线索共用三条上限，仅在终端增量检查中显示。它不执行源码、不新建关系、不改变 JSON、计数或退出码。确认实现迁移后按需调整关系，工具不会持续监视未经登记的新函数。

**共用函数的输出变化。** 例如温室控制器给高温应急入口增加提示，如果将打印放在共用的开阀函数中，原先的定时浇水也可能打印。终端的 `Shared output` 会给出共用函数、输出语句行号、保留的调用位置和新增的调用位置。先用原入口确认其输出约定，再判断是否需要把行为限定到新路径。

这条线索只比较已纳入复核的 Python 文件中的普通模块级函数。共用函数本身、保留的调用方或前后都调用的直接下游函数至少有一个是具名复核片段。共用函数须保留至少一个原调用方，新增另一个调用方，并增加直接写入标准输出或错误输出的语句。识别函数体顶层的 `print`、`sys.stdout` 和 `sys.stderr` 的 `write`、`writelines`，以及一层同文件具名包装调用。不会显示打印的参数。一次最多给出三条路径线索，每个共用函数至多一条。

这里只比较语法结构，不能确定某个输入是否真的走到输出语句。条件或异常分支、异步函数、方法、跨文件调用、同一调用方内部新增分支、输出次数不变的格式变化都可能漏报。仅在增量 `check` 的文本中显示，不增加复核计数，不影响 JSON 或退出码。无需为使用此提示预建调用图。

#### 已有专项检查

选择可以独立变化的两处片段，以及能暴露单端漏改的现有测试。下面的命令演示如何关联写入和读取逻辑。替换为项目真实位置与测试名，确认筛选条件能选中该测试。

```sh
relcheck init --no-hook --no-discover --no-llm
relcheck create codec/write.go:18-24 codec/read.go:36-44 'go test ./codec -run ^(TestRoundTripNonDefault|TestRejectInvalid)$' --type executable
relcheck check
```

除首次登记的 `review` 外，`create` 登记的图关系和 `update` 更新的图关系会进入待验状态。可以先登记多条，一次 `check` 就能完成首验和已有关系的增量复验。之后只复跑改动触发或仍待验的关系。检查失败后即使没有新改动，下次也会重试。若用 `verify --edge graph:e1` 提前验证成功，该关系无需重复首验。

- `.proto` 按普通文本跟踪，支持精确到一行。新增的受支持文本文件可以直接登记，仍遵守 Git 的忽略规则。工具不解析协议语义，具体约定由登记的测试验证。
- 登记时使用工作区的当前行号。相对上次检查已有编辑时，片段暂存登记时的 Git 对象 ID，下一次定位时只计算登记后的变化。同文件较早的关系继续按各自的基线检查。
- 如果显示 `No graph checks ran`，本次没有运行图检查。工具最多列出三个改动位置，每个文件视图显示首个含新行的改动范围，纯删除、新文件和二进制改动按视图提示。只显示位置，不推断关系。没有新改动时不重复列出。JSON 输出仍为 `[]`，退出码为 0。
- 未变化的内容通过批量查询本地 Git 对象并核对实际内容指纹来复用。首次初始化、变化内容和缺失对象仍需写入 Git。
- 所有文件视图仍更新基线。只有图引用的文件需要读取旧内容。没有关系引用的文件仅为前三处位置提示计算行级差异。提示数量上限不影响任何端点和 `--watch` 的检查。

在本机临时仓库中创建 42 个单行 Go 文件，用最后两个文件组成一条静态关系。每轮修改前 40 个文件，预热一次后测量五轮 `Engine.check()`。这次优化将每轮 Git 进程从 123 个减少到 45 个，耗时中位数从 801 毫秒降到 305 毫秒。该用例测量大量未命中改动的处理成本。具体项目中还要计入 CLI 启动、建关系和测试本身的开销。见[触发范围测试](../tests/test_scan_performance.py)和[小项目配对计时](../evaluation/parcel-pilot/README.md)。

### 复用测试时的触发范围

一个约定可能需要几个用例。读写成功只能说明合法样例能够往返。如果还有拒绝非法输入的要求，可以同一条命令运行相应的异常测试。工具能识别一些明确的空筛选信号，包括 Go 测试全部包均报告无测试、Python unittest 报告零项和 pytest 返回 5。此时报运行错误并保留待验状态。多包命令中有用例实际运行时，个别空包不阻断。退出码为零无法证明选中了所有预期用例。

可执行图关系支持在 `create` 和 `update` 时用 `--watch` 补充触发片段。比如解析逻辑分到两个辅助函数中时，可以运行下列命令。

```sh
relcheck update graph:e1 --watch codec/read.go:8-16 --watch codec/validate.go:20-26
relcheck check
```

更新时 `--watch` 替换整组，省略则保留，`--clear-watch` 清空。片段沿用图端点定位语法。多个片段同时变化，每条关系仍只运行一次。监视项只决定何时运行，失败条件由登记的命令定义。

工具还会记录仓库内直接执行的 Python 脚本指纹，以及 `python -m unittest tests.test_codec.CodecTest.test_invalid` 这类明确指定的本地用例指纹。成功验证后只修改检查自身也能触发复验。自动发现的测试、隐式依赖、测试夹具和间接调用不保证被识别。重要依赖可以显式监视。

### 兼容命令与暂存区

图模式需要 Git 和 Python 3.10+。以下命令适用于包含示例端点和检查脚本的目标仓库。未指定参数时，`init` 会尝试安装暂存区检查钩子。已有 TOML 钩子时请保留 `--no-hook`。配置提供方后，`check` 可能调用模型，详见[兼容说明](merge.md)。

```bash
pip install -e ".[pdf]"          # PDF 支持需要可选依赖 pypdf
cd <被检查的 git 仓库>
relcheck init --no-hook --no-llm  # 仅发现 Office 跨文件链接，不安装钩子
relcheck link export.py::export_page pdf_pages.py::read_page \
    --kind contract --spec .relcheck/checks/e2_export_page.py
relcheck check                   # 比较工作区和上次检查的状态
git add .relcheck                # 共享关系图时，一并暂存配置和检查脚本
relcheck check --staged --json   # 检查本次提交，输出 JSON
relcheck report                  # 查看最新的人工报告
relcheck relink e7 --from report.docx:88-93
relcheck unlink e7
```

- 端点写法：`path:10-18`、`path:10`、`path::symbol`（Python 函数）或 `path`（整个文件）。Office 文件默认指向主 XML 部件（如 `word/document.xml`），也可直接写镜像路径。
- `relcheck check` 比较工作区和上次检查时的基线。每次运行后基线前移，未通过的边保持 `stale`，下次工作区检查会重跑。
- `relcheck check --staged` 和图模式钩子比较 HEAD 与暂存内容。首次提交会验证已登记的全部关系。已纳入版本控制的图会在新增边、修改定义或更换直接检查脚本时触发。若仓库同时有清单，图钩子会调用统一的 `verify --staged`。检查失败时不推进基线，检查成功时也不会覆盖未暂存的关系图或索引编辑。
- 团队共享图时，将 `.relcheck/graph.json`、`index.json`、配置和检查脚本一起纳入版本控制。已纳入版本控制的图以暂存版本为准。仅当 HEAD 和暂存区都没有 `.relcheck/` 时，才使用本机的关系图和检查脚本。
- 兼容命令 `link` 保留原有行为，登记本身不安排首验。要立即验证可用 `verify --edge graph:ID`。`link` 带 `--spec 脚本路径` 时默认使用可执行检查。未指定检查方式和脚本时会使用模型评判。未配置模型时，自动发现仍能识别 Office 跨文件链接，需要模型评判的关系在触发后转人工复核并阻止提交。
- 检查脚本以 `0` 表示通过、`1` 表示关系失败、`2` 表示运行错误、`3` 表示需要人工复核。Python 脚本未捕获的异常按运行错误处理。脚本可输出带 `expected` 与 `actual` 的 JSON。
- 退出码：0 全部通过，1 有检查失败，2 需要人工处理（孤立边、检查崩溃）。1 和 2 都会阻止提交。

## 从旧关系图升级

现在由人或 Agent 通过 `link` 指定 Python 关系。图模式保留按符号定位函数和修复片段的能力，取消了批量生成调用关系和签名检查。静态检查支持 `exists` 和 `exists:路径`。

旧图中的 `source: "ast"` 仍可读写，旧的 `nature` 字段会被忽略。已有 `signature` 检查被触发时会报错并给出迁移提示。要保留该关系，可将其 `check.type` 改为 `executable`，将 `check.spec` 指向验证实际行为的脚本。确认无需保留时再用 `relcheck unlink 边ID` 移除。

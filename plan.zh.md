# Relcheck 设计与计划

2026-12-12

## 目标与范围

今天的目标是做出 relcheck 的第一个可运行版本：一个跟踪文件片段之间依赖关系、并在任一端发生变化时重新检查的工具。

- **范围内：** 完整的依赖检测（代码文件和非代码文件）、变更检测、运行检查、触发机制、向 Agent 反馈。
- **今天不做：** 构建 PDF 阅读器演示。由小组决定谁来负责。
- **两个核心问题：** 发现依赖，以及及时触发正确的检查。由此还引出两个问题：如何编写检查本身，以及如何给 Agent 有用的反馈。

## 依赖

依赖指这样一种关系：修改某个片段，可能迫使另一个片段也要修改。例如：import 或函数调用、代码中的文件路径、文档中嵌入的图片、“页码从 1 开始”、描述某个函数作用的文档、同一段文字的两种语言版本。

同一对片段之间可以同时存在多种依赖。`export.py` 对 `read_page` 的调用是一种（行为上），描述同一个函数的手册是另一种。

每条边都必须带有 **kind（类型）**。它向 Agent 解释失败原因，并让 relcheck 能统计哪类依赖最常出问题。

| 类型 | 含义 |
| --- | --- |
| code | 一段代码导入或调用另一段代码 |
| contract | 两处共享同一规则，例如页码从 1 开始 |
| resource | 代码加载某个文件（模板、图片） |
| packaging | 某个配置必须包含某个文件 |
| config | 代码读取配置文件或环境变量中的键 |
| schema | 代码与数据格式或数据库结构必须一致 |
| test | 某个测试覆盖某段代码 |
| generated | 一个文件由另一个文件生成 |
| docs | 文字描述代码或其他文字 |
| translation | 两种语言版本必须表达相同内容 |
| duplicate | 同一事实或数值出现在两处 |

## 图的数据模型

图以片段（Section）为节点，节点之间是边（Edge）；每条边运行一个检查（Check），检查产生结果（Result）。

![图的数据模型](docs/img/data-model.png)

- **File（文件）：** 被跟踪的文件、它的适配器、可比对视图的位置，以及它的基线。
- **Section（片段）：** 某个视图文件中的一段行范围，仅此而已。对于 Office 文件，视图文件就是规范化后的 XML 部件，例如 `.relcheck/mirror/report.docx/word/document.xml`，因此所有文件类型的寻址方式都一样。行范围可以用 Python 符号命名。二进制文件整体算一个片段。每次 diff 之后，`change` 记录它发生了什么：未变、平移或被编辑。
- **Edge（边）：** 连接两个片段。同一对片段之间可以有多条边，例如一条描述调用行为的边，和一条描述该调用的文档所对应的边。当某一端发生变化而检查尚未运行时，`state` 为 `stale`。
- **Check（检查）：** 边被触发时运行的内容，以及失败时是否阻止提交。
- **Result（结果）：** 一次运行的结果，附带 Agent 能看到的证据。

存储为 `.relcheck/graph.json`，例如：

```
{
  "sections": [
    {"id": "s1", "file": "pdf_pages.py", "lines": [10, 18], "symbol": "pdf_pages::read_page"},
    {"id": "s2", "file": "export.py", "lines": [12, 12]}
  ],
  "edges": [
    {"id": "e1", "from": "s2", "to": "s1", "kind": "code",
     "source": "human", "check": {"type": "static", "spec": "exists"}},
    {"id": "e2", "from": "s2", "to": "s1", "kind": "contract",
     "source": "human", "check": {"type": "executable", "spec": "pytest checks/test_export_page.py"}}
  ]
}
```

## 镜像目录与文件适配器

图建立在每个文件的“可比对视图”之上，原始文件保持不变。

- **清单：** `.relcheck/index.json` 列出每个被跟踪的文件、它的适配器，以及可比对视图所在位置。
- **文本文件**（`.py`、`.md`、`.txt`、`.json`、`.yaml`、`.csv` 等）：直接原地读取。不复制、不建链接、不用 `.ref` 文件。
- **标记语言文件**（`.html`、`.xml`、`.svg`）：格式良好时原地读取；压缩过的文件在镜像目录中生成美化后的视图（每行一个元素）。
- **Office 文件**（`.docx`、`.xlsx`、`.pptx`，以及 OpenDocument 的 `.odt`、`.ods`）：都是 zip 包，共用一个适配器。解压到 `.relcheck/mirror/` 下的一个目录中，所有 XML 部件都做规范化，媒体文件保持原样。`.xlsx` 中每行对应一个表格行；`.pptx` 中按幻灯片、每行一个段落。
- **PDF：** 按页提取文本到镜像目录，每行一个段落。
- **图片及其他二进制文件：** 整个文件作为一个节点。只要字节发生变化，所有指向它的边都会触发。

```
.relcheck/
  index.json
  graph.json
  mirror/report.docx/
    word/document.xml     (normalised)
    word/footnotes.xml    (normalised)
    word/media/image1.png
```

**XML 规范化** 让按行 diff 只显示真正的变化：

1. 每个段落（`<w:p>`）占一行。
2. 去掉 Word 每次保存都会变化的保存 ID（`rsid` 属性）。
3. 合并格式相同的相邻文本块（`<w:r>`）。

嵌入图片的 `<w:drawing>` 那一行会自动产生“段落 → 图片”的边。

## 变更检测

Relcheck 用和 git 相同的方式找出变化的片段：对每个视图的新旧版本做 diff，读出发生变化的行范围。

**基线。** 旧版本是上一次提交 HEAD（用于 pre-commit 钩子，检查的是暂存内容），或上一次检查时的状态（用于每次编辑后的检查）。上一次检查的状态以 git blob 形式保存：`git hash-object -w <file>` 会把文件内容存入 git 而不产生提交，并以哈希值标识。

**Diff 输出。** `git diff -U0` 输出不带上下文行的变更块（hunk）：

```
@@ -10,2 +10,5 @@
-old line 10
-old line 11
+new line 10
...
```

`-10,2 +10,5` 表示从第 10 行开始的 2 行旧内容，变成了从第 10 行开始的 5 行新内容。git 用 Myers 算法找出这些变更块，尽量保留最长的未变化行序列。

**每个边端点的处理方式：**

| 端点与变更块的关系 | 动作 |
| --- | --- |
| 与某个变更块重叠，或紧贴其边界 | 边被触发，运行其检查 |
| 不在任何变更块内 | 不触发；按偏移量平移其行范围 |
| 其所在行被删除或移走 | 标记为孤立（orphan），等待修复 |
| 二进制文件的字节发生变化 | 所有指向它的边都触发 |

因此，在运行任何检查之前，diff 会先为每个片段产生一个动作。被平移的片段只需更新节点，处理到此结束；只有被编辑的片段才会让其边变为 stale 并运行检查。

![文件变更后的状态机](docs/img/state-machine.png)

文件保存后进行 diff；未变和被平移的片段直接回到 Synced，不运行任何检查。被编辑的片段使其边变为 stale 并运行检查：通过则保存新基线，失败则报告给 Agent，Agent 的修复会重新开始这个循环。没有把握的 LLM 检查只发出警告，而不是判定失败。

**孤立边的修复** 依次尝试三种方式：

1. **由代码修复**：在新文件中查找符号或精确的旧文本，例如被重命名的函数或被移动的段落。
2. **由 LLM 修复**，代码找不到时：LLM 拿到旧片段的文本和新文件中的候选片段，选出匹配项并给出置信度。
3. **由人处理**：如果以上两步都无法以足够的置信度恢复，孤立边会写入人工报告（见“报告”），并在解决之前阻止提交。

**平移** 让行范围始终正确。在上例中文件增加了 3 行，因此原本位于第 40 到 45 行、未被改动的端点会被更新为第 43 到 48 行。

## 边的发现

边来自 Office XML 或 LLM，Agent 和人也可以自己添加边。

- **Office 文件：通过 XML，无需 LLM。** 文件之间的链接会产生边：外部关系（链接的图片和媒体、指向项目文件的超链接、链接的图表和工作簿、Excel 外部链接）以及 Word 的 `INCLUDETEXT` / `INCLUDEPICTURE` 域。只有目标是仓库中已跟踪的文件才会生成边。同一个 Office 文件内部的链接不跟踪，由 Office 程序自己保证一致。
- **非代码文本：通过 LLM。** 先用低成本的筛选（共同词汇或向量嵌入）挑出可能相关的片段对，再由 LLM 逐一确认并提出检查方案。两两比较所有片段是无法扩展的。
- **Agent：通过 `relcheck link`。** Agent 写下某个引用时，用 `relcheck link <from> <to> --kind <kind>` 记录这条边。该命令会校验端点并记录变更。

发现的边会存入图中，因此不必在每次变更时重新发现。LLM 封装在一个小接口之后，每位组员可以使用自己手头的 API。LLM 是可选的：未配置提供方时，LLM 发现会被静默跳过；检查方式为 LLM 评判的边会作为“需要人工处理”进入人工报告。

## 检查

每条边运行一个检查：静态、可执行或 LLM 评判。

**代码边。** Python 的调用关系不会自动发现。知道这种关系的人用 `relcheck link` 添加，并配上可执行检查（PDF 演示：导出第 2 页必须返回第 2 页）或 LLM 检查。`read_page` 的函数体改变时，diff 变更块落在它的行范围内，所有涉及它的边都会被触发，无论签名是否变化。

**检查类型：**

| 类型 | 用于 | 能否阻止提交 |
| --- | --- | --- |
| static（静态） | 路径是否存在、文件是否被打包 | 能 |
| executable（可执行） | 行为，例如导出第 2 页返回的确实是第 2 页 | 能 |
| LLM judge（LLM 评判） | 文档、没有测试的契约 | 仅在有把握时能；否则只警告 |

**谁来编写检查。** 按可信度从高到低：

1. 由人编写测试。
2. Agent 在创建边时编写，并经过审查。
3. 兜底：由 LLM 评判两端，提供新旧文本。

Relcheck 的检查绝不复用独立评估测试（见 AGENTS.md），以确保 Agent 永远看不到用来给它打分的测试。

## 触发与反馈

检查在两个时机触发，每次失败都会告诉 Agent 哪里出了问题、该去哪里看。

- **每次编辑后：** Agent 运行 `relcheck check`，与上一次检查的状态做 diff。工作过程中快速获得反馈。
- **每次提交前：** git pre-commit 钩子对暂存内容（即将提交的内容）针对上一次提交运行同样的检查，失败时阻止提交。这是安全网。

结果会发送给 Agent，必要时也发送给人，具体见“报告”。

## 报告

Relcheck 生成两种报告：一份简短的供 Agent 处理，一份更完整的用于只有人才能解决的问题。

|  | Agent 报告 | 人工报告 |
| --- | --- | --- |
| 内容 | 失败的检查 | 无法自动修复的孤立边、低于置信度阈值的 LLM 检查、运行崩溃的检查 |
| 输出位置 | `relcheck check` 和钩子的终端输出；`--json` 供工具使用 | `.relcheck/reports/<timestamp>.md`，并在终端输出一行提示 |
| 目的 | Agent 自行修复代码 | 由人重新关联、取消关联或接受 |

**Agent 报告。** 每条失败的边一个块：什么坏了、在哪里、预期与实际，以及一条提示。

```
FAIL e2 [contract] export.py:12 -> pdf_pages.py:10-18 (read_page)
  expected: export of page 2 returns page 2 (Contents)
  actual:   returned page 3 (Chapter 1)
  check:    pytest checks/test_export_page.py
  hint:     read_page now counts from 1; export.py still subtracts 1

1 failed, 12 passed. Commit blocked.
```

**人工报告。** 一个 Markdown 文件，先是摘要，然后每个待处理问题一条：发生了什么、自动修复为何失败、找到的候选项，以及解决问题的确切命令。

```
# Relcheck report, 2026-12-12 16:40

1 needs a human, 1 failed, 12 passed

## Needs a human

### Orphan: report.docx/word/document.xml lines 40-45
- Edge: e7 [docs] section "Page numbering" -> pdf_pages.py::read_page
- What happened: the section was deleted or rewritten
- Code repair: no matching text found
- LLM repair: best match lines 88-93, confidence 0.42 (needs 0.80)
- Resolve: relcheck relink e7 --from report.docx:88-93
           relcheck unlink e7
```

**退出码** 让钩子和 CI 能做出反应：0 表示全部通过，1 表示有检查失败，2 表示有问题需要人处理。1 和 2 都会阻止提交。

## 平台

Relcheck 在 macOS、Windows 和 Linux 上行为一致。

- **纯 Python** 加 git；不用 shell 脚本，不依赖特定操作系统的工具。
- **路径** 用 `pathlib` 处理，以相对仓库根目录、正斜杠的形式存储。
- **不用符号链接**，因为 Windows 对其有限制。
- **换行符与编码：** 文件按 UTF-8 读取，diff 之前把 CRLF 转为 LF，避免 Windows 检出时每一行都被视为已更改。
- **Pre-commit 钩子：** 一个只调用 `python -m relcheck hook` 的单行脚本；Git for Windows 会用自带的 shell 运行它。
- **CI：** 每次推送都在三个系统上运行测试。

## 代码结构

Relcheck 是一个采用 `src/` 布局的 Python 包；设计中的每个部分各自成为一个模块，由 `engine.py` 串起整个流程。

```
agent-relcheck/
  pyproject.toml           # entry point: relcheck = relcheck.cli:main
  src/relcheck/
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

**设计原则**

- `model.py` 不依赖任何其他模块；其他模块都从它导入，反之则不行。
- 适配器、边的发现、修复和检查各自共享一个小的基础接口，新增一种文件类型或检查类型只需新增一个文件。
- 只在 `git.py` 中通过 `subprocess` 调用 git。XML 和 zip 使用标准库；第三方依赖尽量少（例如 PDF 使用 `pypdf`）。
- 每个模块都有基于示例仓库（fixtures）的单元测试，由跨平台 CI 运行。

**可执行检查** 属于被检查的项目，而不属于 relcheck 本身。它们放在该项目中、与图文件相邻：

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

- 边通过路径引用其检查，例如 `"spec": ".relcheck/checks/e2_export_page.py"`。
- 检查可以是任意命令，从仓库根目录运行。退出码 0 通过，1 失败，2 出错，3 需要人工复核（见“检查结果代码”）；可以输出包含 `expected` 和 `actual` 的 JSON，写入报告。
- 检查不放在项目的 `tests/` 中，这样普通的 `pytest` 不会执行它们，也与评估测试明确分开。
- `src/relcheck/checks/executable.py` 是 relcheck 中负责运行这些检查的代码。

**分工**

- 关系图与钩子：`model`、`store`、`git`、`diff`、`adapters`、`discovery`、`hook`
- 验证引擎：`checks`、`llm`、`repair`、`report`、`engine`

先由两人共同确定 `model.py`，作为两部分之间的约定；之后双方在各自的分支上并行开发。

## 今日计划

四个步骤，每一步结束时都有能运行的成果。

1. **核心：** 图存储、清单、带文本和 `.docx` 适配器的镜像目录、diff 到边的映射（触发、平移、孤立）。
2. **边的发现：** `.docx` 图片和链接边、`relcheck link`，以及针对文本的 LLM 建议。
3. **检查与触发：** 静态、可执行和 LLM 评判检查；失败报告；`relcheck check` 和 pre-commit 钩子。
4. **冒烟测试：** 一个小型示例仓库，包含一处 Python 修改（签名不变、行为改变；其边用 `relcheck link` 添加）和一处 `.docx` 修改，端到端运行。

## 已定事项

设计 relcheck 过程中做出的全部决定，汇总如下。

**范围**

- Relcheck 在 macOS、Windows 和 Linux 上运行，需要 Python 3.10 及以上。

**关系图**
- 边连接的是片段，而不是整个文件
- 片段是某个视图文件中的一段行范围
- 二进制文件整体为一个片段
- 同一对片段之间可以有多条边（例如一次调用的行为和描述它的文档）。
- 每条边都必须带有类型（kind）。不再区分显式和隐式。

**文件与视图**
- 文本文件原地读取；清单（`.relcheck/index.json`）记录每个文件的适配器和视图。不复制、不用符号链接、不用 `.ref` 文件。
- Office 文件（`.docx`、`.xlsx`、`.pptx`、`.odt`、`.ods`）解压到 `.relcheck/mirror/<文件>/`，XML 做规范化，而不是转换为纯文本；媒体文件保留。每个 XML 部件就是一个视图文件。
- 标记语言（`.html`、`.xml`、`.svg`）和 PDF 各有自己的适配器。

**变更检测**
- 通过与基线做 git 式 diff 来发现变更：钩子使用 HEAD（检查暂存内容），`relcheck check` 使用上一次检查的状态（以 git blob 存储）。
- 在运行任何检查之前，diff 为每个片段产生一个动作：未变（不处理）、平移（只更新行号）、被编辑（边变为 stale，运行检查）、被删除（孤立）。

**边、检查与修复**
- 边由代码发现（仅 Office XML 中指向其他文件的链接）或由 LLM 发现（可选）；Agent 和人通过 `relcheck link` 添加边。Python 调用关系不会自动发现。
- 代码边通过行为来检查（可执行检查或 LLM 检查），没有签名检查。
- 可执行检查放在被检查项目的 `.relcheck/checks/` 下，绝不复用独立评估测试。
- 孤立边先由代码修复，再由 LLM 修复，仍无法修复则交给人处理。

**报告**
- 两种报告：给 Agent 的（终端输出、`--json`），给人的（`.relcheck/reports/*.md`）。
- 退出码：0 通过，1 有检查失败，2 需要人处理。
- 人工报告只有在包含未解决的错误时才阻止提交；警告不阻止提交。

**LLM**
- 每套环境只使用一个 LLM 提供方：DeepSeek（DSH）、Claude 或 OpenAI（Codex），通过 HTTP API 或 Agent 命令行调用。
- LLM 为每个结论给出 0 到 1 之间的置信度。`confidence_threshold` 可由用户配置，默认 0.8。失败的 LLM 检查只有在置信度达到阈值时才阻止提交，低于阈值则只警告。LLM 修复孤立边时也用同一阈值决定是否采纳。
- 配置文件为 `.relcheck/config.json`：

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

**代码与流程**
- 一个采用 `src/` 布局的 Python 包；先确定 `model.py`，作为两部分之间的约定。
- 实现由 Agent 线程完成，每个工作包使用能胜任的最便宜模型（见 `deployment.md`）。

### 与组员版本的对比

#### 关系图格式

我们把自己的版本与组员的初步版本 `relcheck-mvp`（单个脚本，使用 `relcheck.json`）以及 `integration/relcheck-local` 上合并的 0.4.0（使用 `relations.toml`）做了比较。

| | 我们的版本（`dev`） | 组员的 MVP / 0.4.0 |
| --- | --- | --- |
| 关系存放位置 | `.relcheck/graph.json`，片段是行范围 | `relcheck.json`（代码中的命名标记）或 `relations.toml` |
| 如何添加关系 | 由代码或 LLM 发现，也可用 `relcheck link` 手动添加 | 只能手动写入（`create` 或直接编辑文件） |
| 检查类型 | 静态、可执行和 LLM 判断 | 始终是可执行脚本，输出预期与实际，或以 0/1 退出 |
| 没有脚本时 | 退回到 LLM 判断，只有置信度足够高才阻止提交 | 没有后备；关系必须有脚本 |
| 提交钩子 | 与上一次提交比较变更 | 检查暂存区快照，因此只在工作区里修好的错误提交不会被放过 |

**决定。** 我们保留自己的版本。组员的检查简单而精确，这是真正的优点，我们沿用这种风格作为可执行检查。保留我们版本的理由是后备方案：没有人写脚本时，LLM 检查仍然能判断关系。如果项目范围以后扩展到难以写脚本的文档、合同等文件，这一点会很有帮助。暂存区快照钩子值得以后采用。

#### Office 文件与 LLM

- **组员的版本：** 手动。只有当有人写了检查脚本并声明关系时，Office 文件才会被跟踪。
- **我们的版本：** 在同一思路上加自动化。Office 文件总会被跟踪（解压并规范化 XML），并且无需 LLM，直接从包内容发现指向其他文件的关系：外部关系（`TargetMode="External"`）、Word 的 `INCLUDETEXT` / `INCLUDEPICTURE` 域和 Excel 的 `externalLinks`。只有目标是仓库中已跟踪的文件时才添加边。同一个 Office 文件内部的关系（例如段落与其嵌入图片）不发现，因为 Office 程序已经保证它们一致。人仍然可以手动添加任何边并配上脚本。
- **LLM 是可选的。** 未配置提供方时，LLM 发现和 LLM 评判都会被静默跳过。Office 文件仍被跟踪，XML 中的链接仍能发现；但文本文件之间的关系不会自动发现，检查方式为 LLM 评判（没有脚本）的边会在人工报告中标为“需要人工处理”，与退出码为 3 的脚本相同。
- **是否阻止提交。** 整体退出码为 2，因此提交会被阻止，直到有人查看。这一映射只在 `model.py` 的常量 `NEEDS_HUMAN_BLOCKS` 一处决定；改为 `False` 即变为仅提醒（这也会影响孤立边和退出码为 3 的脚本）。

#### 检查结果代码

检查脚本如何报告自己的结果，对比如下：

| | 我们（之前） | 组员的 MVP | 组员的 0.4.0 |
| --- | --- | --- | --- |
| 通过 | 退出 0 | 退出 0 且输出的 `expected` 与 `actual` 相同 | 退出 0 |
| 失败 | 任意非零 | 退出 0 但两者不同 | 退出 1 |
| 崩溃或环境错误 | 看起来像失败 | 退出非零或输出无效（出错） | 退出 2，或未捕获的异常 |
| 需要人处理 | 无法表示 | 无法表示 | 退出 3 |

**决定。** 我们采用 0.4.0 的脚本退出码，因为它能区分崩溃和真正的失败：

- **0** 通过。
- **1** 失败：关系不成立。脚本可以输出包含 `expected` 和 `actual` 的 JSON。
- **2** 出错：检查本身出了问题。`.py` 脚本中未捕获的异常算作 2，其他意料之外的退出码也算。
- **3** 需要人工复核。

relcheck 自身的退出码仍为 0/1/2。脚本的 1 对应整体 1（Agent 报告）。脚本的 2 或 3 对应整体 2，因为 2 本来就表示“需要人处理”，结果写入人工报告。1、2、3 都会阻止提交。

#### 提交钩子

- **之前：** 我们的钩子对工作区文件运行 `relcheck check`，并与 relcheck 上一次检查的状态比较。如果修复只存在于工作区，有问题的暂存改动就可能被放过，因为提交包含的是暂存文件，而不是工作区。
- **队友的版本（`verify --staged`）：** 钩子从 git 索引读取暂存内容，并与上一次提交（HEAD）比较，检查的正是即将提交的内容。
- **决定：** 采用队友的做法。钩子运行 `relcheck check --staged`：把 HEAD 和 git 索引分别导出到临时目录，以 HEAD 作为基线，在暂存内容的副本上运行常规流程，因此工作区中未暂存的修改不会被看到。普通的 `relcheck check` 不变，仍然比较工作区与上一次检查的状态。
- **状态：** 只有暂存检查通过（提交随之进行）时才保存关系图和基线；提交被阻止时它们保持在 HEAD，下一次尝试仍与同一基线比较。
- **已测试的情形：** 暂存了有问题的改动，修复只在工作区，提交被阻止。

#### 移除的功能

我们去掉三个功能（前两项参照组员的版本，第三项因为已无用处）：

- **签名检查**（比较调用与函数定义参数的静态检查）。编译器、类型检查器和 linter 已经做了这件事，relcheck 增加的价值很小。
- **Python 调用关系的 AST 自动发现。** 它产生了太多价值不高的关系。现在关系由人用 `relcheck link` 手动添加，或由 LLM 发现。

保留的部分：静态的 `exists` 检查（路径必须存在）、Office XML 发现、LLM 发现，以及可执行和 LLM 检查。Python 的 `ast` 模块仍用于一件小事：为 `path::symbol` 链接和孤立边修复找到函数的行范围。
- **边上的显式/隐式标签**（`nature` 字段）。它只决定发现时找什么、边默认用哪种检查，而这两件事随上面两项移除都没有了。该字段已从模型、`graph.json`、命令行（`--nature`）、报告和图示中删除。仍带有 `nature` 的旧 `graph.json` 可以正常加载，该键会被忽略。

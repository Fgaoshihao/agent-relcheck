# Agent 关系检查

我们想做一个小工具，帮写代码的 Agent 在改动后发现漏改的地方。比如，读页接口把 PDF 页码从 0 开始改成从 1 开始，导出代码如果还在减 1，就会成功导出错误的那一页。

我们用一张关系图记录哪些文件、文档小节或代码片段需要保持一致，并给每条关系挂一个检查。改动涉及其中一端时，工具自动运行对应检查。失败时，它会告诉 Agent 哪条关系出了问题、预期是什么、实际发生了什么。

## 设计文档

完整的设计与计划见 [plan.zh.md](plan.zh.md)（English: [plan.en.md](plan.en.md)）。

## 代码结构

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
| `llm.provider` | 使用的 LLM：`deepseek`、`claude` 或 `openai`（每套环境只用一个） | 无。LLM 是可选的：不设置时跳过 LLM 发现；LLM 评判的边标为“需要人工处理”（退出码 2，会阻止提交） |
| `llm.mode` | `api` 调用 HTTP API；`cli` 调用 Agent 命令行（`claude -p`、`codex exec`） | `api` |
| `llm.model` | 模型名称 | 提供方的默认模型 |
| `llm.confidence_threshold` | LLM 置信度达到该值时，失败的检查才阻止提交，LLM 修复孤立边的结果才被采纳；低于该值只警告 | `0.8` |
| `llm.api_key_env` | 存放 API 密钥的环境变量名（api 模式） | `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` |
| `llm.base_url` | 覆盖 API 地址（api 模式） | 提供方默认地址 |
| `llm.command` | 覆盖命令行程序（cli 模式；`deepseek` 无 cli 模式） | `claude` / `codex` |
| `llm.timeout` | 单次调用超时（秒） | `120` |

## 使用

```bash
pip install -e ".[pdf]"          # PDF 支持需要可选依赖 pypdf
cd <被检查的 git 仓库>
relcheck init                    # 跟踪文件、建立基线、发现边、安装 pre-commit 钩子
relcheck link export.py::export_page pdf_pages.py::read_page \
    --kind contract --spec .relcheck/checks/e2_export_page.py
relcheck check                   # 每次修改后运行；--json 供工具读取
relcheck report                  # 查看最新的人工报告
relcheck relink e7 --from report.docx:88-93
relcheck unlink e7
```

- 端点写法：`path:10-18`、`path:10`、`path::symbol`（Python 函数）或 `path`（整个文件）。Office 文件默认指向主 XML 部件（如 `word/document.xml`），也可直接写镜像路径。
- `relcheck check --staged` 只检查**暂存内容**（git 索引），并与上一次提交 HEAD 比较，工作区中未暂存的修改不会被看到。pre-commit 钩子运行的就是它，因此检查的正是即将提交的内容：暂存了有问题的改动、修复只在工作区时，提交会被阻止。只有检查通过时才保存状态，提交被阻止时基线保持在 HEAD。
- `relcheck check` 与上次检查的状态比较。每次运行后基线前移；未通过的边保持 `stale`，下次检查和 pre-commit 钩子会重新运行它，直到通过或被人工处理。
- 退出码：0 全部通过，1 有检查失败，2 需要人工处理（孤立边、检查崩溃）。1 和 2 都会阻止提交。
- 可执行检查脚本的退出码：0 通过，1 失败（关系不成立，可输出含 `expected`、`actual` 的 JSON），2 出错（崩溃、环境问题；`.py` 脚本中未捕获的异常也算），3 需要人工复核。脚本的 1 对应整体退出码 1；2 和 3 对应整体 2，结果写入人工报告。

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

## 使用

图模式需要 Git 和 Python 3.10+。以下命令适用于包含示例端点和检查脚本的目标仓库。未指定参数时，`init` 会尝试安装暂存区检查钩子。已有 TOML 钩子时请保留 `--no-hook`。配置提供方后，`check` 可能调用模型，详见[试合并说明](merge.md)。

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
- `relcheck check --staged` 和图模式钩子比较 HEAD 与暂存内容。首次提交会验证已登记的全部关系。检查失败时不推进基线，检查成功时也不会覆盖未暂存的关系图或索引编辑。
- 团队共享图时，将 `.relcheck/graph.json`、`index.json`、配置和检查脚本一起纳入版本控制。已纳入版本控制的图以暂存版本为准。仅当 HEAD 和暂存区都没有 `.relcheck/` 时，才使用本机的关系图和检查脚本。
- `link` 带 `--spec 脚本路径` 时默认使用可执行检查。未指定检查方式和脚本时会使用模型评判。未配置模型时，自动发现仍能识别 Office 跨文件链接，需要模型评判的关系在触发后转人工复核并阻止提交。
- 检查脚本以 `0` 表示通过、`1` 表示关系失败、`2` 表示运行错误、`3` 表示需要人工复核。Python 脚本未捕获的异常按运行错误处理。脚本可输出带 `expected` 与 `actual` 的 JSON。
- 退出码：0 全部通过，1 有检查失败，2 需要人工处理（孤立边、检查崩溃）。1 和 2 都会阻止提交。

## 从旧关系图升级

现在由人或 Agent 通过 `link` 指定 Python 关系。图模式保留按符号定位函数和修复片段的能力，取消了批量生成调用关系和签名检查。静态检查支持 `exists` 和 `exists:路径`。

旧图中的 `source: "ast"` 仍可读写，旧的 `nature` 字段会被忽略。已有 `signature` 检查被触发时会报错并给出迁移提示。要保留该关系，可将其 `check.type` 改为 `executable`，将 `check.spec` 指向验证实际行为的脚本。确认无需保留时再用 `relcheck unlink 边ID` 移除。

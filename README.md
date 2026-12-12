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
      python_ast.py  office_xml.py  llm.py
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

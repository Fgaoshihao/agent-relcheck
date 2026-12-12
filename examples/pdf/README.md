# Agent 关系检查

我们想做一个小工具，帮写代码的 Agent 在改动后发现漏改的地方。比如，读页接口把 PDF 页码从 0 开始改成从 1 开始，导出代码如果还在减 1，就会成功导出错误的那一页。

我们用一张关系图记录哪些文件、文档小节或代码片段需要保持一致，并给每条关系挂一个检查。改动涉及其中一端时，工具自动运行对应检查。失败时，它会告诉 Agent 哪条关系出了问题、预期是什么、实际发生了什么。

## 准备独立示例仓库

单文件版从 Git 根目录查找 `relcheck.json`，请先把 PDF 示例复制到独立目录。这可以避免将示例钩子安装到外层项目。以下命令从合并版项目根目录执行。

```sh
work=$(mktemp -d)
cp -R examples/pdf/. "$work/"
cd "$work"
git init -q
git add .
git -c user.name=Demo -c user.email=demo@example.invalid commit -qm "PDF baseline"
```

## 运行示例

需要 Git 和 Python 3.10 或更新版本。验证器本身只用标准库，PDF 示例另外需要 pypdf。

```sh
python -m pip install -r requirements-demo.txt
python relcheck.py check --all
python relcheck.py install-hook
```

安装后，Git 在创建提交前检查暂存区。检查失败会阻止提交，并输出失败的边、代码位置、预期和实际结果。如果仓库已有 pre-commit Hook 或配置了 `core.hooksPath`，在现有 Hook 中加入 `python relcheck.py check --staged`，并保留该命令的退出码。新克隆的仓库需要各自安装 Hook。

平时可以用 `python relcheck.py check` 检查工作区相对 `HEAD` 的改动，或用 `python relcheck.py check --staged --json` 查看暂存区的机器可读结果。工作区模式包括未被 Git 忽略的新文件。`--all` 运行全部关系，可以与 `--staged` 同用。退出码 `0` 表示通过或没有受影响的边，`1` 表示预期和实际不一致，`2` 表示配置、锚点或检查执行错误。

## 定义关系

图保存在仓库根目录的 `relcheck.json`，随代码提交。Agent 或组员可以直接编辑，也可以从仓库根目录运行：

```sh
python relcheck.py create pdf-page "demo/pdf_api.py#read-page" "demo/export.py#export" --check demo/check_page.py --arg export --watch demo/two-pages.pdf
```

- 每条边有唯一 ID、两个端点和一个 Python 检查脚本。端点用仓库相对路径，也可以用 `路径#锚点名`。路径统一使用 `/`。
- 在代码里用独立的 `# relcheck:begin 名称` 和 `# relcheck:end 名称` 包裹片段。也支持 `//` 和 Markdown 的 `<!-- relcheck:begin 名称 -->`。保留同名标记并移动行或小节时，片段内容没变就会跳过该边。文件内的两个标记各需出现一次。锚点被移除、重复或移到另一个文件时，检查会提示修复标记或更新端点。
- 检查脚本须在 30 秒内把一个含 `expected` 与 `actual` 的 JSON 对象写到标准输出并以 `0` 退出，验证器负责比较两者。可用 `args` 传参，用 `watch` 登记脚本读取的其他依赖，如测试数据。图变化会重跑全部关系，脚本或其 `watch` 文件变化会重跑对应关系。
- Hook 从暂存区生成临时目录并运行检查。脚本用本机 Python 执行，应保持只读，并且只运行你信任的仓库里的检查代码。

## 复现页码漏改

在独立分支中，将 `demo/pdf_api.py` 的 `read_page` 改为接收从 1 开始的页码，在读页前执行 `index -= 1`。把 `demo/preview.py` 的调用改成直接传 `page`，暂时保留 `demo/export.py` 里的 `page - 1`。

用 `git add demo/pdf_api.py demo/preview.py` 暂存后运行 `python relcheck.py check --staged`。预览通过，导出检查会报告请求第 2 页时预期 `Contents`，实际得到第 1 页的 `Cover`。导出也改成直接传 `page` 并暂存后，两条边都会通过。

用 `python -m unittest discover -s tests -v` 运行集成验证。其中的 Hook 测试还会确认，工作区里有修复但暂存区里没有时，Git 仍会拒绝提交。

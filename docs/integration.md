# 提交前检查与 CI

提交钩子用 `verify --staged` 检查即将提交的内容。CI 用 `verify` 在干净检出中重跑全部关系，覆盖本地跳过钩子或依赖推断遗漏的情况。根目录的清单与图由同一钩子执行。使用本地脚本或静态检查无需模型 API。图配置中的可选模型可能产生调用。请只在可信项目中启用。

## 已有 Git 仓库

从包含 `relations.toml` 的项目目录运行。若 relcheck 源码在别处，请先安装到当前的 Python 环境。

```sh
python3 -m relcheck setup --status
python3 -m relcheck setup
python3 -m relcheck verify --staged
```

`setup` 校验工作区的清单，将可执行的 `pre-commit` 放入 Git 默认钩子目录，记录当前 Python 解释器和清单的仓库相对路径。第一次验收前，请暂存清单、检查脚本和相关项目文件。仅有未暂存的修复时，验收仍会报告暂存版本的错误。检查失败或待复核会阻止普通提交。

- 项目在仓库子目录时，可从仓库根目录运行 `python3 -m relcheck setup --config app/relations.toml`。当前每个仓库只能自动接入一份清单。Git 的多个关联工作树共享默认钩子目录，请确保它们都能访问对应路径。
- 重复启用相同配置会保留原钩子。切换解释器或清单前，在该仓库运行 `python3 -m relcheck setup --remove`。只有本命令安装且内容未改动的钩子才会被移除。钩子不会随克隆自动安装。
- `--status` 只读，查询成功返回 0，包括尚未安装的情况。接入出错返回 2。没有 Git 工作区时，可直接运行 `python3 -m relcheck verify`。接入命令不会初始化仓库、修改 Git 配置、暂存文件或提交。
- 已有提交钩子、特殊路径或设置过 `core.hooksPath` 时，自动安装会停止。请保留自己的钩子，在其中合适的位置加入下面的命令。对多份清单逐条调用，并让任何非零退出码传回 Git。

```sh
python3 -m relcheck verify --staged --config app/relations.toml || exit $?
```

仓库也提供[可执行的钩子模板](../.githooks/pre-commit)，供已通过 `core.hooksPath` 使用该目录的团队维护。它会定位同级项目并使用 PATH 中的 `python3`。模板和自动安装的钩子选择一种即可。

## 干净检出与报告

[GitHub Actions 工作流](../.github/workflows/verify.yml)默认以本项目作为仓库根目录，在推送或拉取请求时执行全量检查。报告保存在运行器临时目录，验收失败时仍会尝试上传 `relcheck-<SHA>`。报告中的 `ci_commit` 来自 `GITHUB_SHA`，对应本次检出的版本。后续的回归测试属于样例项目。接入新项目时，沿用自己的工作流和检查命令即可。

若源码位于仓库子目录，请将所需步骤合入仓库根目录已有的工作流，为 shell 步骤设置对应的 `working-directory`。上传路径仍然使用运行器临时目录。

在其他 CI 中，先按项目要求准备 Python 和构建依赖，在待验收提交的干净检出中执行以下命令。运行器应保留打印出的 JSON 文件，即使检查返回非零也要归档。

```sh
set -eu
report_dir=$(mktemp -d)
echo "$report_dir/relcheck-report.json"
GITHUB_SHA=$(git rev-parse HEAD)
export GITHUB_SHA
python3 -m relcheck verify --brief --json "$report_dir/relcheck-report.json"
```

退出码 0 表示通过，1 表示发现失败或待复核项，2 表示运行出错。全量复验只检查当前清单，无法单独发现已从清单中删除的关系，仍需审阅清单改动。

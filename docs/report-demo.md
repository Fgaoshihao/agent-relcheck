# 报告命令成功，标题却错了

以下命令在项目根目录执行。

```bash
tmp=$(mktemp -d)
python3 demo/cases.py wrong-route "$tmp/bad"
python3 -m relcheck verify --config "$tmp/bad/relations.toml" --edge zh-template-to-zh-title
```

最后一条应退出 `1`。报告会指出中文模板在两版 wheel 中都存在。两次中文命令都成功，标题都为 `Weekly Report`，改动版预期出现 1 次标记，实际 0 次。这能证明指定场景违反约定，单靠标记结果无法确定是哪一行路由代码出错。

[关系清单](../relations.toml) 中有两条对称的模板关系。每条边指定一个 `source`、一个唯一文本 `anchor` 和带 `{marker}` 的 `replacement`。检查器复制 `project` 两次，只在第二份替换锚点。两份分别离线构建 wheel，核对 `wheel_member`，用 `pip install --target` 装到空目录。从源码树外运行安装后的模块，每个场景有独立工作目录，读取 `artifact` 的 `html_title`。原版整个产物不能带本次标记，改动版按 `marker_count` 核对指定字段。

| `demo/cases.py` 样例 | 中文资源在包内 | 改动版中文 / 英文标题标记数 | 中文关系预期 |
|---|---|---|---|
| `healthy` | 是 | 1 / 0 | 通过 |
| `missing-package` | 否 | 0 / 0 | 失败，资源漏打包 |
| `wrong-route` | 是 | 0 / 0 | 失败，中文标题未命中 |
| `shared-template` | 是 | 1 / 1 | 失败，影响扩散到英文 |
| `body-only` | 是 | 0 / 0 | 失败，标记只进了正文 |
| `renamed-title` | 是 | 1 / 0 | 通过，标题和锚点同步更新 |

`results[]` 记录关系 ID、触发理由、涉及文件、状态、问题和复跑命令。模板边还保存构建与安装命令、包内成员、各场景两次命令的退出码、标题、计数和产物 SHA-256。日志保留末尾 2,000 个字符，临时目录会清理。锚点缺失或重复会待复核。命令超时、产物缺失或没有唯一完整标题属于运行错误。


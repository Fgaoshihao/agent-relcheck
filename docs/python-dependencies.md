# 跨文件的 Python 依赖

假设页码检查关联了文档小节和 `pages.py::py=read_page`，而页码起点单独存放在 `settings.py`。

```python
# pages.py
import settings as cfg

def read_page(index):
    return index + cfg.FIRST

# settings.py
FIRST = 1
THEME = "dark"
```

工具能从 `read_page → settings.FIRST` 找到 `settings.py::const=FIRST`。只改 `FIRST` 就会触发原来的页码检查，无需为这次读取再写一条检查。只改 `THEME` 不会改变这条依赖的哈希。页码是否正确，仍由原脚本判断。

## 能追踪什么

- 从 `py=` 或 `const=` 出发，沿引用查找模块顶层函数、简单赋值和带值的类型标注赋值。可以经过多层辅助函数，遇到循环只记录一次。整文件和 Markdown 节点不推断 Python 依赖。
- 支持模块顶层的 `import pkg.settings`、`from pkg.settings import FIRST`、`from . import settings`、别名和直接再导出。用 Python 作用域信息过滤只在局部使用的同名参数或变量。
- 绝对导入在项目根、根下的 `src/` 和当前文件所在的 `src/` 目录查找。非包脚本还查找同目录。相对导入从所在包向上定位。候选是 `.py` 或包的 `__init__.py`，多处匹配或重复绑定会报告歧义。
- 依赖分析只读源码，不加载项目模块。比较暂存区时，HEAD 和暂存快照分别解析，某一版缺失的文件不会从工作区补齐。

## 什么时候补 watch

动态导入、星号导入、函数内导入、条件导入、对象方法分派、运行时重新赋值和外部包都可能无法推断。多个嵌套作用域复用同一个模块别名时，属性归属也可能不够精确。若报告里没有出现预期的触发点，可以为原关系补 `watch = ["settings.py::const=FIRST"]`。依赖范围不明确时，改用 `watch = ["settings.py"]` 监视整文件。

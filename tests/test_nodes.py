import unittest

from relcheck.nodes import dependencies, extract, split_node


class NodeTests(unittest.TestCase):
    def test_node_syntax(self):
        self.assertEqual(split_node("abc"), ("abc", ""))
        self.assertEqual(split_node("手册.md::md=页码约定"), ("手册.md", "md=页码约定"))
        self.assertEqual(split_node("pdf.py::py=Page.read"), ("pdf.py", "py=Page.read"))
        self.assertEqual(split_node("pdf.py::const=FIRST"), ("pdf.py", "const=FIRST"))
        self.assertEqual(extract("a\r\nb", ""), "a\r\nb")
        for spec in ("", "::md=节", "a::", "a::md=", "a::md=#", "a::py=class",
                     "a::py=bad()", "a::py=x..y", "a::line=5", "a::const=", "a::const=Page.FIRST",
                     "a::const=class", "a::const=1a"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                split_node(spec)

    def test_section_and_stable_id(self):
        part = "## 页码约定 {#pages} ##\r\n从 1 开始\r\n### 示例\r\n第一页\r\n"
        text = "# 手册\r\n" + part + "## 附录\r\n其他内容"
        self.assertEqual(extract(text, "md=页码约定"), part)
        self.assertEqual(extract(text, "md=#pages"), part)
        renamed = text.replace("页码约定", "新标题")
        self.assertEqual(extract(renamed, "md=#pages"), part.replace("页码约定", "新标题"))
        with self.assertRaisesRegex(ValueError, "找不到"):
            extract(renamed, "md=页码约定")
        split = text.replace("### 示例", "## 示例")
        self.assertEqual(extract(split, "md=#pages"), part.split("###")[0])

    def test_ignore_fenced_headings_and_invalid_atx(self):
        part = ("## 页面\n````md\n## 页面\n```\n# 假标题\n````\n"
                "  ~~~\n## 页面\n~~~~\n    # 缩进\n##无空格\n")
        self.assertEqual(extract(part + "# 结束", "md=页面"), part)

    def test_ambiguous_heading(self):
        text = "## 约定 {#a}\n## 约定 {#b}\n"
        self.assertEqual(extract(text, "md=#b"), "## 约定 {#b}\n")
        with self.assertRaisesRegex(ValueError, "匹配多处"):
            extract(text, "md=约定")
        with self.assertRaisesRegex(ValueError, "匹配多处"):
            extract(text.replace("#b", "#a"), "md=#a")

    def test_function_and_method(self):
        function = "def read(page):\n    return page - 1\n"
        method = "    @staticmethod\n    @log\n    async def read(page):\n        return page\n"
        text = function + "\nclass Page:\n" + method + "\nother = 42"
        self.assertEqual(extract(text, "py=Page.read"), method)
        self.assertEqual(extract(text, "py=read"), function)
        decorated = "@(\n    log\n)\n" + function
        self.assertEqual(extract("x = 1\n" + decorated, "py=read"), decorated)
        with self.assertRaisesRegex(ValueError, "找不到"):
            extract(text, "py=Missing.read")
        with self.assertRaisesRegex(ValueError, "匹配多处"):
            extract(function + function, "py=read")
        with self.assertRaisesRegex(ValueError, "语法错误"):
            extract("def read(", "py=read")

    def test_constant_location(self):
        first = "FIRST: int = (\r\n    1 + 2\r\n)  # convention\r\n"
        text = "BASE = 0\r\n" + first + "def read():\r\n    FIRST = 9\r\n"
        self.assertEqual(extract(text, "const=FIRST"), first)
        self.assertEqual(extract(text, "const=BASE"), "BASE = 0\r\n")
        self.assertEqual(extract("A = 2; FIRST = 3\n", "const=FIRST"), "FIRST = 3")
        for bad in ("FIRST: int\n", "def f(): FIRST = 0", "obj.FIRST = 1", "FIRST, B = (1, 0)"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "找不到"):
                extract(bad, "const=FIRST")
        with self.assertRaisesRegex(ValueError, "匹配多处"):
            extract("FIRST = 1\nFIRST = 2", "const=FIRST")

    def test_transitive_dependencies_and_cycle(self):
        text = ("OFFSET = 1\nFIRST: int = OFFSET + 1\nUNUSED = 0\n"
                "def helper(n): return n - FIRST if n else read_page(n + 1)\n"
                "def read_page(n): return helper(n)\n")
        self.assertEqual(dependencies(text, "py=read_page"), {
            "py=helper": ("read_page", "helper"),
            "const=FIRST": ("read_page", "helper", "FIRST"),
            "const=OFFSET": ("read_page", "helper", "FIRST", "OFFSET"),
        })
        self.assertEqual(dependencies(text, "const=FIRST"), {"const=OFFSET": ("FIRST", "OFFSET")})
        self.assertEqual(dependencies("not python", ""), {})
        self.assertEqual(dependencies("not python", "md=页码"), {})

    def test_python_scopes(self):
        text = ("FIRST = 1\nARG = 0\nLOCAL = 0\nITEM = 0\n"
                "class Book:\n    def read(self, ARG, start=FIRST):\n"
                "        LOCAL = ARG\n        return [ITEM + LOCAL for ITEM in range(start)]\n")
        self.assertEqual(dependencies(text, "py=Book.read"), {"const=FIRST": ("Book.read", "FIRST")})

    def test_ambiguous_dependency_and_unexecuted_source(self):
        text = "raise RuntimeError('do not import')\nFIRST = 1\ndef read(): return FIRST\n"
        self.assertEqual(dependencies(text, "py=read"), {"const=FIRST": ("read", "FIRST")})
        with self.assertRaisesRegex(ValueError, "匹配多处"):
            dependencies(text + "FIRST = 2\n", "py=read")

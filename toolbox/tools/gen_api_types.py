# -*- coding: utf-8 -*-
"""从 py/api.py 的 Api 类和 py/majing/apis/ 下它的各个部分生成前端用的接口类型 web/src/api-types.ts。
前端写错接口名、多传少传参数，tsc 就会报错。改了公开方法后重跑一次；CI 用 --check 核对有没有忘记。"""
import ast
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = [os.path.join(HERE, "..", "py", "api.py")] + sorted(glob.glob(os.path.join(HERE, "..", "py", "majing", "apis", "*.py")))
OUT = os.path.join(HERE, "..", "web", "src", "api-types.ts")
RESERVED = set("break case catch class const continue debugger default delete do else enum export extends false finally for function if import in instanceof new null return super switch this throw true try typeof var void while with".split())


def ts_type(default):
    """有默认值的参数按默认值猜类型；None 和没有默认值的不猜。"""
    if isinstance(default, ast.Constant):
        v = default.value
        if isinstance(v, bool):
            return "boolean"
        if isinstance(v, str):
            return "string"
        if isinstance(v, (int, float)):
            return "number"
    return "any"


def signature(fn):
    a = fn.args
    names = [x.arg for x in a.args][1:]                      # 去掉 self
    pad = [None] * (len(names) - len(a.defaults)) + list(a.defaults) if len(a.defaults) <= len(names) else list(a.defaults)[-len(names):]
    out = []
    for n, d in zip(names, pad):
        n = n + "_" if n in RESERVED else n
        out.append("%s: any" % n if d is None else "%s?: %s" % (n, ts_type(d)))
    if a.vararg:
        out.append("...%s: any[]" % a.vararg.arg)
    return ", ".join(out)


def generate():
    body = []
    for p in SRC:
        with open(p, encoding="utf-8") as f:
            body += [x for n in ast.parse(f.read()).body if isinstance(n, ast.ClassDef) and n.name.endswith("Api") for x in n.body]
    lines = ["// 由 tools/gen_api_types.py 从 py/api.py 生成，不要手改。", "/* eslint-disable */", "export interface Api {"]
    seen = {}
    for fn in body:
        if isinstance(fn, ast.FunctionDef) and not fn.name.startswith("_") and not any(isinstance(d, ast.Name) and d.id == "property" for d in fn.decorator_list):
            if fn.name in seen:
                sys.exit("两个文件里都有接口 %s，后面的会盖掉前面的" % fn.name)
            seen[fn.name] = fn
    for name in sorted(seen):
        fn = seen[name]
        doc = (ast.get_docstring(fn) or "").strip().split("\n")[0].replace("*/", "* /")
        if doc:
            lines.append("  /** %s */" % doc)
        lines.append("  %s(%s): Promise<any>" % (name, signature(fn)))
    return "\n".join(lines + ["}", ""])


def main():
    new = generate()
    old = ""
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            old = f.read()
    if "--check" in sys.argv:
        if old != new:
            print("web/src/api-types.ts 不是最新的：请运行 python tools/gen_api_types.py 再提交。")
            return 1
        print("接口类型是最新的。")
        return 0
    if old != new:
        with open(OUT, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
    print("已生成 %d 个接口。" % new.count("Promise<any>"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""一个训练任务依次跑好几组实验时，从入口代码和启动命令里读出后面还有哪几组。
只解析语法树、自己算几种简单写法（常量、列表、argparse 默认值、简单推导式），绝不执行对方的代码；读不出来就当不知道。"""
import inspect
import re
import shlex

ast = inspect.ast         # 直接 import ast（或 itertools）会让运行时 id 变、所有人重下 94 MB 整包；inspect 本来就带着它

MAX_ITEMS = 64          # 比这长的循环是训练步数，不是实验分组
MAX_NAMES = 200


class _No(Exception):
    pass


def _items(v):
    if isinstance(v, (list, tuple, dict)) and len(v) <= MAX_ITEMS:
        return list(v)
    raise _No


def _calc(n, env):
    """算一个表达式。env：名字 -> 值；"args.arms" 这种带点的整个当名字。算不了就抛 _No。"""
    if isinstance(n, ast.Constant):
        return n.value
    if isinstance(n, ast.Name) or (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)):
        k = n.id if isinstance(n, ast.Name) else n.value.id + "." + n.attr
        if k in env:
            return env[k]
        raise _No
    if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
        return [_calc(x, env) for x in n.elts]
    if isinstance(n, ast.Dict):
        out = {}
        for k, v in zip(n.keys, n.values):
            if k is None:
                raise _No
            try:
                val = _calc(v, env)
            except _No:
                val = None                          # 每组的具体配置算不出没关系，只要名字
            key = _calc(k, env)
            if isinstance(key, (list, dict)):
                raise _No
            out[key] = val
        return out
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        a, b = _calc(n.left, env), _calc(n.right, env)
        if isinstance(a, list) and isinstance(b, list):
            return a + b
        raise _No
    if isinstance(n, ast.Compare) and len(n.ops) == 1:
        a, b, op = _calc(n.left, env), _calc(n.comparators[0], env), n.ops[0]
        if isinstance(op, (ast.In, ast.NotIn)):
            return (a in _items(b)) == isinstance(op, ast.In)
        if isinstance(op, (ast.Eq, ast.NotEq)):
            return (a == b) == isinstance(op, ast.Eq)
        raise _No
    if isinstance(n, ast.ListComp) and len(n.generators) == 1:
        g, out = n.generators[0], []
        for v in _items(_calc(g.iter, env)):
            e = {**env, **_bind(g.target, v)}
            if all(_calc(c, e) for c in g.ifs):
                out.append(_calc(n.elt, e))
        return out
    if isinstance(n, ast.Call) and not n.keywords:
        f = n.func
        if isinstance(f, ast.Attribute) and f.attr in ("keys", "items", "split"):
            v, a = _calc(f.value, env), [_calc(x, env) for x in n.args]
            if f.attr == "split" and isinstance(v, str) and all(isinstance(x, str) and x for x in a[:1]) and len(a) <= 1:
                return v.split(*a)
            if isinstance(v, dict):
                return list(v) if f.attr == "keys" else [[k, x] for k, x in v.items()]
            raise _No
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        a = [_calc(x, env) for x in n.args]
        if name == "range" and 1 <= len(a) <= 3 and all(type(x) is int for x in a) and (len(a) < 3 or a[2]):
            r = range(*a)
            if len(r) <= MAX_ITEMS:
                return list(r)
        elif name in ("list", "tuple") and len(a) == 1:
            return _items(a[0])
        elif name == "enumerate" and len(a) == 1:
            return [[i, x] for i, x in enumerate(_items(a[0]))]
        elif name == "zip" and a:
            return [list(x) for x in zip(*map(_items, a))]
        elif name == "product" and a:
            out = [[]]
            for xs in map(_items, a):
                out = [o + [x] for o in out for x in xs]
                if len(out) > MAX_ITEMS:
                    raise _No
            return out
    raise _No


def _bind(target, v):
    if isinstance(target, ast.Name):
        return {target.id: v}
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(v, (list, tuple)) and len(v) == len(target.elts):
        out = {}
        for t, x in zip(target.elts, v):
            out.update(_bind(t, x))
        return out
    raise _No


def _cli(cmd):
    """命令行里的 --名字 值 值…：{名字: [值]}。"""
    try:
        toks = shlex.split(cmd or "")
    except ValueError:
        toks = (cmd or "").split()
    out, cur = {}, None
    for t in toks:
        m = re.match(r"--([A-Za-z][\w-]*)(?:=(.*))?$", t, re.S)
        if m:
            cur = out[m.group(1).replace("-", "_")] = [] if m.group(2) is None else [m.group(2)]
        elif cur is not None:
            cur.append(t)
    return out


def _env(tree, cmd):
    env = {}
    for n in tree.body:
        t = n.targets[0] if isinstance(n, ast.Assign) and len(n.targets) == 1 else n.target if isinstance(n, ast.AnnAssign) and n.value else None
        if isinstance(t, ast.Name):
            env.pop(t.id, None)
            try:
                env[t.id] = _calc(n.value, env)
            except _No:
                pass
    cli, opts = _cli(cmd), {}
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "add_argument"):
            continue
        names = [a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("--")]
        if not names:
            continue
        kw = {k.arg: k.value for k in n.keywords}
        key = names[0][2:].replace("-", "_")
        if isinstance(kw.get("dest"), ast.Constant):
            key = str(kw["dest"].value)
        given = next((cli[x[2:].replace("-", "_")] for x in names if x[2:].replace("-", "_") in cli), None)
        try:
            if given is None:
                opts[key] = _calc(kw["default"], env)
            else:
                opts[key] = given if "nargs" in kw else given[0]
        except (_No, KeyError, IndexError):
            pass
    for n in ast.walk(tree):                         # args = parser.parse_args()：变量不一定叫 args
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == "parse_args":
            for t in n.targets:
                if isinstance(t, ast.Name):
                    env.update({t.id + "." + k: v for k, v in opts.items()})
    return env


def _loops(body, env, rows):
    """每一层能算出来的 for（连同外面几层）给出一份按执行先后排好的取值：[[值, …], …]。"""
    for n in body:
        if isinstance(n, ast.For):
            got = []
            for vals, e in rows:
                try:
                    vs = _items(_calc(n.iter, e))
                    for v in vs:
                        b = _bind(n.target, v)
                        got.append((vals + [str(x) for x in b.values() if type(x) in (str, int, float) and str(x)], {**e, **b}))
                except _No:
                    got = []
                    break
                if len(got) > MAX_NAMES:
                    got = []
                    break
            if got:
                yield [v for v, _ in got]
            yield from _loops(n.body, env, got or rows)
        else:
            for f in ("body", "orelse", "finalbody"):
                sub = getattr(n, f, None)
                if isinstance(sub, list):
                    yield from _loops(sub, env, [([], env)] if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else rows)


def _template(name, vals):
    """把组名里的这些取值换成占位符：("clean_2026", ["2026", "clean"]) -> 能套别的取值的函数。对不上就 None。"""
    spans = []
    for i in sorted(range(len(vals)), key=lambda i: -len(vals[i])):
        at = next((m.start() for m in re.finditer(re.escape(vals[i]), name) if all(m.end() <= a or m.start() >= b for a, b, _ in spans)), None)
        if at is None:
            return None
        spans.append((at, at + len(vals[i]), i))
    spans.sort()

    def fill(other):
        out, pos = [], 0
        for a, b, i in spans:
            out += [name[pos:a], other[i]]
            pos = b
        return "".join(out) + name[pos:]
    return fill


def pending(code, cmd, seen):
    """seen：日志里先后出现过的组名（至少两组，最后一个正在跑）。返回后面还没跑的组名，读不出来是 []。"""
    if not code or len(seen) < 2:
        return []
    try:
        tree = ast.parse(code)
        env = _env(tree, cmd)
        best = (0, [])                               # (组名里能解释的字数, 后面的组)：汇总结果的循环也可能碰巧对上一部分，取解释得最全的
        for rows in _loops(tree.body, env, [([], env)]):
            n = len(rows[0])
            if not n or n > 5 or any(len(x) != n for x in rows):
                continue
            nums = [i for i in range(n) if all(x[i].isdigit() for x in rows)]        # 只有序号允许不写进组名
            for r in rows:
                for bits in range(1 << len(nums)):
                    use = [i for i in range(n) if i not in nums or not bits >> nums.index(i) & 1]
                    if not use:
                        continue
                    size = sum(len(r[i]) for i in use)
                    fill = _template(seen[-1], [r[i] for i in use]) if size > best[0] else None
                    names = [fill([x[i] for i in use]) for x in rows] if fill else []
                    if not names or len(set(names)) != len(names) or not all(x in names for x in seen):
                        continue
                    at = [names.index(x) for x in seen]
                    if at == sorted(at):
                        best = (size, names[at[-1] + 1:])
        return best[1]
    except (SyntaxError, ValueError, RecursionError, TypeError, MemoryError):
        pass                                         # 代码被截断、写法太特别：当作不知道
    return []

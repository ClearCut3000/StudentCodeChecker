"""Проверки Python. Каждая возвращает наблюдения в координатах исходного файла."""
import ast
import io
import tokenize
from dataclasses import dataclass
from functools import cached_property
from itertools import chain
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .profile import Profile

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
CONTAINERS = ("list", "dict", "set")


@dataclass
class Context:
    tree: ast.Module
    source: str
    profile: "Profile"

    @cached_property
    def lines(self):
        return self.source.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    @cached_property
    def nodes(self):
        return tuple(ast.walk(self.tree))

    @cached_property
    def functions(self):
        result = []
        stack = [(self.tree, None)]
        while stack:
            node, owner = stack.pop()
            if isinstance(node, FUNCTION):
                result.append((node, owner))
                owner = None
            elif isinstance(node, ast.ClassDef):
                owner = node
            stack.extend((child, owner) for child in ast.iter_child_nodes(node))
        return result

    @cached_property
    def prose_lines(self):
        normalized = "\n".join(self.lines)
        result = set()
        for tok in tokenize.generate_tokens(io.StringIO(normalized).readline):
            if tok.type == tokenize.COMMENT and not tok.line[:tok.start[1]].strip():
                result.add(tok.start[0])
        # AST offsets are UTF-8 byte offsets. Exclude lines shared with other code.
        for node in self.nodes:
            if not isinstance(node, (ast.Module, ast.ClassDef, *FUNCTION)) or not node.body:
                continue
            expr = node.body[0]
            if not (isinstance(expr, ast.Expr) and isinstance(expr.value, ast.Constant)
                    and isinstance(expr.value.value, str)):
                continue
            string = expr.value
            for line in range(string.lineno, string.end_lineno + 1):
                raw = self.lines[line - 1].encode()
                if line == string.lineno and raw[:string.col_offset].strip():
                    continue
                if line == string.end_lineno and raw[string.end_col_offset:].strip():
                    continue
                result.add(line)
        return result

    @cached_property
    def bound_names(self):
        # Консервативно учитываем связывания во всём файле, включая вложенные области.
        names = set()
        for node in self.nodes:
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)
            elif isinstance(node, (ast.ClassDef, *FUNCTION)):
                names.add(node.name)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, ast.alias):
                names.add(node.asname or node.name.split(".")[0])
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
                names.add(node.name)
            elif isinstance(node, ast.MatchMapping):
                names.add(node.rest)
            elif type(node).__name__ in {"TypeVar", "ParamSpec", "TypeVarTuple"}:
                names.add(node.name)
        return names


def names(ctx):
    for fn, owner in ctx.functions:
        if fn.name.isascii() and fn.name != fn.name.lower():
            hint = "Используйте строчные буквы и отделяйте слова подчёркиваниями."
            if owner and (owner.bases or owner.keywords):
                hint = ("Проверьте контракт базового класса. Сохраните имя при переопределении "
                        "метода API. Для собственного метода используйте snake_case.")
            yield fn.lineno, f"В имени функции {fn.name} есть прописные буквы.", hint


def line_length(ctx):
    for number, line in enumerate(ctx.lines, 1):
        if len(line) <= ctx.profile.max_line_length:
            continue
        if ("STY005" in ctx.profile.enabled and ctx.profile.max_prose_length <= ctx.profile.max_line_length
                and number in ctx.prose_lines):
            continue
        yield number, f"В строке {len(line)} символов при лимите {ctx.profile.max_line_length}.", "Перенесите часть строки."


def prose_length(ctx):
    for number in sorted(ctx.prose_lines):
        size = len(ctx.lines[number - 1])
        if size <= ctx.profile.max_prose_length:
            continue
        if "STY002" in ctx.profile.enabled and ctx.profile.max_line_length < ctx.profile.max_prose_length:
            continue
        yield number, f"Длина строки текста — {size}, лимит — {ctx.profile.max_prose_length}.", "Разбейте текст на несколько строк."


def docs(ctx):
    for node in ctx.tree.body:
        if (isinstance(node, FUNCTION) and not node.name.startswith("_")
                and not (ast.get_docstring(node) or "").strip()):
            yield node.lineno, f"У публичной функции {node.name} нет описания.", "Добавьте строку документации в начале тела функции."


def imports(ctx):
    for node in ctx.nodes:
        if isinstance(node, ast.Import) and len(node.names) > 1:
            yield node.lineno, "В одном import перечислено несколько модулей.", "Запишите импорт каждого модуля на отдельной строке."


def mutable_defaults(ctx):
    for fn, _ in ctx.functions:
        args = fn.args
        positional = args.posonlyargs + args.args
        paired = zip(positional[len(positional) - len(args.defaults):], args.defaults)
        for arg, value in chain(paired, zip(args.kwonlyargs, args.kw_defaults)):
            literal = isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))
            constructor = (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                           and value.func.id in CONTAINERS and value.func.id not in ctx.bound_names
                           and "*" not in ctx.bound_names)
            if literal or constructor:
                yield value.lineno, f"Параметр {arg.arg} получает общую для вызовов коллекцию.", (
                    "Если коллекция должна быть новой при каждом вызове, задайте None и создавайте её внутри функции.")


def bare_except(ctx):
    for node in ctx.nodes:
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            yield node.lineno, "Обработчик except перехватывает все исключения.", (
                "Обычно стоит указать ожидаемый тип. При журналировании или очистке с повторным raise проверьте намерение.")


def comparison(ctx):
    for node in ctx.nodes:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Compare):
            yield node.lineno, "Результат отдельного сравнения нигде не используется.", "Проверьте, требовалось ли условие, присваивание или возврат результата."


def arity(ctx):
    for fn, owner in ctx.functions:
        args = fn.args
        pos = args.posonlyargs + args.args
        count = len(pos) + len(args.kwonlyargs) + bool(args.vararg) + bool(args.kwarg)
        static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
        if owner and not static and pos and pos[0].arg in {"self", "cls"}:
            count -= 1
        if count > ctx.profile.max_params:
            yield fn.lineno, f"У функции {fn.name} параметров: {count}. Допустимо: {ctx.profile.max_params}.", "Проверьте, стоит ли объединить связанные параметры."


def nesting(ctx):
    for fn, _ in ctx.functions:
        deepest, line = 0, fn.lineno
        stack = [(node, 0) for node in reversed(fn.body)]
        while stack:
            node, depth = stack.pop()
            if isinstance(node, (*FUNCTION, ast.ClassDef)):
                continue
            if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)):
                depth += 1
                if depth > deepest:
                    deepest, line = depth, node.lineno
            for child in reversed(list(ast.iter_child_nodes(node))):
                is_elif = (isinstance(node, ast.If) and isinstance(child, ast.If)
                           and child in node.orelse and child.col_offset == node.col_offset)
                stack.append((child, depth - int(is_elif)))
        if deepest > ctx.profile.max_depth:
            yield line, f"Глубина условий и циклов в {fn.name}: {deepest}. Допустимо: {ctx.profile.max_depth}.", "Рассмотрите ранний выход или выделение отдельной функции."

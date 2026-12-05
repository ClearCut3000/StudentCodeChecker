"""Чтение AST через публичный C API libclang. Драйвер сборки не запускается."""
import ctypes as C
import ctypes.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


class Cursor(C.Structure):
    _fields_ = [("kind", C.c_uint), ("xdata", C.c_int), ("data", C.c_void_p * 3)]


class Location(C.Structure):
    _fields_ = [("data", C.c_void_p * 2), ("offset", C.c_uint)]


class String(C.Structure):
    _fields_ = [("data", C.c_void_p), ("flags", C.c_uint)]


class UnsavedFile(C.Structure):
    _fields_ = [("name", C.c_char_p), ("contents", C.c_char_p), ("length", C.c_ulong)]


Visitor = C.CFUNCTYPE(C.c_uint, Cursor, Cursor, C.c_void_p)

# CXTranslationUnit_DetailedPreprocessingRecord and CXCursor_MacroDefinition.
DETAILED_PREPROCESSING_RECORD = 0x01
MACRO_DEFINITION = 501


@dataclass
class Node:
    kind: str
    line: int
    children: list = field(default_factory=list)
    arity: int | None = None
    spelling: str = ""


def tool_output(args):
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=6, check=False)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


@lru_cache(maxsize=1)
def bindings():
    ptr, uint, char = C.c_void_p, C.c_uint, C.c_char_p
    candidates = []
    flags = ["-x", "c++", "-std=c++17", "-fsyntax-only", "-fno-modules", "-w", "-ferror-limit=8"]
    if sys.platform == "darwin":
        compiler = tool_output(["/usr/bin/xcrun", "--find", "clang++"])
        if compiler:
            candidates.append(str(Path(compiler).parents[1] / "lib" / "libclang.dylib"))
            sdk = tool_output(["/usr/bin/xcrun", "--show-sdk-path"])
            if sdk:
                flags.extend(["-isysroot", sdk])
    else:
        compiler = shutil.which("clang++")
    if compiler and sys.platform != "darwin":
        tool_dir = Path(compiler).resolve().parent
        candidates.extend(str(p) for p in (tool_dir / "libclang.dll", tool_dir.parent / "lib" / "libclang.so",
                                           tool_dir.parent / "lib" / "libclang.so.1") if p.is_file())
    if compiler:
        resource = tool_output([compiler, "-print-resource-dir"])
        if resource:
            flags.extend(["-resource-dir", resource])
    if os.environ.get("LIBCLANG_LIBRARY_FILE"):
        candidates.insert(0, os.environ["LIBCLANG_LIBRARY_FILE"])
    candidates.extend([ctypes.util.find_library("clang"), "libclang.dll" if os.name == "nt" else "libclang.so"])
    for candidate in filter(None, candidates):
        try:
            lib = C.CDLL(candidate)
            break
        except OSError:
            continue
    else:
        raise OSError("Для C++ нужна библиотека libclang. На Mac установите Command Line Tools (xcode-select --install). "
                      "Для LLVM в другом каталоге укажите путь в LIBCLANG_LIBRARY_FILE.")
    def bind(name, result, *args):
        fn = getattr(lib, "clang_" + name)
        fn.restype, fn.argtypes = result, args
    bind("createIndex", ptr, C.c_int, C.c_int)
    bind("disposeIndex", None, ptr)
    bind("parseTranslationUnit2", C.c_int, ptr, char, C.POINTER(char), C.c_int, C.POINTER(UnsavedFile),
         uint, uint, C.POINTER(ptr))
    bind("disposeTranslationUnit", None, ptr)
    bind("getTranslationUnitCursor", Cursor, ptr)
    bind("visitChildren", uint, Cursor, Visitor, ptr)
    bind("getCursorKindSpelling", String, uint)
    bind("getCursorSpelling", String, Cursor)
    bind("getCString", char, String)
    bind("disposeString", None, String)
    bind("getCursorLocation", Location, Cursor)
    bind("Location_isFromMainFile", C.c_int, Location)
    bind("getExpansionLocation", None, Location, C.POINTER(ptr), C.POINTER(uint), C.POINTER(uint), C.POINTER(uint))
    bind("getFileName", String, ptr)
    bind("isCursorDefinition", uint, Cursor)
    bind("Cursor_getNumArguments", C.c_int, Cursor)
    bind("getNumDiagnostics", uint, ptr)
    bind("getDiagnostic", ptr, ptr, uint)
    bind("getDiagnosticSeverity", uint, ptr)
    bind("getDiagnosticLocation", Location, ptr)
    bind("getDiagnosticSpelling", String, ptr)
    bind("disposeDiagnostic", None, ptr)
    return lib, tuple(os.fsencode(s) for s in flags)


def read_ast(path, source, *, include_macros=False):
    lib, flags = bindings()
    def unpack(string):
        try:
            return (lib.clang_getCString(string) or b"").decode("utf-8", "replace")
        finally:
            lib.clang_disposeString(string)

    def position(location):
        file, line = C.c_void_p(), C.c_uint()
        lib.clang_getExpansionLocation(location, C.byref(file), C.byref(line), None, None)
        return file, line.value

    filename, raw = os.fsencode(Path(path).absolute()), source.encode("utf-8")
    unsaved = UnsavedFile(filename, raw, len(raw))
    argv = (C.c_char_p * len(flags))(*flags)
    index, unit = lib.clang_createIndex(0, 0), C.c_void_p()
    if not index:
        raise OSError("Не удалось создать индекс libclang.")
    try:
        options = DETAILED_PREPROCESSING_RECORD if include_macros else 0
        err = lib.clang_parseTranslationUnit2(index, filename, argv, len(flags), C.byref(unsaved), 1, options, C.byref(unit))
        if err or not unit:
            raise OSError(f"libclang не смог разобрать файл (код {err}).")
        diagnostics = []
        for i in range(lib.clang_getNumDiagnostics(unit)):
            diag = lib.clang_getDiagnostic(unit, i)
            try:
                if lib.clang_getDiagnosticSeverity(diag) >= 3:
                    loc = lib.clang_getDiagnosticLocation(diag)
                    file, line = position(loc)
                    msg = unpack(lib.clang_getDiagnosticSpelling(diag))
                    if file and not lib.clang_Location_isFromMainFile(loc):
                        msg = f"{unpack(lib.clang_getFileName(file))}:{line}: {msg}"
                        line = None
                    diagnostics.append((line or None, msg))
            finally:
                lib.clang_disposeDiagnostic(diag)
        if diagnostics and not include_macros:
            return [], diagnostics

        nodes, names = [], {}
        stack = [(lib.clang_getTranslationUnitCursor(unit), None)]
        functions = {"FunctionDecl", "CXXMethod", "CXXConstructor", "CXXDestructor", "FunctionTemplate",
                     "CXXConversion", "Constructor", "Destructor", "ConversionFunction"}
        while stack:
            parent, parent_node = stack.pop()
            children = []
            @Visitor
            def collect(cur, _parent, _data):
                # On a failed parse only genuine preprocessing records are usable.
                if diagnostics and cur.kind != MACRO_DEFINITION:
                    return 1
                if 500 <= cur.kind <= 503 and cur.kind != MACRO_DEFINITION:
                    return 1
                if lib.clang_Location_isFromMainFile(lib.clang_getCursorLocation(cur)):
                    children.append(Cursor.from_buffer_copy(cur))
                return 1
            lib.clang_visitChildren(parent, collect, None)
            pending = []
            for child in children:
                if child.kind == MACRO_DEFINITION:
                    _, line = position(lib.clang_getCursorLocation(child))
                    nodes.append(Node("MacroDefinition", line, spelling=unpack(lib.clang_getCursorSpelling(child))))
                    continue
                if child.kind not in names:
                    names[child.kind] = unpack(lib.clang_getCursorKindSpelling(child.kind))
                kind = names[child.kind]
                _, line = position(lib.clang_getCursorLocation(child))
                node = Node(kind, line)
                if kind in functions and lib.clang_isCursorDefinition(child):
                    node.arity = lib.clang_Cursor_getNumArguments(child)
                if parent_node is not None:
                    parent_node.children.append(node)
                nodes.append(node)
                pending.append((child, node))
            stack.extend(reversed(pending))
        return nodes, diagnostics
    finally:
        if unit:
            lib.clang_disposeTranslationUnit(unit)
        lib.clang_disposeIndex(index)

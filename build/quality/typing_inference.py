"""Normalize inferred signatures before proposing edits to first-party code."""

import ast
from dataclasses import dataclass
from typing import Literal

import libcst as cst
from libcst.codemod import CodemodContext
from libcst.codemod.visitors import AddImportsVisitor
from libcst.metadata import CodeRange, MetadataWrapper, PositionProvider

type Origin = Literal["inferred", "observed"]
type Function = ast.FunctionDef | ast.AsyncFunctionDef

_PUBLIC_IMPORTS = {
    "Path": "pathlib",
    "Mapping": "collections.abc",
    "Sequence": "collections.abc",
}
_SCALARS = frozenset({"bool", "bytes", "float", "int", "str"})
_PATH_TYPES = frozenset({"Path", "PosixPath", "WindowsPath"})
_PATH_READS = frozenset(
    {
        "exists",
        "is_dir",
        "is_file",
        "iterdir",
        "open",
        "read_bytes",
        "read_text",
        "resolve",
        "stat",
        "with_name",
        "with_suffix",
    }
)


@dataclass(frozen=True, slots=True)
class Proposal:
    """Record an annotation candidate and the decision made for it."""

    line: int
    name: str
    original: str | None
    normalized: str | None
    status: str
    evidence: Origin | Literal["contractual"] = "inferred"


@dataclass(frozen=True, slots=True)
class Plan:
    """Keep the source edits and their audit records together."""

    source: str
    proposals: tuple[Proposal, ...]


def normalize(annotation: ast.expr, aliases: dict[str, str]) -> str | None:
    """Map known concrete types to public spellings and reject dynamic types."""

    if isinstance(annotation, ast.Constant) and isinstance(
        annotation.value, str
    ):
        try:
            annotation = ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return None

    name = ast.unparse(annotation)
    resolved = aliases.get(name, name)
    if resolved in _SCALARS or resolved == "None":
        return resolved
    if resolved.removeprefix("pathlib._local.").removeprefix(
        "pathlib."
    ) in _PATH_TYPES and (resolved.startswith("pathlib.")):
        return "Path"
    if not isinstance(annotation, ast.Subscript):
        return None

    base = ast.unparse(annotation.value)
    match aliases.get(base, base):
        case "list" | "collections.abc.Sequence" | "typing.Sequence":
            args = [annotation.slice]
            normalized_base = "Sequence"
        case "dict" | "collections.abc.Mapping" | "typing.Mapping" if (
            isinstance(annotation.slice, ast.Tuple)
            and len(annotation.slice.elts) == 2
        ):
            args = annotation.slice.elts
            normalized_base = "Mapping"
        case _:
            return None
    parts = [normalize(arg, aliases) for arg in args]
    if all(part is not None for part in parts):
        return f"{normalized_base}[{', '.join(part for part in parts if part is not None)}]"
    return None


def parameters(function: Function) -> tuple[ast.arg, ...]:
    """Return parameters in signature order, including variadic arguments."""

    args = function.args
    return tuple(
        param
        for param in (
            *args.posonlyargs,
            *args.args,
            args.vararg,
            *args.kwonlyargs,
            args.kwarg,
        )
        if param is not None
    )


def enclosing_scope(
    function: Function, parents: dict[ast.AST, ast.AST]
) -> ast.AST:
    """Find the lexical scope containing a function definition."""

    enclosing = parents[function]
    while not isinstance(
        enclosing,
        (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
    ):
        enclosing = parents[enclosing]
    return enclosing


def ignored_callback_parameters(function: Function, scope: ast.AST) -> set[str]:
    """Find callback arguments whose values the implementation never reads."""

    if function.decorator_list or not isinstance(
        scope, (ast.FunctionDef, ast.AsyncFunctionDef)
    ):
        return set()
    references = {
        node.id
        for statement in function.body
        for node in ast.walk(statement)
        if isinstance(node, ast.Name)
    }
    return {parameter.arg for parameter in parameters(function)} - references


def closed_local_callers(
    function: Function, parents: dict[ast.AST, ast.AST]
) -> bool:
    """Require a nested callable that is only referenced by direct calls."""

    enclosing = enclosing_scope(function, parents)
    if not isinstance(enclosing, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False

    references = [
        node
        for node in ast.walk(enclosing)
        if isinstance(node, ast.Name) and node.id == function.name
    ]
    return bool(references) and all(
        isinstance(call := parents[node], ast.Call) and call.func is node
        for node in references
    )


def preserves_contract(
    function: Function, name: str, annotation: str, *, local: bool
) -> bool:
    """Require local scalar inference or a receiver with known operations."""

    if function.decorator_list or function.type_params:
        return False
    if annotation in _SCALARS:
        return local

    parent = {
        child: node
        for node in ast.walk(function)
        for child in ast.iter_child_nodes(node)
    }
    uses = [
        node
        for node in parent
        if isinstance(node, ast.Name) and node.id == name
    ]
    if not uses:
        return False
    for node in uses:
        use = parent[node]
        if annotation == "Path":
            if (
                isinstance(use, ast.BinOp)
                and use.left is node
                and isinstance(use.op, ast.Div)
            ):
                continue
            if isinstance(use, ast.Attribute) and use.attr in _PATH_READS:
                continue
        elif (
            isinstance(use, ast.Subscript)
            and use.value is node
            and isinstance(use.ctx, ast.Load)
        ):
            continue
        elif (
            isinstance(use, ast.Attribute)
            and annotation.startswith("Mapping[")
            and use.attr in {"get", "items", "keys", "values"}
            and isinstance(call := parent.get(use), ast.Call)
            and call.func is use
        ):
            continue
        return False
    return True


def aliases_in(tree: ast.Module) -> dict[str, str]:
    """Resolve public typing names imported at module scope."""

    return {
        alias.asname or alias.name: f"{node.module}.{alias.name}"
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.level == 0
        for alias in node.names
    }


def conflicts(tree: ast.Module, public: dict[str, str]) -> set[str]:
    """Identify names that cannot safely be introduced as annotation bindings."""

    conflicts: set[str] = set()
    for node in ast.walk(tree):
        match node:
            case (
                ast.arg(arg=name)
                | ast.Name(id=name, ctx=ast.Store())
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
            ):
                conflicts.add(name)
            case ast.alias(name=name, asname=alias):
                binding = alias or name.partition(".")[0]
                if (
                    public.get(binding)
                    != _PUBLIC_IMPORTS.get(binding, "builtins") + "." + binding
                ):
                    conflicts.add(binding)
            case _:
                pass
    return conflicts


class ParameterAnnotations(cst.CSTTransformer):
    """Apply accepted insertions without copying any generated source."""

    METADATA_DEPENDENCIES = (PositionProvider,)

    def __init__(self, additions: dict[tuple[int, int], str]) -> None:
        self.additions = additions

    def leave_Param(
        self, original_node: cst.Param, updated_node: cst.Param
    ) -> cst.Param:
        """Use the original parameter location to preserve formatting and defaults."""

        position = self.get_metadata(PositionProvider, original_node.name, None)
        if not isinstance(position, CodeRange):
            raise ValueError("Missing source position for a function parameter")
        start = position.start
        annotation = self.additions.get((start.line, start.column))
        if annotation is None or original_node.annotation is not None:
            return updated_node
        return updated_node.with_changes(
            annotation=cst.Annotation(cst.parse_expression(annotation))
        )


def plan_annotations(
    source: str,
    candidate: str,
    missing: set[tuple[int, str]],
    *,
    origin: Origin,
) -> Plan:
    """Review proposals against original contracts and strict diagnostics."""

    original, inferred = ast.parse(source), ast.parse(candidate)
    functions = [
        node
        for node in ast.walk(original)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    inferred_functions = [
        node
        for node in ast.walk(inferred)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    parents = {
        child: node
        for node in ast.walk(original)
        for child in ast.iter_child_nodes(node)
    }
    lines = source.splitlines()
    active = aliases_in(original)
    aliases = aliases_in(inferred)
    occupied = conflicts(original, active)
    proposals: list[Proposal] = []
    additions: dict[tuple[int, int], str] = {}
    imports: set[str] = set()
    if [node.name for node in functions] != [
        node.name for node in inferred_functions
    ]:
        raise ValueError("The candidate changed the function layout")

    for function, typed in zip(functions, inferred_functions, strict=True):
        if function.returns is None and typed.returns is not None:
            returned = ast.unparse(typed.returns)
            proposals.append(
                Proposal(
                    function.lineno,
                    "return",
                    returned,
                    normalize(typed.returns, aliases),
                    "observation_only"
                    if origin == "observed"
                    else "return_for_review",
                    origin,
                )
            )
        before, after = parameters(function), parameters(typed)
        if [param.arg for param in before] != [param.arg for param in after]:
            raise ValueError(
                f"The candidate changed parameters of {function.name}"
            )
        scope = enclosing_scope(function, parents)
        ignored = (
            ignored_callback_parameters(function, scope)
            if origin == "inferred" and "object" not in occupied
            else set[str]()
        )
        for param, suggestion in zip(before, after, strict=True):
            if param.annotation is not None:
                continue
            has_diagnostic = (param.lineno, param.arg) in missing
            evidence: Origin | Literal["contractual"] = origin
            value = (
                ast.unparse(suggestion.annotation)
                if suggestion.annotation is not None
                else None
            )
            if param.arg in ignored and has_diagnostic:
                evidence = "contractual"
                normalized = "object"
            elif suggestion.annotation is not None:
                normalized = normalize(suggestion.annotation, aliases)
            else:
                continue
            required: set[str] = (
                {
                    node.id
                    for node in ast.walk(ast.parse(normalized, mode="eval"))
                    if isinstance(node, ast.Name)
                }
                if normalized
                else set()
            )
            if origin == "observed":
                status = "observation_only"
            elif not has_diagnostic:
                status = "no_strict_diagnostic"
            elif normalized is None or normalized == "None":
                status = "unsupported_type"
            elif evidence != "contractual" and (
                required & occupied
                or not preserves_contract(
                    function,
                    param.arg,
                    normalized,
                    local=normalized in _SCALARS
                    and closed_local_callers(function, parents),
                )
            ):
                status = "contract_unproven"
            else:
                status = "accepted"
                # AST columns count bytes and LibCST columns count characters.
                line = (
                    lines[param.lineno - 1]
                    .encode()[: param.col_offset]
                    .decode()
                )
                additions[(param.lineno, len(line))] = normalized
                imports.update(required & _PUBLIC_IMPORTS.keys())
            proposals.append(
                Proposal(
                    param.lineno, param.arg, value, normalized, status, evidence
                )
            )
    if not additions:
        return Plan(source, tuple(proposals))

    changed = MetadataWrapper(cst.parse_module(source)).visit(
        ParameterAnnotations(additions)
    )
    context = CodemodContext()
    for name in sorted(imports):
        AddImportsVisitor.add_needed_import(
            context, _PUBLIC_IMPORTS[name], name
        )
    return Plan(
        AddImportsVisitor(context).transform_module(changed).code,
        tuple(proposals),
    )

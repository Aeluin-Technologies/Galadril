"""Check repository boundaries and score functions against Bazel LCOV."""

import re
import tokenize
from ast import Import, ImportFrom, walk
from ast import parse as parse_python
from dataclasses import dataclass
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path

from crapper.languages.treesitter import descendants, parser_for

LANGUAGES = {
    ".py": "python",
    ".rs": "rust",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".vue": "typescript",
}

OUTER_LAYERS = {"adapter", "adapters", "infrastructure", "presentation"}
HOSTS = {"platform", "services", "front"}
PYTHON_SUPPRESSION = re.compile(
    r"^#\s*(?:(?:type|pyright|basedpyright)\s*:\s*ignore\b"
    r"|(?:based)?pyright\s*:)"
)
VUE_SUPPRESSION = re.compile(r"^\s*@vue-(?:ignore|expect-error|skip)\b")
RUST_PATH_SEGMENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


@dataclass(frozen=True, slots=True)
class Finding:
    """Identify a failing rule at a stable source location."""

    path: str
    line: int
    rule: str
    detail: str


class VueSource(HTMLParser):
    """Preserve SFC line coordinates for script coverage produced with source maps."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.scripts: list[str] = []
        self.suppressions: list[tuple[int, str]] = []
        self._active = False

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self._active = tag == "script"

    def handle_endtag(self, tag: str) -> None:
        self._active = False

    def handle_data(self, data: str) -> None:
        if self._active:
            self.scripts.append("\n" * (self.getpos()[0] - 1) + data)

    def handle_comment(self, data: str) -> None:
        if VUE_SUPPRESSION.match(data):
            self.suppressions.append((self.getpos()[0], data.strip()))


def _parse_vue(source: str) -> VueSource:
    parser = VueSource()
    parser.feed(source)
    parser.close()
    return parser


def script_sources(path: str, source: str) -> list[str]:
    """Extract Vue logic without moving the LCOV line ranges."""

    return _parse_vue(source).scripts if path.endswith(".vue") else [source]


def _python_imports(source: str) -> list[tuple[int, str]]:
    imports: list[tuple[int, str]] = []
    for node in walk(parse_python(source)):
        if isinstance(node, Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        if isinstance(node, ImportFrom):
            parent = node.module or ""
            imports.extend(
                (node.lineno, f"{parent}.{alias.name}") for alias in node.names
            )
    return imports


def _typed_imports(language: str, source: str) -> list[tuple[int, str]]:
    data = source.encode()
    tree = parser_for(language).parse(data)
    imports: list[tuple[int, str]] = []

    for node in descendants(tree.root_node):
        if language == "rust":
            if node.type in {
                "use_declaration",
                "scoped_identifier",
                "scoped_type_identifier",
            }:
                text = data[node.start_byte : node.end_byte].decode()
                line = node.start_point[0] + 1
                imports.extend(
                    (line, match.group())
                    for match in RUST_PATH_SEGMENT.finditer(text)
                )
            continue

        target = None
        if node.type in {"import_statement", "export_statement"}:
            target = node.child_by_field_name("source")
        if node.type == "call_expression":
            function = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if function is not None and args is not None:
                callee = data[function.start_byte : function.end_byte]
                if callee in {b"import", b"require"}:
                    target = args.named_child(0)
        if target is not None and target.type == "string":
            imports.append(
                (
                    node.start_point[0] + 1,
                    data[target.start_byte + 1 : target.end_byte - 1].decode(),
                )
            )
    return imports


# Whole-module expectations are restricted to generated declarations and
# standalone harnesses that compile only a subset of a production module.
RUST_MODULES = {
    "platform/registry/src/lib.rs": 'pubmodproto{include!("generated/galadril.registry.v1.rs");}',
    "platform/document-compiler/src/lib.rs": 'pubmodproto{include!("generated/galadril.document_compiler.v1.rs");}',
    "platform/ontology/rust/wire/src/lib.rs": "modblock_generated;",
}
TEST_MODULES = {
    "services/gateway/tests/auth_server.rs": "modfederation;",
    "services/gateway/tests/extension_client.rs": "modextension;",
    "services/gateway/tests/mcp_workspace.rs": "modpolicy;",
    "platform/ontology/rust/tests/ifc_security.rs": "modfixture;",
}
# Positive lists also reject future compiler groups without having to enumerate them.
LOCAL_EXPECTATIONS = {
    "dead_code",
    "clippy::too_many_arguments",
    "clippy::needless_pass_by_value",
    "clippy::cast_possible_truncation",
}
GENERATED_EXPECTATIONS = {
    "clippy::allow_attributes",
    "clippy::allow_attributes_without_reason",
    "clippy::missing_errors_doc",
}


def _module_exception(path: str, item: str, lints: set[str]) -> bool:
    """Check the entire module body, not just its declared name."""
    compact = "".join(item.split())
    if path in RUST_MODULES:
        permitted = GENERATED_EXPECTATIONS.copy()
        if path == "platform/ontology/rust/wire/src/lib.rs":
            permitted.update(
                {
                    "unsafe_code",
                    "dead_code",
                    "clippy::extra_unused_lifetimes",
                    "clippy::undocumented_unsafe_blocks",
                    "clippy::unwrap_used",
                    "clippy::missing_panics_doc",
                    "clippy::missing_safety_doc",
                }
            )
        else:
            permitted.add("clippy::clone_on_ref_ptr")
            if path == "platform/registry/src/lib.rs":
                permitted.add("missing_docs")
        return compact == RUST_MODULES[path] and lints <= permitted
    if path in TEST_MODULES:
        return compact == TEST_MODULES[path] and lints == {"dead_code"}
    return (
        path == "services/gateway/src/application/usecases/iam_admin.rs"
        and compact.startswith("pub(crate)modtests{")
        and lints == {"clippy::items_after_test_module"}
    )


def _rust_exemptions(path: str, source: str) -> list[Finding]:
    """Examine attributes before cfg expansion, including inactive branches."""
    data = source.encode()
    tree = parser_for("rust").parse(data)
    findings: list[Finding] = []
    for node in descendants(tree.root_node):
        if node.type not in {"attribute_item", "inner_attribute_item"}:
            continue
        identifiers = {
            data[item.start_byte : item.end_byte].decode().removeprefix("r#")
            for item in descendants(node)
            if item.type == "identifier"
        }
        if not identifiers.intersection({"allow", "warn", "expect"}):
            continue
        line = node.start_point[0] + 1
        if node.type == "inner_attribute_item":
            findings.append(Finding(path, line, "global-lint", "Rust"))
            continue
        text = data[node.start_byte : node.end_byte].decode()
        match = re.fullmatch(
            r'#\s*\[\s*expect\s*\(([\w\s:,]+),\s*reason\s*=\s*"[^"]*\S[^"]*"\s*,?\s*\)\s*\]',
            text,
        )
        if not match or "cfg_attr" in identifiers:
            findings.append(
                Finding(path, line, "lint-exemption", "use local expect")
            )
            continue
        lints = set("".join(match[1].split()).split(","))
        target = node.next_named_sibling
        while target and target.type in {
            "attribute_item",
            "line_comment",
            "block_comment",
        }:
            target = target.next_named_sibling
        if target and target.type == "mod_item":
            item = data[target.start_byte : target.end_byte].decode()
            if _module_exception(path, item, lints):
                continue
            findings.append(Finding(path, line, "module-exemption", "Rust"))
        elif not lints <= LOCAL_EXPECTATIONS:
            findings.append(Finding(path, line, "lint-group", "Rust"))
    return findings


def architecture_violations(path: str, source: str) -> list[Finding]:
    """Enforce inward imports, plugin isolation and Python typing directives."""

    source_path = Path(path)
    parts = source_path.parts[:-1]
    layers = {*parts, source_path.stem}
    forbidden: set[str] = set()
    if {"domain", "application"}.intersection(layers):
        forbidden.update(OUTER_LAYERS)
    if "domain" in layers:
        forbidden.add("application")
    if path.startswith("front/ui/src/"):
        forbidden.add("dashboard")

    findings: set[Finding] = set()
    imports: list[tuple[int, str]]
    if path.endswith((".py", ".pyi")):
        imports = _python_imports(source)
        findings.update(
            Finding(path, token.start[0], "type-suppression", token.string)
            for token in tokenize.generate_tokens(StringIO(source).readline)
            if token.type == tokenize.COMMENT
            and PYTHON_SUPPRESSION.match(token.string)
        )
    elif path.endswith(".vue"):
        vue = _parse_vue(source)
        findings.update(
            Finding(path, line, "type-suppression", detail)
            for line, detail in vue.suppressions
        )
        imports = []
        if forbidden:
            for script in vue.scripts:
                imports.extend(_typed_imports("typescript", script))
    elif path.endswith(".rs"):
        findings.update(_rust_exemptions(path, source))
        imports = _typed_imports("rust", source) if forbidden else []
    elif forbidden:
        imports = _typed_imports("typescript", source)
    else:
        return []

    for line, name in imports:
        segments = re.split(r"[./:]+", name)
        plugin = (
            bool(parts)
            and (
                parts[0] in HOSTS
                or parts[:3] == ("machine-learning", "scribe", "python")
            )
            and "galadril_plugins" in segments
        )
        if forbidden.intersection(segments) or plugin:
            findings.add(Finding(path, line, "dependency-direction", name))

    return sorted(
        findings,
        key=lambda finding: (finding.line, finding.rule, finding.detail),
    )

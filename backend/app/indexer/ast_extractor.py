import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import tree_sitter_javascript as tsjavascript
import tree_sitter_python as tspython
import tree_sitter_typescript as tstypescript
from tree_sitter import Language, Node, Parser

PY_LANGUAGE = Language(tspython.language())
TS_LANGUAGE = Language(tstypescript.language_typescript())
TSX_LANGUAGE = Language(tstypescript.language_tsx())
JS_LANGUAGE = Language(tsjavascript.language())

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}
HTTP_CLIENT_OBJECTS = {"axios", "api", "apiClient", "http", "httpClient", "client", "request"}
ROUTE_OBJECTS = {"router", "app", "api_router", "bp", "blueprint", "route"}


def _make_parser(lang: Language) -> Parser:
    try:
        return Parser(lang)
    except TypeError:
        p = Parser()
        p.set_language(lang)  # type: ignore[attr-defined]
        return p


def normalize_api_path(raw_path: str) -> str:
    """Normalizes URL paths across FE template strings and BE route params (/users/{id} -> /users/:param)."""
    path = raw_path.strip().strip("\"'`")
    path = re.sub(r"^https?://[^/]+", "", path)
    path = path.split("?")[0]
    path = re.sub(r"\$\{[^}]+\}", ":param", path)
    path = re.sub(r"\{[^}]+\}", ":param", path)
    path = re.sub(r":[A-Za-z_][A-Za-z0-9_]*", ":param", path)
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return path


@dataclass
class ExtractedImport:
    module_path: str
    imported_name: str
    local_alias: str
    line: int


@dataclass
class ExtractedSymbol:
    name: str
    qualified_name: str
    kind: str  # class | function | method | component | route | model | interface
    start_line: int
    end_line: int
    signature: str
    docstring: str
    snippet: str


@dataclass
class ExtractedCall:
    caller_qualified_name: Optional[str]
    callee_name: str
    receiver_hint: Optional[str]  # e.g. "AuthService" or "authApi"
    relation_type: str  # CALLS | USES_MODEL
    line: int
    snippet: str


@dataclass
class ExtractedEndpoint:
    direction: str  # EXPOSED_BACKEND | CONSUMED_FRONTEND
    http_method: str
    raw_path: str
    normalized_path: str
    symbol_qualified_name: Optional[str]
    line: int


@dataclass
class FileASTResult:
    imports: List[ExtractedImport] = field(default_factory=list)
    symbols: List[ExtractedSymbol] = field(default_factory=list)
    calls: List[ExtractedCall] = field(default_factory=list)
    endpoints: List[ExtractedEndpoint] = field(default_factory=list)


def _node_text(node: Optional[Node], source_bytes: bytes) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _line_snippet(lines: List[str], line_1based: int) -> str:
    if 1 <= line_1based <= len(lines):
        return lines[line_1based - 1].strip()[:200]
    return ""


def _symbol_snippet(lines: List[str], start_line: int, end_line: int, max_lines: int = 45) -> str:
    slice_end = min(len(lines), start_line - 1 + max_lines, end_line)
    return "\n".join(lines[start_line - 1 : slice_end])


class TreeSitterASTExtractor:
    """Multi-language AST analyzer powered by Tree-sitter for Python and TypeScript/TSX/JavaScript."""

    def extract(self, content: str, language: str) -> FileASTResult:
        if language == "python":
            return self._extract_python(content)
        if language in {"typescript", "tsx", "javascript", "jsx"}:
            return self._extract_ts_js(content, language)
        return FileASTResult()

    # -------------------------------------------------------------------------
    # PYTHON AST EXTRACTION
    # -------------------------------------------------------------------------
    def _extract_python(self, content: str) -> FileASTResult:
        result = FileASTResult()
        source_bytes = content.encode("utf-8")
        lines = content.splitlines()
        tree = _make_parser(PY_LANGUAGE).parse(source_bytes)
        root = tree.root_node

        known_models_in_file: Set[str] = set()
        imported_type_map: Dict[str, str] = {}

        for child in root.children:
            if child.type == "import_statement":
                self._parse_py_import(child, source_bytes, result)
            elif child.type == "import_from_statement":
                self._parse_py_import_from(child, source_bytes, result, imported_type_map)

        for imp in result.imports:
            if imp.local_alias.endswith("Model") or "models" in imp.module_path:
                known_models_in_file.add(imp.local_alias)

        for child in root.children:
            if child.type == "class_definition":
                self._parse_py_class(child, child, [], source_bytes, lines, result, known_models_in_file)
            elif child.type == "function_definition":
                self._parse_py_function(
                    fn_node=child,
                    outer_node=child,
                    decorators=[],
                    class_name=None,
                    class_attr_types={},
                    source_bytes=source_bytes,
                    lines=lines,
                    result=result,
                    known_models=known_models_in_file,
                )
            elif child.type == "decorated_definition":
                decorators = [c for c in child.children if c.type == "decorator"]
                definition = child.child_by_field_name("definition")
                if definition is not None:
                    if definition.type == "class_definition":
                        self._parse_py_class(
                            definition, child, decorators, source_bytes, lines, result, known_models_in_file
                        )
                    elif definition.type == "function_definition":
                        self._parse_py_function(
                            fn_node=definition,
                            outer_node=child,
                            decorators=decorators,
                            class_name=None,
                            class_attr_types={},
                            source_bytes=source_bytes,
                            lines=lines,
                            result=result,
                            known_models=known_models_in_file,
                        )

        return result

    def _parse_py_import(self, node: Node, source_bytes: bytes, result: FileASTResult) -> None:
        line = node.start_point[0] + 1
        for child in node.children:
            if child.type == "dotted_name":
                mod = _node_text(child, source_bytes)
                alias = mod.split(".")[-1]
                result.imports.append(ExtractedImport(mod, mod, alias, line))
            elif child.type == "aliased_import":
                name_node = child.child_by_field_name("name")
                alias_node = child.child_by_field_name("alias")
                mod = _node_text(name_node, source_bytes)
                alias = _node_text(alias_node, source_bytes) or mod.split(".")[-1]
                result.imports.append(ExtractedImport(mod, mod, alias, line))

    def _parse_py_import_from(
        self,
        node: Node,
        source_bytes: bytes,
        result: FileASTResult,
        imported_type_map: Dict[str, str],
    ) -> None:
        line = node.start_point[0] + 1
        mod_node = node.child_by_field_name("module_name")
        module_path = _node_text(mod_node, source_bytes)
        seen_import_kw = False
        for child in node.children:
            if child.type == "import":
                seen_import_kw = True
                continue
            if not seen_import_kw:
                continue
            if child.type == "dotted_name":
                imp_name = _node_text(child, source_bytes)
                result.imports.append(ExtractedImport(module_path, imp_name, imp_name, line))
                imported_type_map[imp_name] = imp_name
            elif child.type == "aliased_import":
                name_node = child.child_by_field_name("name")
                alias_node = child.child_by_field_name("alias")
                imp_name = _node_text(name_node, source_bytes)
                alias = _node_text(alias_node, source_bytes) or imp_name
                result.imports.append(ExtractedImport(module_path, imp_name, alias, line))
                imported_type_map[alias] = imp_name

    def _extract_py_docstring(self, body_node: Optional[Node], source_bytes: bytes) -> str:
        if body_node is None or not body_node.children:
            return ""
        first_stmt = body_node.children[0]
        if first_stmt.type == "expression_statement" and first_stmt.children:
            expr = first_stmt.children[0]
            if expr.type == "string":
                raw = _node_text(expr, source_bytes).strip()
                return raw.strip("\"'").strip()
        return ""

    def _parse_py_param_types(self, params_node: Optional[Node], source_bytes: bytes) -> Dict[str, str]:
        """Maps parameter names to their type annotation identifiers (e.g. controller: AuthController)."""
        param_types: Dict[str, str] = {}
        if params_node is None:
            return param_types
        for child in params_node.children:
            target = child
            if child.type in {"typed_parameter", "typed_default_parameter"}:
                type_node = child.child_by_field_name("type")
                name_text = ""
                for sub in child.children:
                    if sub.type == "identifier":
                        name_text = _node_text(sub, source_bytes)
                        break
                type_text = _node_text(type_node, source_bytes).strip()
                # Clean Optional[UserRepository] -> UserRepository
                m = re.search(r"([A-Z][A-Za-z0-9_]*)", type_text)
                if name_text and m:
                    param_types[name_text] = m.group(1)
            elif target.type == "default_parameter":
                pass
        return param_types

    def _parse_py_class(
        self,
        cls_node: Node,
        outer_node: Node,
        decorators: List[Node],
        source_bytes: bytes,
        lines: List[str],
        result: FileASTResult,
        known_models: Set[str],
    ) -> None:
        name_node = cls_node.child_by_field_name("name")
        class_name = _node_text(name_node, source_bytes)
        if not class_name:
            return

        super_node = cls_node.child_by_field_name("superclasses")
        bases_text = _node_text(super_node, source_bytes)
        body_node = cls_node.child_by_field_name("body")
        body_text = _node_text(body_node, source_bytes)
        docstring = self._extract_py_docstring(body_node, source_bytes)

        is_db_model = (
            "__tablename__" in body_text
            or "Base" in bases_text
            or "DeclarativeBase" in bases_text
            or (class_name.endswith("Model") and "Column(" in body_text)
        )
        kind = "model" if is_db_model else "class"
        if is_db_model:
            known_models.add(class_name)
            table_match = re.search(r'__tablename__\s*=\s*["\']([^"\']+)["\']', body_text)
            if table_match:
                table_name = table_match.group(1)
                docstring = f"[Table: {table_name}] {docstring}".strip()

        start_line = outer_node.start_point[0] + 1
        end_line = outer_node.end_point[0] + 1
        signature = f"class {class_name}{bases_text}"

        result.symbols.append(
            ExtractedSymbol(
                name=class_name,
                qualified_name=class_name,
                kind=kind,
                start_line=start_line,
                end_line=end_line,
                signature=signature,
                docstring=docstring,
                snippet=_symbol_snippet(lines, start_line, end_line),
            )
        )

        if body_node is None:
            return

        # Pre-pass on __init__ to map self.<attr> = <typed_param> (Dependency Injection resolution!)
        class_attr_types: Dict[str, str] = {}
        for member in body_node.children:
            fn = member if member.type == "function_definition" else None
            if fn and _node_text(fn.child_by_field_name("name"), source_bytes) == "__init__":
                init_param_types = self._parse_py_param_types(fn.child_by_field_name("parameters"), source_bytes)
                init_body = _node_text(fn.child_by_field_name("body"), source_bytes)
                for m in re.finditer(r"self\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)", init_body):
                    attr_name, rhs_param = m.group(1), m.group(2)
                    if rhs_param in init_param_types:
                        class_attr_types[attr_name] = init_param_types[rhs_param]

        # Parse class methods
        for member in body_node.children:
            if member.type == "function_definition":
                self._parse_py_function(
                    fn_node=member,
                    outer_node=member,
                    decorators=[],
                    class_name=class_name,
                    class_attr_types=class_attr_types,
                    source_bytes=source_bytes,
                    lines=lines,
                    result=result,
                    known_models=known_models,
                )
            elif member.type == "decorated_definition":
                m_decs = [c for c in member.children if c.type == "decorator"]
                m_def = member.child_by_field_name("definition")
                if m_def is not None and m_def.type == "function_definition":
                    self._parse_py_function(
                        fn_node=m_def,
                        outer_node=member,
                        decorators=m_decs,
                        class_name=class_name,
                        class_attr_types=class_attr_types,
                        source_bytes=source_bytes,
                        lines=lines,
                        result=result,
                        known_models=known_models,
                    )

    def _parse_py_function(
        self,
        fn_node: Node,
        outer_node: Node,
        decorators: List[Node],
        class_name: Optional[str],
        class_attr_types: Dict[str, str],
        source_bytes: bytes,
        lines: List[str],
        result: FileASTResult,
        known_models: Set[str],
    ) -> None:
        name_node = fn_node.child_by_field_name("name")
        fn_name = _node_text(name_node, source_bytes)
        if not fn_name:
            return

        qualified_name = f"{class_name}.{fn_name}" if class_name else fn_name
        params_node = fn_node.child_by_field_name("parameters")
        ret_node = fn_node.child_by_field_name("return_type")
        params_text = _node_text(params_node, source_bytes)
        ret_text = f" -> {_node_text(ret_node, source_bytes)}" if ret_node else ""
        signature = f"def {fn_name}{params_text}{ret_text}"

        body_node = fn_node.child_by_field_name("body")
        docstring = self._extract_py_docstring(body_node, source_bytes)
        start_line = outer_node.start_point[0] + 1
        end_line = outer_node.end_point[0] + 1

        kind = "method" if class_name else "function"

        # Check decorators for FastAPI / Flask API routes
        for dec in decorators:
            dec_text = _node_text(dec, source_bytes).strip()
            route_match = re.match(
                r"@([A-Za-z_][A-Za-z0-9_]*)\.(get|post|put|patch|delete|api_route|route)\(\s*[\"']([^\"']+)[\"']",
                dec_text,
            )
            if route_match:
                obj_name, method_kw, raw_path = route_match.group(1), route_match.group(2), route_match.group(3)
                if obj_name.lower() in ROUTE_OBJECTS or "router" in obj_name.lower():
                    http_method = "ANY" if method_kw in {"route", "api_route"} else method_kw.upper()
                    kind = "route"
                    result.endpoints.append(
                        ExtractedEndpoint(
                            direction="EXPOSED_BACKEND",
                            http_method=http_method,
                            raw_path=raw_path,
                            normalized_path=normalize_api_path(raw_path),
                            symbol_qualified_name=qualified_name,
                            line=dec.start_point[0] + 1,
                        )
                    )

        result.symbols.append(
            ExtractedSymbol(
                name=fn_name,
                qualified_name=qualified_name,
                kind=kind,
                start_line=start_line,
                end_line=end_line,
                signature=signature,
                docstring=docstring,
                snippet=_symbol_snippet(lines, start_line, end_line),
            )
        )

        # Build local type hints from typed params (e.g. controller: AuthController = Depends())
        local_var_types = self._parse_py_param_types(params_node, source_bytes)
        if body_node is not None:
            self._walk_py_calls(
                node=body_node,
                caller_qname=qualified_name,
                class_name=class_name,
                class_attr_types=class_attr_types,
                local_var_types=local_var_types,
                known_models=known_models,
                source_bytes=source_bytes,
                lines=lines,
                result=result,
            )

    def _walk_py_calls(
        self,
        node: Node,
        caller_qname: str,
        class_name: Optional[str],
        class_attr_types: Dict[str, str],
        local_var_types: Dict[str, str],
        known_models: Set[str],
        source_bytes: bytes,
        lines: List[str],
        result: FileASTResult,
    ) -> None:
        if node.type == "call":
            func_node = node.child_by_field_name("function")
            args_node = node.child_by_field_name("arguments")
            call_line = node.start_point[0] + 1
            snippet = _line_snippet(lines, call_line)

            if func_node is not None:
                if func_node.type == "identifier":
                    callee = _node_text(func_node, source_bytes)
                    rel_type = "USES_MODEL" if callee in known_models else "CALLS"
                    result.calls.append(
                        ExtractedCall(
                            caller_qualified_name=caller_qname,
                            callee_name=callee,
                            receiver_hint=None,
                            relation_type=rel_type,
                            line=call_line,
                            snippet=snippet,
                        )
                    )
                elif func_node.type == "attribute":
                    obj_node = func_node.child_by_field_name("object")
                    attr_node = func_node.child_by_field_name("attribute")
                    obj_text = _node_text(obj_node, source_bytes)
                    method_name = _node_text(attr_node, source_bytes)

                    receiver_hint: Optional[str] = None
                    if obj_text == "self" and class_name:
                        receiver_hint = class_name
                    elif obj_text.startswith("self."):
                        field_name = obj_text.split(".", 1)[1]
                        receiver_hint = class_attr_types.get(field_name, field_name)
                    elif obj_text in local_var_types:
                        receiver_hint = local_var_types[obj_text]
                    elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", obj_text):
                        receiver_hint = obj_text

                    # Detect SQLAlchemy query(UserModel) / select(OrderModel)
                    if method_name in {"query", "select", "get"} and args_node is not None:
                        args_text = _node_text(args_node, source_bytes)
                        for model_name in known_models:
                            if re.search(rf"\b{re.escape(model_name)}\b", args_text):
                                result.calls.append(
                                    ExtractedCall(
                                        caller_qualified_name=caller_qname,
                                        callee_name=model_name,
                                        receiver_hint=None,
                                        relation_type="USES_MODEL",
                                        line=call_line,
                                        snippet=snippet,
                                    )
                                )

                    if method_name not in {"append", "strip", "lower", "upper", "encode", "hexdigest", "isoformat"}:
                        result.calls.append(
                            ExtractedCall(
                                caller_qualified_name=caller_qname,
                                callee_name=method_name,
                                receiver_hint=receiver_hint,
                                relation_type="CALLS",
                                line=call_line,
                                snippet=snippet,
                            )
                        )

        for child in node.children:
            self._walk_py_calls(
                child,
                caller_qname,
                class_name,
                class_attr_types,
                local_var_types,
                known_models,
                source_bytes,
                lines,
                result,
            )

    # -------------------------------------------------------------------------
    # TYPESCRIPT / TSX / JAVASCRIPT AST EXTRACTION
    # -------------------------------------------------------------------------
    def _extract_ts_js(self, content: str, language: str) -> FileASTResult:
        result = FileASTResult()
        source_bytes = content.encode("utf-8")
        lines = content.splitlines()
        ts_lang = (
            TSX_LANGUAGE
            if language in {"tsx", "jsx"}
            else (TS_LANGUAGE if language == "typescript" else JS_LANGUAGE)
        )
        tree = _make_parser(ts_lang).parse(source_bytes)
        root = tree.root_node

        for child in root.children:
            if child.type == "import_statement":
                self._parse_ts_import(child, source_bytes, result)
            else:
                self._parse_ts_top_statement(child, child, language, source_bytes, lines, result)

        return result

    def _parse_ts_import(self, node: Node, source_bytes: bytes, result: FileASTResult) -> None:
        line = node.start_point[0] + 1
        src_node = node.child_by_field_name("source")
        module_path = _node_text(src_node, source_bytes).strip("\"'`")
        if not module_path:
            return

        clause_nodes = [c for c in node.children if c.type == "import_clause"]
        if not clause_nodes:
            return
        clause = clause_nodes[0]
        for sub in clause.children:
            if sub.type == "identifier":
                name = _node_text(sub, source_bytes)
                result.imports.append(ExtractedImport(module_path, "default", name, line))
            elif sub.type == "namespace_import":
                for ns_child in sub.children:
                    if ns_child.type == "identifier":
                        alias = _node_text(ns_child, source_bytes)
                        result.imports.append(ExtractedImport(module_path, "*", alias, line))
            elif sub.type == "named_imports":
                for spec in sub.children:
                    if spec.type == "import_specifier":
                        orig_node = spec.child_by_field_name("name")
                        alias_node = spec.child_by_field_name("alias")
                        orig = _node_text(orig_node, source_bytes)
                        alias = _node_text(alias_node, source_bytes) or orig
                        if orig:
                            result.imports.append(ExtractedImport(module_path, orig, alias, line))

    def _parse_ts_top_statement(
        self,
        stmt: Node,
        outer_node: Node,
        language: str,
        source_bytes: bytes,
        lines: List[str],
        result: FileASTResult,
    ) -> None:
        if stmt.type == "export_statement":
            decl = stmt.child_by_field_name("declaration")
            if decl is not None:
                self._parse_ts_top_statement(decl, stmt, language, source_bytes, lines, result)
            return

        if stmt.type == "function_declaration":
            name = _node_text(stmt.child_by_field_name("name"), source_bytes)
            if not name:
                return
            params = _node_text(stmt.child_by_field_name("parameters"), source_bytes)
            ret = _node_text(stmt.child_by_field_name("return_type"), source_bytes)
            body_node = stmt.child_by_field_name("body")
            body_text = _node_text(body_node, source_bytes)
            is_component = name[0].isupper() and (language in {"tsx", "jsx"} or "<" in body_text)
            kind = "component" if is_component else "function"
            start_line = outer_node.start_point[0] + 1
            end_line = outer_node.end_point[0] + 1

            result.symbols.append(
                ExtractedSymbol(
                    name=name,
                    qualified_name=name,
                    kind=kind,
                    start_line=start_line,
                    end_line=end_line,
                    signature=f"function {name}{params}{ret}",
                    docstring="",
                    snippet=_symbol_snippet(lines, start_line, end_line),
                )
            )
            if body_node is not None:
                self._walk_ts_calls(body_node, name, source_bytes, lines, result)

        elif stmt.type in {"lexical_declaration", "variable_declaration"}:
            for decl in stmt.children:
                if decl.type == "variable_declarator":
                    var_name = _node_text(decl.child_by_field_name("name"), source_bytes)
                    val_node = decl.child_by_field_name("value")
                    if var_name and val_node and val_node.type in {"arrow_function", "function_expression"}:
                        params = _node_text(val_node.child_by_field_name("parameters"), source_bytes)
                        body_text = _node_text(val_node, source_bytes)
                        is_comp = var_name[0].isupper() and (language in {"tsx", "jsx"} or "<" in body_text)
                        kind = "component" if is_comp else "function"
                        start_line = outer_node.start_point[0] + 1
                        end_line = outer_node.end_point[0] + 1
                        result.symbols.append(
                            ExtractedSymbol(
                                name=var_name,
                                qualified_name=var_name,
                                kind=kind,
                                start_line=start_line,
                                end_line=end_line,
                                signature=f"const {var_name} = {params} => ...",
                                docstring="",
                                snippet=_symbol_snippet(lines, start_line, end_line),
                            )
                        )
                        self._walk_ts_calls(val_node, var_name, source_bytes, lines, result)

        elif stmt.type == "class_declaration":
            cls_name = _node_text(stmt.child_by_field_name("name"), source_bytes)
            if not cls_name:
                return
            start_line = outer_node.start_point[0] + 1
            end_line = outer_node.end_point[0] + 1
            result.symbols.append(
                ExtractedSymbol(
                    name=cls_name,
                    qualified_name=cls_name,
                    kind="class",
                    start_line=start_line,
                    end_line=end_line,
                    signature=f"class {cls_name}",
                    docstring="",
                    snippet=_symbol_snippet(lines, start_line, end_line),
                )
            )
            body_node = stmt.child_by_field_name("body")
            if body_node is not None:
                for member in body_node.children:
                    if member.type == "method_definition":
                        m_name = _node_text(member.child_by_field_name("name"), source_bytes)
                        if m_name and m_name != "constructor":
                            qname = f"{cls_name}.{m_name}"
                            m_start = member.start_point[0] + 1
                            m_end = member.end_point[0] + 1
                            m_params = _node_text(member.child_by_field_name("parameters"), source_bytes)
                            result.symbols.append(
                                ExtractedSymbol(
                                    name=m_name,
                                    qualified_name=qname,
                                    kind="method",
                                    start_line=m_start,
                                    end_line=m_end,
                                    signature=f"{m_name}{m_params}",
                                    docstring="",
                                    snippet=_symbol_snippet(lines, m_start, m_end),
                                )
                            )
                            self._walk_ts_calls(member, qname, source_bytes, lines, result)

        elif stmt.type == "interface_declaration":
            iface_name = _node_text(stmt.child_by_field_name("name"), source_bytes)
            if iface_name:
                start_line = outer_node.start_point[0] + 1
                end_line = outer_node.end_point[0] + 1
                result.symbols.append(
                    ExtractedSymbol(
                        name=iface_name,
                        qualified_name=iface_name,
                        kind="interface",
                        start_line=start_line,
                        end_line=end_line,
                        signature=f"interface {iface_name}",
                        docstring="",
                        snippet=_symbol_snippet(lines, start_line, end_line),
                    )
                )

        elif stmt.type == "expression_statement":
            # Support top-level Express router.post("/api/orders", handler)
            self._walk_ts_calls(stmt, None, source_bytes, lines, result)

    def _extract_first_string_arg(self, args_node: Optional[Node], source_bytes: bytes) -> Optional[str]:
        if args_node is None:
            return None
        for child in args_node.children:
            if child.type in {"string", "template_string"}:
                raw = _node_text(child, source_bytes).strip("\"'`")
                if raw.startswith("/") or "http" in raw or "/api/" in raw:
                    if "/api/" in raw and not raw.startswith("/"):
                        raw = "/api/" + raw.split("/api/", 1)[1]
                    return raw
        return None

    def _walk_ts_calls(
        self,
        node: Node,
        caller_qname: Optional[str],
        source_bytes: bytes,
        lines: List[str],
        result: FileASTResult,
    ) -> None:
        if node.type == "call_expression":
            fn_node = node.child_by_field_name("function")
            while fn_node is not None and fn_node.type in {"await_expression", "instantiation_expression", "parenthesized_expression"}:
                inner = next(
                    (c for c in fn_node.children if c.type in {"member_expression", "identifier", "call_expression"}),
                    None,
                )
                if inner is None:
                    break
                fn_node = inner
            args_node = node.child_by_field_name("arguments")
            call_line = node.start_point[0] + 1
            snippet = _line_snippet(lines, call_line)

            if fn_node is not None:
                if fn_node.type == "identifier":
                    callee = _node_text(fn_node, source_bytes)
                    if callee == "fetch":
                        url_arg = self._extract_first_string_arg(args_node, source_bytes)
                        if url_arg:
                            args_text = _node_text(args_node, source_bytes)
                            m_method = re.search(r'method\s*:\s*["\']([A-Za-z]+)["\']', args_text)
                            http_method = m_method.group(1).upper() if m_method else "GET"
                            result.endpoints.append(
                                ExtractedEndpoint(
                                    direction="CONSUMED_FRONTEND",
                                    http_method=http_method,
                                    raw_path=url_arg,
                                    normalized_path=normalize_api_path(url_arg),
                                    symbol_qualified_name=caller_qname,
                                    line=call_line,
                                )
                            )
                    elif callee not in {"useState", "useEffect", "useCallback", "useMemo", "useRef", "require"}:
                        result.calls.append(
                            ExtractedCall(
                                caller_qualified_name=caller_qname,
                                callee_name=callee,
                                receiver_hint=None,
                                relation_type="CALLS",
                                line=call_line,
                                snippet=snippet,
                            )
                        )

                elif fn_node.type == "member_expression":
                    obj_node = fn_node.child_by_field_name("object")
                    prop_node = fn_node.child_by_field_name("property")
                    obj_text = _node_text(obj_node, source_bytes)
                    prop_name = _node_text(prop_node, source_bytes)

                    if prop_name.lower() in HTTP_METHODS:
                        url_arg = self._extract_first_string_arg(args_node, source_bytes)
                        if url_arg:
                            if obj_text in HTTP_CLIENT_OBJECTS:
                                result.endpoints.append(
                                    ExtractedEndpoint(
                                        direction="CONSUMED_FRONTEND",
                                        http_method=prop_name.upper(),
                                        raw_path=url_arg,
                                        normalized_path=normalize_api_path(url_arg),
                                        symbol_qualified_name=caller_qname,
                                        line=call_line,
                                    )
                                )
                            elif obj_text.lower() in ROUTE_OBJECTS:
                                # Express router.post("/api/orders", createOrderHandler)
                                handler_name = caller_qname
                                if args_node is not None:
                                    id_args = [c for c in args_node.children if c.type == "identifier"]
                                    if id_args:
                                        handler_name = _node_text(id_args[-1], source_bytes)
                                result.endpoints.append(
                                    ExtractedEndpoint(
                                        direction="EXPOSED_BACKEND",
                                        http_method=prop_name.upper(),
                                        raw_path=url_arg,
                                        normalized_path=normalize_api_path(url_arg),
                                        symbol_qualified_name=handler_name,
                                        line=call_line,
                                    )
                                )

                    if obj_text not in {"console", "localStorage", "sessionStorage", "JSON", "Math", "event", "e"}:
                        if prop_name not in {"preventDefault", "stopPropagation", "json", "map", "filter"}:
                            result.calls.append(
                                ExtractedCall(
                                    caller_qualified_name=caller_qname,
                                    callee_name=prop_name,
                                    receiver_hint=obj_text,
                                    relation_type="CALLS",
                                    line=call_line,
                                    snippet=snippet,
                                )
                            )

        for child in node.children:
            self._walk_ts_calls(child, caller_qname, source_bytes, lines, result)

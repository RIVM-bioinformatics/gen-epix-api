"""
Unit test to detect unnecessarily long import statements that increase coupling.

This test creates a directed acyclic graph (DAG) of all imports within the gen-epix
package and identifies import statements that could be shortened without creating
circular imports.
"""

import ast
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Union

import pytest


@dataclass
class ModuleNode:
    """Represents a module in the import graph."""

    module_path: str
    file_path: str


@dataclass
class SymbolNode:
    """Represents a symbol (variable/class/function) in a module."""

    module_path: str
    file_path: str
    symbol_name: str


@dataclass
# An edge records both original and proposed locations for import-graph rewrites.
class ImportEdge:  # pylint: disable=too-many-instance-attributes
    """Represents an import relationship in the graph."""

    source_module: str
    target_key: Union[str, tuple[str, str]]  # module_path or (module_path, symbol_name)
    line_number: int
    symbol_name: str | None
    is_original: bool
    is_current: bool
    file_path: str
    original_import_statement: str
    new_edge: tuple[str, int, str] | None = None


class ImportGraphAnalyzer:
    """Analyzes import relationships to find unnecessarily long imports."""

    def __init__(self):
        self.module_nodes: dict[str, ModuleNode] = {}
        self.symbol_nodes: dict[tuple[str, str], SymbolNode] = {}
        self.edges: list[ImportEdge] = []
        self.adjacency: dict[
            Union[str, tuple[str, str]], set[Union[str, tuple[str, str]]]
        ] = defaultdict(set)

    def add_module_node(self, module_path: str, file_path: str) -> None:
        """Add a module node to the graph."""
        if module_path not in self.module_nodes:
            self.module_nodes[module_path] = ModuleNode(module_path, file_path)

    def add_symbol_node(
        self, module_path: str, file_path: str, symbol_name: str
    ) -> None:
        """Add a symbol node to the graph."""
        key = (module_path, symbol_name)
        if key not in self.symbol_nodes:
            self.symbol_nodes[key] = SymbolNode(module_path, file_path, symbol_name)

    def add_import_edge(self, edge: ImportEdge) -> None:
        """Add an import edge to the graph."""
        self.edges.append(edge)
        source_key = edge.source_module
        self.adjacency[source_key].add(edge.target_key)

    def has_cycle(
        self,
        start_node: Union[str, tuple[str, str]],
        new_edge_target: Union[str, tuple[str, str]],
    ) -> bool:
        """Check if adding an edge would create a cycle."""
        # Simple DFS to check if new_edge_target can reach start_node
        visited = set()

        def dfs(node: Union[str, tuple[str, str]]) -> bool:
            if node == start_node:
                return True
            if node in visited:
                return False

            visited.add(node)

            # Check neighbors in current adjacency list
            for neighbor in self.adjacency.get(node, set()):
                if dfs(neighbor):
                    return True

            return False

        return dfs(new_edge_target)

    def find_shortest_paths(self) -> None:
        """Find shortest import paths and update edges accordingly."""
        symbol_availability = self._get_symbol_availability()
        print(
            f"DEBUG: Symbol availability built for {len(symbol_availability)} modules"
        )

        test_symbol = ("gen_epix.commondb.api.organization", "UpdateUserRequestBody")
        modules_with_symbol = [
            module
            for module, symbols in symbol_availability.items()
            if test_symbol in symbols
        ]
        print(f"DEBUG: Modules that provide {test_symbol}: {modules_with_symbol}")

        original_edges = [e for e in self.edges if e.is_original and e.is_current]
        print(f"DEBUG: Processing {len(original_edges)} original edges")

        changes_made = 0
        for edge in original_edges:
            if not isinstance(edge.target_key, tuple):
                continue

            target_module, symbol_name = edge.target_key
            source_module = edge.source_module
            if self._is_special_symbol(target_module, symbol_name):
                print(
                    f"DEBUG: Processing UpdateUserRequestBody import from {source_module}"
                )

            best_intermediate = self._find_best_intermediate(
                source_module,
                target_module,
                symbol_name,
                symbol_availability,
            )
            if best_intermediate is None:
                continue

            self._add_shorter_edge(edge, source_module, symbol_name, best_intermediate)
            changes_made += 1

        print(f"DEBUG: Made {changes_made} changes")

    def _get_symbol_availability(self) -> dict[str, set[tuple[str, str]]]:
        """Map each module to symbols it re-exports."""
        symbol_availability: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for edge in self.edges:
            if not isinstance(edge.target_key, tuple):
                continue
            target_module, symbol_name = edge.target_key
            source_module = edge.source_module
            if source_module.endswith(".__init__"):
                source_module = source_module[:-9]
            symbol_availability[source_module].add((target_module, symbol_name))
        return symbol_availability

    @staticmethod
    def _is_special_symbol(target_module: str, symbol_name: str) -> bool:
        """Check whether an import is the symbol tracked by debug output."""
        return (
            symbol_name == "UpdateUserRequestBody"
            and target_module == "gen_epix.commondb.api.organization"
        )

    def _find_best_intermediate(
        self,
        source_module: str,
        target_module: str,
        symbol_name: str,
        symbol_availability: dict[str, set[tuple[str, str]]],
    ) -> str | None:
        """Find the shortest valid re-export that does not create a cycle."""
        best_intermediate = None
        target_parts = target_module.split(".")
        best_length = len(target_parts)

        for intermediate_module, symbols in symbol_availability.items():
            if (target_module, symbol_name) not in symbols:
                continue

            intermediate_parts = intermediate_module.split(".")
            if self._is_special_symbol(target_module, symbol_name):
                print(f"  Considering intermediate: {intermediate_module}")
                print(
                    f"    Intermediate parts: {len(intermediate_parts)}, Target parts: {len(target_parts)}"
                )
                print(
                    f"    Is prefix: {target_parts[: len(intermediate_parts)] == intermediate_parts}"
                )
                print(
                    f"    Would be shorter: {len(intermediate_parts) < len(target_parts)}"
                )

            if len(intermediate_parts) >= len(target_parts):
                continue
            if len(intermediate_parts) >= best_length:
                continue
            if target_parts[: len(intermediate_parts)] != intermediate_parts:
                continue
            if self.has_cycle(source_module, intermediate_module):
                continue

            best_intermediate = intermediate_module
            best_length = len(intermediate_parts)
            if symbol_name == "UpdateUserRequestBody":
                print(f"    Found valid shorter path: {intermediate_module}")

        return best_intermediate

    def _add_shorter_edge(
        self,
        edge: ImportEdge,
        source_module: str,
        symbol_name: str,
        intermediate_module: str,
    ) -> None:
        """Replace an edge's current target with the shorter intermediate."""
        new_edge = ImportEdge(
            source_module=source_module,
            target_key=(intermediate_module, symbol_name),
            line_number=edge.line_number,
            symbol_name=symbol_name,
            is_original=False,
            is_current=True,
            file_path=edge.file_path,
            original_import_statement=edge.original_import_statement,
        )
        edge.is_current = False
        edge.new_edge = (intermediate_module, new_edge.line_number, symbol_name)
        self.add_import_edge(new_edge)
        print(
            f"DEBUG: Created shorter path: {source_module} -> {intermediate_module} for {symbol_name}"
        )


class ImportStatementVisitor(ast.NodeVisitor):
    """AST visitor to extract import statements from Python files."""

    def __init__(self, file_path: str, module_path: str):
        self.file_path = file_path
        self.module_path = module_path
        self.imports: list[
            tuple[int, str, str | None, str]
        ] = []  # line, module, symbol, statement

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # pylint: disable=invalid-name
        """Visit 'from ... import ...' statements."""
        if node.module is None:
            return

        # Only process gen_epix imports
        if not node.module.startswith("gen_epix"):
            return

        line_no = node.lineno
        import_stmt = self._reconstruct_import_from(node)

        for alias in node.names:
            symbol_name = alias.name
            self.imports.append((line_no, node.module, symbol_name, import_stmt))

        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:  # pylint: disable=invalid-name
        """Visit 'import ...' statements."""
        line_no = node.lineno

        for alias in node.names:
            if not alias.name.startswith("gen_epix"):
                continue

            import_stmt = f"import {alias.name}"
            if alias.asname:
                import_stmt += f" as {alias.asname}"

            self.imports.append((line_no, alias.name, None, import_stmt))

        self.generic_visit(node)

    def _reconstruct_import_from(self, node: ast.ImportFrom) -> str:
        """Reconstruct the 'from ... import ...' statement as a string."""
        module = node.module or ""
        names = []

        for alias in node.names:
            if alias.asname:
                names.append(f"{alias.name} as {alias.asname}")
            else:
                names.append(alias.name)

        return f"from {module} import {', '.join(names)}"


def scan_python_files(root_dir: Path) -> list[Path]:
    """Scan for all Python files in the gen_epix package."""
    python_files: list[Path] = []
    gen_epix_dir = root_dir / "gen_epix"

    if not gen_epix_dir.exists():
        return python_files

    ignore_patterns = {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
    }

    for py_file in gen_epix_dir.rglob("*.py"):
        # Skip files in ignored directories
        if any(ignore_pattern in str(py_file) for ignore_pattern in ignore_patterns):
            continue

        python_files.append(py_file)

    return python_files


def analyze_imports(project_root: Path) -> ImportGraphAnalyzer:
    """Analyze all imports in the gen_epix package and build the import graph."""
    analyzer = ImportGraphAnalyzer()
    python_files = scan_python_files(project_root)

    print(f"Analyzing imports in {len(python_files)} Python files...")

    for py_file in python_files:
        _add_file_imports(analyzer, project_root, py_file)

    analyzer.find_shortest_paths()

    return analyzer


def _add_file_imports(
    analyzer: ImportGraphAnalyzer,
    project_root: Path,
    py_file: Path,
) -> None:
    """Extract a file's imports and add them to the graph."""
    try:
        content = py_file.read_text(encoding="utf-8")
        tree = ast.parse(content, filename=str(py_file))
        relative_path = py_file.relative_to(project_root)
        module_path = (
            str(relative_path.with_suffix("")).replace("\\", ".").replace("/", ".")
        )
        analyzer.add_module_node(module_path, str(py_file))

        visitor = ImportStatementVisitor(str(py_file), module_path)
        visitor.visit(tree)
        for line_no, imported_module, symbol_name, import_stmt in visitor.imports:
            target_key: Union[str, tuple[str, str]]
            if symbol_name:
                target_key = (imported_module, symbol_name)
                analyzer.add_symbol_node(imported_module, "", symbol_name)
            else:
                target_key = imported_module
                analyzer.add_module_node(imported_module, "")

            edge = ImportEdge(
                source_module=module_path,
                target_key=target_key,
                line_number=line_no,
                symbol_name=symbol_name,
                is_original=True,
                is_current=True,
                file_path=str(py_file),
                original_import_statement=import_stmt,
            )
            analyzer.add_import_edge(edge)
    except (SyntaxError, UnicodeDecodeError, OSError) as error:
        print(f"Warning: Could not analyze {py_file}: {error}")


def _edge_report_values(
    edge: ImportEdge, project_root: Path
) -> tuple[str, str, str | None]:
    """Return the location, original import, and suggested import for an edge."""
    location = f"{Path(edge.file_path).relative_to(project_root)}:{edge.line_number}"
    if not edge.new_edge:
        return location, edge.original_import_statement, None

    intermediate_module, _, _ = edge.new_edge
    if edge.symbol_name:
        shortest_import = f"from {intermediate_module} import {edge.symbol_name}"
    else:
        shortest_import = f"import {intermediate_module}"
    return location, edge.original_import_statement, shortest_import


def _write_import_report(
    output_file: Path, project_root: Path, updated_edges: list[ImportEdge]
) -> None:
    """Write and print the full list of import paths that can be shortened."""
    with output_file.open("w", encoding="utf-8", newline="") as report:
        report.write("location\tcurrent_import\tshortest_import\n")
        if not updated_edges:
            report.write("# No unnecessarily long import statements found!\n")
        else:
            for edge in updated_edges:
                location, current_import, shortest_import = _edge_report_values(
                    edge, project_root
                )
                suggested_import = shortest_import or "ERROR: No new edge found"
                report.write(f"{location}\t{current_import}\t{suggested_import}\n")

    print(f"Results written to: {output_file}")
    if not updated_edges:
        print("\nNo unnecessarily long import statements found!")
        return

    print(f"\nFound {len(updated_edges)} unnecessarily long import statements:\n")
    print("LOCATION\t\t\t\tCURRENT IMPORT\t\t\t\tSUGGESTED IMPORT")
    print("=" * 120)
    for edge in updated_edges[:20]:
        location, current_import, shortest_import = _edge_report_values(
            edge, project_root
        )
        print(f"{location:<40}\t{current_import:<50}\t{shortest_import or 'ERROR'}")

    if len(updated_edges) > 20:
        print(
            f"\n... and {len(updated_edges) - 20} more "
            f"(see {output_file} for complete list)"
        )


def _format_import_failure(
    output_file: Path, project_root: Path, updated_edges: list[ImportEdge]
) -> str:
    """Format the first few shortened imports for the test failure."""
    failure_message = (
        f"Found {len(updated_edges)} unnecessarily long import statements. "
        f"See {output_file} for complete list.\n\n"
        "First few examples:\n"
    )
    for edge in updated_edges[:5]:
        location, current_import, shortest_import = _edge_report_values(
            edge, project_root
        )
        failure_message += f"  {location} - {current_import}\n"
        if shortest_import is not None:
            failure_message += f"    Suggested: {shortest_import}\n"

    if len(updated_edges) > 5:
        failure_message += f"  ... and {len(updated_edges) - 5} more\n"
    return failure_message


@pytest.mark.scenario_ids("TC-SEC-28-08")
def test_shortest_import_path() -> None:
    """Check import paths for shorter cycle-free re-exports."""
    project_root = Path(__file__).parent.parent.parent.parent
    output_dir = project_root / "test" / "output"
    output_file = output_dir / "too_long_import_statements.tsv"
    output_dir.mkdir(exist_ok=True)
    analyzer = analyze_imports(project_root)
    updated_edges = [e for e in analyzer.edges if e.is_original and not e.is_current]
    _write_import_report(output_file, project_root, updated_edges)
    if updated_edges:
        pytest.fail(_format_import_failure(output_file, project_root, updated_edges))


if __name__ == "__main__":
    # Allow running the test directly for debugging
    test_shortest_import_path()

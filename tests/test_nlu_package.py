"""O mapa de `src.nlu.intent` diz a verdade.

Um mapa que envelhece engana mais do que ajuda, e um ciclo de imports só aparece quando alguém muda a
ordem dos imports em outro arquivo.
"""

import ast
import re
from graphlib import TopologicalSorter
from pathlib import Path

import src.nlu.intent as intent

ROOT = Path(__file__).resolve().parent.parent
NLU = ROOT / "src" / "nlu"
MAP = re.findall(r"^    (\w+) {2,}\S", intent.__doc__ or "", re.MULTILINE)


def name_of(path: Path) -> str:
    return ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")


def imports_of(path: Path) -> set[str]:
    """Os módulos importados, seja `from pacote import modulo` ou `from pacote.modulo import nome`."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found


def test_the_map_lists_every_file() -> None:
    files = {path.stem for path in (NLU / "intent").glob("*.py")} - {"__init__"}
    assert sorted(MAP) == sorted(files)


def test_each_file_only_imports_the_ones_above_it() -> None:
    for position, module in enumerate(MAP):
        imported = imports_of(NLU / "intent" / f"{module}.py")
        below = {f"src.nlu.intent.{other}" for other in MAP[position:]}
        assert not imported & below, module


def test_the_package_has_no_import_cycle() -> None:
    modules = {name_of(path): path for path in NLU.rglob("*.py") if path.name != "__init__.py"}
    graph = {name: imports_of(path) & modules.keys() for name, path in modules.items()}
    # `static_order` levanta `CycleError` com o caminho do ciclo.
    assert set(TopologicalSorter(graph).static_order()) == modules.keys()


def test_the_rest_of_the_project_enters_through_rules() -> None:
    outsiders = [
        name_of(path)
        for path in (ROOT / "src").rglob("*.py")
        if path.parent != NLU / "intent"
        and any(name.startswith("src.nlu.intent") for name in imports_of(path))
    ]
    assert outsiders == ["src.nlu.rules"]

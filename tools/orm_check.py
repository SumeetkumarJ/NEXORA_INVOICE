"""Static ORM keyword check (runs without Django).

For calls shaped like ``Model.all_objects.filter(...)`` / ``.get`` / ``.create`` / ``.exclude`` / ``.update`` /
``.get_or_create`` (optionally with ``select_for_update()``/``select_related()`` in between), verify that every
keyword's first path segment is a field, a reverse relation name, ``pk``/``id``, or a Q-lookup-free name.
Chains containing ``annotate``/``values``/``alias`` are skipped because they may use annotation names.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELD_CALL_SUFFIXES = ("Field", "ForeignKey", "OneToOneField", "ManyToManyField")
TERMINALS = {"filter", "get", "exclude", "create", "update", "get_or_create", "update_or_create"}
PASS_THROUGH = {"select_for_update", "select_related", "prefetch_related", "order_by", "all", "only", "defer"}
SKIP_IN_CHAIN = {"annotate", "values", "values_list", "alias", "aggregate"}
ALWAYS_OK = {"pk", "id", "defaults"}


class ModelInfo:
    def __init__(self, name: str, bases: list[str]):
        self.name = name
        self.bases = bases
        self.fields: set[str] = set()
        self.reverse: set[str] = set()


def parse_models() -> dict[str, ModelInfo]:
    models: dict[str, ModelInfo] = {}
    files = list((ROOT / "apps").glob("*/models.py")) + [ROOT / "apps/core/documents.py"]
    for path in files:
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases]
            info = ModelInfo(node.name, bases)
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
                    func = stmt.value.func
                    fname = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                    if fname.endswith(FIELD_CALL_SUFFIXES):
                        for target in stmt.targets:
                            if isinstance(target, ast.Name):
                                info.fields.add(target.id)
                                if fname in ("ForeignKey", "OneToOneField"):
                                    info.fields.add(f"{target.id}_id")
                        for kw in stmt.value.keywords:
                            if kw.arg == "related_name" and isinstance(kw.value, ast.Constant):
                                target_model = None
                                # first positional arg or `to` names the related model
                                if stmt.value.args:
                                    arg = stmt.value.args[0]
                                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                        target_model = arg.value.split(".")[-1]
                                    elif isinstance(arg, ast.Name):
                                        target_model = arg.id
                                if kw.value.value != "+" and target_model:
                                    info.reverse.add(f"{target_model}:{kw.value.value}")
                elif isinstance(stmt, ast.FunctionDef):
                    pass
            models[node.name] = info
    return models


def all_fields(models: dict[str, ModelInfo], name: str, seen=None) -> set[str]:
    seen = seen or set()
    if name in seen or name not in models:
        return set()
    seen.add(name)
    info = models[name]
    out = set(info.fields)
    for base in info.bases:
        out |= all_fields(models, base, seen)
    return out


def reverse_names(models: dict[str, ModelInfo], name: str) -> set[str]:
    out = set()
    for info in models.values():
        for item in info.reverse:
            target, rel = item.split(":", 1)
            if target == name or (target == "self" and info.name == name):
                out.add(rel)
    # relations declared on abstract bases that point to 'self' are handled above
    return out


def is_model_ref(node: ast.AST, models: dict[str, ModelInfo]):
    """Return the model name for ``Model.all_objects`` / ``Model.objects``."""
    if isinstance(node, ast.Attribute) and node.attr in ("all_objects", "objects"):
        if isinstance(node.value, ast.Name) and node.value.id in models:
            return node.value.id
    return None


def check_file(path: Path, models: dict[str, ModelInfo]) -> list[str]:
    errors = []
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in TERMINALS):
            continue
        # walk down the chain
        chain = []
        cur = node.func.value
        while isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
            chain.append(cur.func.attr)
            cur = cur.func.value
        model = is_model_ref(cur, models)
        if model is None:
            continue
        if any(c in SKIP_IN_CHAIN for c in chain):
            continue
        if any(c not in PASS_THROUGH and c not in TERMINALS for c in chain):
            continue
        valid = all_fields(models, model) | reverse_names(models, model) | ALWAYS_OK
        for base in models[model].bases:
            valid |= reverse_names(models, base)
        # abstract-base relations such as DocumentBase.journal_entry are already in fields
        for kw in node.keywords:
            if kw.arg is None:
                continue
            first = kw.arg.split("__")[0]
            if node.func.attr in ("create", "get_or_create", "update_or_create", "update") or True:
                if first not in valid:
                    errors.append(
                        f"{path.relative_to(ROOT)}:{node.lineno}: {model}.{node.func.attr}({kw.arg}=...) "
                        f"- '{first}' is not a field of {model}"
                    )
    return errors


def main() -> int:
    models = parse_models()
    errors: list[str] = []
    for path in sorted((ROOT / "apps").rglob("*.py")) + sorted((ROOT / "tests").rglob("*.py")):
        if "migrations" in path.parts:
            continue
        errors.extend(check_file(path, models))
    for e in errors:
        print(e)
    print(f"{len(errors)} ORM keyword problem(s); {len(models)} models parsed")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

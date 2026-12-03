"""Growing store tables must be filtered in SQL before loading their payloads."""

import ast
from pathlib import Path

import pytest


BOUNDED_TABLES = {
    "organizations": "Control-plane directory: one configuration row per provisioned organization.",
    "tenant_databases": "Control-plane registry: one routing row per dedicated tenant.",
    "worker_heartbeats": "One row per worker; health reads prune expired heartbeats.",
}


def unfiltered_reads(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    aliases: dict[str, str] = {}

    def table(node):
        name = ast.unparse(node)
        if name in aliases:
            return aliases[name]
        if isinstance(node, ast.Attribute) and (
            isinstance(node.value, ast.Name) and node.value.id in {"store", "store_like"}
            or isinstance(node.value, ast.Attribute) and node.value.attr == "_store"
        ):
            return node.attr
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == "getattr"
            and len(node.args) >= 2
            and ast.unparse(node.args[0]) in {"store", "store_like", "self._store"}
            and isinstance(node.args[1], ast.Constant)
        ):
            return node.args[1].value
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = node.value
            if isinstance(value, ast.IfExp):
                value = value.orelse
            name = table(value)
            if name:
                for target in node.targets:
                    aliases[ast.unparse(target)] = name

    # Memory services accept dictionaries for offline fixtures. Only the else
    # branch of an explicit SQLRowMap type check can enumerate those dictionaries.
    dictionary_reads = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.IfExp)
            and isinstance(node.test, ast.Call)
            and ast.unparse(node.test.func) == "isinstance"
            and len(node.test.args) == 2
            and ast.unparse(node.test.args[1]) == "SQLRowMap"
            and isinstance(node.body, ast.Call)
            and isinstance(node.body.func, ast.Attribute)
            and node.body.func.attr == "values_where"
        ):
            dictionary_reads.update(id(child) for child in ast.walk(node.orelse))

    failures = []
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"values", "items", "keys", "__iter__"}:
                name = table(node.func.value)
            elif node.func.attr == "values_where" and not node.keywords and not any(
                isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                and arg.func.attr == "in_" for arg in node.args
            ):
                name = table(node.func.value)
        elif isinstance(node, (ast.For, ast.comprehension)):
            name = table(node.iter)
        elif isinstance(node, ast.Compare):
            for operator, right in zip(node.ops, node.comparators):
                if isinstance(operator, (ast.In, ast.NotIn)) and isinstance(right, ast.Attribute):
                    name = table(right)
                    if name and name not in BOUNDED_TABLES:
                        break
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"iter", "list", "tuple", "set", "sorted"} and node.args:
                name = table(node.args[0])
        if name and name not in BOUNDED_TABLES and id(node) not in dictionary_reads:
            failures.append((getattr(node, "lineno", node.iter.lineno if isinstance(node, ast.comprehension) else 0), name))
    return failures


def test_application_store_reads_are_filtered():
    root = Path(__file__).resolve().parents[1] / "app"
    violations = [
        f"{path.relative_to(root)}:{line}: {table}"
        for path in sorted(root.rglob("*.py"))
        for line, table in unfiltered_reads(path.read_text())
    ]
    assert not violations, "Unfiltered growing-table reads:\n" + "\n".join(violations)


@pytest.mark.parametrize("source", [
    "store.job_runs.values()",
    "self._store.job_runs.items()",
    "[row for row in store.job_runs]",
    "list(store.job_runs)",
    "jobs = store.job_runs\njobs.values()",
    'getattr(store_like, "assessment_participants").values()',
    "store.job_runs.values_where()",
    "job_id in store.job_runs",
    "job_id not in store.job_runs",
])
def test_guard_rejects_new_growing_table_reads(source):
    assert unfiltered_reads(source)


def test_guard_allows_filtered_and_bounded_reads():
    assert not unfiltered_reads("store.memberships.values_where(MembershipModel.organization_id.in_(orgs))")
    assert not unfiltered_reads('store.job_runs.values_where(target_id="session")')
    for name, reason in BOUNDED_TABLES.items():
        assert reason
        assert not unfiltered_reads(f"store.{name}.values()")

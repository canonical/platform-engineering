# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Static analysis of ``paas_charm.relations.CustomRelation`` classes against the contract.

The contract comes from ``paas_charm/relations.py``, ``PaasCharm._init_custom_relations`` and the
custom relations reference: the framework instantiates each registered class as ``cls(charm)``,
injects ``context`` and the required flag, then calls ``setup(on_change=...)`` inside
``PaasCharm.__init__``.
"""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

RELATION_EVENTS = re.compile(r"relation_(created|joined|changed|departed|broken)$")
RELATION_ERRORS = frozenset({"RelationDataError", "InvalidRelationDataError"})
# Variables paas-charm generates; a custom relation emitting one overwrites it.
GENERATED_ENV_PREFIXES = (
    "FLASK_",
    "DJANGO_",
    "APP_",
    "POSTGRESQL_DB_",
    "MYSQL_DB_",
    "MONGODB_DB_",
    "VALKEY_DB_",
    "RABBITMQ_",
    "S3_",
    "SAML_",
    "SMTP_",
    "OTEL_",
    "OPENFGA_",
)


@dataclass
class ClassInfo:
    """A class definition found in the charm source."""

    name: str
    path: Path
    node: ast.ClassDef
    bases: list[str]
    methods: dict[str, ast.FunctionDef] = field(default_factory=dict)
    relation_name: str | None = None
    relation_name_line: int | None = None


@dataclass(frozen=True)
class MethodRef:
    """A method together with the class that defines it."""

    owner: ClassInfo
    node: ast.FunctionDef


@dataclass
class Analysis:
    """Findings of the contract analysis of one charm."""

    contract: list[str] = field(default_factory=list)
    practices: list[str] = field(default_factory=list)
    relation_names: set[str] = field(default_factory=set)
    dynamic_paths: set[Path] = field(default_factory=set)
    dynamic_names: set[str] = field(default_factory=set)


def _name(node: ast.expr) -> str | None:
    """Return the trailing name of ``a``, ``a.b`` or ``a.b.c``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _parse(paths: tuple[Path, ...]) -> tuple[dict[Path, ast.Module], list[str]]:
    """Parse the charm sources, returning the trees and syntax errors."""
    trees: dict[Path, ast.Module] = {}
    errors: list[str] = []
    for path in paths:
        try:
            trees[path] = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            errors.append(f"{path}: cannot be parsed: {exc.msg}")
    return trees, errors


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """Return the module-level string constants, so ``relation_name = CONSTANT`` resolves."""
    constants: dict[str, str] = {}
    for item in tree.body:
        if not isinstance(item, (ast.Assign, ast.AnnAssign)):
            continue
        value = item.value
        if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
            continue
        targets = item.targets if isinstance(item, ast.Assign) else [item.target]
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = value.value
    return constants


def _collect_classes(trees: dict[Path, ast.Module]) -> dict[str, ClassInfo]:
    """Return every top-level and nested class, keyed by name."""
    classes: dict[str, ClassInfo] = {}
    for path, tree in trees.items():
        constants = _module_constants(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            info = ClassInfo(node.name, path, node, [b for b in map(_name, node.bases) if b])
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    info.methods[item.name] = item
                targets = (
                    item.targets
                    if isinstance(item, ast.Assign)
                    else [item.target]
                    if isinstance(item, ast.AnnAssign)
                    else []
                )
                value = getattr(item, "value", None)
                for target in targets:
                    if isinstance(target, ast.Name) and target.id == "relation_name":
                        if isinstance(value, ast.Constant) and isinstance(value.value, str):
                            info.relation_name = value.value
                        elif isinstance(value, ast.Name) and value.id in constants:
                            info.relation_name = constants[value.id]
                        info.relation_name_line = item.lineno
            classes[node.name] = info
    return classes


def _is_custom_relation(name: str, classes: dict[str, ClassInfo], seen: set[str]) -> bool:
    """Return whether class ``name`` derives from ``CustomRelation``."""
    if name == "CustomRelation":
        return True
    if name in seen or name not in classes:
        return False
    seen.add(name)
    return any(_is_custom_relation(base, classes, seen) for base in classes[name].bases)


def _ancestry(info: ClassInfo, classes: dict[str, ClassInfo]) -> list[ClassInfo]:
    """Return ``info`` and its ancestors defined in the charm source."""
    chain = [info]
    for base in info.bases:
        if base in classes and classes[base] not in chain:
            chain += [c for c in _ancestry(classes[base], classes) if c not in chain]
    return chain


def _inherited_relation_name(info: ClassInfo, classes: dict[str, ClassInfo]) -> str | None:
    """Return the first ``relation_name`` found along the ancestry."""
    for item in _ancestry(info, classes):
        if item.relation_name:
            return item.relation_name
    return None


def _inherited_method(
    info: ClassInfo, classes: dict[str, ClassInfo], name: str
) -> MethodRef | None:
    """Return the effective method ``name`` and the class that defines it."""
    for item in _ancestry(info, classes):
        if name in item.methods:
            return MethodRef(item, item.methods[name])
    return None


def _accepts_on_change(function: ast.FunctionDef) -> bool:
    """Return whether the method accepts the ``on_change`` keyword the framework passes.

    Positional-only parameters cannot satisfy a keyword call, so they do not count.
    """
    args = function.args
    names = {a.arg for a in (*args.args, *args.kwonlyargs)}
    return "on_change" in names or args.kwarg is not None


def _uses_on_change(function: ast.FunctionDef) -> bool:
    """Return whether the method passes ``on_change`` on to the framework."""
    args = function.args
    names = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    names -= {"self", "cls"}
    return any(
        isinstance(node, ast.Name) and node.id in names for node in ast.walk(function)
    ) or any(
        isinstance(node, ast.Attribute) and node.attr == "_framework_observe"
        for node in ast.walk(function)
    )


def _registrations(
    classes: dict[str, ClassInfo], analysis: Analysis, where: "_Where"
) -> tuple[set[str], list[ClassInfo]]:
    """Return the registered class names and the charm classes registering them."""
    registered: set[str] = set()
    charms: list[ClassInfo] = []
    for info in classes.values():
        for item in info.node.body:
            if not isinstance(item, (ast.Assign, ast.AnnAssign)):
                continue
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            if not any(isinstance(t, ast.Name) and t.id == "custom_relations" for t in targets):
                continue
            charms.append(info)
            elements = _list_elements(item.value)
            if elements is None:
                analysis.dynamic_paths.add(info.path)
                analysis.practices.append(
                    f"{where(info.path, item.lineno)}: custom_relations is built dynamically; "
                    "list the CustomRelation classes literally so they can be checked"
                )
                # Best effort: names referenced by the expression are still registered.
                for node in ast.walk(item.value):
                    if isinstance(node, ast.Name):
                        analysis.dynamic_names.add(node.id)
                    elif isinstance(node, ast.Attribute):
                        analysis.dynamic_names.add(node.attr)
                continue
            for element in elements:
                if isinstance(element, ast.Call):
                    analysis.contract.append(
                        f"{where(info.path, element.lineno)}: custom_relations must list "
                        f"classes, not instances; use {_name(element.func)} instead of "
                        f"{_name(element.func)}(...) (paas-charm raises CustomRelationError)"
                    )
                elif (name := _name(element)) is not None:
                    registered.add(name)
    return registered, charms


def _list_elements(node: ast.expr | None) -> list[ast.expr] | None:
    """Return the elements of a literal list, tuple or concatenation, or None if dynamic."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return list(node.elts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _list_elements(node.left), _list_elements(node.right)
        if left is not None and right is not None:
            return left + right
    return None


class _Where:
    """Format ``path:line`` relative to the repository root."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def __call__(self, path: Path, line: int | None = None) -> str:
        try:
            text = str(path.relative_to(self.root))
        except ValueError:
            text = str(path)
        return f"{text}:{line}" if line else text


def _late_charm_attributes(charm: ClassInfo) -> set[str]:
    """Return ``self.<attr>`` set in the charm's ``__init__`` after ``super().__init__()``."""
    init = charm.methods.get("__init__")
    if init is None:
        return set()
    late: set[str] = set()
    after_super = False
    for statement in init.body:
        for node in ast.walk(statement):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "__init__"
                and isinstance(node.func.value, ast.Call)
                and _name(node.func.value.func) == "super"
            ):
                after_super = True
            elif (
                after_super
                and isinstance(node, (ast.Assign, ast.AnnAssign))
                and not _contains_super_init(statement)
            ):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        late.add(target.attr)
    return late


def _contains_super_init(statement: ast.stmt) -> bool:
    """Return whether ``statement`` calls ``super().__init__``."""
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "__init__"
        and isinstance(node.value, ast.Call)
        and _name(node.value.func) == "super"
        for node in ast.walk(statement)
    )


def _check_relation_errors(
    trees: dict[Path, ast.Module], analysis: Analysis, where: _Where
) -> None:
    """Report ``RelationDataError`` constructions without a relation name."""
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _name(node.func) in RELATION_ERRORS):
                continue
            if any(k.arg == "relation" for k in node.keywords) or len(node.args) >= 2:
                continue
            if any(k.arg is None for k in node.keywords):
                continue
            analysis.contract.append(
                f"{where(path, node.lineno)}: {_name(node.func)} needs relation=<endpoint>; "
                "without it the constructor raises ValueError"
            )


def _check_observers(
    trees: dict[Path, ast.Module],
    classes: dict[str, ClassInfo],
    relation_classes: set[str],
    analysis: Analysis,
    where: _Where,
) -> None:
    """Report relation events observed anywhere outside a ``CustomRelation``."""
    inside: set[int] = {
        id(node) for name in relation_classes for node in ast.walk(classes[name].node)
    }
    for path, tree in trees.items():
        owners = {
            id(node): owner.name
            for owner in ast.walk(tree)
            if isinstance(owner, ast.ClassDef)
            for node in ast.walk(owner)
        }
        for node in ast.walk(tree):
            if id(node) in inside or not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "observe"
                and node.args
            ):
                continue
            event = _name(node.args[0])
            if event and RELATION_EVENTS.search(event):
                owner = owners.get(id(node), "module code")
                analysis.contract.append(
                    f"{where(path, node.lineno)}: {owner} observes {event} directly; "
                    "move this integration into a paas_charm.relations.CustomRelation subclass"
                )


def _raised_names(function: ast.FunctionDef) -> list[tuple[str | None, int]]:
    """Return the exception names raised in ``function`` with their lines."""
    raised = []
    for node in ast.walk(function):
        if isinstance(node, ast.Raise) and node.exc is not None:
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            raised.append((_name(target), node.lineno))
    return raised


def _check_relation_class(
    info: ClassInfo,
    classes: dict[str, ClassInfo],
    late_attributes: set[str],
    analysis: Analysis,
    where: _Where,
) -> None:
    """Report contract and practice findings for one registered relation class."""
    location = where(info.path, info.node.lineno)

    init = _inherited_method(info, classes, "__init__")
    if init is not None:
        analysis.contract.append(
            f"{where(init.owner.path, init.node.lineno)}: {init.owner.name} overrides "
            "__init__; paas-charm instantiates cls(charm) and injects context afterwards, so "
            "move this logic into setup()"
        )

    setup = _inherited_method(info, classes, "setup")
    external_bases = any(
        base not in classes and base != "CustomRelation"
        for c in _ancestry(info, classes)
        for base in c.bases
    )
    if setup is None and not external_bases:
        analysis.contract.append(
            f"{location}: {info.name} does not implement setup(self, on_change); "
            "it is abstract and the class cannot be instantiated"
        )
    elif setup is not None:
        setup_location = where(setup.owner.path, setup.node.lineno)
        if not _accepts_on_change(setup.node):
            analysis.contract.append(
                f"{setup_location}: {setup.owner.name}.setup does not accept the on_change "
                "keyword argument; paas-charm calls setup(on_change=...)"
            )
        elif not _uses_on_change(setup.node):
            analysis.practices.append(
                f"{setup_location}: {setup.owner.name}.setup never calls on_change or "
                "_framework_observe; relation changes will not reconcile the workload"
            )

    ensure_ready = _inherited_method(info, classes, "ensure_ready")
    if ensure_ready is not None:
        for name, line in _raised_names(ensure_ready.node):
            if name not in RELATION_ERRORS:
                analysis.contract.append(
                    f"{where(ensure_ready.owner.path, line)}: {ensure_ready.owner.name}."
                    f"ensure_ready raises {name}; raise RelationDataError or "
                    "InvalidRelationDataError so paas-charm blocks the unit instead of "
                    "failing the hook"
                )

    gen_environment = _inherited_method(info, classes, "gen_environment")
    if gen_environment is not None:
        for name, line in _raised_names(gen_environment.node):
            analysis.practices.append(
                f"{where(gen_environment.owner.path, line)}: {gen_environment.owner.name}."
                f"gen_environment raises {name}; it is called even when the relation is not "
                "ready and should return {} instead"
            )
        for node in ast.walk(gen_environment.node):
            if not isinstance(node, ast.Dict):
                continue
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(value, ast.Constant) and not isinstance(value.value, str):
                    analysis.practices.append(
                        f"{where(gen_environment.owner.path, value.lineno)}: "
                        f"{gen_environment.owner.name}.gen_environment returns a non-string "
                        f"value {value.value!r}; return dict[str, str]"
                    )
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and key.value.startswith(GENERATED_ENV_PREFIXES)
                ):
                    analysis.practices.append(
                        f"{where(gen_environment.owner.path, key.lineno)}: "
                        f"{gen_environment.owner.name}.gen_environment sets {key.value}, "
                        "which overwrites a variable paas-charm generates"
                    )
        if ensure_ready is None:
            analysis.practices.append(
                f"{location}: {info.name} emits environment but does not override "
                "ensure_ready; raise RelationDataError there when relation data is missing"
            )

    effective: dict[str, MethodRef] = {}
    for ancestor in _ancestry(info, classes):
        for name, node in ancestor.methods.items():
            effective.setdefault(name, MethodRef(ancestor, node))
    for ref in effective.values():
        for node in ast.walk(ref.node):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in late_attributes
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "charm"
            ):
                analysis.contract.append(
                    f"{where(ref.owner.path, node.lineno)}: {ref.owner.name}.{ref.node.name} "
                    f"reads self.charm.{node.attr}, which the charm sets after "
                    "super().__init__(); custom relations are set up before that, so keep "
                    "this state in the relation"
                )


def analyse(
    sources: tuple[Path, ...],
    requires: dict[str, object],
    built_in: frozenset[str],
    root: Path,
    charmcraft: Path,
) -> Analysis:
    """Check the charm's custom relations against the ``paas-charm`` contract."""
    analysis = Analysis()
    where = _Where(root)
    trees, errors = _parse(sources)
    analysis.contract += errors
    classes = _collect_classes(trees)
    relation_classes = {name for name in classes if _is_custom_relation(name, classes, set())} - {
        "CustomRelation"
    }
    registered, charms = _registrations(classes, analysis, where)
    late_attributes = {attr for charm in charms for attr in _late_charm_attributes(charm)}
    # A relation class that others extend and that is not registered is an abstract helper.
    extended = {base for name in relation_classes for base in classes[name].bases}

    names: dict[str, str] = {}
    for name in sorted(relation_classes):
        info = classes[name]
        location = where(info.path, info.node.lineno)
        if name not in registered | analysis.dynamic_names:
            if name in extended:
                continue
            if info.path not in analysis.dynamic_paths:
                analysis.contract.append(
                    f"{location}: {name} is a CustomRelation but is not listed in the charm's "
                    "custom_relations, so paas-charm never sets it up"
                )
                continue
        relation_name = _inherited_relation_name(info, classes)
        if not relation_name:
            analysis.contract.append(
                f"{location}: {name} does not set relation_name to a string literal or a "
                "module-level string constant; set it to the endpoint name under requires"
            )
            continue
        relation_name = str(relation_name)
        analysis.relation_names.add(relation_name)
        if relation_name in names:
            analysis.contract.append(
                f"{location}: {name} reuses relation_name {relation_name!r} of "
                f"{names[relation_name]}; each endpoint has one CustomRelation"
            )
        names[relation_name] = name
        if relation_name in built_in:
            analysis.contract.append(
                f"{location}: {name} uses the built-in endpoint {relation_name!r}; paas-charm "
                "already handles it, rename the endpoint"
            )
        endpoint = requires.get(relation_name)
        if isinstance(endpoint, dict) and "optional" not in endpoint:
            analysis.contract.append(
                f"{where(charmcraft)}: requires.{relation_name} has no explicit "
                "optional; it defaults to false and makes the custom relation required"
            )
        _check_relation_class(info, classes, late_attributes, analysis, where)

    for name in sorted(registered - relation_classes):
        if name in classes:
            info = classes[name]
            analysis.contract.append(
                f"{where(info.path, info.node.lineno)}: {name} is listed in custom_relations "
                "but does not subclass paas_charm.relations.CustomRelation"
            )

    for path, tree in trees.items():
        if not any(classes[n].path == path for n in relation_classes):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in (
                "paas_charm.exceptions",
                "paas_charm.charm",
            ):
                analysis.practices.append(
                    f"{where(path, node.lineno)}: import custom relation types from "
                    f"paas_charm.relations, not {node.module}"
                )

    _check_relation_errors(trees, analysis, where)
    _check_observers(trees, classes, relation_classes, analysis, where)
    # A method inherited by several registered classes is reported once.
    analysis.contract = list(dict.fromkeys(analysis.contract))
    analysis.practices = list(dict.fromkeys(analysis.practices))
    return analysis

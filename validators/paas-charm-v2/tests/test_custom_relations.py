# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Tests for the CustomRelation contract analysis."""

import textwrap
from pathlib import Path

import pytest
from paas_charm_v2.check import BUILT_IN_ENDPOINTS
from paas_charm_v2.custom_relations import Analysis, analyse

REQUIRES = {"temporal": {"interface": "temporal", "optional": True}}

GOOD_RELATION = """\
from paas_charm.relations import CustomRelation, RelationDataError


class TemporalRelation(CustomRelation):
    relation_name = "temporal"

    def setup(self, on_change):
        self._requirer = Requirer(self.charm)
        self._framework_observe(self._requirer.on.changed, on_change)

    def ensure_ready(self):
        if not self._requirer.host:
            raise RelationDataError("not ready", relation=self.relation_name)

    def gen_environment(self):
        if not self._requirer.host:
            return {}
        return {"TEMPORAL_HOST": self._requirer.host}


class Charm(paas_charm.flask.Charm):
    custom_relations = [TemporalRelation]
"""


def run(tmp_path: Path, source: str, requires: dict | None = None) -> Analysis:
    """Analyse one charm source file."""
    path = tmp_path / "src" / "charm.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source))
    return analyse(
        (path,),
        REQUIRES if requires is None else requires,
        BUILT_IN_ENDPOINTS,
        tmp_path,
        tmp_path / "charmcraft.yaml",
    )


def test_good_relation_passes(tmp_path: Path) -> None:
    analysis = run(tmp_path, GOOD_RELATION)
    assert analysis.contract == []
    assert analysis.practices == []
    assert analysis.relation_names == {"temporal"}


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "custom_relations = [TemporalRelation]",
            "custom_relations = [TemporalRelation()]",
            "must list classes, not instances",
        ),
        (
            "custom_relations = [TemporalRelation]",
            "custom_relations = []",
            "is not listed in the charm's custom_relations",
        ),
        ('    relation_name = "temporal"\n', "", "does not set relation_name"),
        (
            "    def setup(self, on_change):",
            "    def __init__(self, charm):\n        super().__init__(charm)\n\n"
            "    def setup(self, on_change):",
            "overrides __init__",
        ),
        (
            "    def setup(self, on_change):\n"
            "        self._requirer = Requirer(self.charm)\n"
            "        self._framework_observe(self._requirer.on.changed, on_change)\n",
            "",
            "does not implement setup",
        ),
        (
            'RelationDataError("not ready", relation=self.relation_name)',
            'RelationDataError("not ready")',
            "needs relation=<endpoint>",
        ),
        (
            'raise RelationDataError("not ready", relation=self.relation_name)',
            'raise ValueError("not ready")',
            "ensure_ready raises ValueError",
        ),
        (
            "class TemporalRelation(CustomRelation):",
            "class TemporalRelation(object):",
            "does not subclass paas_charm.relations.CustomRelation",
        ),
        ('relation_name = "temporal"', 'relation_name = "postgresql"', "built-in endpoint"),
    ],
)
def test_contract_violations(tmp_path: Path, old: str, new: str, expected: str) -> None:
    assert old in GOOD_RELATION
    analysis = run(tmp_path, GOOD_RELATION.replace(old, new))
    assert any(expected in finding for finding in analysis.contract), analysis.contract


def test_duplicate_relation_name(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [TemporalRelation]",
        "class Other(TemporalRelation):\n    pass\n\n\n"
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [TemporalRelation, Other]",
    )
    analysis = run(tmp_path, source)
    assert any("reuses relation_name 'temporal'" in f for f in analysis.contract)


def test_relation_name_constant_is_resolved(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        '    relation_name = "temporal"', "    relation_name = ENDPOINT"
    ).replace(
        "from paas_charm.relations import CustomRelation, RelationDataError",
        "from paas_charm.relations import CustomRelation, RelationDataError"
        '\n\nENDPOINT = "temporal"',
    )
    analysis = run(tmp_path, source)
    assert analysis.contract == []
    assert analysis.relation_names == {"temporal"}


def test_abstract_base_relation_is_not_reported(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "class TemporalRelation(CustomRelation):",
        "class Base(CustomRelation):\n    pass\n\n\nclass TemporalRelation(Base):",
    )
    assert run(tmp_path, source).contract == []


def test_missing_explicit_optional(tmp_path: Path) -> None:
    analysis = run(tmp_path, GOOD_RELATION, {"temporal": {"interface": "temporal"}})
    assert any("has no explicit optional" in f for f in analysis.contract)


def test_late_charm_attribute(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "        if not self._requirer.host:\n            return {}",
        "        if not self.charm.settings:\n            return {}",
    ).replace(
        "    custom_relations = [TemporalRelation]",
        "    custom_relations = [TemporalRelation]\n\n"
        "    def __init__(self, *args):\n"
        "        super().__init__(*args)\n"
        "        self.settings = {}",
    )
    analysis = run(tmp_path, source)
    assert any("reads self.charm.settings" in f for f in analysis.contract)


def test_direct_observer_only_outside_relations(tmp_path: Path) -> None:
    inside = GOOD_RELATION.replace(
        "        self._framework_observe(self._requirer.on.changed, on_change)",
        "        self.framework.observe(self.charm.on.temporal_relation_broken, self._broken)",
    )
    assert not any("observes" in f for f in run(tmp_path, inside).contract)
    outside = GOOD_RELATION + textwrap.dedent("""\

        class Helper:
            def __init__(self, charm):
                charm.framework.observe(charm.on["temporal"].relation_changed, self._changed)
        """)
    assert any("Helper observes relation_changed" in f for f in run(tmp_path, outside).contract)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "        self._framework_observe(self._requirer.on.changed, on_change)\n",
            "",
            "never calls on_change",
        ),
        (
            "            return {}\n",
            '            raise RelationDataError("x", relation="temporal")\n',
            "gen_environment raises RelationDataError",
        ),
        ('"TEMPORAL_HOST": self._requirer.host', '"TEMPORAL_PORT": 7233', "non-string value"),
        ('"TEMPORAL_HOST"', '"APP_TEMPORAL_HOST"', "overwrites a variable paas-charm generates"),
        (
            "    def ensure_ready(self):\n"
            "        if not self._requirer.host:\n"
            '            raise RelationDataError("not ready", relation=self.relation_name)\n',
            "",
            "does not override ensure_ready",
        ),
        (
            "from paas_charm.relations import CustomRelation, RelationDataError",
            "from paas_charm.relations import CustomRelation\n"
            "from paas_charm.exceptions import RelationDataError",
            "not paas_charm.exceptions",
        ),
        (
            "custom_relations = [TemporalRelation]",
            "custom_relations = Base.custom_relations + RELATIONS",
            "built dynamically",
        ),
    ],
)
def test_practice_findings(tmp_path: Path, old: str, new: str, expected: str) -> None:
    assert old in GOOD_RELATION
    analysis = run(tmp_path, GOOD_RELATION.replace(old, new))
    assert any(expected in finding for finding in analysis.practices), analysis.practices


def test_dynamic_registration_does_not_report_unlisted(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "custom_relations = [TemporalRelation]", "custom_relations = Base.custom_relations + X"
    )
    analysis = run(tmp_path, source)
    assert analysis.contract == []
    assert analysis.relation_names == {"temporal"}


def test_syntax_error_is_reported(tmp_path: Path) -> None:
    assert any("cannot be parsed" in f for f in run(tmp_path, "def (:\n").contract)


def test_setup_must_accept_on_change(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "    def setup(self, on_change):\n"
        "        self._requirer = Requirer(self.charm)\n"
        "        self._framework_observe(self._requirer.on.changed, on_change)\n",
        "    def setup(self):\n"
        "        self._requirer = Requirer(self.charm)\n"
        "        self._framework_observe(self._requirer.on.changed, self._on_changed)\n",
    )
    analysis = run(tmp_path, source)
    assert any("does not accept the on_change keyword" in f for f in analysis.contract)


@pytest.mark.parametrize(
    "signature",
    ["def setup(self, *, on_change):", "def setup(self, **kwargs):"],
)
def test_setup_accepts_keyword_forms(tmp_path: Path, signature: str) -> None:
    source = GOOD_RELATION.replace("    def setup(self, on_change):", f"    {signature}").replace(
        "self._framework_observe(self._requirer.on.changed, on_change)", "pass"
    )
    analysis = run(tmp_path, source)
    assert analysis.contract == []


def test_inherited_init_is_reported_once(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        'class TemporalRelation(CustomRelation):\n    relation_name = "temporal"',
        'class Base(CustomRelation):\n    relation_name = "temporal"\n'
        "\n    def __init__(self, charm):\n        super().__init__(charm)",
    ).replace(
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [TemporalRelation]",
        "class Child(Base):\n    pass\n\n\n"
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [Base, Child]",
    )
    source = source.replace(
        "class TemporalRelation(CustomRelation):", "class TemporalRelation(Base):"
    )
    analysis = run(tmp_path, source, {"temporal": {"interface": "temporal", "optional": True}})
    overrides = [f for f in analysis.contract if "overrides __init__" in f]
    assert len(overrides) == 1, analysis.contract
    assert overrides[0].startswith("src/charm.py:")


def test_inherited_ensure_ready_is_checked(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "    def ensure_ready(self):",
        "    def ensure_ready(self):\n        raise ValueError('nope')",
    ).replace(
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [TemporalRelation]",
        "class Child(TemporalRelation):\n    pass\n\n\n"
        "class Charm(paas_charm.flask.Charm):\n    custom_relations = [Child]",
    )
    analysis = run(tmp_path, source)
    raises = [f for f in analysis.contract if "ensure_ready raises ValueError" in f]
    assert len(raises) == 1, analysis.contract
    assert "TemporalRelation.ensure_ready raises ValueError" in raises[0]


def test_positional_only_on_change_does_not_count(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "    def setup(self, on_change):", "    def setup(self, on_change, /):"
    )
    analysis = run(tmp_path, source)
    assert any("does not accept the on_change keyword" in f for f in analysis.contract)


def test_dynamic_registration_only_exempts_its_own_file(tmp_path: Path) -> None:
    charm_source = textwrap.dedent(
        """
        from paas_charm.relations import CustomRelation

        from relations import Stray


        class Charm(paas_charm.flask.Charm):
            custom_relations = RELATIONS
        """
    )
    stray = textwrap.dedent(
        """
        from paas_charm.relations import CustomRelation


        class Stray(CustomRelation):
            relation_name = "stray"

            def setup(self, on_change):
                self._framework_observe(self.charm.on.config_changed, on_change)
        """
    )
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "charm.py").write_text(charm_source)
    (tmp_path / "src" / "relations.py").write_text(stray)
    analysis = analyse(
        (tmp_path / "src" / "charm.py", tmp_path / "src" / "relations.py"),
        {"stray": {"interface": "stray", "optional": True}},
        BUILT_IN_ENDPOINTS,
        tmp_path,
        tmp_path / "charmcraft.yaml",
    )
    assert any("Stray is a CustomRelation but is not listed" in f for f in analysis.contract)


def test_dynamic_registration_names_count_as_registered(tmp_path: Path) -> None:
    source = GOOD_RELATION.replace(
        "custom_relations = [TemporalRelation]",
        "custom_relations = Base.custom_relations + [TemporalRelation]",
    ).replace(
        "class Charm(paas_charm.flask.Charm):",
        "class Base:\n    custom_relations = []\n\n\nclass Charm(paas_charm.flask.Charm):",
    )
    analysis = run(tmp_path, source)
    assert analysis.contract == []

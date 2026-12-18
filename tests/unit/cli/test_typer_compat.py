"""Tests that the CLI declares options in a way every supported Typer accepts.

Typer 0.29 removed the ``click_type=`` argument of ``typer.Option`` and
``typer.Argument``. Passing it raises ``TypeError`` when the CLI modules are
imported, so a fresh ``pip install mixpanel_headless`` that resolves Typer
0.29 or later crashed on every ``mp`` command. Choice-restricted options are
declared with ``Literal`` types instead, which Typer supports from 0.19.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

import mixpanel_headless.cli as cli_pkg
from mixpanel_headless.cli.main import app

CLI_ROOT = Path(cli_pkg.__file__).parent
"""Directory holding every CLI module."""

REMOVED_TYPER_KWARGS = frozenset({"click_type"})
"""Keyword arguments Typer 0.29 no longer accepts on Option/Argument."""


def _removed_kwarg_uses() -> list[str]:
    """Find calls in the CLI package that pass a keyword Typer 0.29 removed.

    Returns:
        ``"<relative path>:<line> <kwarg>"`` for each offending call.
    """
    hits: list[str] = []
    for path in sorted(CLI_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg in REMOVED_TYPER_KWARGS:
                    rel = path.relative_to(CLI_ROOT)
                    hits.append(f"{rel}:{node.lineno} {kw.arg}")
    return hits


@pytest.fixture
def cli_runner() -> CliRunner:
    """Create a CLI runner for testing commands."""
    return CliRunner()


class TestNoRemovedTyperKeywords:
    """The CLI must import under Typer 0.29+."""

    def test_cli_does_not_pass_click_type(self) -> None:
        """No CLI module passes ``click_type=``, which Typer 0.29 rejects."""
        assert _removed_kwarg_uses() == []


class TestChoiceOptionsStillValidate:
    """Choice-restricted options keep rejecting values outside their set."""

    def test_format_option_rejects_unknown_value(self, cli_runner: CliRunner) -> None:
        """``--format`` on a data command rejects a value outside its choices."""
        result = cli_runner.invoke(app, ["inspect", "events", "--format", "bad"])

        assert result.exit_code == 2
        assert "'bad' is not one of" in result.output

    def test_format_option_lists_choices_in_help(
        self,
        cli_runner: CliRunner,
        option_choices: Callable[[str, str], list[str]],
    ) -> None:
        """``--help`` for a data command lists exactly the ``--format`` choices."""
        result = cli_runner.invoke(app, ["inspect", "events", "--help"])

        assert result.exit_code == 0
        assert option_choices(result.output, "--format") == [
            "json",
            "jsonl",
            "table",
            "csv",
            "plain",
        ]

    @pytest.mark.parametrize("fmt", ["json", "jsonl", "table", "csv", "plain"])
    def test_format_option_accepts_each_choice(
        self, cli_runner: CliRunner, mock_workspace: MagicMock, fmt: str
    ) -> None:
        """Every documented ``--format`` value runs the command and prints its data."""
        with patch(
            "mixpanel_headless.cli.commands.inspect.get_workspace",
            return_value=mock_workspace,
        ):
            result = cli_runner.invoke(app, ["inspect", "events", "--format", fmt])

        assert result.exit_code == 0, result.output
        assert "Event1" in result.output

    @pytest.mark.parametrize("level", ["organization", "project"])
    def test_level_option_passes_each_choice_to_workspace(
        self, cli_runner: CliRunner, level: str
    ) -> None:
        """Each ``--level`` value reaches ``get_business_context`` unchanged."""
        workspace = MagicMock()
        workspace.get_business_context.return_value.model_dump.return_value = {}
        with patch(
            "mixpanel_headless.cli.commands.business_context.get_workspace",
            return_value=workspace,
        ):
            result = cli_runner.invoke(
                app, ["business-context", "get", "--level", level, "-f", "json"]
            )

        assert result.exit_code == 0, result.output
        workspace.get_business_context.assert_called_once_with(
            level=level, organization_id=None
        )

    def test_level_option_rejects_unknown_value(self, cli_runner: CliRunner) -> None:
        """``business-context --level`` rejects a value outside its choices."""
        result = cli_runner.invoke(app, ["business-context", "get", "--level", "team"])

        assert result.exit_code == 2
        assert "'team' is not one of" in result.output

    def test_level_option_lists_choices_in_help(
        self,
        cli_runner: CliRunner,
        option_choices: Callable[[str, str], list[str]],
    ) -> None:
        """``business-context get --help`` lists exactly the ``--level`` choices."""
        result = cli_runner.invoke(app, ["business-context", "get", "--help"])

        assert result.exit_code == 0
        assert option_choices(result.output, "--level") == ["organization", "project"]

    def test_help_format_rejects_unknown_value(self, cli_runner: CliRunner) -> None:
        """``mp help -f`` rejects a value outside the help formats."""
        result = cli_runner.invoke(app, ["help", "Filter", "-f", "table"])

        assert result.exit_code == 2
        assert "'table' is not one of" in result.output

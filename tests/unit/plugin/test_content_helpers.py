"""Unit tests for the plugin-content scanners in ``tests/unit/plugin/_content.py``.

The guards in ``test_plugin_content.py`` run these scanners over the real
plugin files. The tests here pin the scanners themselves on small synthetic
markdown samples, so a guard that passes means the content is right, not
that the scanner missed it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.plugin._content import (
    PERMISSION_NOTE_RULES,
    UNTRUSTED_DATA_HEADING,
    UNTRUSTED_DATA_REMINDER,
    UNTRUSTED_DATA_RULES,
    CodeBlock,
    allowed_tools_violations,
    check_help_query,
    extract_help_queries,
    forbidden_text_violations,
    has_contents_list,
    import_violations,
    injection_grant_violations,
    injection_violations,
    is_analysis_skill,
    iter_links,
    markdown_section,
    parse_frontmatter,
    parse_help_args,
    parse_version_floor,
    permission_note_violations,
    split_markdown,
    system_python_violations,
    untrusted_data_violations,
    untrusted_reminder_violations,
    version_floor_violations,
    workspace_call_violations,
)

SAMPLE = Path("sample.md")
"""Placeholder path used in synthetic scans (never read from disk)."""


def _block(source: str, line: int = 1) -> CodeBlock:
    """Build a Python ``CodeBlock`` for the AST-based scanners.

    Args:
        source: The Python source of the block.
        line: The 1-based file line of the first source line.

    Returns:
        A ``CodeBlock`` with language ``python`` at ``SAMPLE``.
    """
    return CodeBlock(path=SAMPLE, line=line, lang="python", text=source)


# =============================================================================
# Markdown splitting
# =============================================================================


class TestSplitMarkdown:
    """``split_markdown`` separates fenced blocks from prose lines."""

    def test_fence_language_line_and_text(self) -> None:
        """A fence yields its language, first code line number, and body."""
        text = "intro\n\n```python\nx = 1\ny = 2\n```\nafter\n"
        blocks, prose = split_markdown(SAMPLE, text)
        assert len(blocks) == 1
        assert blocks[0].lang == "python"
        assert blocks[0].line == 4
        assert blocks[0].text == "x = 1\ny = 2\n"
        assert [n for n, _ in prose] == [1, 2, 7]

    def test_indented_fence_is_dedented(self) -> None:
        """A fence nested in a list item is dedented before parsing."""
        text = "1. Step\n\n   ```python\n   x = 1\n   ```\n"
        blocks, _ = split_markdown(SAMPLE, text)
        assert blocks[0].text == "x = 1\n"

    def test_tilde_fence_and_no_language(self) -> None:
        """Tilde fences and fences without a language are recognized."""
        text = "~~~\nmp help Filter\n~~~\n"
        blocks, prose = split_markdown(SAMPLE, text)
        assert blocks[0].lang == ""
        assert prose == []


# =============================================================================
# Help query extraction and resolution
# =============================================================================


class TestParseHelpArgs:
    """``parse_help_args`` strips flags and flags placeholder queries."""

    @pytest.mark.parametrize(
        ("rest", "query", "domain"),
        [
            ("Workspace.query", "Workspace.query", None),
            ("Filter -f json --jq '.construction[].name'", "Filter", None),
            ('Workspace --domain "feature flags"', "Workspace", "feature flags"),
            ("Workspace --domain=cohorts", "Workspace", "cohorts"),
            ("--no-hints MathType", "MathType", None),
            ("search retention", "search retention", None),
            ("", "", None),
            ("Filter  # a comment", "Filter", None),
            ("-f json Workspace.query >/dev/null", "Workspace.query", None),
            ("Filter | head", "Filter", None),
        ],
    )
    def test_strips_flags(self, rest: str, query: str, domain: str | None) -> None:
        """Flags and their values are removed; the query tokens remain.

        Args:
            rest: The text after ``mp help``.
            query: The expected query text.
            domain: The expected ``--domain`` value.
        """
        assert parse_help_args(rest) == (query, domain)

    @pytest.mark.parametrize(
        "rest", ["<query>", "Workspace.<method>", "search <term>", "X ..."]
    )
    def test_placeholder_returns_none(self, rest: str) -> None:
        """A placeholder token means the command is a template, not a query.

        Args:
            rest: The text after ``mp help``.
        """
        assert parse_help_args(rest) is None


class TestExtractHelpQueries:
    """``extract_help_queries`` finds every help invocation form."""

    def test_inline_fenced_and_python_forms(self) -> None:
        """Inline spans, shell fences, and ``mp.help("...")`` are all found."""
        text = (
            "Run `mp help search cohort` first.\n"
            "```bash\n"
            "python3 -m mixpanel_headless help Filter\n"
            "```\n"
            "```python\n"
            'mp.help("Workspace.query")\n'
            "```\n"
            "Template: `mp help <query>`.\n"
        )
        found = [(q.line, q.query) for q in extract_help_queries(SAMPLE, text)]
        assert found == [
            (1, "search cohort"),
            (3, "Filter"),
            (6, "Workspace.query"),
        ]

    def test_prose_without_backticks_is_ignored(self) -> None:
        """Plain prose is not scanned, so sentences are not read as queries."""
        text = "Use mp help when you are unsure.\n"
        assert extract_help_queries(SAMPLE, text) == []


class TestCheckHelpQuery:
    """``check_help_query`` resolves queries against the reference API."""

    @pytest.mark.parametrize(
        ("query", "domain"),
        [
            ("Workspace.query_funnel", None),
            ("Filter", None),
            ("search retention", None),
            ("", None),
            ("types", None),
        ],
    )
    def test_valid(self, query: str, domain: str | None) -> None:
        """A resolvable query yields no failure reason.

        Args:
            query: The query text.
            domain: The ``--domain`` value.
        """
        assert check_help_query(query, domain) is None

    def test_valid_domain(self) -> None:
        """A real domain title on ``Workspace`` resolves."""
        from mixpanel_headless._internal.help.registry import WORKSPACE_DOMAINS

        title = WORKSPACE_DOMAINS[0][0]
        assert check_help_query("Workspace", title) is None

    @pytest.mark.parametrize(
        ("query", "domain"),
        [
            ("Workspace.no_such_method", None),
            ("search zzqqxxnomatch", None),
            ("search", None),
            ("Workspace", "no such domain"),
            ("Filter", "cohorts"),
            ("search cohort", "cohorts"),
        ],
    )
    def test_invalid(self, query: str, domain: str | None) -> None:
        """A miss, an empty search, or a bad domain yields a reason.

        Args:
            query: The query text.
            domain: The ``--domain`` value.
        """
        assert check_help_query(query, domain)


# =============================================================================
# Python AST scanners
# =============================================================================


class TestWorkspaceCallViolations:
    """``workspace_call_violations`` checks ``ws.<name>`` and keywords."""

    def test_real_method_and_keywords_pass(self) -> None:
        """A real method with real keyword names has no violations."""
        src = "ws = mp.Workspace()\nr = ws.query('Login', last=30, math='unique')\n"
        assert workspace_call_violations(_block(src)) == ([], [])

    def test_unknown_method(self) -> None:
        """An unknown method is a member violation with the file line."""
        members, keywords = workspace_call_violations(
            _block("x = 1\nws.not_a_method()\n", line=10)
        )
        assert len(members) == 1
        assert "sample.md:11" in members[0]
        assert "not_a_method" in members[0]
        assert keywords == []

    def test_unknown_keyword(self) -> None:
        """An unknown keyword is a keyword violation naming the method."""
        _, keywords = workspace_call_violations(
            _block("ws.property_values(property='x')\n")
        )
        assert len(keywords) == 1
        assert "property_values" in keywords[0]
        assert "property" in keywords[0]

    def test_property_access_and_splat(self) -> None:
        """Property access and ``**kwargs`` splats are not flagged."""
        src = "ws.project.id\nopts = {}\nws.query('x', **opts)\n"
        assert workspace_call_violations(_block(src)) == ([], [])

    def test_workspace_constructor_chain(self) -> None:
        """A call chained on ``mp.Workspace(...)`` is checked too."""
        members, _ = workspace_call_violations(_block("mp.Workspace().nope()\n"))
        assert len(members) == 1


class TestImportViolations:
    """``import_violations`` checks public names of ``mixpanel_headless``."""

    def test_public_names_pass(self) -> None:
        """Public exports, submodules, and submodule members pass."""
        src = (
            "import mixpanel_headless as mp\n"
            "from mixpanel_headless import Workspace, Filter\n"
            "from mixpanel_headless.types import SegmentationResult\n"
            "mp.Filter\nmp.accounts\nmp.reference.describe\nmp.__version__\n"
        )
        assert import_violations(_block(src)) == []

    def test_private_and_missing_names(self) -> None:
        """Missing names and private modules are each reported."""
        src = (
            "from mixpanel_headless import NoSuchThing\n"
            "from mixpanel_headless._internal.config import ConfigManager\n"
            "import mixpanel_headless as mp\n"
            "mp.NotReal\n"
            "from mixpanel_headless.types import AlsoNotReal\n"
        )
        found = import_violations(_block(src))
        assert len(found) == 4
        assert any("NoSuchThing" in v for v in found)
        assert any("_internal" in v for v in found)
        assert any("NotReal" in v for v in found)
        assert any("AlsoNotReal" in v for v in found)


# =============================================================================
# Structure and text helpers
# =============================================================================


class TestHasContentsList:
    """``has_contents_list`` detects a contents list near the top."""

    def test_contents_heading(self) -> None:
        """A ``## Contents`` heading counts."""
        assert has_contents_list("# Title\n\n## Contents\n\n- [A](#a)\n")

    def test_anchor_list(self) -> None:
        """Three anchor links near the top count."""
        text = "# Title\n\n- [A](#a)\n- [B](#b)\n- [C](#c)\n"
        assert has_contents_list(text)

    def test_missing(self) -> None:
        """Plain prose does not count."""
        assert not has_contents_list("# Title\n\nSome text.\n" * 5)


class TestIterLinks:
    """``iter_links`` yields markdown link targets outside code fences."""

    def test_links(self) -> None:
        """Inline links are found with line numbers; fenced ones are not."""
        text = "See [a](references/a.md) and [b](https://x.y).\n```\n[c](c.md)\n```\n"
        assert iter_links(SAMPLE, text) == [
            (1, "references/a.md"),
            (1, "https://x.y"),
        ]


class TestParseFrontmatter:
    """``parse_frontmatter`` reads the YAML subset skills use."""

    def test_folded_and_plain(self) -> None:
        """Folded scalars are joined with spaces; plain values are kept."""
        text = (
            "---\nname: setup\ndescription: >-\n  One line.\n  Two line.\n"
            "allowed-tools: Bash Read\n---\n# Body\n"
        )
        assert parse_frontmatter(text) == {
            "name": "setup",
            "description": "One line. Two line.",
            "allowed-tools": "Bash Read",
        }

    def test_quoted(self) -> None:
        """Quoted values lose their quotes."""
        text = "---\nname: \"auth\"\ndescription: 'Hi: there'\n---\n"
        assert parse_frontmatter(text) == {"name": "auth", "description": "Hi: there"}

    def test_missing(self) -> None:
        """A file without frontmatter yields ``None``."""
        assert parse_frontmatter("# Title\n") is None


class TestForbiddenText:
    """``forbidden_text_violations`` flags plan codes and shouting."""

    @pytest.mark.parametrize(
        "line",
        [
            "Run help.py first.",
            "See the ai-plugins repo.",
            "Per the 042 redesign.",
            "Implements FR-012.",
            "From Plan 047.",
            "See § 5.2.",
            "Guard G3 checks this.",
            "Chosen in (D6).",
            "Per D12, no agents.",
            "Details in specs/045-report-links/plan.md.",
            "You MUST do this.",
            "NEVER guess.",
        ],
    )
    def test_flagged(self, line: str) -> None:
        """Each forbidden form is reported.

        Args:
            line: A line of shipped text.
        """
        assert forbidden_text_violations(SAMPLE, line, caps_allowed=False)

    @pytest.mark.parametrize(
        "line",
        [
            "D1 retention and D7 retention are day buckets.",
            "Use G-Suite login.",
            "Always check the date range.",
            "The MUSTANG event.",
            "A 404 means the dashboard is gone.",
        ],
    )
    def test_not_flagged(self, line: str) -> None:
        """Ordinary analytics text is not reported.

        Args:
            line: A line of shipped text.
        """
        assert forbidden_text_violations(SAMPLE, line, caps_allowed=False) == []

    def test_caps_allowed(self) -> None:
        """All-caps words pass where the caller allows them (auth rules)."""
        assert forbidden_text_violations(SAMPLE, "NEVER log", caps_allowed=True) == []


class TestParseVersionFloor:
    """``parse_version_floor`` reads the pin in ``setup.sh``."""

    def test_floor(self) -> None:
        """A ``>=`` pin yields its version tuple."""
        text = 'MIXPANEL_HEADLESS_PKG="mixpanel-headless>=0.3.0"\n'
        assert parse_version_floor(text) == (0, 3, 0)

    def test_unpinned(self) -> None:
        """An unpinned package yields ``None``."""
        assert (
            parse_version_floor('MIXPANEL_HEADLESS_PKG="mixpanel-headless"\n') is None
        )


class TestVersionFloorViolations:
    """``version_floor_violations`` flags minimum-version phrases off the floor."""

    @pytest.mark.parametrize(
        "line",
        [
            "The skills need `mixpanel_headless` 0.3.0 or later.",
            "installs mixpanel_headless (0.3.0 or newer) with pandas",
            "If the version is older than 0.3.0, run setup.",
            "| `✓ mixpanel-headless OK <version>` | The library met the 0.3.0 floor. |",
            'MIXPANEL_HEADLESS_PKG="mixpanel-headless>=0.3.0"',
        ],
    )
    def test_phrase_below_floor(self, line: str) -> None:
        """Each minimum-version phrase that names another version is flagged."""
        found = version_floor_violations(SAMPLE, f"intro\n{line}\n", (0, 4, 0))
        assert len(found) == 1
        assert found[0].startswith("sample.md:2: ")
        assert "0.3.0" in found[0]

    def test_phrase_at_floor(self) -> None:
        """Phrases that name the floor pass."""
        text = (
            "Needs 0.4.0 or later. Upgrade when older than 0.4.0.\n"
            'pin "mixpanel-headless>=0.4.0"; the 0.4.0 floor\n'
        )
        assert version_floor_violations(SAMPLE, text, (0, 4, 0)) == []

    def test_history_is_not_a_floor(self) -> None:
        """A release fact such as "first shipped in 0.3.0" is not a floor."""
        text = "`mp help` first shipped in 0.3.0, and 0.4.0 added saved metrics.\n"
        assert version_floor_violations(SAMPLE, text, (0, 4, 0)) == []


# =============================================================================
# Plugin-owned Python environment scanners
# =============================================================================


class TestAllowedToolsViolations:
    """``allowed_tools_violations`` accepts only look-ups and a skill's own script."""

    def test_look_up_grants_pass(self) -> None:
        """The read-only look-ups of the analysis skills are allowed."""
        value = (
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version) "
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help) "
            "Read(/${CLAUDE_SKILL_DIR}/**) WebFetch(domain:mixpanel.github.io)"
        )
        assert allowed_tools_violations(SAMPLE, value) == []

    def test_read_only_mp_grants_pass(self) -> None:
        """The two exact read-only ``mp`` grants for an ``mp`` on ``PATH`` pass."""
        value = "Bash(mp --version) Bash(mp help)"
        assert allowed_tools_violations(SAMPLE, value) == []

    def test_own_script_grants_pass(self) -> None:
        """The fixed scripts of the ``setup`` and ``auth`` skills are allowed."""
        value = (
            "Bash(bash ${CLAUDE_SKILL_DIR}/scripts/setup.sh ${CLAUDE_PLUGIN_DATA}/venv) "
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/python "
            "${CLAUDE_PLUGIN_ROOT}/skills/auth/scripts/auth_manager.py *)"
        )
        assert allowed_tools_violations(SAMPLE, value) == []

    @pytest.mark.parametrize(
        "entry",
        [
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/python *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/python -c *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp query *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help Filter)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/python other.py *)",
            "Bash",
            "Bash(*)",
            "Read",
            "Read(/**)",
            "Read(${CLAUDE_SKILL_DIR}/**)",
            "Write",
            "Edit",
            "WebFetch",
            "WebFetch(domain:example.com)",
        ],
    )
    def test_general_grants_flagged(self, entry: str) -> None:
        """A grant that runs code, writes, or reads any file is reported.

        Args:
            entry: One ``allowed-tools`` entry.
        """
        value = f"Bash(mp help) {entry} WebFetch(domain:mixpanel.github.io)"
        found = allowed_tools_violations(SAMPLE, value)
        assert len(found) == 1
        assert entry in found[0]

    @pytest.mark.parametrize(
        "entry",
        [
            "Bash(python3 *)",
            "Bash(python *)",
            "Bash(mp *)",
            "Bash(python3:*)",
            "Bash(mp:*)",
            "Bash(mp)",
            "Bash(mp query *)",
            "Bash(mp help *)",
            "Bash(mp help:*)",
            "Bash(mp --version *)",
            "Bash(mp help  x)",
            "Bash(mp helper *)",
            "Bash(python3 -c *)",
            "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/skills/auth/scripts/auth_manager.py *)",
        ],
    )
    def test_system_grants_flagged(self, entry: str) -> None:
        """Each system Python or bare ``mp`` grant is reported.

        Args:
            entry: One ``allowed-tools`` entry.
        """
        value = f"Bash(mp help) {entry} WebFetch(domain:mixpanel.github.io)"
        found = allowed_tools_violations(SAMPLE, value)
        assert len(found) == 1
        assert entry in found[0]

    @pytest.mark.parametrize(
        "entry",
        [
            "Bash(mp help *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp  help  Workspace.query)",
        ],
    )
    def test_help_grants_with_arguments_name_the_reason(self, entry: str) -> None:
        """A grant that gives ``mp help`` arguments is reported with the reason.

        ``mp help`` accepts ``--jq``, and a jq program can print environment
        variables and read local JSON files.

        Args:
            entry: One ``allowed-tools`` entry.
        """
        value = f"Bash(mp help) {entry} WebFetch(domain:mixpanel.github.io)"
        found = allowed_tools_violations(SAMPLE, value)
        assert len(found) == 1
        assert entry in found[0]
        assert "--jq" in found[0]

    @pytest.mark.parametrize(
        "entry",
        [
            "Bash(uv run *)",
            "Bash(uv run:*)",
            "Bash(uv run python *)",
            "Bash(uv *)",
            "Bash(uv:*)",
        ],
    )
    def test_uv_grants_flagged(self, entry: str) -> None:
        """Each ``uv`` grant is reported, because ``uv run`` runs any command.

        Args:
            entry: One ``allowed-tools`` entry.
        """
        value = f"Bash(mp help) {entry} WebFetch(domain:mixpanel.github.io)"
        found = allowed_tools_violations(SAMPLE, value)
        assert len(found) == 1
        assert entry in found[0]
        assert "uv" in found[0]


class TestSystemPythonViolations:
    """``system_python_violations`` finds system ``python3`` runs in skill text."""

    @pytest.mark.parametrize(
        "line",
        [
            'python3 -c "import mixpanel_headless"',
            "Run `python3 -m mixpanel_headless help Filter`.",
            "python3 analysis.py",
            "python3 ${CLAUDE_PLUGIN_ROOT}/skills/auth/scripts/auth_manager.py status",
            "${CLAUDE_PLUGIN_DATA}/venv/bin/python3 -c 'x'",
        ],
    )
    def test_flagged(self, line: str) -> None:
        """Each system ``python3`` run is reported.

        Args:
            line: A line of skill markdown.
        """
        assert system_python_violations(SAMPLE, line)

    @pytest.mark.parametrize(
        "line",
        [
            '${CLAUDE_PLUGIN_DATA}/venv/bin/python -c "import mixpanel_headless"',
            "${CLAUDE_PLUGIN_DATA}/venv/bin/python script.py",
            "uv run python analysis.py",
            "Python 3.10 or later is required; python3 must be on PATH.",
            "python3 -m venv is the fallback that setup uses.",
        ],
    )
    def test_not_flagged(self, line: str) -> None:
        """Venv runs and plain mentions of Python are not reported.

        Args:
            line: A line of skill markdown.
        """
        assert system_python_violations(SAMPLE, line) == []


class TestInjectionViolations:
    """``injection_violations`` checks ``!`command``` lines in skill text."""

    def test_clean_injection_passes(self) -> None:
        """A venv command with only ``${CLAUDE_...}`` substitutions passes."""
        text = (
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version "
            '2>/dev/null || echo "run setup"`\n'
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help 2>/dev/null | grep -A 30 "
            '"^Workspace domains" || echo "none"`\n'
        )
        assert injection_violations(SAMPLE, text) == []

    @pytest.mark.parametrize(
        "line",
        [
            "!`$CLAUDE_PLUGIN_DATA/venv/bin/python -V`",
            "!`echo $HOME`",
            "!`echo $(date)`",
            "!`mp help 2>/dev/null | head -1`",
            "!`python3 -m mixpanel_headless --version`",
            "!`echo hi && python -V`",
        ],
    )
    def test_flagged(self, line: str) -> None:
        """A shell variable, a subshell, or a bare ``mp`` / ``python`` is reported.

        Args:
            line: A line of skill markdown with one injection.
        """
        found = injection_violations(SAMPLE, f"Intro.\n{line}\n")
        assert found
        assert found[0].startswith("sample.md:2:")

    def test_plain_bang_text_is_ignored(self) -> None:
        """An exclamation mark before ordinary code is not an injection."""
        assert injection_violations(SAMPLE, "Done!`x` is fine?\n") == []


# =============================================================================
# Untrusted-data guidance
# =============================================================================


def _skill_with_section(rules: tuple[str, ...]) -> str:
    """Build skill text whose untrusted-data section holds ``rules``.

    Args:
        rules: The lines to put in the section.

    Returns:
        Markdown with a title, the section, and a section after it.
    """
    body = "\n".join(rules)
    return f"# Skill\n\n{UNTRUSTED_DATA_HEADING}\n\n{body}\n\n## Workflow\n\nSteps.\n"


class TestIsAnalysisSkill:
    """``is_analysis_skill`` finds the reference grant of the plugin environment."""

    @pytest.mark.parametrize(
        "value",
        [
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help) Bash(mp help)",
            "Bash(mp help) Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp  help)",
        ],
    )
    def test_look_up_grant_counts(self, value: str) -> None:
        """A skill that reads the reference with the environment's ``mp`` writes analysis code.

        Args:
            value: An ``allowed-tools`` value.
        """
        assert is_analysis_skill(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "Bash(mp --version) Bash(mp help)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/python "
            "${CLAUDE_PLUGIN_ROOT}/skills/auth/scripts/auth_manager.py *)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version)",
            "Bash(${CLAUDE_PLUGIN_DATA}/venv/bin/mp help *)",
            "",
        ],
    )
    def test_other_grants_do_not_count(self, value: str) -> None:
        """A grant for one script or for the ``PATH`` fallback alone does not count.

        Args:
            value: An ``allowed-tools`` value.
        """
        assert is_analysis_skill(value) is False


class TestInjectionGrantViolations:
    """``injection_grant_violations`` accepts only pre-approved look-ups in ``!`` lines."""

    def test_look_up_lines_pass(self) -> None:
        """The version line and the help line with a filter and a fallback pass."""
        text = (
            "Installed: !`${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version 2>&1 "
            '|| echo "not set up; run /mixpanel-headless:setup"`\n'
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help 2>/dev/null | grep -A 30 "
            '"^Workspace domains" || echo "none (0.4.0 or later); run setup"`\n'
        )
        assert injection_grant_violations(SAMPLE, text) == []

    def test_redirection_sign_inside_quotes_is_text(self) -> None:
        """A ``>`` or ``<`` inside a quoted message is not a redirection."""
        text = '!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help || echo "needs version >= 0.4.0 <setup>"`\n'
        assert injection_grant_violations(SAMPLE, text) == []

    @pytest.mark.parametrize(
        "line",
        [
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/python -m mixpanel_headless --version`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp query segmentation -e Login`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp account token`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help | head -5`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version; cat notes.txt`",
            "!`ls`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help Filter`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help Filter -f json --jq env`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version -v`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help || echo unavailable > /tmp/lookup-note`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help | grep Workspace > /tmp/out`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help | grep Workspace >> /tmp/out`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help | grep -f - < /tmp/patterns`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp --version > /tmp/version`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help 2> /tmp/errors`",
            "!`${CLAUDE_PLUGIN_DATA}/venv/bin/mp help |`",
        ],
    )
    def test_other_commands_flagged(self, line: str) -> None:
        """A command that no skill pre-approves is reported, because it aborts the skill.

        Args:
            line: A line of skill markdown with one injection.
        """
        found = injection_grant_violations(SAMPLE, f"Intro.\n{line}\n")
        assert len(found) == 1
        assert "sample.md:2" in found[0]


class TestPermissionNoteViolations:
    """``permission_note_violations`` checks the sentences on permission prompts."""

    def test_full_note_passes(self) -> None:
        """Text with every sentence passes, wherever the sentences stand."""
        text = "# Skill\n\n" + " ".join(PERMISSION_NOTE_RULES) + "\n"
        assert permission_note_violations(SAMPLE, text) == []

    @pytest.mark.parametrize("missing", range(len(PERMISSION_NOTE_RULES)))
    def test_missing_sentence_flagged(self, missing: int) -> None:
        """Each sentence that is absent gives one violation that quotes it.

        Args:
            missing: Index of the sentence that the text leaves out.
        """
        kept = [r for i, r in enumerate(PERMISSION_NOTE_RULES) if i != missing]
        found = permission_note_violations(SAMPLE, " ".join(kept))
        assert len(found) == 1
        assert PERMISSION_NOTE_RULES[missing] in found[0]


class TestMarkdownSection:
    """``markdown_section`` returns the text under one heading."""

    def test_body_ends_at_the_next_heading_of_the_same_level(self) -> None:
        """The section stops before the next ``##`` heading."""
        text = "# T\n\n## A\n\none\ntwo\n\n## B\n\nthree\n"
        assert markdown_section(text, "## A") == "\none\ntwo\n"

    def test_body_ends_at_a_higher_heading(self) -> None:
        """A ``#`` heading ends a ``##`` section."""
        text = "## A\none\n# Top\ntwo\n"
        assert markdown_section(text, "## A") == "one"

    def test_deeper_headings_stay_in_the_section(self) -> None:
        """A ``###`` heading belongs to its ``##`` section."""
        text = "## A\none\n### Deep\ntwo\n## B\n"
        assert markdown_section(text, "## A") == "one\n### Deep\ntwo"

    def test_last_section_runs_to_the_end(self) -> None:
        """A section with no heading after it runs to the end of the text."""
        assert markdown_section("## A\none\ntwo\n", "## A") == "one\ntwo"

    def test_absent_heading_gives_none(self) -> None:
        """A heading that the text does not hold gives ``None``."""
        assert markdown_section("## A\none\n", "## B") is None


class TestUntrustedDataViolations:
    """``untrusted_data_violations`` needs the section and every shared rule."""

    def test_complete_section_passes(self) -> None:
        """A section with every shared rule has no violation."""
        text = _skill_with_section(UNTRUSTED_DATA_RULES)
        assert untrusted_data_violations(SAMPLE, text) == []

    def test_absent_section_is_one_violation(self) -> None:
        """A skill without the heading is reported once."""
        found = untrusted_data_violations(SAMPLE, "# Skill\n\n## Workflow\n")
        assert len(found) == 1
        assert UNTRUSTED_DATA_HEADING in found[0]

    def test_each_missing_rule_is_reported(self) -> None:
        """Each shared rule that the section lacks is one violation."""
        text = _skill_with_section(UNTRUSTED_DATA_RULES[:-2])
        found = untrusted_data_violations(SAMPLE, text)
        assert len(found) == 2
        assert UNTRUSTED_DATA_RULES[-1] in found[1]

    def test_rule_outside_the_section_does_not_count(self) -> None:
        """A rule under a different heading does not satisfy the check."""
        text = _skill_with_section(UNTRUSTED_DATA_RULES[1:])
        text += f"\n{UNTRUSTED_DATA_RULES[0]}\n"
        found = untrusted_data_violations(SAMPLE, text)
        assert len(found) == 1
        assert UNTRUSTED_DATA_RULES[0] in found[0]


class TestUntrustedReminderViolations:
    """``untrusted_reminder_violations`` needs the reminder near the top."""

    def test_reminder_near_the_top_passes(self) -> None:
        """The reminder on the third line has no violation."""
        text = f"# Topic\n\n{UNTRUSTED_DATA_REMINDER}\n\nBody.\n"
        assert untrusted_reminder_violations(SAMPLE, text) == []

    def test_absent_reminder_is_reported(self) -> None:
        """A file without the reminder is reported."""
        assert len(untrusted_reminder_violations(SAMPLE, "# Topic\n\nBody.\n")) == 1

    def test_reminder_far_from_the_top_is_reported(self) -> None:
        """The reminder below the first ten lines does not count."""
        text = "# Topic\n" + "line\n" * 10 + f"{UNTRUSTED_DATA_REMINDER}\n"
        assert len(untrusted_reminder_violations(SAMPLE, text)) == 1

    def test_reworded_reminder_is_reported(self) -> None:
        """Text that only resembles the reminder does not count."""
        text = f"# Topic\n\n{UNTRUSTED_DATA_REMINDER} Extra words.\n"
        assert len(untrusted_reminder_violations(SAMPLE, text)) == 1

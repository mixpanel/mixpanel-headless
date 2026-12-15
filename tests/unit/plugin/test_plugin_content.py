"""Repository guards for the ``mixpanel-plugin/`` content.

The plugin's skills point at the library's built-in reference (``mp help``)
instead of copying signatures. These guards keep the remaining text honest
against the installed library, and keep the skill structure inside its
budgets. Every guard is offline and reports every violation (file, line,
reason) in one assertion message.

| Guard | Fails when |
| --- | --- |
| Help queries | A help query in plugin markdown does not resolve. |
| Workspace members | A ``ws.<name>`` in a Python block is not a ``Workspace`` member. |
| Keyword arguments | A keyword argument in a ``ws.<method>(...)`` call is not a parameter. |
| Public imports | A ``mixpanel_headless`` import or ``mp.X`` names a non-public object. |
| Python parses | A ```` ```python ```` block does not parse. |
| Size budgets | A skill or reference file is over its size budget. |
| Links | A relative link is broken, crosses skills, or a reference is orphaned. |
| Frontmatter | Skill frontmatter breaks the name, length, or key rules. |
| Forbidden text | Shipped text carries removed names, plan codes, or all-caps rules. |
| Version floor | ``setup.sh`` pins a floor below the version the skills need, or shipped text names another minimum version. |
| Plugin Python environment | A skill grants or runs the system Python or a bare ``mp``, or a ``!`` line uses a shell variable. |

Scanners live in ``_content.py`` and have their own tests in
``test_content_helpers.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.unit.plugin._content import (
    PLUGIN_ROOT,
    PYTHON_LANGS,
    SKILLS_ROOT,
    UNTRUSTED_OUTPUT_NOTE,
    allowed_tools_violations,
    check_help_query,
    extract_help_queries,
    forbidden_text_violations,
    has_contents_list,
    import_violations,
    injection_grant_violations,
    injection_violations,
    is_analysis_skill,
    is_external,
    iter_links,
    markdown_blocks,
    parse_frontmatter,
    parse_version_floor,
    permission_note_violations,
    plugin_markdown_files,
    read,
    reference_files,
    rel,
    report,
    shipped_text_files,
    skill_dirs,
    system_python_violations,
    untrusted_data_violations,
    untrusted_reminder_violations,
    version_floor_violations,
    workspace_call_violations,
)

LIBRARY_FLOOR = (0, 6, 0)
"""The ``mixpanel_headless`` version that the skills need.

``mp help`` shipped in 0.3.0. Saved metrics, saved behaviors, and metric
references, which the ``mixpanelyst`` skill teaches, shipped in 0.4.0.
Business context on the v1 Platform API, which the ``mixpanelyst`` skill
also teaches, shipped in 0.6.0.
"""

ANY_SKILL_MAX_LINES = 500
"""Line budget for any ``SKILL.md``."""

SKILL_MAX_LINES = {
    "mixpanelyst": 250,
    "dashboard-expert": 250,
    "session-replay": 200,
    "setup": 120,
}
"""Tighter per-skill line budgets for ``SKILL.md``."""

REFERENCE_TOC_THRESHOLD = 100
"""A reference file longer than this needs a contents list at the top."""

DESCRIPTION_MAX_CHARS = 1024
"""Maximum length of a skill ``description``."""

PORTABLE_KEYS = frozenset(
    {"name", "description", "allowed-tools", "license", "compatibility", "metadata"}
)
"""Frontmatter keys allowed on every skill."""

EXTRA_KEYS = {
    "setup": frozenset({"disable-model-invocation"}),
    "auth": frozenset({"argument-hint"}),
}
"""Frontmatter keys allowed on one skill only."""

CAPS_EXEMPT = frozenset({SKILLS_ROOT / "auth" / "SKILL.md"})
"""Files whose security rules may use all-caps ALWAYS / NEVER / MUST."""


def _python_blocks() -> list[tuple[Path, int, str]]:
    """Collect every Python fence in shipped plugin markdown.

    Returns:
        ``(path, first_line, source)`` for each ```` ```python ```` block.
    """
    return [
        (block.path, block.line, block.text)
        for path in plugin_markdown_files()
        for block in markdown_blocks(path)
        if block.lang in PYTHON_LANGS
    ]


class TestHelpQueries:
    """Every help query in plugin markdown resolves."""

    def test_help_queries_resolve(self) -> None:
        """Each ``mp help`` / ``mp.help()`` query resolves via the reference API.

        Covers ``mp help <query>``, ``python3 -m mixpanel_headless help
        <query>``, and ``mp.help("<query>")``; ``search <term>`` needs at
        least one hit, and a ``--domain`` value must name a real domain.
        """
        violations: list[str] = []
        for path in plugin_markdown_files():
            for query in extract_help_queries(path, read(path)):
                reason = check_help_query(query.query, query.domain)
                if reason:
                    violations.append(
                        f"{rel(query.path)}:{query.line}: {reason} [{query.raw}]"
                    )
        assert not violations, report("Help queries resolve", violations)


class TestWorkspaceMembers:
    """Every ``ws.<name>`` in a Python block exists on ``Workspace``."""

    def test_workspace_members_exist(self) -> None:
        """Each ``ws.<name>`` names a real ``Workspace`` method or property."""
        violations: list[str] = []
        for path in plugin_markdown_files():
            for block in markdown_blocks(path):
                if block.lang in PYTHON_LANGS:
                    violations.extend(workspace_call_violations(block)[0])
        assert not violations, report("Workspace calls exist", violations)


class TestKeywordArguments:
    """Every keyword in a ``ws.<method>(...)`` call is a real parameter."""

    def test_keyword_arguments_exist(self) -> None:
        """Each keyword is a parameter of the method (unless it takes ``**kwargs``)."""
        violations: list[str] = []
        for path in plugin_markdown_files():
            for block in markdown_blocks(path):
                if block.lang in PYTHON_LANGS:
                    violations.extend(workspace_call_violations(block)[1])
        assert not violations, report("Keyword arguments exist", violations)


class TestPublicImports:
    """Python blocks use only public ``mixpanel_headless`` names."""

    def test_imports_are_public(self) -> None:
        """Each import and ``mp.X`` access names a public object."""
        violations: list[str] = []
        for path in plugin_markdown_files():
            for block in markdown_blocks(path):
                if block.lang in PYTHON_LANGS:
                    violations.extend(import_violations(block))
        assert not violations, report("Imports exist", violations)


class TestPythonParses:
    """Every Python block parses."""

    def test_python_blocks_parse(self) -> None:
        """Each ```` ```python ```` block parses with ``ast.parse``."""
        violations: list[str] = []
        for path, line, source in _python_blocks():
            try:
                ast.parse(source)
            except SyntaxError as exc:
                where = line + (exc.lineno or 1) - 1
                violations.append(
                    f"{rel(path)}:{where}: does not parse ({exc.msg}); "
                    "use ```text for pseudo-code"
                )
        assert not violations, report("Python blocks parse", violations)


class TestSizeBudgets:
    """Skill entry files and reference files stay inside their budgets."""

    def test_skill_line_budgets(self) -> None:
        """Each ``SKILL.md`` fits the general and per-skill line budgets."""
        violations: list[str] = []
        for skill in skill_dirs():
            entry = skill / "SKILL.md"
            if not entry.is_file():
                continue
            lines = len(read(entry).splitlines())
            budget = min(ANY_SKILL_MAX_LINES, SKILL_MAX_LINES.get(skill.name, 10**9))
            if lines > budget:
                violations.append(f"{rel(entry)}:1: {lines} lines > budget {budget}")
        assert not violations, report("Skill size budgets", violations)

    def test_long_references_have_contents(self) -> None:
        """A reference file over 100 lines starts with a contents list."""
        violations: list[str] = []
        for skill in skill_dirs():
            for ref in reference_files(skill):
                text = read(ref)
                lines = len(text.splitlines())
                if lines > REFERENCE_TOC_THRESHOLD and not has_contents_list(text):
                    violations.append(
                        f"{rel(ref)}:1: {lines} lines and no contents list at the top"
                    )
        assert not violations, report("Reference contents lists", violations)


class TestLinks:
    """Links resolve, stay inside their skill, and references stay one deep."""

    def test_relative_links_resolve(self) -> None:
        """Each relative link resolves inside the plugin and inside its own skill."""
        violations: list[str] = []
        for path in plugin_markdown_files():
            skill = _skill_of(path)
            for line, target in iter_links(path, read(path)):
                if is_external(target):
                    continue
                where = f"{rel(path)}:{line}"
                target_path = target.split("#", 1)[0]
                if target_path.startswith("/"):
                    violations.append(f"{where}: absolute link {target!r}")
                    continue
                resolved = (path.parent / target_path).resolve()
                if not resolved.exists():
                    violations.append(f"{where}: broken link {target!r}")
                elif not resolved.is_relative_to(PLUGIN_ROOT.resolve()):
                    violations.append(f"{where}: link leaves the plugin {target!r}")
                elif skill is not None and _skill_of(resolved) not in {None, skill}:
                    violations.append(f"{where}: link into another skill {target!r}")
        assert not violations, report("Relative links", violations)

    def test_references_are_linked_from_skill(self) -> None:
        """Each reference file is named by its skill's ``SKILL.md``.

        A markdown link or a ``references/<file>`` mention (for example in a
        reading-guide table) both count.
        """
        violations: list[str] = []
        for skill in skill_dirs():
            entry = skill / "SKILL.md"
            text = read(entry) if entry.is_file() else ""
            for ref in reference_files(skill):
                name = ref.relative_to(skill).as_posix()
                if name not in text:
                    violations.append(f"{rel(ref)}:1: not referenced from {rel(entry)}")
        assert not violations, report("Orphan references", violations)

    def test_references_do_not_link_references(self) -> None:
        """A reference file does not link to or name another reference file."""
        violations: list[str] = []
        for skill in skill_dirs():
            for ref in reference_files(skill):
                text = read(ref)
                for line, target in iter_links(ref, text):
                    if is_external(target):
                        continue
                    resolved = (ref.parent / target.split("#", 1)[0]).resolve()
                    if resolved != ref.resolve() and "references" in resolved.parts:
                        violations.append(
                            f"{rel(ref)}:{line}: links another reference {target!r}"
                        )
                for number, content in enumerate(text.splitlines(), start=1):
                    for other in reference_files(skill):
                        mention = f"references/{other.name}"
                        if other != ref and mention in content:
                            violations.append(
                                f"{rel(ref)}:{number}: names another reference "
                                f"{mention!r}"
                            )
        assert not violations, report("One-level references", violations)


def _skill_of(path: Path) -> str | None:
    """Return the skill directory name that holds a path.

    Args:
        path: Any path.

    Returns:
        The skill name for paths under ``mixpanel-plugin/skills/<name>/``,
        else ``None``.
    """
    try:
        parts = path.resolve().relative_to(SKILLS_ROOT.resolve()).parts
    except ValueError:
        return None
    return parts[0] if len(parts) > 1 else None


class TestFrontmatter:
    """Skill frontmatter follows the name, length, and key rules."""

    def test_frontmatter(self) -> None:
        """Each skill has frontmatter with a matching name, a short description, allowed keys."""
        violations: list[str] = []
        for skill in skill_dirs():
            entry = skill / "SKILL.md"
            where = f"{rel(entry)}:1"
            if not entry.is_file():
                violations.append(f"{where}: skill directory has no SKILL.md")
                continue
            meta = parse_frontmatter(read(entry))
            if meta is None:
                violations.append(f"{where}: no frontmatter")
                continue
            if meta.get("name") != skill.name:
                violations.append(
                    f"{where}: name {meta.get('name')!r} != directory {skill.name!r}"
                )
            description = meta.get("description", "")
            if not description:
                violations.append(f"{where}: no description")
            elif len(description) > DESCRIPTION_MAX_CHARS:
                violations.append(
                    f"{where}: description is {len(description)} chars "
                    f"> {DESCRIPTION_MAX_CHARS}"
                )
            allowed = PORTABLE_KEYS | EXTRA_KEYS.get(skill.name, frozenset())
            for key in sorted(set(meta) - allowed):
                violations.append(f"{where}: key {key!r} is not allowed here")
        assert not violations, report("Frontmatter", violations)


class TestForbiddenText:
    """Shipped text carries no removed names, plan codes, or shouting."""

    def test_no_forbidden_text(self) -> None:
        """No ``help.py``, ``ai-plugins``, plan codes, or all-caps rule words.

        The all-caps check applies to markdown only, and not to the ``auth``
        skill, whose security rules are the one place firm rules stay.
        """
        violations: list[str] = []
        for path in shipped_text_files():
            caps_allowed = path.suffix != ".md" or path in CAPS_EXEMPT
            violations.extend(
                forbidden_text_violations(path, read(path), caps_allowed=caps_allowed)
            )
        assert not violations, report("Forbidden text", violations)


class TestVersionFloor:
    """``setup.sh`` installs the library version that the skills need."""

    def test_setup_floor(self) -> None:
        """The ``mixpanel-headless>=`` floor in ``setup.sh`` is at least 0.6.0."""
        script = SKILLS_ROOT / "setup" / "scripts" / "setup.sh"
        floor = parse_version_floor(read(script))
        expected = ".".join(map(str, LIBRARY_FLOOR))
        assert floor is not None, (
            f"Version floor: {rel(script)} does not pin mixpanel-headless>={expected}"
        )
        assert floor >= LIBRARY_FLOOR, (
            f"Version floor: {rel(script)} pins "
            f">={'.'.join(map(str, floor))}, needs >={expected}"
        )

    def test_version_mentions_match_setup_floor(self) -> None:
        """Every minimum-version phrase in shipped text names the setup floor.

        Phrases such as "0.4.0 or later", "older than 0.4.0", and "the 0.4.0
        floor" tell users and agents which library the skills need, so they
        must agree with the pin in ``setup.sh``.
        """
        floor = parse_version_floor(
            read(SKILLS_ROOT / "setup" / "scripts" / "setup.sh")
        )
        assert floor is not None
        violations: list[str] = []
        for path in shipped_text_files():
            violations.extend(version_floor_violations(path, read(path), floor))
        assert not violations, report("Version mentions", violations)


def _skill_markdown() -> list[Path]:
    """List every markdown file under ``mixpanel-plugin/skills/``.

    Returns:
        Sorted ``SKILL.md`` and reference paths. The README and ``docs/``
        are out of scope for the plugin-environment checks.
    """
    return sorted(SKILLS_ROOT.rglob("*.md"))


class TestPluginPythonEnvironment:
    """Skills run code only through the plugin-owned venv.

    The venv lives at ``${CLAUDE_PLUGIN_DATA}/venv``. A grant or a command for
    the system Python or a bare ``mp`` either fails the permission check or
    runs outside the environment that setup built.
    """

    def test_allowed_tools_grant_only_look_ups_and_own_scripts(self) -> None:
        """Each ``allowed-tools`` entry is a read-only look-up or the skill's own script.

        No skill pre-approves an interpreter, a general ``mp`` command, ``uv``,
        a file write, or a read of any file. Mixpanel data can hold an
        instruction, so the user approves each command that runs code,
        changes a Mixpanel object, or writes a file.
        """
        violations: list[str] = []
        for skill in skill_dirs():
            entry = skill / "SKILL.md"
            meta = parse_frontmatter(read(entry)) if entry.is_file() else None
            if meta and "allowed-tools" in meta:
                violations.extend(
                    allowed_tools_violations(entry, meta["allowed-tools"])
                )
        assert not violations, report("Pre-approved tools", violations)

    def test_skill_text_does_not_run_system_python(self) -> None:
        """No skill markdown runs ``python3 -c``, ``python3 -m mixpanel_headless``, or ``python3 <file>.py``.

        ``setup.sh`` is a script, not skill markdown, so it may bootstrap
        the venv with the system ``python3``.
        """
        violations: list[str] = []
        for path in _skill_markdown():
            violations.extend(system_python_violations(path, read(path)))
        assert not violations, report("System Python runs", violations)

    def test_injection_lines_use_only_claude_substitutions(self) -> None:
        """Each ``!`command``` line uses no ``$`` except ``${CLAUDE_...}`` and no bare ``mp`` / ``python``."""
        violations: list[str] = []
        for path in _skill_markdown():
            violations.extend(injection_violations(path, read(path)))
        assert not violations, report("Shell injection lines", violations)

    def test_injection_lines_run_only_pre_approved_look_ups(self) -> None:
        """Each ``!`command``` line runs only look-ups that the skills pre-approve.

        Claude Code checks a ``!`` line against the grants of the skill, and a
        denied line aborts the whole skill.
        """
        violations: list[str] = []
        for path in _skill_markdown():
            violations.extend(injection_grant_violations(path, read(path)))
        assert not violations, report("Shell injection grants", violations)


def _analysis_skills() -> list[Path]:
    """List the analysis skills.

    Returns:
        The directories of the skills that look up the API with the plugin
        environment's ``mp help``. These skills read Mixpanel data and write
        analysis code for it.
    """
    found: list[Path] = []
    for skill in skill_dirs():
        entry = skill / "SKILL.md"
        meta = parse_frontmatter(read(entry)) if entry.is_file() else None
        if meta and is_analysis_skill(meta.get("allowed-tools", "")):
            found.append(skill)
    return found


class TestUntrustedDataGuidance:
    """Each place that shows Mixpanel text says that the text is data.

    Mixpanel returns text that other people write: event and property
    values, replay page text, dashboard cards. A skill that reads it tells
    the model not to follow it.
    """

    def test_scan_finds_the_analysis_skills(self) -> None:
        """The scan finds the three analysis skills."""
        names = {skill.name for skill in _analysis_skills()}
        assert {"mixpanelyst", "session-replay", "dashboard-expert"} <= names

    def test_analysis_skills_carry_the_section(self) -> None:
        """Each analysis skill has the untrusted-data section with every shared rule."""
        violations: list[str] = []
        for skill in _analysis_skills():
            entry = skill / "SKILL.md"
            violations.extend(untrusted_data_violations(entry, read(entry)))
        assert not violations, report("Untrusted-data section", violations)

    def test_their_references_carry_the_reminder(self) -> None:
        """Each reference file of an analysis skill points back at the section."""
        violations: list[str] = []
        for skill in _analysis_skills():
            for ref in reference_files(skill):
                violations.extend(untrusted_reminder_violations(ref, read(ref)))
        assert not violations, report("Untrusted-data reminder", violations)

    def test_other_skills_mark_the_text_they_show_as_data(self) -> None:
        """A skill that is not an analysis skill still says not to follow shown text."""
        analysis = set(_analysis_skills())
        violations: list[str] = []
        for skill in skill_dirs():
            entry = skill / "SKILL.md"
            if skill in analysis or not entry.is_file():
                continue
            if UNTRUSTED_OUTPUT_NOTE not in read(entry):
                violations.append(
                    f"{rel(entry)}:1: no sentence that starts {UNTRUSTED_OUTPUT_NOTE!r}"
                )
        assert not violations, report("Untrusted output note", violations)


class TestPermissionNote:
    """Each analysis skill tells the model which commands the user approves.

    The skills pre-approve only look-ups. The model must know that analysis
    code can prompt, and that it must not try another way after a denial.
    """

    def test_analysis_skills_say_which_commands_need_approval(self) -> None:
        """Each analysis skill says what is pre-approved and what a denial means."""
        violations: list[str] = []
        for skill in _analysis_skills():
            entry = skill / "SKILL.md"
            violations.extend(permission_note_violations(entry, read(entry)))
        assert not violations, report("Permission note", violations)

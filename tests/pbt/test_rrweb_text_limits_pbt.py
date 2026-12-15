"""Property-based tests for the analyzer's limits on recording-supplied text.

Random DOM recordings (tag names, labels, selectors, page URLs, and
selection ranges of any length) check these invariants:

- A selected text equals a plain slice of the stored node text when the
  range is within the cap. A longer range gives its first characters and
  an ellipsis.
- A Selection event reads only its first ranges, and its description never
  exceeds a fixed bound.
- No node description exceeds the description cap, whatever the tag names,
  the attribute values, the text, and the depth of the unlabeled ancestors.
- No action carries more ``data-*`` selectors than the count cap, and no
  selector name or value exceeds the label cap.
- No action carries a page URL that exceeds the URL cap, typed text that
  exceeds the label cap, or a console message that exceeds the message cap.
"""

from __future__ import annotations

from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from mixpanel_headless._internal.replays.rrweb_analyzer import (
    MAX_DESCRIPTION_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_MESSAGE_LENGTH,
    MAX_SELECTION_RANGES,
    MAX_SELECTION_TEXT,
    MAX_SELECTOR_ATTRS,
    MAX_URL_LENGTH,
    DOMTracker,
    RrwebAnalyzer,
)

# =============================================================================
# Strategies
# =============================================================================

_ELEMENT = 10
"""The id of the element under test."""

_TEXT_NODE = 11
"""The id of the text child of the element."""

_SPAN = 12
"""The id of a child with no label, which falls back to its ancestor."""

_CHAIN_START = 100
"""The id of the first node of the chain of unlabeled nested elements."""

_texts = st.one_of(
    st.text(max_size=40),
    st.tuples(st.text(min_size=1, max_size=8), st.integers(0, 120)).map(
        lambda pair: pair[0] * pair[1]
    ),
)
"""Recording text: short values, and repeated chunks far over the caps."""

_values = st.one_of(
    _texts,
    _texts,
    st.integers(),
    st.booleans(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.lists(st.integers(), max_size=120),
)
"""Attribute values: mostly strings, sometimes another JSON type."""

_attribute_names = st.one_of(
    st.sampled_from([*DOMTracker.DESCRIPTIVE_ATTRS, "class", "data-testid"]),
    _texts.map(lambda name: "data-" + name),
)
"""Attribute names: the descriptive ones, and ``data-*`` names of any length."""

_attributes = st.dictionaries(_attribute_names, _values, max_size=40)
"""One attribute map, with up to 40 entries."""

_tags = st.one_of(st.sampled_from(["button", "a", "input", "div"]), _texts)
"""Tag names: real tags, and names of any length."""

_offsets = st.one_of(st.none(), st.integers(min_value=-700, max_value=700))
"""Selection offsets: an open end, or an index on either side of the text."""

_SELECTION_BOUND = (
    len("Selected ``")
    + MAX_SELECTION_RANGES * (MAX_SELECTION_TEXT + 1)
    + MAX_SELECTION_RANGES * len(" ... ")
    + 1
)
"""Upper bound of a selection description: the capped texts and the mark."""


def _snapshot(
    tag: str,
    attributes: dict[str, Any],
    text: str,
    chain_tags: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a FullSnapshot with one element, its text child, and a span.

    Args:
        tag: The tag name of the element.
        attributes: The raw attribute map of the element.
        text: The content of the text child.
        chain_tags: The tag names of a chain of unlabeled elements, each
            the only child of the one before. The first is a child of the
            span, and the ids count up from :data:`_CHAIN_START`.

    Returns:
        The rrweb FullSnapshot event dict.
    """
    chain: list[dict[str, Any]] = []
    for offset, chain_tag in reversed(list(enumerate(chain_tags))):
        chain = [
            {
                "id": _CHAIN_START + offset,
                "type": 2,
                "tagName": chain_tag,
                "attributes": {},
                "childNodes": chain,
            }
        ]
    element = {
        "id": _ELEMENT,
        "type": 2,
        "tagName": tag,
        "attributes": attributes,
        "childNodes": [
            {"id": _TEXT_NODE, "type": 3, "textContent": text},
            {
                "id": _SPAN,
                "type": 2,
                "tagName": "span",
                "attributes": {},
                "childNodes": chain,
            },
        ],
    }
    root = {"id": 1, "type": 0, "childNodes": [element]}
    return {"type": 2, "timestamp": 1500, "data": {"node": root}}


def _expected_selection(stored: str, start: int | None, end: int | None) -> str:
    """Model one selected text from a plain slice of the stored text.

    Args:
        stored: The node text as the tracker stores it.
        start: The start offset of the range.
        end: The end offset of the range.

    Returns:
        The text that the description must show for the range, or ``""``.
    """
    whole = stored[start:end]
    if len(whole) <= MAX_SELECTION_TEXT:
        return whole.strip()
    head = whole[:MAX_SELECTION_TEXT].strip()
    return head + "…" if head else ""


# =============================================================================
# Properties
# =============================================================================


@given(
    text=_texts,
    ranges=st.lists(st.tuples(_offsets, _offsets), min_size=1, max_size=25),
)
@settings(deadline=None)
def test_selection_matches_the_slice_model(
    text: str, ranges: list[tuple[int | None, int | None]]
) -> None:
    """A Selection event shows the capped slice of each of its first ranges."""
    selection = {
        "type": 3,
        "timestamp": 3000,
        "data": {
            "source": 14,
            "ranges": [
                {
                    "start": _TEXT_NODE,
                    "end": _TEXT_NODE,
                    "startOffset": start,
                    "endOffset": end,
                }
                for start, end in ranges
            ],
        },
    }
    result = RrwebAnalyzer().analyze([_snapshot("p", {}, text), selection])
    (select,) = [a for a in result.actions if a.action == "select"]

    stored = DOMTracker._sanitize_value(text)
    pieces: list[str] = []
    if stored:
        for start, end in ranges[:MAX_SELECTION_RANGES]:
            piece = _expected_selection(stored, start, end)
            if piece:
                pieces.append(piece)
    if pieces and len(ranges) > MAX_SELECTION_RANGES:
        pieces.append("…")
    expected = f"Selected '{' ... '.join(pieces)}'" if pieces else "Selected text"

    assert select.description == expected
    assert select.metadata == {"range_count": len(ranges)}
    assert len(select.description) <= _SELECTION_BOUND


@given(
    href=_texts,
    tag=_tags,
    attributes=_attributes,
    text=_texts,
    chain_tags=st.lists(_tags, max_size=12).map(tuple),
    changed_attributes=_attributes,
    changed_text=_values,
    typed=_values,
    messages=st.lists(_texts, min_size=1, max_size=4),
)
@settings(deadline=None)
def test_actions_carry_bounded_recording_text(
    href: str,
    tag: str,
    attributes: dict[str, Any],
    text: str,
    chain_tags: tuple[str, ...],
    changed_attributes: dict[str, Any],
    changed_text: Any,
    typed: Any,
    messages: list[str],
) -> None:
    """Descriptions, selectors, URLs, typed text, and messages stay capped."""
    targets = (
        _ELEMENT,
        _TEXT_NODE,
        _SPAN,
        *(_CHAIN_START + offset for offset in range(len(chain_tags))),
    )
    events: list[dict[str, Any]] = [
        {"type": 4, "timestamp": 1000, "data": {"href": "https://e.com/" + href}},
        _snapshot(tag, attributes, text, chain_tags),
    ]
    # Click from the outside in, so each ancestor fallback finds its parent's
    # description in the cache and chains onto it.
    events.extend(
        {
            "type": 3,
            "timestamp": 2000 + index,
            "data": {"source": 2, "type": 2, "id": node_id},
        }
        for index, node_id in enumerate(targets)
    )
    events.append(
        {
            "type": 3,
            "timestamp": 3000,
            "data": {
                "source": 0,
                "attributes": [{"id": _ELEMENT, "attributes": changed_attributes}],
                "texts": [{"id": _TEXT_NODE, "value": changed_text}],
            },
        }
    )
    events.extend(
        {
            "type": 3,
            "timestamp": 4000 + index,
            "data": {"source": 2, "type": 2, "id": node_id},
        }
        for index, node_id in enumerate(targets)
    )
    events.append(
        {
            "type": 3,
            "timestamp": 6000,
            "data": {"source": 5, "id": _ELEMENT, "text": typed},
        }
    )
    events.append(
        {
            "type": 6,
            "timestamp": 7000,
            "data": {
                "plugin": "rrweb/console@1",
                "payload": {"level": "error", "payload": messages},
            },
        }
    )

    result = RrwebAnalyzer().analyze(events)
    clicks = [a for a in result.actions if a.action == "click"]
    assert len(clicks) == 2 * len(targets)

    for action in result.actions:
        assert action.url is not None
        assert len(action.url) <= MAX_URL_LENGTH + 1
        selectors = {
            name: value
            for name, value in action.metadata.items()
            if name.startswith("data-")
        }
        assert len(selectors) <= MAX_SELECTOR_ATTRS
        for name, value in selectors.items():
            assert len(name) <= MAX_LABEL_LENGTH
            assert len(value) <= MAX_LABEL_LENGTH + 1
        if action.action == "click":
            assert len(action.target_desc) <= MAX_DESCRIPTION_LENGTH + 1
            assert action.description == f"Clicked {action.target_desc}"
        elif action.action == "input":
            assert len(action.target_desc) <= MAX_DESCRIPTION_LENGTH + 1
            fixed = len("Entered '' in ")
            longest = fixed + MAX_LABEL_LENGTH + 1 + len(action.target_desc)
            assert len(action.description) <= longest
        elif action.action == "console_error":
            assert len(action.target_desc) <= MAX_MESSAGE_LENGTH + 1
            assert action.description == f"Console error: {action.target_desc}"

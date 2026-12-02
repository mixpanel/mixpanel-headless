"""Tests for null show-clause types on the Workspace save paths.

The Query API refuses ``params.sections.show[i].type: null`` on a clause it
reads as a behavior clause, and on a formula operand. ``create_bookmark``,
``update_bookmark``, ``bulk_update_bookmarks``, ``create_report_link``,
``create_dashboard`` and ``update_dashboard`` therefore send ``"metric"``
instead. They do not change the caller's input or any other null.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from mixpanel_headless import Workspace
from mixpanel_headless._internal.api_client import MixpanelAPIClient
from mixpanel_headless._internal.auth.account import ServiceAccount
from mixpanel_headless._internal.auth.session import Project, Session
from mixpanel_headless.types import (
    BulkUpdateBookmarkEntry,
    CreateBookmarkParams,
    CreateDashboardParams,
    DashboardRow,
    DashboardRowContent,
    UpdateBookmarkParams,
    UpdateDashboardParams,
)

_SESSION = Session(
    account=ServiceAccount(
        name="test_account",
        region="us",
        username="test_user",
        secret=SecretStr("test_secret"),
        default_project="12345",
    ),
    project=Project(id="12345"),
)

_BOOKMARK_RESPONSE: dict[str, Any] = {
    "id": 1,
    "name": "Signup funnel",
    "type": "funnels",
    "params": {},
}

_DASHBOARD_RESPONSE: dict[str, Any] = {"id": 7, "title": "Board"}


def _funnel_show_clause() -> dict[str, Any]:
    """Return a funnel show clause as the UI writes it, with ``type: null``.

    The shape follows the web app's funnel metric show clause, with the
    UI-only keys and nested nulls of a report saved from raw params.

    Returns:
        A behavior show clause whose ``type`` is ``None``.
    """
    return {
        "type": None,
        "hasUnsavedChanges": False,
        "isHidden": False,
        "isExpanded": False,
        "behavior": {
            "type": "funnel",
            "resourceType": "events",
            "dataGroupId": None,
            "behaviors": [
                {
                    "type": "event",
                    "name": "Signup",
                    "filtersDeterminer": "all",
                    "filters": [
                        {
                            "resourceType": "events",
                            "propertyName": "plan",
                            "propertyType": "string",
                            "propertyObjectKey": None,
                            "filterType": "string",
                            "filterOperator": "equals",
                            "filterValue": ["pro"],
                            "search": "",
                        }
                    ],
                },
                {"type": "event", "name": "Purchase", "filters": []},
            ],
            "conversionWindowDuration": 7,
            "conversionWindowUnit": "day",
        },
        "measurement": {
            "stepIndex": 1,
            "math": "conversion_rate_unique",
            "perUserAggregation": None,
            "rolling": None,
            "cumulative": False,
            "segmentMethod": "all",
            "dataGroupId": None,
            "property": None,
        },
    }


def _funnel_params(show: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return funnel bookmark params wrapping the given show clauses.

    Args:
        show: Show clauses; defaults to the single null-type funnel clause.

    Returns:
        A ``params`` dict with ``sections.show`` and a ``time`` section.
    """
    return {
        "sections": {
            "show": [_funnel_show_clause()] if show is None else show,
            "time": [
                {
                    "dateRangeType": "in the last",
                    "unit": "day",
                    "window": {"unit": "day", "value": 30},
                    "rolling": None,
                }
            ],
            "filter": [],
            "group": [],
        },
        "displayOptions": {"chartType": "funnel-steps"},
    }


def _formula_show_clause() -> dict[str, Any]:
    """Return a formula show clause with ``type: null``.

    Returns:
        A formula clause (identified by its ``formula`` key).
    """
    return {"type": None, "formula": "A / B", "definition": "A / B", "name": "ratio"}


def _saved_metric_show_clause() -> dict[str, Any]:
    """Return a saved-metric reference show clause with ``type: null``.

    Returns:
        A clause with an ``id`` and no ``behavior`` block.
    """
    return {"type": None, "id": 42, "name": "Saved metric", "measurement": {}}


@pytest.fixture
def mock_api_client() -> MagicMock:
    """Create a spec'd mock API client that echoes valid responses."""
    client = MagicMock(spec=MixpanelAPIClient)
    client.close = MagicMock()
    client.create_bookmark.return_value = _BOOKMARK_RESPONSE
    client.update_bookmark.return_value = _BOOKMARK_RESPONSE
    client.create_dashboard.return_value = _DASHBOARD_RESPONSE
    client.update_dashboard.return_value = _DASHBOARD_RESPONSE
    client.resolve_workspace_id.return_value = 99
    client.create_bookmark_url.side_effect = lambda body: {
        **body,
        "project_id": 12345,
        "created_at": "2026-09-02T10:00:00",
    }
    return client


@pytest.fixture
def ws(mock_api_client: MagicMock) -> Iterator[Workspace]:
    """A Workspace bound to the mocked API client."""
    workspace = Workspace(session=_SESSION, _api_client=mock_api_client)
    workspace.add_report_to_dashboard = MagicMock()  # type: ignore[method-assign]
    yield workspace
    workspace.close()


def _sent_show(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Return ``params.sections.show`` from a request body's params.

    Args:
        params: The ``params`` value that was sent to the API.

    Returns:
        The list of show clauses.
    """
    show: list[dict[str, Any]] = params["sections"]["show"]
    return show


class TestCreateBookmark:
    """create_bookmark normalises null behavior show types."""

    def test_null_type_becomes_metric(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """A null behavior-clause type is sent as ``"metric"``."""
        ws.create_bookmark(
            CreateBookmarkParams(
                name="Signup funnel",
                bookmark_type="funnels",
                params=_funnel_params(),
                dashboard_id=7,
            )
        )
        body = mock_api_client.create_bookmark.call_args.args[0]
        assert _sent_show(body["params"])[0]["type"] == "metric"

    def test_other_nulls_are_preserved(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """Nulls other than the show-clause type survive."""
        ws.create_bookmark(
            CreateBookmarkParams(
                name="Signup funnel",
                bookmark_type="funnels",
                params=_funnel_params(),
                dashboard_id=7,
            )
        )
        sent = mock_api_client.create_bookmark.call_args.args[0]["params"]
        clause = _sent_show(sent)[0]
        assert clause["measurement"]["dataGroupId"] is None
        assert clause["measurement"]["rolling"] is None
        assert clause["measurement"]["perUserAggregation"] is None
        assert (
            clause["behavior"]["behaviors"][0]["filters"][0]["propertyObjectKey"]
            is None
        )
        assert sent["sections"]["time"][0]["rolling"] is None

    def test_caller_params_not_mutated(self, ws: Workspace) -> None:
        """The caller's params model and dict keep their null type."""
        raw_params = _funnel_params()
        original = copy.deepcopy(raw_params)
        create_params = CreateBookmarkParams(
            name="Signup funnel",
            bookmark_type="funnels",
            params=raw_params,
            dashboard_id=7,
        )
        ws.create_bookmark(create_params)
        assert raw_params == original
        assert _sent_show(create_params.params)[0]["type"] is None


class TestUpdateBookmark:
    """update_bookmark normalises null behavior show types."""

    def test_null_type_becomes_metric_and_input_untouched(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """The request carries ``"metric"``; the caller's params are unchanged."""
        raw_params = _funnel_params()
        original = copy.deepcopy(raw_params)
        ws.update_bookmark(5, UpdateBookmarkParams(params=raw_params))
        body = mock_api_client.update_bookmark.call_args.args[1]
        clause = _sent_show(body["params"])[0]
        assert clause["type"] == "metric"
        assert clause["measurement"]["dataGroupId"] is None
        assert raw_params == original

    def test_name_only_update_has_no_params(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """An update without params sends none."""
        ws.update_bookmark(5, UpdateBookmarkParams(name="Renamed"))
        assert mock_api_client.update_bookmark.call_args.args[1] == {"name": "Renamed"}


class TestBulkUpdateBookmarks:
    """bulk_update_bookmarks normalises null behavior show types."""

    def test_null_type_becomes_metric_and_input_untouched(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """Entries with params are normalised; entries without are unchanged."""
        raw_params = _funnel_params()
        original = copy.deepcopy(raw_params)
        ws.bulk_update_bookmarks(
            [
                BulkUpdateBookmarkEntry(id=1, params=raw_params),
                BulkUpdateBookmarkEntry(id=2, name="Renamed"),
            ]
        )
        sent = mock_api_client.bulk_update_bookmarks.call_args.args[0]
        clause = _sent_show(sent[0]["params"])[0]
        assert clause["type"] == "metric"
        assert clause["measurement"]["dataGroupId"] is None
        assert sent[1] == {"id": 2, "name": "Renamed"}
        assert raw_params == original


class TestCreateReportLink:
    """create_report_link normalises null behavior show types."""

    def test_null_type_becomes_metric_and_input_untouched(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """The posted params carry ``"metric"``; the caller's dict is unchanged."""
        raw_params = _funnel_params()
        original = copy.deepcopy(raw_params)
        ws.create_report_link(raw_params, report_type="funnels")
        body = mock_api_client.create_bookmark_url.call_args.args[0]
        clause = _sent_show(body["params"])[0]
        assert clause["type"] == "metric"
        assert clause["measurement"]["dataGroupId"] is None
        assert raw_params == original


class TestFormulaAndSavedMetricClauses:
    """Formula clauses keep their null type; saved-metric references get 'metric'.

    The Query API accepts a null type on a formula clause. It reads a
    saved-metric reference (``id`` and no ``behavior``) as a behavior
    clause, so a null type there fails the same way.
    """

    @staticmethod
    def _show() -> list[dict[str, Any]]:
        """Return a formula, a saved-metric reference and a funnel clause.

        Returns:
            Three show clauses, each with ``type: null``.
        """
        return [
            _formula_show_clause(),
            _saved_metric_show_clause(),
            _funnel_show_clause(),
        ]

    @staticmethod
    def _assert_fixed(show: list[dict[str, Any]]) -> None:
        """Assert the formula clause is untouched and the other two are fixed.

        Args:
            show: The show clauses that were sent.
        """
        assert show[0] == _formula_show_clause()
        assert show[1] == {**_saved_metric_show_clause(), "type": "metric"}
        assert show[2]["type"] == "metric"

    def test_create_bookmark(self, ws: Workspace, mock_api_client: MagicMock) -> None:
        """create_bookmark fixes only the non-formula clauses."""
        ws.create_bookmark(
            CreateBookmarkParams(
                name="Mixed",
                bookmark_type="insights",
                params=_funnel_params(self._show()),
                dashboard_id=7,
            )
        )
        sent = mock_api_client.create_bookmark.call_args.args[0]["params"]
        self._assert_fixed(_sent_show(sent))

    def test_update_bookmark(self, ws: Workspace, mock_api_client: MagicMock) -> None:
        """update_bookmark fixes only the non-formula clauses."""
        ws.update_bookmark(5, UpdateBookmarkParams(params=_funnel_params(self._show())))
        body = mock_api_client.update_bookmark.call_args.args[1]
        self._assert_fixed(_sent_show(body["params"]))

    def test_bulk_update_bookmarks(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """bulk_update_bookmarks fixes only the non-formula clauses."""
        ws.bulk_update_bookmarks(
            [BulkUpdateBookmarkEntry(id=1, params=_funnel_params(self._show()))]
        )
        sent = mock_api_client.bulk_update_bookmarks.call_args.args[0]
        self._assert_fixed(_sent_show(sent[0]["params"]))

    def test_create_report_link(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """create_report_link fixes only the non-formula clauses."""
        ws.create_report_link(
            _funnel_params(self._show()),
            report_type="insights",
            validate=False,
        )
        body = mock_api_client.create_bookmark_url.call_args.args[0]
        self._assert_fixed(_sent_show(body["params"]))


def _report_content(params: Any) -> DashboardRowContent:
    """Return a dashboard report content item with inline bookmark params.

    Args:
        params: The inline bookmark params, as a dict or a JSON string.

    Returns:
        A ``report`` content item.
    """
    return DashboardRowContent(
        content_type="report",
        content_params={
            "bookmark": {"name": "Signup funnel", "type": "funnels", "params": params}
        },
    )


class TestCreateDashboard:
    """create_dashboard fixes null show types in inline report params."""

    def test_json_string_and_dict_params_are_fixed(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """Both inline forms get 'metric'; text cards and the input are unchanged."""
        raw_params = _funnel_params()
        original = copy.deepcopy(raw_params)
        text = DashboardRowContent(
            content_type="text", content_params={"markdown": "<h2>Hi</h2>"}
        )
        ws.create_dashboard(
            CreateDashboardParams(
                title="Board",
                rows=[
                    DashboardRow(contents=[text]),
                    DashboardRow(
                        contents=[
                            _report_content(json.dumps(raw_params)),
                            _report_content(raw_params),
                        ]
                    ),
                ],
            )
        )
        body = mock_api_client.create_dashboard.call_args.args[0]
        assert body["rows"][0]["contents"] == [text.model_dump(exclude_none=True)]
        string_item, dict_item = body["rows"][1]["contents"]
        string_params = json.loads(string_item["content_params"]["bookmark"]["params"])
        dict_params = dict_item["content_params"]["bookmark"]["params"]
        for sent in (string_params, dict_params):
            clause = _sent_show(sent)[0]
            assert clause["type"] == "metric"
            assert clause["measurement"]["dataGroupId"] is None
        assert raw_params == original

    def test_dashboard_without_rows(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """A dashboard with no rows is sent as before."""
        ws.create_dashboard(CreateDashboardParams(title="Board"))
        assert mock_api_client.create_dashboard.call_args.args[0] == {"title": "Board"}


class TestUpdateDashboard:
    """update_dashboard fixes null show types in new inline report content."""

    def test_new_report_content_is_fixed(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """A 'create' content action with inline params gets 'metric'."""
        raw_params = _funnel_params()
        ws.update_dashboard(
            7,
            UpdateDashboardParams(
                content={
                    "action": "create",
                    **_report_content(json.dumps(raw_params)).model_dump(),
                }
            ),
        )
        content = mock_api_client.update_dashboard.call_args.args[1]["content"]
        assert content["action"] == "create"
        sent = json.loads(content["content_params"]["bookmark"]["params"])
        assert _sent_show(sent)[0]["type"] == "metric"

    def test_update_without_content(
        self, ws: Workspace, mock_api_client: MagicMock
    ) -> None:
        """An update with no content is sent as before."""
        ws.update_dashboard(7, UpdateDashboardParams(title="New"))
        assert mock_api_client.update_dashboard.call_args.args[1] == {"title": "New"}

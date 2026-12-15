# ruff: noqa: ARG001, ARG005
"""Tests for lookup-tables CLI commands.

Tests cover all lookup-tables subcommands:
- list: List lookup tables
- upload: Upload a CSV file as a new lookup table
- update: Update a lookup table
- delete: Delete lookup tables
- upload-url: Get a signed upload URL
- download: Download lookup table data
- download-url: Get a signed download URL
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
import typer.testing

from mixpanel_headless import Workspace
from mixpanel_headless._internal.api_client import MixpanelAPIClient
from mixpanel_headless.cli.main import app
from tests.conftest import make_session

runner = typer.testing.CliRunner()

BEARER = "s3cr3t-token-value"


def _workspace_failing_at(step: str, error: Exception) -> Workspace:
    """Build a real Workspace whose transport fails at one step.

    Args:
        step: ``"every-request"`` to fail all requests, ``"signed-put"`` to fail
            the upload to the signed URL, or ``"register"`` to fail the call
            that registers the uploaded table.
        error: The transport error to raise.

    Returns:
        A Workspace over a mock transport, with retries disabled.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Answer the steps before ``step`` and fail at it.

        Args:
            request: The outgoing request.

        Returns:
            A canned response for a step that comes before the failure.

        Raises:
            Exception: ``error``, at the step that fails.
        """
        is_upload_url = request.url.path.endswith("/upload-url/")
        if step != "every-request" and is_upload_url:
            results = {
                "url": "https://storage.test.invalid/signed",
                "path": "gs://bucket/path",
                "key": "id",
            }
            return httpx.Response(200, json={"status": "ok", "results": results})
        if step == "register" and request.method == "PUT":
            return httpx.Response(200)
        raise error

    session = make_session(oauth_token=BEARER)
    client = MixpanelAPIClient(
        session=session, max_retries=0, _transport=httpx.MockTransport(handler)
    )
    return Workspace(session=session, _api_client=client)


def _printed(text: str) -> str:
    """Remove all whitespace, so that a line wrap cannot hide a value.

    Args:
        text: Captured console output.

    Returns:
        ``text`` without whitespace.
    """
    return "".join(text.split())


class TestLookupTablesList:
    """Tests for mp lookup-tables list."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_returns_json_list(self, mock_get_ws: MagicMock) -> None:
        """Successful list returns JSON list of lookup tables."""
        mock_ws = MagicMock()
        mock_ws.list_lookup_tables.return_value = [
            MagicMock(
                model_dump=lambda: {
                    "data_group_id": 1,
                    "name": "countries",
                    "row_count": 200,
                }
            ),
        ]
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(app, ["lookup-tables", "list"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert isinstance(data, list)
        assert data[0]["name"] == "countries"

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_list_with_data_group_id(self, mock_get_ws: MagicMock) -> None:
        """List with --data-group-id passes it to workspace."""
        mock_ws = MagicMock()
        mock_ws.list_lookup_tables.return_value = []
        mock_get_ws.return_value = mock_ws

        runner.invoke(app, ["lookup-tables", "list", "--data-group-id", "42"])
        mock_ws.list_lookup_tables.assert_called_once_with(data_group_id=42)

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_list_without_data_group_id(self, mock_get_ws: MagicMock) -> None:
        """List without --data-group-id passes None."""
        mock_ws = MagicMock()
        mock_ws.list_lookup_tables.return_value = []
        mock_get_ws.return_value = mock_ws

        runner.invoke(app, ["lookup-tables", "list"])
        mock_ws.list_lookup_tables.assert_called_once_with(data_group_id=None)


class TestLookupTablesUpload:
    """Tests for mp lookup-tables upload."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_returns_json(self, mock_get_ws: MagicMock, tmp_path: Path) -> None:
        """Successful upload returns JSON."""
        csv_file = tmp_path / "data.csv"
        csv_file.write_text("id,name\n1,foo\n2,bar\n")

        mock_ws = MagicMock()
        mock_ws.upload_lookup_table.return_value = MagicMock(
            model_dump=lambda: {
                "data_group_id": 10,
                "name": "my-table",
                "row_count": 2,
            }
        )
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app,
            [
                "lookup-tables",
                "upload",
                "--name",
                "my-table",
                "--file",
                str(csv_file),
            ],
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["name"] == "my-table"

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_missing_file_exits_3(self, mock_get_ws: MagicMock) -> None:
        """Missing CSV file exits with code 3 (INVALID_ARGS)."""
        mock_ws = MagicMock()
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app,
            [
                "lookup-tables",
                "upload",
                "--name",
                "my-table",
                "--file",
                "/nonexistent/path/data.csv",
            ],
        )
        assert result.exit_code == 3

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_with_data_group_id(
        self, mock_get_ws: MagicMock, tmp_path: Path
    ) -> None:
        """Upload with --data-group-id includes it in params."""
        csv_file = tmp_path / "data.csv"
        csv_file.write_text("id,name\n1,foo\n")

        mock_ws = MagicMock()
        mock_ws.upload_lookup_table.return_value = MagicMock(
            model_dump=lambda: {
                "data_group_id": 5,
                "name": "replace-table",
            }
        )
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app,
            [
                "lookup-tables",
                "upload",
                "--name",
                "replace-table",
                "--file",
                str(csv_file),
                "--data-group-id",
                "5",
            ],
        )
        assert result.exit_code == 0


class TestLookupTablesUpdate:
    """Tests for mp lookup-tables update."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_update_returns_json(self, mock_get_ws: MagicMock) -> None:
        """Successful update returns JSON."""
        mock_ws = MagicMock()
        mock_ws.update_lookup_table.return_value = MagicMock(
            model_dump=lambda: {"data_group_id": 1, "name": "renamed-table"}
        )
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app,
            [
                "lookup-tables",
                "update",
                "--data-group-id",
                "1",
                "--name",
                "renamed-table",
            ],
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["name"] == "renamed-table"

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_update_passes_params(self, mock_get_ws: MagicMock) -> None:
        """Update passes data_group_id and params to workspace."""
        mock_ws = MagicMock()
        mock_ws.update_lookup_table.return_value = MagicMock(
            model_dump=lambda: {"data_group_id": 7, "name": "new-name"}
        )
        mock_get_ws.return_value = mock_ws

        runner.invoke(
            app,
            [
                "lookup-tables",
                "update",
                "--data-group-id",
                "7",
                "--name",
                "new-name",
            ],
        )
        args, kwargs = mock_ws.update_lookup_table.call_args
        assert args[0] == 7


class TestLookupTablesDelete:
    """Tests for mp lookup-tables delete."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_delete_succeeds(self, mock_get_ws: MagicMock) -> None:
        """Successful delete exits with code 0."""
        mock_ws = MagicMock()
        mock_ws.delete_lookup_tables.return_value = None
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app, ["lookup-tables", "delete", "--data-group-ids", "1,2,3"]
        )
        assert result.exit_code == 0
        mock_ws.delete_lookup_tables.assert_called_once_with([1, 2, 3])

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_delete_invalid_ids_exits_3(self, mock_get_ws: MagicMock) -> None:
        """Non-integer data group IDs exit with code 3."""
        mock_ws = MagicMock()
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app, ["lookup-tables", "delete", "--data-group-ids", "abc,def"]
        )
        assert result.exit_code == 3


class TestLookupTablesUploadUrl:
    """Tests for mp lookup-tables upload-url."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_url_returns_json(self, mock_get_ws: MagicMock) -> None:
        """Successful upload-url returns JSON with URL info."""
        mock_ws = MagicMock()
        mock_ws.get_lookup_upload_url.return_value = MagicMock(
            model_dump=lambda: {
                "url": "https://storage.example.com/upload",
                "path": "/uploads/abc",
                "key": "xyz",
            }
        )
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(app, ["lookup-tables", "upload-url"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert "url" in data

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_url_with_content_type(self, mock_get_ws: MagicMock) -> None:
        """Upload-url with --content-type passes it to workspace."""
        mock_ws = MagicMock()
        mock_ws.get_lookup_upload_url.return_value = MagicMock(
            model_dump=lambda: {"url": "https://example.com"}
        )
        mock_get_ws.return_value = mock_ws

        runner.invoke(
            app, ["lookup-tables", "upload-url", "--content-type", "application/json"]
        )
        mock_ws.get_lookup_upload_url.assert_called_once_with("application/json")


class TestLookupTablesDownload:
    """Tests for mp lookup-tables download."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_to_stdout(self, mock_get_ws: MagicMock) -> None:
        """Download without --output prints CSV to stdout."""
        mock_ws = MagicMock()
        mock_ws.download_lookup_table.return_value = b"id,name\n1,foo\n2,bar\n"
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app, ["lookup-tables", "download", "--data-group-id", "1"]
        )
        assert result.exit_code == 0
        assert "id,name" in result.stdout

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_to_file(self, mock_get_ws: MagicMock, tmp_path: Path) -> None:
        """Download with --output writes CSV to file."""
        mock_ws = MagicMock()
        mock_ws.download_lookup_table.return_value = b"id,name\n1,foo\n"
        mock_get_ws.return_value = mock_ws

        out_file = tmp_path / "output.csv"
        result = runner.invoke(
            app,
            [
                "lookup-tables",
                "download",
                "--data-group-id",
                "1",
                "--output",
                str(out_file),
            ],
        )
        assert result.exit_code == 0
        assert out_file.exists()
        assert out_file.read_text() == "id,name\n1,foo\n"

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_with_options(self, mock_get_ws: MagicMock) -> None:
        """Download passes file_name and limit to workspace."""
        mock_ws = MagicMock()
        mock_ws.download_lookup_table.return_value = b"data"
        mock_get_ws.return_value = mock_ws

        runner.invoke(
            app,
            [
                "lookup-tables",
                "download",
                "--data-group-id",
                "5",
                "--file-name",
                "countries.csv",
                "--limit",
                "100",
            ],
        )
        mock_ws.download_lookup_table.assert_called_once_with(
            5, file_name="countries.csv", limit=100
        )


class TestLookupTablesDownloadUrl:
    """Tests for mp lookup-tables download-url."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_url_returns_json(self, mock_get_ws: MagicMock) -> None:
        """Successful download-url returns JSON with url field."""
        mock_ws = MagicMock()
        mock_ws.get_lookup_download_url.return_value = (
            "https://storage.example.com/download/abc"
        )
        mock_get_ws.return_value = mock_ws

        result = runner.invoke(
            app, ["lookup-tables", "download-url", "--data-group-id", "1"]
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["url"] == "https://storage.example.com/download/abc"

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_url_passes_id(self, mock_get_ws: MagicMock) -> None:
        """Download-url passes data_group_id to workspace."""
        mock_ws = MagicMock()
        mock_ws.get_lookup_download_url.return_value = "https://example.com"
        mock_get_ws.return_value = mock_ws

        runner.invoke(app, ["lookup-tables", "download-url", "--data-group-id", "99"])
        mock_ws.get_lookup_download_url.assert_called_once_with(99)


class TestLookupTablesTransportFailure:
    """A transport failure gives the one-line CLI error, not a traceback."""

    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_download_prints_one_error_line(self, mock_get_ws: MagicMock) -> None:
        """``download`` exits 1 with ``Error:`` when the connection fails."""
        mock_get_ws.return_value = _workspace_failing_at(
            "every-request", httpx.ConnectError("connection refused")
        )

        result = runner.invoke(
            app, ["lookup-tables", "download", "--data-group-id", "42"]
        )

        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "Error:" in result.output
        assert "connection refused" in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize("step", ["every-request", "signed-put", "register"])
    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_upload_prints_one_error_line(
        self, mock_get_ws: MagicMock, step: str, tmp_path: Path
    ) -> None:
        """``upload`` exits 1 with ``Error:`` when any of its three calls fails."""
        csv_file = tmp_path / "data.csv"
        csv_file.write_text("id,name\n1,foo\n")
        mock_get_ws.return_value = _workspace_failing_at(
            step, httpx.ConnectError("connection refused")
        )

        result = runner.invoke(
            app,
            ["lookup-tables", "upload", "--name", "plans", "--file", str(csv_file)],
        )

        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "Error:" in result.output
        assert "connection refused" in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize(
        "args",
        [
            ["lookup-tables", "download", "--data-group-id", "42"],
            ["lookup-tables", "upload", "--name", "plans", "--file", "{csv}"],
        ],
        ids=["download", "upload"],
    )
    @patch("mixpanel_headless.cli.commands.lookup_tables.get_workspace")
    def test_header_error_output_has_no_bearer(
        self, mock_get_ws: MagicMock, args: list[str], tmp_path: Path
    ) -> None:
        """An error that quotes the Authorization header is printed without it."""
        csv_file = tmp_path / "data.csv"
        csv_file.write_text("id,name\n1,foo\n")
        step = "register" if "upload" in args else "every-request"
        mock_get_ws.return_value = _workspace_failing_at(
            step,
            httpx.LocalProtocolError(f"Illegal header value b'Bearer {BEARER}\\n'"),
        )

        result = runner.invoke(
            app, [arg.replace("{csv}", str(csv_file)) for arg in args]
        )

        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "Error:" in result.output
        assert BEARER not in _printed(result.output)

"""Exercise executor failure handling without importing runtime integrations."""

import argparse
import ast
import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests


SOURCE = Path(__file__).resolve().parents[1] / "code/execution/alpaca_paper_executor.py"
PRIVATE = "private-token-in-request-url"


def isolated_functions():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {"build_failure_status", "main"}]
    assert len(functions) == 2
    namespace = {"argparse": argparse, "json": json, "requests": requests, "socket": socket,
                 "now_utc": lambda: "2026-09-03T22:00:00+00:00"}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace


@pytest.mark.parametrize("exception_type, category", [
    (requests.exceptions.ConnectionError, "connection_error"),
    (requests.exceptions.ProxyError, "proxy_error"),
    (requests.exceptions.SSLError, "tls_error"),
    (requests.exceptions.Timeout, "request_timeout"),
    (requests.exceptions.HTTPError, "http_error"),
    (requests.exceptions.RequestException, "request_error"),
    (ValueError, "internal_error"),
])
def test_failure_categories_never_expose_exception_text(exception_type, category):
    payload = isolated_functions()["build_failure_status"](exception_type(PRIVATE), observation_only=True)
    assert payload["failure_code"] == category
    assert payload["observation_completed"] is False
    assert payload["observation_only"] is True
    assert PRIVATE not in json.dumps(payload)
    assert "allow_live_orders" not in payload


def test_nested_dns_failure_is_classified_without_parsing_private_text():
    inner = RuntimeError(PRIVATE)
    inner.reason = socket.gaierror(-2, PRIVATE)
    exc = requests.exceptions.ConnectionError(inner)
    exc.__context__ = exc
    payload = isolated_functions()["build_failure_status"](exc, observation_only=True)
    assert payload["failure_code"] == "dns_resolution_error"
    assert PRIVATE not in json.dumps(payload)


@pytest.mark.parametrize("flag", ["--no-orders", "--status-only", None])
@pytest.mark.parametrize("exception_type", [requests.exceptions.ConnectionError, ValueError, None])
def test_main_exit_status_with_fully_fake_client(flag, exception_type, monkeypatch, capsys):
    ns = isolated_functions()
    saved = []
    def execute(*args):
        if exception_type:
            raise exception_type(PRIVATE)
        return {"status": "READY"}
    ns.update({"load_api_keys": lambda: {},
               "AlpacaPaperClient": lambda *a, **k: SimpleNamespace(is_configured=lambda: True),
               "load_json": lambda *a: {}, "execute_once": execute,
               "save_json": lambda path, payload: saved.append(payload),
               "RUNTIME_FILE": None, "PAPER_RUNTIME_FILE": None,
               "SELECTION_FILE": None, "STATUS_FILE": None})
    monkeypatch.setattr(sys, "argv", ["executor"] + ([flag] if flag else []))
    assert ns["main"]() == (1 if exception_type else 0)
    output = capsys.readouterr().out
    assert PRIVATE not in output
    if exception_type:
        assert saved[-1]["observation_only"] is (flag is not None)
        assert saved[-1]["observation_completed"] is False
        assert json.loads(output) == saved[-1]
    else:
        assert not saved


def test_module_propagates_main_exit_code():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    guard = tree.body[-1]
    assert isinstance(guard, ast.If)
    statement = guard.body[0]
    assert isinstance(statement, ast.Raise)
    assert ast.unparse(statement.exc) == "SystemExit(main())"

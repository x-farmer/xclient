"""Tests for xclient CLI option resolution, request flow, and exit codes.

The ``run_chat`` tests replace the SDK boundary in ``xclient.openai_client`` so
no socket, collector, or real credential is involved. Stub SDK exceptions
subclass ``openai.OpenAIError`` so the CLI's real SDK-exception predicate is
exercised while its classification sees the SDK class names.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import dataclasses
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opentelemetry import trace
from opentelemetry.propagate import set_global_textmap
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from xclient import cli

# A recognisable token value: the tests assert it never reaches stderr or
# stdout, which is the CLI's credential-handling contract.
_API_KEY = "xfk_test_secret"

_BASE_OPTIONS = cli.ChatOptions(
    base_url="http://localhost:8080/v1",
    api_key=_API_KEY,
    model="demo/llama3-2-latest",
    message="hello",
    stream=False,
    timeout=None,
    debug=False,
)


def test_chat_argument_parsing_uses_cli_flags() -> None:
    parser = cli.build_parser()

    namespace = parser.parse_args(
        [
            "chat",
            "--base-url",
            "http://localhost:8080/v1",
            "--api-key",
            "xfk_test",
            "--model",
            "bill-qwen3:latest",
            "--message",
            "hello",
            "--stream",
            "--timeout",
            "3.5",
            "--debug",
        ]
    )
    options = cli.resolve_chat_options(namespace, env={})

    assert options.base_url == "http://localhost:8080/v1"
    assert options.api_key == "xfk_test"
    assert options.model == "bill-qwen3:latest"
    assert options.message == "hello"
    assert options.stream is True
    assert options.timeout == 3.5
    assert options.debug is True


def test_chat_options_fall_back_to_environment() -> None:
    parser = cli.build_parser()
    namespace = parser.parse_args(["chat", "--message", "hello"])

    options = cli.resolve_chat_options(
        namespace,
        env={
            "XF_BASE_URL": "http://localhost:8080/v1",
            "XF_API_KEY": "xfk_env",
            "XF_MODEL": "bill-qwen3:latest",
        },
    )

    assert options.base_url == "http://localhost:8080/v1"
    assert options.api_key == "xfk_env"
    assert options.model == "bill-qwen3:latest"
    assert options.message == "hello"
    assert options.stream is False
    assert options.timeout is None


def test_build_outbound_headers_injects_traceparent_inside_span() -> None:
    set_global_textmap(TraceContextTextMapPropagator())
    provider = TracerProvider(sampler=ALWAYS_ON)
    tracer = provider.get_tracer("test")
    with tracer.start_as_current_span("client"):
        headers = cli._build_outbound_headers("req-123")

    assert headers["X-Request-ID"] == "req-123"
    assert "traceparent" in headers


def test_build_outbound_headers_without_active_span_only_carries_request_id() -> None:
    set_global_textmap(TraceContextTextMapPropagator())
    trace.set_tracer_provider(trace.NoOpTracerProvider())

    headers = cli._build_outbound_headers("req-456")

    assert headers == {"X-Request-ID": "req-456"}


def _options(**overrides: object) -> cli.ChatOptions:
    """Returns the resolved options of a plain non-streaming request, with overrides applied."""
    return dataclasses.replace(_BASE_OPTIONS, **overrides)


def _sdk_error(class_name: str, message: str = "simulated failure") -> Exception:
    """Builds an exception the CLI must report as an OpenAI SDK failure.

    The class is created on the fly as a subclass of ``openai.OpenAIError`` so
    ``openai_client.is_openai_sdk_exception`` accepts it through the real
    predicate while ``cli._classify_sdk_error`` sees the SDK class name. Real
    SDK exception constructors need ``httpx`` request or response objects; the
    stub keeps these tests independent of those signatures.
    """
    import openai

    return type(class_name, (openai.OpenAIError,), {})(message)


def _completion(content: str | None) -> SimpleNamespace:
    """Mimics the non-streaming ChatCompletion shape the CLI reads through ``getattr``."""
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _stream(*parts: str) -> Iterator[SimpleNamespace]:
    """Mimics streaming chunks; the trailing chunk without content stands in for the stop chunk."""
    for part in parts:
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])
    yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None))])


@contextmanager
def _stubbed_sdk(
    *,
    completion: object = None,
    error: BaseException | None = None,
) -> Iterator[SimpleNamespace]:
    """Replaces the SDK boundary so ``run_chat`` neither builds a client nor opens a socket.

    ``create_chat_completion`` returns ``completion`` or raises ``error``. The
    yielded namespace exposes both mocks (``create_client``,
    ``create_completion``) for assertions on what the CLI handed to the SDK;
    assert inside the ``with`` block, because the real functions are restored
    on exit.
    """
    with (
        mock.patch.object(
            cli.openai_client,
            "create_openai_client",
            return_value=mock.Mock(name="client"),
        ) as create_client,
        mock.patch.object(
            cli.openai_client,
            "create_chat_completion",
            return_value=completion,
            side_effect=error,
        ) as create_completion,
    ):
        yield SimpleNamespace(create_client=create_client, create_completion=create_completion)


def _run(options: cli.ChatOptions, env: Mapping[str, str] | None = None) -> tuple[int, str, str]:
    """Runs ``run_chat`` against in-memory streams and returns (exit code, stdout, stderr).

    An empty ``env`` keeps logging on (JSON to the stderr buffer, which the
    tests parse) and tracing off, so no exporter is ever constructed.
    """
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = cli.run_chat(options, stdout=stdout, stderr=stderr, env={} if env is None else env)
    return code, stdout.getvalue(), stderr.getvalue()


def _error_types(stderr: str) -> list[object]:
    """Returns the ``error_type`` of every JSON log record on stderr, skipping human-readable lines."""
    records = [json.loads(line) for line in stderr.splitlines() if line.startswith("{")]
    return [record["error_type"] for record in records if "error_type" in record]


def test_run_chat_prints_assistant_content_and_exits_zero() -> None:
    with _stubbed_sdk(completion=_completion("hi there")) as sdk:
        code, out, err = _run(_options(timeout=2.5))

        client_kwargs = sdk.create_client.call_args.kwargs
        sdk.create_completion.assert_called_once_with(
            sdk.create_client.return_value,
            model="demo/llama3-2-latest",
            message="hello",
            stream=False,
        )

    assert code == 0
    assert out == "hi there\n"
    assert _API_KEY not in err
    assert client_kwargs["base_url"] == "http://localhost:8080/v1"
    assert client_kwargs["api_key"] == _API_KEY
    assert client_kwargs["timeout"] == 2.5
    assert "X-Request-ID" in client_kwargs["default_headers"]


def test_run_chat_streams_chunks_in_order() -> None:
    with _stubbed_sdk(completion=_stream("hel", "lo")) as sdk:
        code, out, _ = _run(_options(stream=True))

        assert sdk.create_completion.call_args.kwargs["stream"] is True

    assert code == 0
    assert out == "hello\n"


@pytest.mark.parametrize(
    ("sdk_exception", "error_type"),
    [
        ("AuthenticationError", "auth.invalid_token"),
        ("PermissionDeniedError", "auth.invalid_token"),
        ("NotFoundError", "routing.endpoint_not_found"),
        ("APITimeoutError", "worker.llm_server_unreachable"),
        ("APIConnectionError", "worker.llm_server_unreachable"),
        ("RateLimitError", "routing.worker_not_available"),
        ("InternalServerError", "internal.unexpected"),
    ],
)
def test_run_chat_reports_sdk_errors_with_exit_one_and_a_stable_error_type(
    sdk_exception: str,
    error_type: str,
) -> None:
    with _stubbed_sdk(error=_sdk_error(sdk_exception, "upstream said no")):
        code, out, err = _run(_options())

    assert code == 1
    assert out == ""
    assert f"OpenAI SDK error ({sdk_exception}): upstream said no" in err
    assert _error_types(err) == [error_type]
    assert _API_KEY not in err


def test_run_chat_debug_prints_sdk_exception_details_without_the_api_key() -> None:
    with _stubbed_sdk(error=_sdk_error("AuthenticationError", "bad token")):
        code, out, err = _run(_options(debug=True))

    assert code == 1
    assert out == ""
    assert "debug: base_url=http://localhost:8080/v1" in err
    assert "debug: sdk_exception_type=AuthenticationError" in err
    assert "debug: sdk_exception_message=bad token" in err
    assert "OpenAI SDK error" not in err
    assert _API_KEY not in err


def test_run_chat_treats_a_missing_sdk_as_an_sdk_error() -> None:
    missing = ModuleNotFoundError("No module named 'openai'", name="openai")
    with _stubbed_sdk(error=missing):
        code, out, err = _run(_options())

    assert code == 1
    assert out == ""
    assert "OpenAI SDK error (ModuleNotFoundError): No module named 'openai'" in err
    assert _error_types(err) == ["internal.unexpected"]


def test_run_chat_returns_130_when_the_request_is_interrupted() -> None:
    with _stubbed_sdk(error=KeyboardInterrupt()):
        code, out, err = _run(_options())

    assert code == 130
    assert out == ""
    assert _error_types(err) == ["client.request_cancelled"]


def test_run_chat_lets_unexpected_errors_surface() -> None:
    with (
        _stubbed_sdk(error=RuntimeError("bug in the client")),
        pytest.raises(RuntimeError, match="bug in the client"),
    ):
        _run(_options())


def test_run_chat_rejects_invalid_observability_config_before_calling_the_sdk() -> None:
    with _stubbed_sdk(completion=_completion("never")) as sdk:
        code, out, err = _run(_options(), env={"XF_OBS_TRACING_SAMPLE_RATIO": "2"})

        sdk.create_client.assert_not_called()

    assert code == 2
    assert out == ""
    assert err.startswith("observability config error: XF_OBS_TRACING_SAMPLE_RATIO=")


def test_main_exits_two_and_names_the_missing_options(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("XF_BASE_URL", "XF_API_KEY", "XF_MODEL"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["chat", "--message", "hello"])

    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert "--base-url or XF_BASE_URL" in captured.err
    assert "--api-key or XF_API_KEY" in captured.err
    assert "--model or XF_MODEL" in captured.err


def test_main_resolves_environment_values_and_returns_the_chat_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XF_BASE_URL", "http://localhost:8080/v1")
    monkeypatch.setenv("XF_API_KEY", _API_KEY)
    monkeypatch.setenv("XF_MODEL", "demo/llama3-2-latest")

    with mock.patch.object(cli, "run_chat", return_value=7) as run_chat:
        assert cli.main(["chat", "--message", "hello", "--stream"]) == 7

    assert run_chat.call_args.args[0] == _options(stream=True)

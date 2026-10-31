"""OpenAI chat timeouts through a mocked HTTP transport.

The transport never opens a socket. litellm.completion and litellm.acompletion
are the real pinned entry points. This is not the batch 2 mock_completion
string contract.
"""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
import importlib.metadata
import json
import os
import sys
from pathlib import Path


PINNED_SHA = "5d5e3685c1d52841082c199a88f8190f35e7be9b"
PINNED_VERSION = "1.109.0"
HOST = "timeout.example.invalid"
API_BASE = f"https://{HOST}/v1"
API_KEY = "sk-synthetic-local-only"
MODEL = "gpt-4o-mini"
MESSAGES = ({"role": "user", "content": "synthetic ping"},)
PATH_SUFFIX = "/chat/completions"
SOURCE_FILES = (
    "exceptions.py",
    "litellm_core_utils/exception_mapping_utils.py",
    "llms/openai/openai.py",
    "main.py",
)


class InlineExecutor(ThreadPoolExecutor):
    """Run dispatch inline because the gate denies asyncio thread-wakeup writes."""

    def submit(self, fn, /, *args, **kwargs):
        future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future


def _run_async(coro):
    loop = asyncio.new_event_loop()
    executor = InlineExecutor()
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        executor.shutdown(wait=True)
        loop.close()


def _import_litellm(upstream: Path):
    """Load the pinned package. Chat completions are PYTHON_ONLY at this pin.

    The Rust extension is imported at startup for other routes. Prefer an
    installed extension. If that shared object is absent, register an empty
    module and import again. The empty module implements no timeout mapping.
    """
    import sys
    import types

    root = str(upstream.resolve())
    added = False
    stubbed = False
    litellm = None
    for _ in range(3):
        try:
            import litellm as loaded
        except ImportError as exc:
            if isinstance(exc, ModuleNotFoundError) and exc.name == "litellm" and not added:
                sys.path.insert(0, root)
                added = True
                continue
            missing_native = exc.name == "litellm.rust_bridge._native" or (
                exc.name == "litellm.rust_bridge"
                and str(exc).startswith("cannot import name '_native'")
            )
            if missing_native and not stubbed:
                sys.modules["litellm.rust_bridge._native"] = types.ModuleType("litellm.rust_bridge._native")
                for name in list(sys.modules):
                    if name != "litellm.rust_bridge._native" and (
                        name == "litellm" or name.startswith("litellm.")
                    ):
                        del sys.modules[name]
                stubbed = True
                continue
            raise
        else:
            litellm = loaded
            break
    if litellm is None:
        raise SystemExit("could not import the pinned litellm package")
    native = sys.modules.get("litellm.rust_bridge._native")
    native_file = str(getattr(native, "__file__", "") or "")
    kind = "extension" if native_file.endswith(".so") else "import-only"
    return litellm, kind


def _prepare_environment() -> None:
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["LITELLM_MODE"] = "PRODUCTION"
    os.environ["OTEL_SDK_DISABLED"] = "true"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["DO_NOT_TRACK"] = "1"
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("OPENAI_BASE_URL", None)


def _normalized(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def _pyproject_version(upstream: Path) -> str:
    for line in (upstream / "pyproject.toml").read_text(encoding="utf-8").splitlines():
        if line.startswith("version = "):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit("pinned pyproject version missing")


def _prove_install(package: Path, upstream: Path) -> None:
    root = upstream.resolve()
    prefix = Path(sys.prefix).resolve()
    if not (package.is_relative_to(prefix) or package.is_relative_to(root)):
        raise SystemExit(f"litellm loaded from an unexpected path: {package}")
    declared = _pyproject_version(upstream)
    if declared != PINNED_VERSION:
        raise SystemExit(f"pyproject version {declared} != {PINNED_VERSION}")
    try:
        installed = importlib.metadata.version("litellm")
    except importlib.metadata.PackageNotFoundError:
        installed = ""
    if installed and installed != declared:
        raise SystemExit(f"litellm version {installed} != {declared}")
    if not installed and not package.is_relative_to(root):
        raise SystemExit("installed litellm has no distribution metadata")
    source = upstream / "litellm"
    for relative in SOURCE_FILES:
        installed = _normalized(package / relative)
        pinned = _normalized(source / relative)
        if installed != pinned:
            raise SystemExit(f"installed {relative} differs from the pinned checkout")


def _label(exc: BaseException) -> str:
    if exc.__class__.__module__.startswith("litellm") and exc.__class__.__name__ == "Timeout":
        return "litellm.Timeout"
    if exc.__class__.__module__.startswith("litellm") and exc.__class__.__name__ == "BadRequestError":
        return "litellm.BadRequestError"
    if exc.__class__.__module__.startswith("openai") and exc.__class__.__name__ == "APITimeoutError":
        return "openai.APITimeoutError"
    return f"{exc.__class__.__module__}.{exc.__class__.__name__}"


def _transport(mode: str, seen: dict[str, str]):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["path"] = request.url.path
        if mode == "read":
            raise httpx.ReadTimeout("synthetic read timeout", request=request)
        if mode == "connect":
            raise httpx.ConnectTimeout("synthetic connect timeout", request=request)
        if mode == "reject":
            body = {
                "error": {
                    "message": "synthetic invalid request",
                    "type": "invalid_request_error",
                    "param": None,
                    "code": None,
                }
            }
            return httpx.Response(400, json=body, request=request)
        raise RuntimeError("unknown mode")

    return httpx.MockTransport(handler)


def _call(mode: str, sync: bool) -> dict[str, object]:
    import httpx
    import openai

    import litellm

    litellm.suppress_debug_info = True
    litellm.telemetry = False
    litellm.callbacks = []
    litellm.success_callback = []
    litellm.failure_callback = []
    seen: dict[str, str] = {"host": "", "path": ""}
    transport = _transport(mode, seen)
    timeout = httpx.Timeout(1.0)
    if sync:
        http_client = httpx.Client(transport=transport, timeout=timeout, trust_env=False)
        client = openai.OpenAI(
            api_key=API_KEY,
            base_url=API_BASE,
            http_client=http_client,
            max_retries=0,
            timeout=timeout,
        )
    else:
        http_client = httpx.AsyncClient(transport=transport, timeout=timeout, trust_env=False)
        client = openai.AsyncOpenAI(
            api_key=API_KEY,
            base_url=API_BASE,
            http_client=http_client,
            max_retries=0,
            timeout=timeout,
        )
    kwargs = {
        "model": MODEL,
        "messages": [dict(message) for message in MESSAGES],
        "client": client,
        "api_key": API_KEY,
        "api_base": API_BASE,
        "timeout": 1,
        "max_retries": 0,
        "num_retries": 0,
    }
    caught: BaseException | None = None
    try:
        if sync:
            litellm.completion(**kwargs)
        else:
            _run_async(litellm.acompletion(**kwargs))
    except Exception as exc:
        caught = exc
    finally:
        if sync:
            http_client.close()
        else:
            _run_async(http_client.aclose())
    if caught is None:
        return {"type": "none", "provider": None, "status": None, "host": seen["host"], "path": seen["path"]}
    provider = getattr(caught, "llm_provider", None)
    status = getattr(caught, "status_code", None)
    return {
        "type": _label(caught),
        "provider": provider,
        "status": status,
        "host": seen["host"],
        "path": seen["path"],
    }


def _expected(name: str, expect_base: bool) -> dict[str, object]:
    if name.endswith("reject"):
        return {
            "type": "litellm.BadRequestError",
            "provider": "openai",
            "status": 400,
            "host": HOST,
            "path_suffix": PATH_SUFFIX,
        }
    if expect_base:
        return {"type": "openai.APITimeoutError", "host": HOST, "path_suffix": PATH_SUFFIX}
    return {
        "type": "litellm.Timeout",
        "provider": "openai",
        "status": 408,
        "host": HOST,
        "path_suffix": PATH_SUFFIX,
    }


def _matches(observed: dict[str, object], expected: dict[str, object]) -> bool:
    suffix = str(expected["path_suffix"])
    path = str(observed.get("path") or "")
    if not path.endswith(suffix):
        return False
    for key, value in expected.items():
        if key == "path_suffix":
            continue
        if observed.get(key) != value:
            return False
    return True


def run(expect_base: bool) -> dict[str, object]:
    _prepare_environment()
    upstream = Path(os.environ["OSI_UPSTREAM_ROOT"]).resolve()
    litellm, native_kind = _import_litellm(upstream)
    package = Path(litellm.__file__).resolve().parent
    _prove_install(package, upstream)
    cases = []
    for name, mode, sync in (
        ("sync_read", "read", True),
        ("sync_connect", "connect", True),
        ("async_read", "read", False),
        ("async_connect", "connect", False),
        ("sync_reject", "reject", True),
        ("async_reject", "reject", False),
    ):
        observed = _call(mode, sync)
        expected = _expected(name, expect_base)
        cases.append(
            {
                "name": name,
                "ok": _matches(observed, expected),
                "expected": expected,
                "observed": observed,
            }
        )
    return {
        "ok": all(case["ok"] for case in cases),
        "provider": "openai",
        "distinct_from": "batch2-27-mock-completion",
        "pin": {
            "sha": PINNED_SHA,
            "version": PINNED_VERSION,
            "origin": str(package),
            "native": native_kind,
        },
        "cases": cases,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect-base", action="store_true")
    args = parser.parse_args()
    if sys.platform != "linux":
        raise SystemExit("run this lab under the WSL network gate")
    report = run(args.expect_base)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

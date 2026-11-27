#!/usr/bin/env python3
"""Zero-dependency Multi-Vendor Same-Task Cost (CPQT) Benchmark Suite.

Cross-platform (macOS / Linux / Windows, Python 3.9+ stdlib only).
Unifies Pay-As-You-Go Token billing and Subscription Credits/Coding-Plan billing
into one procurement metric: CPQT (Cost Per Qualified Task in RMB).
"""

import argparse
import csv
from dataclasses import dataclass, asdict
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent


def load_dotenv_if_present(env_path: Path) -> None:
    """Lightweight stdlib .env loader so Windows/macOS/Linux users don't fight shell export syntax."""
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ and v != "":
            os.environ[k] = v


@dataclass
class CallMetrics:
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    ttft_ms: float = 0.0
    latency_ms: float = 0.0
    rate_limited_429: int = 0


@dataclass
class TaskRunResult:
    provider_id: str
    provider_name: str
    task_id: str
    task_category: str
    passed: bool
    turns: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int
    avg_ttft_ms: float
    total_time_s: float
    rate_limited_429: int
    detail: str = ""


def extract_usage(usage: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Normalize usage fields across Bailian, Volcengine Ark, Tencent, Zhipu, DeepSeek, MiniMax, vLLM, LiteLLM."""
    if not usage:
        return 0, 0, 0, 0
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

    p_details = usage.get("prompt_tokens_details") or {}
    c_details = usage.get("completion_tokens_details") or {}

    cached = int(
        p_details.get("cached_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or usage.get("cached_tokens")
        or 0
    )
    if in_tok == 0 and ("prompt_cache_hit_tokens" in usage or "prompt_cache_miss_tokens" in usage):
        in_tok = int(usage.get("prompt_cache_hit_tokens", 0)) + int(usage.get("prompt_cache_miss_tokens", 0))
    cached = min(cached, in_tok)

    reasoning = int(c_details.get("reasoning_tokens") or usage.get("reasoning_tokens") or 0)
    return in_tok, cached, out_tok, reasoning


class OpenAICompatClient:
    """Pure-stdlib OpenAI-compatible Chat Completions client with SSE TTFT measurement, tool fallback & 429 tracking."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout_sec: int = 90, temperature: float = 0.1):
        self.endpoint = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec
        self.temperature = temperature

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None) -> Tuple[Dict[str, Any], CallMetrics]:
        metrics = CallMetrics()
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        for attempt in range(3):
            t0 = time.perf_counter()
            try:
                msg, m = self._send_sse_or_json(payload, t0)
                metrics.input_tokens += m.input_tokens
                metrics.cached_tokens += m.cached_tokens
                metrics.output_tokens += m.output_tokens
                metrics.reasoning_tokens += m.reasoning_tokens
                metrics.ttft_ms = m.ttft_ms
                metrics.latency_ms = m.latency_ms
                return msg, metrics
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    metrics.rate_limited_429 += 1
                    wait_s = min(10.0, 2.0 * (attempt + 1))
                    time.sleep(wait_s)
                    continue
                if e.code in (400, 422) and payload.get("stream"):
                    # Fallback for private gateways/vLLM builds rejecting stream_options
                    payload.pop("stream_options", None)
                    payload["stream"] = False
                    continue
                body = e.read().decode("utf-8", errors="replace")[:400]
                raise RuntimeError(f"HTTP {e.code}: {body}") from e
        raise RuntimeError("Exceeded retry attempts due to HTTP 429 rate limiting (rolling window limit hit)")

    def _send_sse_or_json(self, payload: Dict[str, Any], t0: float) -> Tuple[Dict[str, Any], CallMetrics]:
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "text/event-stream, application/json",
            },
            method="POST",
        )
        m = CallMetrics()
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            ctype = resp.headers.get("Content-Type", "")
            if "text/event-stream" not in ctype and not payload.get("stream"):
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
                m.latency_ms = (time.perf_counter() - t0) * 1000.0
                m.ttft_ms = m.latency_ms
                m.input_tokens, m.cached_tokens, m.output_tokens, m.reasoning_tokens = extract_usage(raw.get("usage") or {})
                choice = (raw.get("choices") or [{}])[0]
                return choice.get("message") or {"role": "assistant", "content": ""}, m

            content_parts: List[str] = []
            tool_calls_acc: Dict[int, Dict[str, Any]] = {}
            usage_obj: Dict[str, Any] = {}
            first_token_seen = False

            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if chunk.get("usage"):
                    usage_obj = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                c_piece = delta.get("content")
                r_piece = delta.get("reasoning_content")
                tc_list = delta.get("tool_calls") or []
                if (c_piece or r_piece or tc_list) and not first_token_seen:
                    m.ttft_ms = (time.perf_counter() - t0) * 1000.0
                    first_token_seen = True
                if c_piece:
                    content_parts.append(c_piece)
                for tc in tc_list:
                    idx = int(tc.get("index", 0))
                    slot = tool_calls_acc.setdefault(
                        idx,
                        {"id": tc.get("id") or f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]

            m.latency_ms = (time.perf_counter() - t0) * 1000.0
            if not first_token_seen:
                m.ttft_ms = m.latency_ms
            m.input_tokens, m.cached_tokens, m.output_tokens, m.reasoning_tokens = extract_usage(usage_obj)
            msg_out: Dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
            if tool_calls_acc:
                msg_out["tool_calls"] = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]
            return msg_out, m


AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 file inside the repository workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write full UTF-8 content to a file inside the repository workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_unittest",
            "description": "Run `python -m unittest` inside the repository workspace and return test output.",
            "parameters": {
                "type": "object",
                "properties": {"test_module": {"type": "string", "description": "Optional module name, e.g. test_smoke"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Declare the coding task complete and trigger hidden acceptance tests.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
            },
        },
    },
]


def prepare_isolated_workspace(task: Dict[str, Any]) -> Tuple[Path, Path, Optional[Path]]:
    """Create an isolated sandbox directory for a coding task.

    - For the built-in `seed_repo/` (tracked inside this benchmark repo without a nested `.git`), copies files cleanly.
    - For an external company Git repository (`repo_path` with `.git`), creates a detached `git worktree` at `commit`
      so the company's working directory is never touched.
    Returns `(tmp_parent, workspace_dir, external_git_repo_or_None)`.
    """
    tmp_parent = Path(tempfile.mkdtemp(prefix="cpqt_wt_"))
    wt_dir = tmp_parent / "work"
    custom_repo = task.get("repo_path")
    if custom_repo:
        repo_src = Path(custom_repo).expanduser().resolve()
        if (repo_src / ".git").exists():
            commit_ref = task.get("commit") or "HEAD"
            subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt_dir), commit_ref], cwd=repo_src, check=True)
            return tmp_parent, wt_dir, repo_src
        shutil.copytree(repo_src, wt_dir)
        return tmp_parent, wt_dir, None

    seed_src = (ROOT / "seed_repo").resolve()
    shutil.copytree(seed_src, wt_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
    return tmp_parent, wt_dir, None


def cleanup_isolated_workspace(tmp_parent: Path, wt_dir: Path, ext_git_repo: Optional[Path]) -> None:
    if ext_git_repo is not None:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt_dir)], cwd=ext_git_repo, stderr=subprocess.DEVNULL)
    shutil.rmtree(tmp_parent, ignore_errors=True)


def safe_worktree_path(worktree: Path, rel: str) -> Path:
    target = (worktree / rel).resolve()
    wt_root = worktree.resolve()
    if target != wt_root and wt_root not in target.parents:
        raise ValueError("Path escapes workspace sandbox")
    return target


def execute_agent_tool(worktree: Path, name: str, args: Dict[str, Any]) -> Tuple[str, bool]:
    if name == "read_file":
        p = safe_worktree_path(worktree, str(args.get("path", "")))
        return (p.read_text(encoding="utf-8") if p.exists() else f"ERROR: {args.get('path')} not found"), False
    if name == "write_file":
        p = safe_worktree_path(worktree, str(args.get("path", "")))
        p.parent.mkdir(parents=True, exist_ok=True)
        content = str(args.get("content", ""))
        p.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} chars to {args.get('path')}", False
    if name == "run_unittest":
        cmd = [sys.executable, "-m", "unittest"]
        if args.get("test_module"):
            cmd.append(str(args["test_module"]))
        proc = subprocess.run(cmd, cwd=worktree, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        return proc.stdout.decode("utf-8", errors="replace")[-3000:], False
    if name == "finish":
        return "Finished.", True
    return f"Unknown tool: {name}", False


def run_hidden_acceptance(worktree: Path, test_code: str, custom_cmd: Optional[str] = None) -> Tuple[bool, str]:
    if custom_cmd:
        proc = subprocess.run(custom_cmd, shell=True, cwd=worktree, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
        return proc.returncode == 0, proc.stdout.decode("utf-8", errors="replace")[-1000:]
    hp = worktree / "_hidden_accept_eval.py"
    hp.write_text(test_code, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "_hidden_accept_eval"],
            cwd=worktree,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=25,
        )
        out = proc.stdout.decode("utf-8", errors="replace")
        return proc.returncode == 0, out[-800:]
    finally:
        if hp.exists():
            hp.unlink()


def run_coding_task_live(client: OpenAICompatClient, provider: Dict[str, Any], task: Dict[str, Any], max_turns: int) -> TaskRunResult:
    tmp_parent, wt_dir, ext_repo = prepare_isolated_workspace(task)
    messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are a senior software engineer evaluated on accuracy and token efficiency. "
                "Use the provided tools (`read_file`, `write_file`, `run_unittest`, `finish`) to fix the repository issue, "
                "verify with unit tests, and call `finish` once confident."
            ),
        },
        {"role": "user", "content": task["prompt"]},
    ]
    in_tok = cached_tok = out_tok = reas_tok = rl_429 = 0
    ttfts: List[float] = []
    t_start = time.perf_counter()
    turns_used = 0

    try:
        for turn in range(1, max_turns + 1):
            turns_used = turn
            msg, m = client.chat(messages, tools=AGENT_TOOLS)
            in_tok += m.input_tokens
            cached_tok += m.cached_tokens
            out_tok += m.output_tokens
            reas_tok += m.reasoning_tokens
            rl_429 += m.rate_limited_429
            if m.ttft_ms > 0:
                ttfts.append(m.ttft_ms)
            messages.append(msg)

            tcalls = msg.get("tool_calls") or []
            if not tcalls:
                break
            done_flag = False
            for tc in tcalls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                try:
                    obs, is_done = execute_agent_tool(wt_dir, fn_name, fn_args)
                except Exception as tool_err:
                    obs, is_done = f"TOOL_ERROR: {tool_err}", False
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": obs})
                if is_done:
                    done_flag = True
            if done_flag:
                break

        passed, accept_out = run_hidden_acceptance(wt_dir, task.get("acceptance_test_code", ""), task.get("judge_command"))
    finally:
        cleanup_isolated_workspace(tmp_parent, wt_dir, ext_repo)

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=passed,
        turns=turns_used,
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if passed else (accept_out.splitlines()[-1] if accept_out else "FAIL"),
    )


def parse_json_block(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S)
    if m:
        cleaned = m.group(1)
    else:
        b0, b1 = cleaned.find("{"), cleaned.rfind("}")
        if b0 != -1 and b1 > b0:
            cleaned = cleaned[b0 : b1 + 1]
    return json.loads(cleaned)


def grade_office_dpa(turn_idx: int, text: str) -> bool:
    try:
        obj = parse_json_block(text)
    except Exception:
        return False
    if turn_idx == 0:
        rv = set(str(x).replace("第", "").replace("条", "").strip() for x in obj.get("redline_violations", []))
        ct = set(str(x).replace("第", "").replace("条", "").strip() for x in obj.get("commercial_traps", []))
        return {"3.4", "5.3"}.issubset(rv) and {"2.1", "4.2"}.issubset(ct)
    if turn_idx == 1:
        return float(obj.get("actual_total_spend_rmb", -1)) == 12500.0 and float(obj.get("wasted_package_rmb", -1)) == 3800.0
    if turn_idx == 2:
        c34 = str(obj.get("clause_3_4_override", ""))
        c53 = str(obj.get("clause_5_3_override", ""))
        return ("中国大陆境内" in c34 and "香港" in c34) and ("去标识化" in c53 and "人工" in c53)
    return False


def grade_ifeval_brief(text: str) -> bool:
    n = len(text)
    if not (260 <= n <= 650):
        return False
    if "| 通道名称 | 总输入(M) | 缓存命中率 | 账单金额(元) |" not in text:
        return False
    if not ("18340.8" in text or "18,340.8" in text):
        return False
    if not any(line.strip().startswith("[RISK-429]") for line in text.splitlines()):
        return False
    if any(bad in text for bad in ("赋能", "抓手", "闭环")):
        return False
    if not ("65%" in text and "60%" in text):
        return False
    return True


def run_office_task_live(client: OpenAICompatClient, provider: Dict[str, Any], task: Dict[str, Any]) -> TaskRunResult:
    in_tok = cached_tok = out_tok = reas_tok = rl_429 = 0
    ttfts: List[float] = []
    t_start = time.perf_counter()

    if task["category"] == "office_multiturn_cache":
        long_doc = "\n\n".join(
            [f"【参考长文档附录区块 {i+1}】\n" + task["shared_document"] for i in range(int(task.get("shared_context_repeat", 6)))]
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": "你是企业采购合规与财务审计专家。\n\n" + long_doc}]
        all_ok = True
        for idx, t_item in enumerate(task["turns"]):
            messages.append({"role": "user", "content": t_item["user"]})
            msg, m = client.chat(messages)
            in_tok += m.input_tokens
            cached_tok += m.cached_tokens
            out_tok += m.output_tokens
            reas_tok += m.reasoning_tokens
            rl_429 += m.rate_limited_429
            if m.ttft_ms > 0:
                ttfts.append(m.ttft_ms)
            messages.append(msg)
            if not grade_office_dpa(idx, msg.get("content") or ""):
                all_ok = False
        turns_n = len(task["turns"])
    else:
        messages = [{"role": "user", "content": task["prompt"]}]
        msg, m = client.chat(messages)
        in_tok, cached_tok, out_tok, reas_tok, rl_429 = (
            m.input_tokens, m.cached_tokens, m.output_tokens, m.reasoning_tokens, m.rate_limited_429
        )
        if m.ttft_ms > 0:
            ttfts.append(m.ttft_ms)
        all_ok = grade_ifeval_brief(msg.get("content") or "")
        turns_n = 1

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=all_ok,
        turns=turns_n,
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if all_ok else "Failed deterministic check",
    )


FIXED_GATEWAY_CORE = '''"""Reference fixed implementation used ONLY in --demo-sim self-test mode to verify sandbox & hidden tests."""
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import json, re, time
from typing import Callable, Dict, List, Optional, Tuple

class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_seconds: float):
        if max_requests <= 0 or window_seconds <= 0:
            raise ValueError("positive required")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._events: Dict[str, deque] = {}

    def allow(self, api_key: str, now: Optional[float] = None) -> Tuple[bool, float]:
        ts = time.monotonic() if now is None else float(now)
        q = self._events.setdefault(api_key, deque())
        cutoff = ts - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            wait = max(0.0, (q[0] + self.window_seconds) - ts)
            return False, wait
        q.append(ts)
        return True, 0.0

    def reset_key(self, api_key: str) -> None:
        self._events.pop(api_key, None)

@dataclass
class UsageEvent:
    tenant: str
    model: str
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int = 0
    reasoning_included_in_output: bool = True

@dataclass
class ModelTariff:
    uncached_in_per_m: Decimal
    cached_in_per_m: Decimal
    out_per_m: Decimal

def settle_monthly_ledger(events: List[UsageEvent], tariffs: Dict[str, ModelTariff], discount_rate: Decimal = Decimal("1.00")) -> Dict[str, Decimal]:
    acc: Dict[str, Decimal] = {}
    million = Decimal("1000000")
    for ev in events:
        if ev.input_tokens < 0 or ev.cached_tokens < 0 or ev.output_tokens < 0 or ev.reasoning_tokens < 0 or ev.cached_tokens > ev.input_tokens:
            raise ValueError("invalid tokens")
        t = tariffs[ev.model]
        uncached = Decimal(ev.input_tokens - ev.cached_tokens)
        cached = Decimal(ev.cached_tokens)
        out_b = Decimal(ev.output_tokens + (0 if ev.reasoning_included_in_output else ev.reasoning_tokens))
        raw = (uncached * t.uncached_in_per_m + cached * t.cached_in_per_m + out_b * t.out_per_m) / million
        acc[ev.tenant] = acc.get(ev.tenant, Decimal("0")) + raw * discount_rate
    return {k: v.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) for k, v in acc.items()}

class UpstreamHTTPError(Exception):
    def __init__(self, status_code: int, message: str = "", retry_after: Optional[float] = None):
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after

def call_with_failover(primary_fn, backup_fn, sleep_fn, max_retries: int = 2, base_delay: float = 0.5, max_delay: float = 8.0):
    retryable = {429, 500, 502, 503, 504}
    p_attempts = 0
    for attempt in range(max_retries + 1):
        p_attempts += 1
        try:
            return primary_fn(), {"primary_attempts": p_attempts, "backup_attempts": 0}
        except TimeoutError:
            r_after = None
        except UpstreamHTTPError as err:
            if err.status_code not in retryable:
                raise
            r_after = err.retry_after
        if attempt < max_retries:
            delay = min(max_delay, base_delay * (2 ** attempt))
            if r_after is not None:
                delay = min(max_delay, max(delay, float(r_after)))
            sleep_fn(delay)
    return backup_fn(), {"primary_attempts": p_attempts, "backup_attempts": 1}

def _sanitize_obj(obj):
    if isinstance(obj, str):
        s = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "sk-***REDACTED***", obj)
        s = re.sub(r"(?<!\\d)1[3-9]\\d{9}(?!\\d)", "1**********", s)
        return s
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_obj(x) for x in obj]
    return obj

def export_sanitized_ndjson(records: List[Dict[str, object]]) -> str:
    return "\\n".join(json.dumps(_sanitize_obj(r), ensure_ascii=False, separators=(",", ":")) for r in records)
'''


def run_demo_simulation(providers: List[Dict[str, Any]], coding_tasks: List[Dict[str, Any]], office_tasks: List[Dict[str, Any]]) -> Tuple[List[TaskRunResult], Dict[str, float]]:
    """Run real sandbox + unittest & deterministic office graders with realistic vendor token/credit profiles."""
    tmp_p, wt, ext_repo = prepare_isolated_workspace(coding_tasks[0])
    try:
        for ct in coding_tasks:
            ok_before, _ = run_hidden_acceptance(wt, ct["acceptance_test_code"])
            if ok_before:
                raise AssertionError(f"Seed repo unexpectedly passed {ct['id']} before fix!")
        (wt / "gateway_core.py").write_text(FIXED_GATEWAY_CORE, encoding="utf-8")
        for ct in coding_tasks:
            ok_after, out_after = run_hidden_acceptance(wt, ct["acceptance_test_code"])
            if not ok_after:
                raise AssertionError(f"Reference fix failed {ct['id']}: {out_after}")
    finally:
        cleanup_isolated_workspace(tmp_p, wt, ext_repo)

    assert grade_office_dpa(0, '{"redline_violations":["3.4","5.3"],"commercial_traps":["2.1","4.2"]}')
    assert grade_office_dpa(1, '{"actual_total_spend_rmb":12500,"wasted_package_rmb":3800}')
    assert grade_office_dpa(2, '{"clause_3_4_override":"推理锁定中国大陆境内，禁止路由至香港","clause_5_3_override":"禁止去标识化训练与人工复核"}')
    sample_brief = (
        "本周研发网关主备通道运行平稳，三路账单总计 18340.8 元，整体缓存命中表现符合立项预期。\n\n"
        "| 通道名称 | 总输入(M) | 缓存命中率 | 账单金额(元) |\n"
        "| --- | --- | --- | --- |\n"
        "| 阿里云百炼 qwen3.7-flash | 4800 | 65% | 1180.8 |\n"
        "| 火山方舟 seed-2.1-pro | 2500 | 60% | 13200.0 |\n"
        "| 智谱原厂 GLM-5.3 | 600 | 60% | 3960.0 |\n\n"
        "[RISK-429] 周二晚 20:15 主通道出现 12 分钟限流波动，已由异构备源智谱通道自动无感承接溢出请求，后续需锁定高峰 TPM 配额。"
    )
    assert grade_ifeval_brief(sample_brief), f"Sample brief failed check (len={len(sample_brief)})"

    sim_profiles = {
        "company_internal_llm":   {"pass_mask": [1, 1, 1, 0, 1, 1], "turns": 5, "in_mult": 1.15, "cache_r": 0.50, "out_mult": 1.10, "ttft": 490.0, "rl": 0},
        "bailian_qwen_payg":      {"pass_mask": [1, 1, 0, 1, 1, 1], "turns": 5, "in_mult": 1.25, "cache_r": 0.64, "out_mult": 1.15, "ttft": 420.0, "rl": 0},
        "bailian_token_plan":     {"pass_mask": [1, 1, 1, 1, 1, 1], "turns": 4, "in_mult": 1.00, "cache_r": 0.66, "out_mult": 1.00, "ttft": 580.0, "rl": 1},
        "ark_doubao_pro_payg":    {"pass_mask": [1, 1, 1, 1, 1, 1], "turns": 3, "in_mult": 0.92, "cache_r": 0.62, "out_mult": 0.90, "ttft": 510.0, "rl": 0},
        "tencent_hy4_payg":       {"pass_mask": [1, 1, 1, 0, 1, 1], "turns": 5, "in_mult": 1.18, "cache_r": 0.58, "out_mult": 1.10, "ttft": 610.0, "rl": 0},
        "zhipu_glm53_payg":       {"pass_mask": [1, 1, 1, 1, 1, 1], "turns": 4, "in_mult": 1.02, "cache_r": 0.61, "out_mult": 0.95, "ttft": 640.0, "rl": 0},
        "zhipu_coding_plan":      {"pass_mask": [1, 1, 1, 1, 1, 1], "turns": 4, "in_mult": 1.02, "cache_r": 0.61, "out_mult": 0.95, "ttft": 660.0, "rl": 0},
    }
    all_tasks = coding_tasks + office_tasks
    results: List[TaskRunResult] = []
    for prov in providers:
        prof = sim_profiles.get(prov["id"], {"pass_mask": [1]*len(all_tasks), "turns": 4, "in_mult": 1.0, "cache_r": 0.6, "out_mult": 1.0, "ttft": 550.0, "rl": 0})
        for idx, t in enumerate(all_tasks):
            base_in = 42000 if t["category"] == "coding_agent" else (28000 if t["category"] == "office_multiturn_cache" else 3500)
            base_out = 3800 if t["category"] == "coding_agent" else (1600 if t["category"] == "office_multiturn_cache" else 650)
            in_t = int(base_in * prof["in_mult"])
            ca_t = int(in_t * (prof["cache_r"] if t["category"] != "office_ifeval" else 0.0))
            ou_t = int(base_out * prof["out_mult"])
            ok = bool(prof["pass_mask"][idx % len(prof["pass_mask"])])
            results.append(
                TaskRunResult(
                    provider_id=prov["id"],
                    provider_name=prov["name"],
                    task_id=t["id"],
                    task_category=t["category"],
                    passed=ok,
                    turns=prof["turns"] if t["category"] == "coding_agent" else (3 if t["category"] == "office_multiturn_cache" else 1),
                    input_tokens=in_t,
                    cached_tokens=ca_t,
                    output_tokens=ou_t,
                    reasoning_tokens=int(ou_t * 0.35),
                    avg_ttft_ms=prof["ttft"],
                    total_time_s=round(prof["turns"] * 3.8, 1),
                    rate_limited_429=prof["rl"] if idx == 2 else 0,
                    detail="DEMO_PASS" if ok else "DEMO_RETRY_EXHAUSTED",
                )
            )
    demo_credits = {"bailian_token_plan": 185.0}
    return results, demo_credits


def resolve_provider_runtime(prov: Dict[str, Any]) -> Tuple[str, str, str]:
    base_url = os.environ.get(prov.get("base_url_env") or "", "").strip() or prov["base_url"]
    api_key = os.environ.get(prov["api_key_env"], "").strip()
    model = os.environ.get(prov.get("model_env") or "", "").strip() or prov["model"]
    return base_url, api_key, model


def aggregate_summary(
    providers: List[Dict[str, Any]],
    results: List[TaskRunResult],
    credits_delta_map: Dict[str, float],
    is_demo: bool,
) -> List[Dict[str, Any]]:
    summary_rows: List[Dict[str, Any]] = []
    for prov in providers:
        pid = prov["id"]
        p_res = [r for r in results if r.provider_id == pid]
        if not p_res:
            continue
        _, _, resolved_model = resolve_provider_runtime(prov)
        total_tasks = len(p_res)
        passed_tasks = sum(1 for r in p_res if r.passed)
        total_in = sum(r.input_tokens for r in p_res)
        total_cached = sum(r.cached_tokens for r in p_res)
        total_uncached = max(0, total_in - total_cached)
        total_out = sum(r.output_tokens for r in p_res)
        avg_ttft = round(statistics.mean([r.avg_ttft_ms for r in p_res if r.avg_ttft_ms > 0] or [0.0]), 1)
        rl_count = sum(r.rate_limited_429 for r in p_res)
        mode = prov.get("billing_mode", "payg_token")

        credits_used = 0.0
        plan_total_credits = float(prov.get("plan_total_credits") or 0.0)
        monthly_plan_rmb = float(prov.get("monthly_plan_rmb") or 0.0)
        p_in = float(prov.get("price_uncached_in_per_m") or 0.0)
        p_ca = float(prov.get("price_cached_in_per_m") or 0.0)
        p_ou = float(prov.get("price_out_per_m") or 0.0)
        disc = float(prov.get("discount_rate") or 1.0)

        if mode == "payg_token":
            total_cost_rmb = ((total_uncached * p_in + total_cached * p_ca + total_out * p_ou) / 1_000_000.0) * disc
        else:
            if pid in credits_delta_map:
                credits_used = float(credits_delta_map[pid])
            elif prov.get("zhipu_credit_weights"):
                w = prov["zhipu_credit_weights"]
                credits_used = round((total_uncached * w["in"] + total_cached * w["cached"] + total_out * w["out"]) / 10000.0, 2)
            total_cost_rmb = (credits_used / plan_total_credits) * monthly_plan_rmb if plan_total_credits > 0 else 0.0

        cpqt_rmb = (total_cost_rmb / passed_tasks) if passed_tasks > 0 else None
        summary_rows.append(
            {
                "provider_id": pid,
                "provider_name": prov["name"],
                "vendor": prov.get("vendor", prov["name"]),
                "model": resolved_model,
                "billing_mode": "按量Token" if mode == "payg_token" else "Credits套餐",
                "is_demo_data": is_demo,
                "total_tasks": total_tasks,
                "passed_tasks": passed_tasks,
                "pass_rate": round(passed_tasks / total_tasks, 4) if total_tasks else 0.0,
                "total_input_tokens": total_in,
                "cached_input_tokens": total_cached,
                "uncached_input_tokens": total_uncached,
                "cache_hit_rate": round(total_cached / total_in, 4) if total_in else 0.0,
                "output_tokens": total_out,
                "price_uncached_in_per_m": p_in,
                "price_cached_in_per_m": p_ca,
                "price_out_per_m": p_ou,
                "discount_rate": disc,
                "monthly_plan_rmb": monthly_plan_rmb,
                "plan_total_credits": plan_total_credits,
                "credits_used": credits_used,
                "total_cost_rmb": round(total_cost_rmb, 4),
                "cpqt_rmb": round(cpqt_rmb, 4) if cpqt_rmb is not None else None,
                "avg_ttft_ms": avg_ttft,
                "rate_limited_429": rl_count,
            }
        )
    return summary_rows


def write_reports(summary_rows: List[Dict[str, Any]], raw_results: List[TaskRunResult], is_demo: bool) -> Path:
    out_dir = ROOT / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "is_demo_simulation": is_demo,
        "summary": summary_rows,
        "task_runs": [asdict(r) for r in raw_results],
    }
    json_path = out_dir / "latest_summary.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = out_dir / "latest_cpqt_report.csv"
    if summary_rows:
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
            writer.writeheader()
            writer.writerows(summary_rows)

    tag = "【离线仿真自检数据 — 在 .env 填入真实 API Key 重跑即可输出实测报告】" if is_demo else "【真实 API 实测数据】"
    md_lines = [
        f"# 多通道同题完结成本（CPQT）评测报告 {tag}\n",
        "| 渠道与模型 | 计费模式 | 通过数/总数 | 通过率 | 缓存命中率 | 整轮总花费(元) | **单合格任务成本 CPQT(元)** | 平均首字TTFT(ms) | 429限流次数 |",
        "| --- | --- | :---: | :---: | :---: | ---: | ---: | ---: | :---: |",
    ]
    for r in sorted(summary_rows, key=lambda x: (x["cpqt_rmb"] is None, x["cpqt_rmb"] or 999999)):
        cpqt_str = f"¥{r['cpqt_rmb']:.4f}" if r["cpqt_rmb"] is not None else "未通过验收"
        md_lines.append(
            f"| {r['provider_name']} | {r['billing_mode']} | {r['passed_tasks']}/{r['total_tasks']} | "
            f"{r['pass_rate']*100:.1f}% | {r['cache_hit_rate']*100:.1f}% | ¥{r['total_cost_rmb']:.4f} | "
            f"**{cpqt_str}** | {r['avg_ttft_ms']:.0f} | {r['rate_limited_429']} |"
        )
    md_path = out_dir / "latest_cpqt_report.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print("\n".join(md_lines))
    print(f"\nSaved JSON -> {json_path}\nSaved Markdown -> {md_path}\nSaved CSV -> {csv_path}")
    return json_path


def main() -> None:
    load_dotenv_if_present(ROOT / ".env")
    default_cfg = ROOT / "config/providers.local.json"
    if not default_cfg.exists():
        default_cfg = ROOT / "config/providers.example.json"

    parser = argparse.ArgumentParser(description="Run Multi-Vendor Same-Task Cost (CPQT) Benchmark.")
    parser.add_argument("--config", default=str(default_cfg), help="Provider JSON config path")
    parser.add_argument("--demo-sim", action="store_true", help="Run full sandbox & grader self-test with simulated vendor usage")
    parser.add_argument("--credits-delta", default="{}", help='JSON map of credits consumed for credits_plan providers, e.g. \'{"bailian_token_plan": 210}\'')
    parser.add_argument("--only-provider", default="", help="Comma-separated provider IDs to run")
    args = parser.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    coding_tasks = json.loads((ROOT / "tasks/coding_tasks.json").read_text(encoding="utf-8"))
    office_tasks = json.loads((ROOT / "tasks/office_tasks.json").read_text(encoding="utf-8"))
    credits_map = json.loads(args.credits_delta)
    only_ids = {x.strip() for x in args.only_provider.split(",") if x.strip()}

    providers = cfg["providers"]
    if only_ids:
        providers = [p for p in providers if p["id"] in only_ids]

    if args.demo_sim:
        results, demo_c = run_demo_simulation(providers, coding_tasks, office_tasks)
        merged_credits = {**demo_c, **credits_map}
        summary = aggregate_summary(providers, results, merged_credits, is_demo=True)
        write_reports(summary, results, is_demo=True)
        return

    settings = cfg.get("benchmark_settings", {})
    max_turns = int(settings.get("max_agent_turns", 8))
    timeout_s = int(settings.get("request_timeout_sec", 90))
    temp = float(settings.get("temperature", 0.1))

    active_providers = []
    results = []
    for prov in providers:
        if not prov.get("enabled", True) and not only_ids:
            continue
        base_url, api_key, model_name = resolve_provider_runtime(prov)
        if not api_key:
            print(f"[SKIP] {prov['name']} — env var {prov['api_key_env']} not set.")
            continue
        active_providers.append(prov)
        client = OpenAICompatClient(base_url, api_key, model_name, timeout_sec=timeout_s, temperature=temp)
        print(f"\n>>> Running provider: {prov['name']} (model={model_name}, endpoint={base_url})")
        for ct in coding_tasks:
            r = run_coding_task_live(client, prov, ct, max_turns=max_turns)
            print(f"  [{ct['id']}] {'PASS' if r.passed else 'FAIL'} | turns={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) | out={r.output_tokens} | ttft={r.avg_ttft_ms}ms")
            results.append(r)
        for ot in office_tasks:
            r = run_office_task_live(client, prov, ot)
            print(f"  [{ot['id']}] {'PASS' if r.passed else 'FAIL'} | turns={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) | out={r.output_tokens} | ttft={r.avg_ttft_ms}ms")
            results.append(r)

    if not active_providers:
        print("No API keys found in environment or .env. Copy `.env.example` to `.env`, or run `--demo-sim` to preview full self-test.")
        sys.exit(1)

    summary = aggregate_summary(active_providers, results, credits_map, is_demo=False)
    write_reports(summary, results, is_demo=False)


if __name__ == "__main__":
    main()

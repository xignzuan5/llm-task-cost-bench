#!/usr/bin/env python3
"""Zero-dependency Multi-Vendor Same-Task Cost (CPQT) Benchmark Suite.

Cross-platform (macOS / Linux / Windows, Python 3.9+ stdlib only).
Supports:
  1. `openai_http` driver: Any OpenAI-compatible HTTP endpoint (company internal gateway/vLLM, Bailian, Ark, Tencent, Zhipu, Ollama)
  2. `opencode_cli` driver: Local `opencode run --format json` CLI agent with exact step token & cache telemetry
  3. `codex_cli` driver: Local OpenAI `codex exec --json` CLI agent (GPT-5 / GPT-6 series) with isolated sandbox & cache telemetry
  4. `workbuddy_cli` driver: Local WorkBuddy / WorkBuddy AI headless CLI (`codebuddy -p --output-format json`)

Unifies Pay-As-You-Go Token billing and Subscription Credits/Coding-Plan billing
into one procurement metric: CPQT (Cost Per Qualified Task in RMB).
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, asdict
import datetime as dt
import glob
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
import urllib.parse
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
    """Normalize usage fields across Bailian, Volcengine Ark, Tencent, Zhipu, DeepSeek, MiniMax, OpenAI, vLLM, LiteLLM."""
    if not usage:
        return 0, 0, 0, 0
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

    p_details = usage.get("prompt_tokens_details") or {}
    c_details = usage.get("completion_tokens_details") or {}

    cached = int(
        p_details.get("cached_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or usage.get("cached_input_tokens")
        or usage.get("cached_tokens")
        or 0
    )
    if in_tok == 0 and ("prompt_cache_hit_tokens" in usage or "prompt_cache_miss_tokens" in usage):
        in_tok = int(usage.get("prompt_cache_hit_tokens", 0)) + int(usage.get("prompt_cache_miss_tokens", 0))
    cached = min(cached, in_tok)

    reasoning = int(
        c_details.get("reasoning_tokens")
        or usage.get("reasoning_output_tokens")
        or usage.get("reasoning_tokens")
        or 0
    )
    return in_tok, cached, out_tok, reasoning


class OpenAICompatClient:
    """Pure-stdlib OpenAI-compatible Chat Completions client with SSE TTFT measurement, loopback proxy bypass & 429 tracking."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout_sec: int = 90, temperature: float = 0.1):
        self.endpoint = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec
        self.temperature = temperature
        host = (urllib.parse.urlparse(self.endpoint).hostname or "").lower()
        self._no_proxy = host in ("localhost", "127.0.0.1", "::1")

    def _open(self, req: urllib.request.Request):
        if self._no_proxy:
            return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=self.timeout_sec)
        return urllib.request.urlopen(req, timeout=self.timeout_sec)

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
                    time.sleep(min(10.0, 2.0 * (attempt + 1)))
                    continue
                if e.code in (400, 422) and payload.get("stream"):
                    payload.pop("stream_options", None)
                    payload["stream"] = False
                    continue
                body = e.read().decode("utf-8", errors="replace")[:400]
                raise RuntimeError(f"HTTP {e.code}: {body}") from e
        raise RuntimeError("Exceeded retry attempts due to HTTP 429 rate limiting")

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
        with self._open(req) as resp:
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


def find_opencode_bin() -> str:
    found = shutil.which("opencode")
    if found:
        return found
    cand = Path.home() / ".opencode/bin/opencode"
    if cand.exists():
        return str(cand)
    raise FileNotFoundError("`opencode` CLI not found in PATH or ~/.opencode/bin/opencode")


def find_codex_bin() -> str:
    """Locate a working `codex` CLI binary (preferring ~/.local/bin/codex over broken global npm shims)."""
    candidates: List[str] = []
    local_bin = Path.home() / ".local/bin/codex"
    if local_bin.exists():
        candidates.append(str(local_bin))
    which_bin = shutil.which("codex")
    if which_bin and which_bin not in candidates:
        candidates.append(which_bin)
    for cand in candidates:
        try:
            proc = subprocess.run([cand, "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
            if proc.returncode == 0:
                return cand
        except Exception:
            continue
    raise FileNotFoundError("Working `codex` CLI not found in ~/.local/bin/codex or PATH")


def run_opencode_cli_prompt(
    model: str,
    prompt: str,
    cwd: Path,
    timeout_sec: int = 120,
    session_id: Optional[str] = None,
    pure_text: bool = False,
) -> Tuple[str, Optional[str], int, int, int, int, int, List[float], int]:
    """Invoke `opencode run --format json` and parse exact step tokens, cache reads, TTFT, and output text."""
    oc_bin = find_opencode_bin()
    cmd = [oc_bin, "run", "--format", "json", "--pure", "-m", model, "--dir", str(cwd)]
    if not pure_text:
        cmd.append("--auto")
    if session_id:
        cmd.extend(["-s", session_id])
    cmd.append(prompt)

    env = os.environ.copy()
    nvm_bins = sorted(glob.glob(str(Path.home() / ".nvm/versions/node/*/bin")), reverse=True)
    if nvm_bins:
        env["PATH"] = nvm_bins[0] + os.pathsep + env.get("PATH", "")

    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout_sec)
        raw_out = proc.stdout.decode("utf-8", errors="replace")
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        raw_bytes = exc.stdout or b""
        raw_out = raw_bytes.decode("utf-8", errors="replace") if isinstance(raw_bytes, bytes) else str(raw_bytes)
        timed_out = True

    total_in = 0
    cached_in = 0
    out_tok = 0
    reas_tok = 0
    steps = 0
    rl_429 = 0
    sess_id = session_id
    texts: List[str] = []
    ttfts: List[float] = []
    last_step_start: Optional[int] = None

    for line in raw_out.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        if ev.get("sessionID"):
            sess_id = ev["sessionID"]
        etype = ev.get("type")
        part = ev.get("part") or {}
        if etype == "error":
            err_msg = json.dumps(ev, ensure_ascii=False).lower()
            if "429" in err_msg or "rate limit" in err_msg or "too many requests" in err_msg:
                rl_429 += 1
        elif etype == "step_start":
            last_step_start = ev.get("timestamp")
        elif etype == "text":
            texts.append(part.get("text") or "")
            t_info = part.get("time") or {}
            if last_step_start and t_info.get("start"):
                ttfts.append(max(1.0, float(t_info["start"] - last_step_start)))
                last_step_start = None
        elif etype == "step_finish":
            steps += 1
            tok = part.get("tokens") or {}
            uncached_step = int(tok.get("input") or 0)
            cache_obj = tok.get("cache") or {}
            cache_read = int(cache_obj.get("read") or 0)
            cache_write = int(cache_obj.get("write") or 0)
            step_out = int(tok.get("output") or 0)
            step_reas = int(tok.get("reasoning") or 0)
            # In OpenCode step_finish, `input` is uncached input, `cache.read` is cached input,
            # and `reasoning` is separate from `output` (all vendors bill reasoning at output token price).
            total_in += uncached_step + cache_read + cache_write
            cached_in += cache_read
            out_tok += step_out + step_reas
            reas_tok += step_reas

    if timed_out:
        texts.append("\n[TIMEOUT_AFTER_PARTIAL_STEPS]")
    return "".join(texts), sess_id, steps, total_in, cached_in, out_tok, reas_tok, ttfts, rl_429


def run_codex_cli_prompt(
    model: str,
    prompt: str,
    cwd: Path,
    timeout_sec: int = 180,
    session_id: Optional[str] = None,
    pure_text: bool = False,
    reasoning_effort: str = "medium",
    persist_session: bool = False,
) -> Tuple[str, Optional[str], int, int, int, int, int, List[float], int]:
    """Invoke `codex exec --json` (or `codex exec resume`) in a clean isolated config without host skills/plugins."""
    codex_bin = find_codex_bin()
    base_flags = [
        "--ignore-user-config",
        "--enable", "skip_host_skill_discovery",
        "--disable", "plugins",
        "--disable", "apps",
        "--skip-git-repo-check",
        "-c", 'approval_policy="never"',
        "-c", f'model_reasoning_effort="{reasoning_effort}"',
        "--json",
        "-m", model,
    ]
    if session_id:
        cmd = [codex_bin, "exec", "resume"] + base_flags + [session_id, prompt]
    else:
        sandbox_mode = "read-only" if pure_text else "workspace-write"
        cmd = [codex_bin, "exec"] + base_flags + ["-s", sandbox_mode, "-C", str(cwd)]
        if not persist_session:
            cmd.append("--ephemeral")
        cmd.append(prompt)

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout_sec)
        raw_out = proc.stdout.decode("utf-8", errors="replace")
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        raw_bytes = exc.stdout or b""
        raw_out = raw_bytes.decode("utf-8", errors="replace") if isinstance(raw_bytes, bytes) else str(raw_bytes)
        timed_out = True

    total_in = 0
    cached_in = 0
    out_tok = 0
    reas_tok = 0
    cmd_steps = 0
    turns_completed = 0
    rl_429 = 0
    sess_id = session_id
    agent_messages: List[str] = []
    ttfts: List[float] = []
    first_item_ms: Optional[float] = None

    for line in raw_out.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        if etype == "thread.started" and ev.get("thread_id"):
            sess_id = ev["thread_id"]
        elif etype == "item.completed":
            if first_item_ms is None:
                first_item_ms = (time.perf_counter() - t0) * 1000.0
            item = ev.get("item") or {}
            itype = item.get("type")
            if itype == "agent_message":
                txt = (item.get("text") or "").strip()
                if txt:
                    agent_messages.append(txt)
            elif itype == "command_execution":
                cmd_steps += 1
            elif itype == "error":
                emsg = (item.get("message") or "").lower()
                if "429" in emsg or "rate limit" in emsg or "too many requests" in emsg:
                    rl_429 += 1
        elif etype == "error":
            emsg = json.dumps(ev, ensure_ascii=False).lower()
            if "429" in emsg or "rate limit" in emsg or "too many requests" in emsg:
                rl_429 += 1
        elif etype == "turn.completed":
            turns_completed += 1
            u = ev.get("usage") or {}
            # In Codex Responses API usage, input_tokens already includes cached_input_tokens,
            # and output_tokens already includes reasoning_output_tokens.
            in_u = int(u.get("input_tokens") or 0)
            ca_u = int(u.get("cached_input_tokens") or 0)
            cw_u = int(u.get("cache_write_input_tokens") or 0)
            ou_u = int(u.get("output_tokens") or 0)
            re_u = int(u.get("reasoning_output_tokens") or 0)
            total_in += in_u + cw_u
            cached_in += min(ca_u, in_u)
            out_tok += max(ou_u, re_u)
            reas_tok += re_u

    if first_item_ms is not None:
        ttfts.append(round(first_item_ms, 1))
    steps = max(1, turns_completed + cmd_steps)
    final_text = agent_messages[-1] if (pure_text and agent_messages) else "\n".join(agent_messages)
    if timed_out:
        final_text += "\n[TIMEOUT_AFTER_PARTIAL_STEPS]"
    return final_text, sess_id, steps, total_in, cached_in, out_tok, reas_tok, ttfts, rl_429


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


def run_coding_task_opencode_cli(provider: Dict[str, Any], model_name: str, task: Dict[str, Any], timeout_sec: int) -> TaskRunResult:
    tmp_parent, wt_dir, ext_repo = prepare_isolated_workspace(task)
    t_start = time.perf_counter()
    try:
        prompt = (
            f"Working directory is `{wt_dir}`. {task['prompt']}\n"
            "Be concise and fast: directly read/edit the target file(s) in the current directory, run `python3 -m unittest` once to verify, and stop immediately without extra exploration."
        )
        _, _, steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = run_opencode_cli_prompt(
            model=model_name, prompt=prompt, cwd=wt_dir, timeout_sec=timeout_sec
        )
        passed, accept_out = run_hidden_acceptance(wt_dir, task.get("acceptance_test_code", ""), task.get("judge_command"))
    except subprocess.TimeoutExpired:
        steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = 0, 0, 0, 0, 0, [], 0
        passed, accept_out = False, "TIMEOUT"
    finally:
        cleanup_isolated_workspace(tmp_parent, wt_dir, ext_repo)

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=passed,
        turns=max(1, steps),
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if passed else (accept_out.splitlines()[-1] if accept_out else "FAIL"),
    )


def run_office_task_opencode_cli(provider: Dict[str, Any], model_name: str, task: Dict[str, Any], timeout_sec: int) -> TaskRunResult:
    tmp_dir = Path(tempfile.mkdtemp(prefix="cpqt_office_"))
    t_start = time.perf_counter()
    in_tok = cached_tok = out_tok = reas_tok = rl_429 = total_steps = 0
    ttfts: List[float] = []
    try:
        if task["category"] == "office_multiturn_cache":
            long_doc = "\n\n".join(
                [f"【参考长文档附录区块 {i+1}】\n" + task["shared_document"] for i in range(int(task.get("shared_context_repeat", 6)))]
            )
            sess_id: Optional[str] = None
            all_ok = True
            for idx, t_item in enumerate(task["turns"]):
                p_text = (long_doc + "\n\n" + t_item["user"]) if idx == 0 else t_item["user"]
                p_text += "\n请直接回答文本，不要调用任何文件或命令工具。"
                txt, sess_id, steps, i_t, c_t, o_t, r_t, t_list, rl = run_opencode_cli_prompt(
                    model=model_name, prompt=p_text, cwd=tmp_dir, timeout_sec=timeout_sec, session_id=sess_id, pure_text=True
                )
                in_tok += i_t
                cached_tok += c_t
                out_tok += o_t
                reas_tok += r_t
                rl_429 += rl
                total_steps += max(1, steps)
                ttfts.extend(t_list)
                if not grade_office_dpa(idx, txt):
                    all_ok = False
        else:
            p_text = task["prompt"] + "\n请直接输出正文，不要调用任何工具。"
            txt, _, steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = run_opencode_cli_prompt(
                model=model_name, prompt=p_text, cwd=tmp_dir, timeout_sec=timeout_sec, pure_text=True
            )
            total_steps = max(1, steps)
            all_ok = grade_ifeval_brief(txt)
    except subprocess.TimeoutExpired:
        all_ok = False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=all_ok,
        turns=total_steps,
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if all_ok else "Failed deterministic check",
    )


def run_coding_task_codex_cli(provider: Dict[str, Any], model_name: str, task: Dict[str, Any], timeout_sec: int) -> TaskRunResult:
    tmp_parent, wt_dir, ext_repo = prepare_isolated_workspace(task)
    t_start = time.perf_counter()
    effort = str(provider.get("reasoning_effort") or "medium")
    try:
        prompt = (
            f"Working directory is `{wt_dir}`. {task['prompt']}\n"
            "Be concise and fast: directly inspect/edit `gateway_core.py` in the current directory, run `python3 -m unittest` once to verify, and reply DONE immediately without extra exploration."
        )
        _, _, steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = run_codex_cli_prompt(
            model=model_name, prompt=prompt, cwd=wt_dir, timeout_sec=timeout_sec, pure_text=False, reasoning_effort=effort
        )
        passed, accept_out = run_hidden_acceptance(wt_dir, task.get("acceptance_test_code", ""), task.get("judge_command"))
    except subprocess.TimeoutExpired:
        steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = 0, 0, 0, 0, 0, [], 0
        passed, accept_out = False, "TIMEOUT"
    finally:
        cleanup_isolated_workspace(tmp_parent, wt_dir, ext_repo)

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=passed,
        turns=max(1, steps),
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if passed else (accept_out.splitlines()[-1] if accept_out else "FAIL"),
    )


def run_office_task_codex_cli(provider: Dict[str, Any], model_name: str, task: Dict[str, Any], timeout_sec: int) -> TaskRunResult:
    tmp_dir = Path(tempfile.mkdtemp(prefix="cpqt_office_codex_"))
    t_start = time.perf_counter()
    in_tok = cached_tok = out_tok = reas_tok = rl_429 = total_steps = 0
    ttfts: List[float] = []
    effort = str(provider.get("office_reasoning_effort") or "low")
    try:
        if task["category"] == "office_multiturn_cache":
            long_doc = "\n\n".join(
                [f"【参考长文档附录区块 {i+1}】\n" + task["shared_document"] for i in range(int(task.get("shared_context_repeat", 6)))]
            )
            sess_id: Optional[str] = None
            all_ok = True
            for idx, t_item in enumerate(task["turns"]):
                p_text = (long_doc + "\n\n" + t_item["user"]) if idx == 0 else t_item["user"]
                p_text += "\n请直接输出要求的 JSON 文本，严禁调用任何 shell 命令或工具。"
                txt, sess_id, steps, i_t, c_t, o_t, r_t, t_list, rl = run_codex_cli_prompt(
                    model=model_name,
                    prompt=p_text,
                    cwd=tmp_dir,
                    timeout_sec=timeout_sec,
                    session_id=sess_id,
                    pure_text=True,
                    reasoning_effort=effort,
                    persist_session=True,
                )
                in_tok += i_t
                cached_tok += c_t
                out_tok += o_t
                reas_tok += r_t
                rl_429 += rl
                total_steps += max(1, steps)
                ttfts.extend(t_list)
                if not grade_office_dpa(idx, txt):
                    all_ok = False
        else:
            p_text = task["prompt"] + "\n请直接输出最终简报正文（不要包含任何前后解释文字，严禁调用任何命令或工具）。"
            txt, _, steps, in_tok, cached_tok, out_tok, reas_tok, ttfts, rl_429 = run_codex_cli_prompt(
                model=model_name,
                prompt=p_text,
                cwd=tmp_dir,
                timeout_sec=timeout_sec,
                pure_text=True,
                reasoning_effort=effort,
                persist_session=False,
            )
            total_steps = max(1, steps)
            all_ok = grade_ifeval_brief(txt)
    except subprocess.TimeoutExpired:
        all_ok = False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return TaskRunResult(
        provider_id=provider["id"],
        provider_name=provider["name"],
        task_id=task["id"],
        task_category=task["category"],
        passed=all_ok,
        turns=total_steps,
        input_tokens=in_tok,
        cached_tokens=cached_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        avg_ttft_ms=round(statistics.mean(ttfts), 1) if ttfts else 0.0,
        total_time_s=round(time.perf_counter() - t_start, 2),
        rate_limited_429=rl_429,
        detail="PASS" if all_ok else "Failed deterministic check",
    )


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
    n = len(text.strip())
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
    return results, {"bailian_token_plan": 185.0}


def resolve_provider_runtime(prov: Dict[str, Any]) -> Tuple[str, str, str, str]:
    driver = prov.get("driver", "openai_http")
    base_url = os.environ.get(prov.get("base_url_env") or "", "").strip() or prov.get("base_url", "")
    api_key = os.environ.get(prov.get("api_key_env") or "", "").strip() if prov.get("api_key_env") else "cli"
    model = os.environ.get(prov.get("model_env") or "", "").strip() or prov["model"]
    return driver, base_url, api_key, model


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
        _, _, _, resolved_model = resolve_provider_runtime(prov)
        total_tasks = len(p_res)
        passed_tasks = sum(1 for r in p_res if r.passed)
        total_in = sum(r.input_tokens for r in p_res)
        total_cached = sum(r.cached_tokens for r in p_res)
        total_uncached = max(0, total_in - total_cached)
        total_out = sum(r.output_tokens for r in p_res)
        total_reas = sum(r.reasoning_tokens for r in p_res)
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
                "reasoning_tokens": total_reas,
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

    tag = "【离线仿真自检数据 — 在 .env 填入真实 API Key 重跑即可输出实测报告】" if is_demo else "【真实在线模型实测数据】"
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
    parser.add_argument("--append-summary", action="store_true", help="Merge new provider runs into existing results/latest_summary.json")
    parser.add_argument("--parallel-providers", type=int, default=3, help="Number of providers to benchmark concurrently (default: 3)")
    args = parser.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    all_cfg_providers = cfg["providers"]
    coding_tasks = json.loads((ROOT / "tasks/coding_tasks.json").read_text(encoding="utf-8"))
    office_tasks = json.loads((ROOT / "tasks/office_tasks.json").read_text(encoding="utf-8"))
    credits_map = json.loads(args.credits_delta)
    only_ids = {x.strip() for x in args.only_provider.split(",") if x.strip()}

    providers = all_cfg_providers
    if only_ids:
        providers = [p for p in all_cfg_providers if p["id"] in only_ids]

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
    for prov in providers:
        if not prov.get("enabled", True) and not only_ids:
            continue
        driver, base_url, api_key, model_name = resolve_provider_runtime(prov)
        if driver == "openai_http" and not api_key:
            print(f"[SKIP] {prov['name']} — env var {prov.get('api_key_env')} not set.")
            continue
        active_providers.append(prov)

    if not active_providers:
        print("No active providers configured. Copy `.env.example` to `.env`, or run `--demo-sim`.")
        sys.exit(1)

    def _run_one_provider(prov: Dict[str, Any]) -> List[TaskRunResult]:
        driver, base_url, api_key, model_name = resolve_provider_runtime(prov)
        prov_results: List[TaskRunResult] = []
        print(f">>> Starting provider: {prov['name']} (driver={driver}, model={model_name})", flush=True)
        if driver == "opencode_cli":
            for ct in coding_tasks:
                r = run_coding_task_opencode_cli(prov, model_name, ct, timeout_sec=timeout_s)
                print(
                    f"  [{prov['id']} | {ct['id']}] {'PASS' if r.passed else 'FAIL'} | steps={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} (reas={r.reasoning_tokens}) | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
            for ot in office_tasks:
                r = run_office_task_opencode_cli(prov, model_name, ot, timeout_sec=timeout_s)
                print(
                    f"  [{prov['id']} | {ot['id']}] {'PASS' if r.passed else 'FAIL'} | steps={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} (reas={r.reasoning_tokens}) | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
        elif driver == "codex_cli":
            for ct in coding_tasks:
                r = run_coding_task_codex_cli(prov, model_name, ct, timeout_sec=timeout_s)
                print(
                    f"  [{prov['id']} | {ct['id']}] {'PASS' if r.passed else 'FAIL'} | steps={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} (reas={r.reasoning_tokens}) | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
            for ot in office_tasks:
                r = run_office_task_codex_cli(prov, model_name, ot, timeout_sec=timeout_s)
                print(
                    f"  [{prov['id']} | {ot['id']}] {'PASS' if r.passed else 'FAIL'} | steps={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} (reas={r.reasoning_tokens}) | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
        else:
            client = OpenAICompatClient(base_url, api_key, model_name, timeout_sec=timeout_s, temperature=temp)
            for ct in coding_tasks:
                r = run_coding_task_live(client, prov, ct, max_turns=max_turns)
                print(
                    f"  [{prov['id']} | {ct['id']}] {'PASS' if r.passed else 'FAIL'} | turns={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} | ttft={r.avg_ttft_ms}ms | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
            for ot in office_tasks:
                r = run_office_task_live(client, prov, ot)
                print(
                    f"  [{prov['id']} | {ot['id']}] {'PASS' if r.passed else 'FAIL'} | turns={r.turns} | in={r.input_tokens} (cached={r.cached_tokens}) "
                    f"| out={r.output_tokens} | ttft={r.avg_ttft_ms}ms | time={r.total_time_s}s",
                    flush=True,
                )
                prov_results.append(r)
        return prov_results

    new_results: List[TaskRunResult] = []
    # `opencode` shares a single SQLite DB (`~/.local/share/opencode`) so serialize `opencode_cli`;
    # `codex_cli` uses independent UUID session files and isolated temp workspaces so 2 concurrent workers are safe.
    has_opencode = any(p.get("driver") == "opencode_cli" for p in active_providers)
    has_codex = any(p.get("driver") == "codex_cli" for p in active_providers)
    if has_opencode:
        effective_parallel = 1
    elif has_codex:
        effective_parallel = min(2, args.parallel_providers)
    else:
        effective_parallel = args.parallel_providers
    workers = max(1, min(effective_parallel, len(active_providers)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for prov_res in pool.map(_run_one_provider, active_providers):
            new_results.extend(prov_res)

    combined_results = new_results
    summary_providers = active_providers
    existing_json = ROOT / "results/latest_summary.json"
    if args.append_summary and existing_json.exists():
        old_payload = json.loads(existing_json.read_text(encoding="utf-8"))
        new_pids = {p["id"] for p in active_providers}
        kept_old: List[TaskRunResult] = []
        for raw_r in old_payload.get("task_runs", []):
            if raw_r["provider_id"] not in new_pids:
                kept_old.append(TaskRunResult(**raw_r))
        combined_results = kept_old + new_results
        present_pids = {r.provider_id for r in combined_results}
        summary_providers = [p for p in all_cfg_providers if p["id"] in present_pids]

    summary = aggregate_summary(summary_providers, combined_results, credits_map, is_demo=False)
    write_reports(summary, combined_results, is_demo=False)


if __name__ == "__main__":
    main()

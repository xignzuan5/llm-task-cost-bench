# AGENTS.md — Instructions for AI Coding Assistants

When a user clones this repository onto their company computer and asks you (Claude Code, Cursor, Codex, Antigravity, Aider, Trae, Windsurf, etc.) to benchmark their company's LLM or compare vendors:

1. **Read `SKILL.md` and `README.md` first.**
2. **Never commit API keys or internal URLs**: Put all keys and internal endpoints in `.env` and `config/providers.local.json` (both are gitignored; `run_benchmark.py` loads them automatically).
3. **Zero pip dependencies required**: Run directly with standard Python 3.9+ (`python3 run_benchmark.py` on macOS/Linux, `python run_benchmark.py` on Windows).
4. **Adding company codebase tasks safely**: Follow `tasks/custom_repo_task.example.json`. `run_benchmark.py` uses detached `git worktree` sandboxes so the company's local repository is never modified.

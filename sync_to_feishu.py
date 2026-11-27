#!/usr/bin/env python3
"""Optional Feishu/Lark Sheets sync utility for CPQT benchmark results.

Reads `FEISHU_SPREADSHEET_TOKEN` from `.env` or `--spreadsheet-token` and creates/updates
sub-sheet `单任务成本实测CPQT` via `lark-cli` with live formulas.
"""

import argparse
import glob
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Optional

from run_benchmark import load_dotenv_if_present

ROOT = Path(__file__).resolve().parent
SHEET_TITLE = "单任务成本实测CPQT"


def find_lark_cli(explicit: str = "") -> str:
    if explicit:
        return explicit
    found = shutil.which("lark-cli")
    if found:
        return found
    nvm_candidates = sorted(glob.glob(str(Path.home() / ".nvm/versions/node/*/bin/lark-cli")), reverse=True)
    if nvm_candidates:
        return nvm_candidates[0]
    raise FileNotFoundError("`lark-cli` not found in PATH. Install via https://github.com/larksuite/cli or view CSV/Markdown reports in `results/`.")


def run_lark(lark_bin: str, args: list, stdin_obj=None) -> dict:
    cmd = [lark_bin] + args
    inp = None
    if stdin_obj is not None:
        inp = (json.dumps(stdin_obj, ensure_ascii=False) if not isinstance(stdin_obj, str) else stdin_obj).encode("utf-8")
    proc = subprocess.run(cmd, input=inp, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        print(f"lark-cli error rc={proc.returncode}: {' '.join(args)}\n{out}\n{err}", file=sys.stderr)
        sys.exit(proc.returncode)
    return json.loads(out) if out else {}


def cv(v):
    return {} if v is None or v == "" else {"value": v}


def cf(f):
    return {"formula": f}


def main() -> None:
    load_dotenv_if_present(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Sync CPQT benchmark summary to a Feishu spreadsheet.")
    parser.add_argument("--summary", default=str(ROOT / "results/latest_summary.json"), help="Path to latest_summary.json")
    parser.add_argument("--spreadsheet-token", default=os.environ.get("FEISHU_SPREADSHEET_TOKEN", ""), help="Target Feishu spreadsheet token (or set FEISHU_SPREADSHEET_TOKEN in .env)")
    parser.add_argument("--lark-bin", default=os.environ.get("LARK_CLI_BIN", ""), help="Optional explicit path to lark-cli")
    parser.add_argument("--clear-demo-values", action="store_true", help="Write template structure with zeroed measured cells")
    args = parser.parse_args()

    if not args.spreadsheet_token:
        print("Error: --spreadsheet-token or FEISHU_SPREADSHEET_TOKEN in .env is required to sync to Feishu.", file=sys.stderr)
        sys.exit(1)

    lark_bin = find_lark_cli(args.lark_bin)
    payload = json.loads(Path(args.summary).read_text(encoding="utf-8"))
    is_demo = bool(payload.get("is_demo_simulation"))
    rows_data = payload.get("summary", [])

    wb = run_lark(lark_bin, ["sheets", "+workbook-info", "--as", "user", "--spreadsheet-token", args.spreadsheet_token])["data"]
    existing = {s.get("title") or s.get("sheet_name"): s["sheet_id"] for s in wb["sheets"]}
    if SHEET_TITLE not in existing:
        run_lark(
            lark_bin,
            [
                "sheets", "+sheet-create", "--as", "user",
                "--spreadsheet-token", args.spreadsheet_token,
                "--title", SHEET_TITLE,
                "--index", "3",
                "--row-count", "50",
                "--col-count", "20",
            ],
        )
        wb = run_lark(lark_bin, ["sheets", "+workbook-info", "--as", "user", "--spreadsheet-token", args.spreadsheet_token])["data"]
        existing = {s.get("title") or s.get("sheet_name"): s["sheet_id"] for s in wb["sheets"]}

    sid = existing[SHEET_TITLE]
    run_lark(
        lark_bin,
        ["sheets", "+sheet-set-tab-color", "--as", "user", "--spreadsheet-token", args.spreadsheet_token, "--sheet-id", sid, "--color", "#2E6B9E"],
    )

    banner_status = (
        "⚠️ 当前表内为【离线仿真演示数据】（用于验证双口径公式闭环）；在本地配置真实测试 Key 运行 run_benchmark.py && sync_to_feishu.py 后即自动覆盖为真实实测值。"
        if is_demo and not args.clear_demo_values
        else "✅ 当前表内为本地基准测试集实测回写数据（黄色格也可直接在飞书内手填修改，右侧 CPQT 与排名实时重算）。"
    )

    headers = [
        "测试通道与模型",
        "计费模式",
        "总测试题数",
        "一次验收通过数",
        "任务通过率",
        "未命中输入(Token)",
        "缓存命中输入(Token)",
        "实测缓存命中率",
        "计费输出(Token)",
        "未命中/缓存/输出单价(元/M)",
        "协议折扣或套餐常规月费(元)",
        "套餐月总Credits",
        "本轮实扣Credits",
        "整轮实测总花费(元)",
        "单合格任务真实成本CPQT(元)",
        "平均首字延迟TTFT(ms)",
        "429限流次数",
        "CPQT性价比排名",
    ]

    grid = [
        [cv("大模型采购验货：Token 按量与 Credits 套餐同题完结成本（CPQT）实测对比表")],
        [cv(banner_status)],
        [cv("统一折算公式：按量渠道总花费 = [(未命中输入×输入价 + 缓存命中×缓存价 + 输出×输出价)/10^6] × 折扣率；Credits套餐总花费 = (本轮实扣Credits ÷ 套餐月总Credits) × 常规续费月租。单合格任务成本 CPQT = 整轮总花费 ÷ 验收通过题数（含失败重试损耗）。")],
        [cv(h) for h in headers],
    ]

    n_items = len(rows_data)
    end_row = 4 + n_items
    for idx, item in enumerate(rows_data, start=5):
        mode_str = item["billing_mode"]
        p_in = item["price_uncached_in_per_m"]
        p_ca = item["price_cached_in_per_m"]
        p_ou = item["price_out_per_m"]
        if mode_str == "按量Token":
            cost_formula = f"=((F{idx}*{p_in}+G{idx}*{p_ca}+I{idx}*{p_ou})/1000000)*K{idx}"
            price_desc = f"{p_in:.2f} / {p_ca:.2f} / {p_ou:.2f}"
            k_val = item["discount_rate"]
            l_val = ""
            m_val = ""
        else:
            cost_formula = f"=IF(L{idx}>0,(M{idx}/L{idx})*K{idx},0)"
            price_desc = "按套餐Credits折算"
            k_val = item["monthly_plan_rmb"]
            l_val = item["plan_total_credits"]
            m_val = 0 if args.clear_demo_values else item["credits_used"]

        grid.append(
            [
                cv(item["provider_name"]),
                cv(mode_str),
                cv(item["total_tasks"]),
                cv(0 if args.clear_demo_values else item["passed_tasks"]),
                cf(f"=IF(C{idx}>0,D{idx}/C{idx},0)"),
                cv(0 if args.clear_demo_values else item["uncached_input_tokens"]),
                cv(0 if args.clear_demo_values else item["cached_input_tokens"]),
                cf(f"=IF((F{idx}+G{idx})>0,G{idx}/(F{idx}+G{idx}),0)"),
                cv(0 if args.clear_demo_values else item["output_tokens"]),
                cv(price_desc),
                cv(k_val),
                cv(l_val),
                cv(m_val),
                cf(cost_formula),
                cf(f"=IF(D{idx}>0,N{idx}/D{idx},999999)"),
                cv(0 if args.clear_demo_values else item["avg_ttft_ms"]),
                cv(0 if args.clear_demo_values else item["rate_limited_429"]),
                cf(f"=IF(D{idx}>0,RANK(O{idx},$O$5:$O${end_row},1),\"未达标\")"),
            ]
        )

    run_lark(
        lark_bin,
        [
            "sheets", "+cells-set", "--as", "user",
            "--spreadsheet-token", args.spreadsheet_token,
            "--sheet-id", sid,
            "--range", "A1",
            "--cells", "-",
        ],
        stdin_obj=grid,
    )

    sinfo = run_lark(
        lark_bin,
        ["sheets", "+sheet-info", "--as", "user", "--spreadsheet-token", args.spreadsheet_token, "--sheet-id", sid],
    )["data"]
    already_merged = {m.get("range") for m in (sinfo.get("merged_cells") or [])}
    desired_merges = [{"range": r} for r in ("A1:R1", "A2:R2", "A3:R3") if r not in already_merged]

    thin = {"style": "solid", "weight": "thin", "color": "#D0D7DE"}
    style_entry = {
        "name": SHEET_TITLE,
        "cell_styles": [
            {"range": f"A1:R{end_row}", "font_family": "PingFang SC", "font_size": 10, "font_color": "#173043", "vertical_alignment": "middle", "word_wrap": "auto-wrap"},
            {"range": "A1:R1", "font_size": 16, "font_weight": "bold", "font_color": "#18344A"},
            {"range": "A2:R2", "font_size": 10, "font_weight": "bold", "font_color": "#B54708" if is_demo else "#0F7B0F", "background_color": "#FFF8E6" if is_demo else "#ECFDF3"},
            {"range": "A3:R3", "font_size": 10, "font_color": "#475A66"},
            {"range": "A4:R4", "background_color": "#18344A", "font_color": "#FFFFFF", "font_weight": "bold", "horizontal_alignment": "center", "border": thin},
            {"range": f"A5:R{end_row}", "border": thin},
            {"range": f"B5:B{end_row}", "horizontal_alignment": "center"},
            {"range": f"C5:D{end_row}", "background_color": "#FEECB8", "font_color": "#154F86", "font_weight": "bold", "horizontal_alignment": "right", "number_format": "#,##0"},
            {"range": f"E5:E{end_row}", "horizontal_alignment": "right", "number_format": "0.0%"},
            {"range": f"F5:G{end_row}", "background_color": "#FEECB8", "font_color": "#154F86", "horizontal_alignment": "right", "number_format": "#,##0"},
            {"range": f"H5:H{end_row}", "horizontal_alignment": "right", "number_format": "0.0%"},
            {"range": f"I5:I{end_row}", "background_color": "#FEECB8", "font_color": "#154F86", "horizontal_alignment": "right", "number_format": "#,##0"},
            {"range": f"J5:J{end_row}", "horizontal_alignment": "center"},
            {"range": f"K5:M{end_row}", "background_color": "#FEECB8", "font_color": "#154F86", "horizontal_alignment": "right", "number_format": "#,##0.00"},
            {"range": f"N5:O{end_row}", "background_color": "#EBF1F8", "font_weight": "bold", "horizontal_alignment": "right", "number_format": "¥#,##0.0000"},
            {"range": f"P5:Q{end_row}", "horizontal_alignment": "right", "number_format": "#,##0"},
            {"range": f"R5:R{end_row}", "background_color": "#F2F8F7", "font_weight": "bold", "horizontal_alignment": "center", "number_format": "0"},
        ],
        "row_sizes": [
            {"range": "1:1", "size": 36},
            {"range": "2:3", "size": 28},
            {"range": "4:4", "size": 36},
            {"range": f"5:{end_row}", "size": 32},
        ],
        "col_sizes": [
            {"range": "A:A", "size": 230},
            {"range": "B:B", "size": 100},
            {"range": "C:E", "size": 95},
            {"range": "F:I", "size": 120},
            {"range": "J:J", "size": 145},
            {"range": "K:M", "size": 125},
            {"range": "N:O", "size": 145},
            {"range": "P:R", "size": 110},
        ],
        "freeze": {"rows": 4, "cols": 2},
    }
    if desired_merges:
        style_entry["cell_merges"] = desired_merges

    run_lark(lark_bin, ["sheets", "+styles-put", "--as", "user", "--spreadsheet-token", args.spreadsheet_token, "--styles", "-"], stdin_obj={"styles": [style_entry]})

    vf = run_lark(
        lark_bin,
        [
            "sheets", "+formula-verify", "--as", "user",
            "--spreadsheet-token", args.spreadsheet_token,
            "--sheet-name", SHEET_TITLE,
            "--range", f"A1:R{end_row}",
            "--exit-on-error",
        ],
    )
    print(f"Synced to Feishu sheet '{SHEET_TITLE}' (sheet_id={sid}) | formula-verify:", json.dumps(vf["data"], ensure_ascii=False))


if __name__ == "__main__":
    main()

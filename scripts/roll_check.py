# -*- coding: utf-8 -*-
"""换月检查：记录主力合约切换，并把换月备注回填到历史表/CSV。

评分已改为「直接用当前主力合约自己的日线」，所以换月时不需要再做复权平移；
这里只负责：
1. 对比当前主力合约与 data/contracts.json
2. 发现变化 → 记到 data/rolls.json（{品种: [{date, from, to}]}）
3. 把当天该品种的历史记录（CSV + 飞书两张历史表）的「备注」填成换月说明
4. 更新 contracts.json

用法：python scripts/roll_check.py [--dry-run]
"""
import argparse
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import akdata as akd
import config as cfg
from feishu import Feishu, as_text, ms_to_str, now_ms

CONTRACT_FILE = os.path.join(cfg.DATA_DIR, "contracts.json")
ROLL_FILE = os.path.join(cfg.DATA_DIR, "rolls.json")
H = cfg.HIST_FIELDS


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def backfill_csv(name, day_str, note):
    """把 CSV 里该品种当天的行补上备注。"""
    changed = 0
    for tname in cfg.HISTORY_SPLIT:
        path = os.path.join(cfg.DATA_DIR, f"{tname}.csv")
        if not os.path.exists(path):
            continue
        df = pd.read_csv(path, encoding="utf-8-sig", dtype={"时间": str})
        if df.empty:
            continue
        if "备注" not in df.columns:
            df["备注"] = ""
        mask = (df["品种"].astype(str) == name) & df["时间"].astype(str).str.startswith(day_str)
        if not mask.any():
            continue
        df.loc[mask, "备注"] = note
        df.to_csv(path, index=False, encoding="utf-8-sig")
        changed += int(mask.sum())
    return changed


def backfill_feishu(fs, name, day_str, note):
    """把飞书历史表里该品种当天的行补上备注。"""
    changed = 0
    for tname in cfg.HISTORY_SPLIT:
        rows = fs.read(tname)
        hits = []
        for r in rows:
            if as_text(r.get(H["name"])) != name:
                continue
            ts = r.get(H["time"])
            if ts and ms_to_str(ts)[:10] == day_str:
                hits.append({"record_id": r["_id"], "fields": {H["note"]: note}})
        if hits:
            fs.batch_update(cfg.TABLES[tname], hits)
            changed += len(hits)
    return changed


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    fs = Feishu()
    rows = fs.read("monitor")
    old_map = load_json(CONTRACT_FILE, {})
    rolls = load_json(ROLL_FILE, {})
    today_str = ms_to_str(now_ms())[:10]

    changed = []
    for r in rows:
        name = as_text(r.get(cfg.MONITOR_FIELDS["name"]))
        code = as_text(r.get(cfg.MONITOR_FIELDS["code"]))
        if not name or not code:
            continue
        quote = akd.get_quote(code) or {}
        cur = quote.get("contract")
        if not cur:
            continue
        prev = old_map.get(name)
        if prev and prev != cur:
            note = f"换月：{prev}→{cur}（{today_str}）"
            entry = {"date": today_str, "from": prev, "to": cur}
            lst = rolls.setdefault(name, [])
            if not any(x.get("date") == today_str and x.get("to") == cur for x in lst):
                lst.append(entry)
            changed.append((name, prev, cur, note))
            if not args.dry_run:
                n_csv = backfill_csv(name, today_str, note)
                n_fs = backfill_feishu(fs, name, today_str, note)
                print(f"[换月] {name}: {prev} -> {cur}  回填 CSV {n_csv} 行 / 飞书 {n_fs} 行")
        old_map[name] = cur

    if not args.dry_run:
        save_json(CONTRACT_FILE, old_map)
        save_json(ROLL_FILE, rolls)

    print(f"检查 {len(old_map)} 个品种，换月 {len(changed)} 个")
    for c in changed:
        print("  ", c[0], c[1], "->", c[2])


if __name__ == "__main__":
    main()

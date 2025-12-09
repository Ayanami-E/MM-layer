# mm_router4_judge.py
import os
import json
import argparse
from typing import List, Dict, Any

from judgers import judge_item


def main():
    parser = argparse.ArgumentParser(
        description="L4：对每个 item 做审判/打分（基于 L3 的 engine_output.metrics）"
    )
    parser.add_argument(
        "--in_json",
        default=os.path.join("mm_router_routed", "all_with_results.json"),
        help="L3 输出的 all_with_results.json（默认: mm_router_routed/all_with_results.json）",
    )
    parser.add_argument(
        "--out_json",
        default=os.path.join("mm_router_routed", "all_with_scores.json"),
        help="L4 输出路径（默认: mm_router_routed/all_with_scores.json）",
    )

    args = parser.parse_args()

    if not os.path.exists(args.in_json):
        raise FileNotFoundError(args.in_json)

    with open(args.in_json, "r", encoding="utf-8") as f:
        items: List[Dict[str, Any]] = json.load(f)

    num_scored = 0
    for it in items:
        try:
            j = judge_item(it)
            it["judge"] = j
            num_scored += 1
        except Exception as e:
            it["judge_error"] = str(e)

    os.makedirs(os.path.dirname(args.out_json), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    print(f"已对 {num_scored}/{len(items)} 个 item 生成 judge 结果。")
    print(f"L4 输出已写入: {args.out_json}")


if __name__ == "__main__":
    main()

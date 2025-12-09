# mm_router5_aggregate.py
import os
import json
import argparse
from typing import List, Dict, Any, DefaultDict
from collections import defaultdict


def _safe_overall_score(item: Dict[str, Any]) -> float | None:
    judge = item.get("judge")
    if not isinstance(judge, dict):
        return None
    v = judge.get("score_overall")
    try:
        return float(v)
    except Exception:
        return None


def _safe_dim_metrics(item: Dict[str, Any]) -> Dict[str, float]:
    judge = item.get("judge") or {}
    m = judge.get("metrics") or {}
    if not isinstance(m, dict):
        return {}
    out: Dict[str, float] = {}
    for k, v in m.items():
        try:
            out[k] = float(v)
        except Exception:
            continue
    return out


def main():
    parser = argparse.ArgumentParser(
        description="L5：根据 all_with_scores.json 做文档级 final score 汇总"
    )
    parser.add_argument(
        "--in_json",
        default=os.path.join("mm_router_routed", "all_with_scores.json"),
        help="L4 输出的 all_with_scores.json（默认: mm_router_routed/all_with_scores.json）",
    )
    parser.add_argument(
        "--out_json",
        default=os.path.join("mm_router_routed", "final_summary.json"),
        help="L5 汇总输出路径（默认: mm_router_routed/final_summary.json）",
    )

    args = parser.parse_args()

    if not os.path.exists(args.in_json):
        raise FileNotFoundError(args.in_json)

    with open(args.in_json, "r", encoding="utf-8") as f:
        items: List[Dict[str, Any]] = json.load(f)

    n_total = len(items)

    scores_all: List[float] = []
    scores_by_type: DefaultDict[str, List[float]] = defaultdict(list)
    counts_by_type: DefaultDict[str, int] = defaultdict(int)
    scores_by_judge: DefaultDict[str, List[float]] = defaultdict(list)

    dim_metrics_all: DefaultDict[str, List[float]] = defaultdict(list)

    for it in items:
        t = (it.get("type_final") or it.get("type") or "photo").lower()
        counts_by_type[t] += 1

        judge = it.get("judge") or {}
        judge_name = str(judge.get("judge_name", "unknown"))

        overall = _safe_overall_score(it)
        if overall is not None:
            scores_all.append(overall)
            scores_by_type[t].append(overall)
            scores_by_judge[judge_name].append(overall)

        dims = _safe_dim_metrics(it)
        for k, v in dims.items():
            dim_metrics_all[k].append(v)

    def avg(lst: List[float]) -> float | None:
        if not lst:
            return None
        return sum(lst) / len(lst)

    summary: Dict[str, Any] = {}
    summary["num_items_total"] = n_total
    summary["num_items_by_type"] = dict(counts_by_type)

    summary["avg_score_overall"] = avg(scores_all)
    summary["avg_score_by_type"] = {t: avg(v) for t, v in scores_by_type.items()}
    summary["avg_score_by_judge"] = {j: avg(v) for j, v in scores_by_judge.items()}
    summary["avg_metric_by_dim"] = {d: avg(v) for d, v in dim_metrics_all.items()}

    out_obj = {
        "summary": summary,
        "items": items,
    }

    os.makedirs(os.path.dirname(args.out_json), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, ensure_ascii=False, indent=2)

    print("====== L5 Final Summary ======")
    print(f"总样本数: {n_total}")
    print(f"整体平均分: {summary['avg_score_overall']}")
    print("按类型平均分:")
    for t, s in summary["avg_score_by_type"].items():
        print(f"  {t:9s}: {s}")
    print("按 judge_name 平均分:")
    for j, s in summary["avg_score_by_judge"].items():
        print(f"  {j:20s}: {s}")
    print("按三大指标平均值（semantic/faithful/formatting）:")
    for d, s in summary["avg_metric_by_dim"].items():
        print(f"  {d:10s}: {s}")
    print("=" * 40)
    print(f"L5 汇总已写入: {args.out_json}")


if __name__ == "__main__":
    main()

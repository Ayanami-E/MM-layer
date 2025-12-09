# mm_router2.py
import os
import json
import argparse
from typing import List, Dict, Any

try:
    from clip_classifier import classify_image
    HAS_CLIP = True
except Exception as e:  # 没装 clip 或没写 clip_classifier 时兜底
    HAS_CLIP = False
    _IMPORT_ERR = str(e)

    def classify_image(*args, **kwargs):
        raise RuntimeError(f"clip_classifier not available: {_IMPORT_ERR}")


def refine_type_with_clip(
    item: Dict[str, Any],
    use_clip: bool = True,
    prob_thresh: float = 0.5,
) -> Dict[str, Any]:
    """
    用 CLIP 对有图片的条目做一次视觉分类，和原来的 rule-based type 结合。
    - 保存:
        item["type_rule"]  : 原始类型
        item["clip_pred"]  : CLIP 预测
        item["clip_probs"] : 各类概率
        item["type_final"] : 合并后的最终类型
        item["clip_used"]  : 是否真的调用了 CLIP
    """
    # 原始类型
    type_rule = (item.get("type") or "photo").lower()
    item["type_rule"] = type_rule

    # 默认先设 final
    item["type_final"] = type_rule
    item["clip_used"] = False

    if not use_clip or not HAS_CLIP:
        return item

    img_path = (item.get("image_path") or "").strip()
    if not img_path or not os.path.exists(img_path):
        return item

    try:
        pred, probs = classify_image(img_path)
    except Exception as e:
        # 出错就保持 rule-based 结果，多记录一个错误信息
        item["clip_error"] = str(e)
        return item

    item["clip_used"] = True
    item["clip_pred"] = pred
    item["clip_probs"] = probs

    # 置信度够高才覆盖原来的 type
    if probs.get(pred, 0.0) >= prob_thresh:
        item["type_final"] = pred
    else:
        item["type_final"] = type_rule

    return item


def finalize_type_and_ocr_flags(item: Dict[str, Any]) -> Dict[str, Any]:
    """
    把 type_final 落实到 type 上，并自动推导：
      - ocr_needed: 是否需要额外 OCR
      - table_source: "text" / "screenshot" / "none"
    规则：
      1) type == "ocrchart" 且 image_path 为空 → 文本表格 → ocr_needed=False, table_source="text"
      2) type == "ocrchart" 且 有 image_path → 截图表格 → ocr_needed=True, table_source="screenshot"
      3) 其余 → ocr_needed=False, table_source="none"
    """
    t_final = (item.get("type_final")
               or item.get("type_rule")
               or item.get("type")
               or "photo").lower()

    item["type"] = t_final

    img_path = (item.get("image_path") or "").strip()
    has_image = bool(img_path)

    if t_final == "ocrchart":
        if has_image:
            item["ocr_needed"] = True
            item["table_source"] = "screenshot"
        else:
            item["ocr_needed"] = False
            item["table_source"] = "text"
    else:
        item["ocr_needed"] = False
        item["table_source"] = "none"

    return item


def route_by_type(items: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    按最终 type 分桶：
      - diagram / datachart / ocrchart / photo
    其他未知类型统一归到 photo 里兜底。
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {
        "diagram": [],
        "datachart": [],
        "ocrchart": [],
        "photo": [],
    }

    for it in items:
        t = (it.get("type") or "photo").lower()
        if t not in buckets:
            t = "photo"
        buckets[t].append(it)

    return buckets


def main():
    parser = argparse.ArgumentParser(
        description="MM Router 第二层：基于 CLIP 的路由器"
    )
    parser.add_argument(
        "json_path",
        nargs="?",
        default="mm_router_results.json",
        help="第一层 mm_router 输出的 JSON 路径（默认: mm_router_results.json）",
    )
    parser.add_argument(
        "--out_dir",
        default="mm_router_routed",
        help="路由结果输出目录（默认: mm_router_routed）",
    )
    parser.add_argument(
        "--no_clip",
        action="store_true",
        help="禁用 CLIP，只使用原始 rule-based type",
    )
    parser.add_argument(
        "--clip_thresh",
        type=float,
        default=0.5,
        help="CLIP 覆盖原始类型的置信度阈值（默认 0.5）",
    )

    args = parser.parse_args()

    if not os.path.exists(args.json_path):
        raise FileNotFoundError(args.json_path)

    with open(args.json_path, "r", encoding="utf-8") as f:
        items = json.load(f)

    use_clip = not args.no_clip

    if use_clip and not HAS_CLIP:
        print("⚠️ 未能导入 clip_classifier，自动退回纯 rule-based 模式。")
        use_clip = False

    routed_items: List[Dict[str, Any]] = []
    for it in items:
        it = refine_type_with_clip(it, use_clip=use_clip, prob_thresh=args.clip_thresh)
        it = finalize_type_and_ocr_flags(it)
        routed_items.append(it)

    os.makedirs(args.out_dir, exist_ok=True)

    # 1) 完整版：带 CLIP 信息 + OCR 标记的所有条目
    all_path = os.path.join(args.out_dir, "all_routed.json")
    with open(all_path, "w", encoding="utf-8") as f:
        json.dump(routed_items, f, ensure_ascii=False, indent=2)

    # 2) 分桶输出四个文件
    buckets = route_by_type(routed_items)
    for t, arr in buckets.items():
        out_path = os.path.join(args.out_dir, f"{t}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(arr, f, ensure_ascii=False, indent=2)
        print(f"{t:9s}: {len(arr):3d} items -> {out_path}")

    print("=" * 40)
    print(f"总样本数: {len(routed_items)}")
    print(f"汇总文件: {all_path}")


if __name__ == "__main__":
    main()

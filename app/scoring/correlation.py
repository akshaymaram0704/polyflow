"""Observed directional/market overlap, with explicit minimum evidence."""


def overlap(left, right, minimum=10):
    a = {(x["condition_id"], x["asset"], x["side"]) for x in left}
    b = {(x["condition_id"], x["asset"], x["side"]) for x in right}
    am = {x[0] for x in a}
    bm = {x[0] for x in b}
    return {
        "left_opportunities": len(a),
        "right_opportunities": len(b),
        "sufficient": min(len(a), len(b)) >= minimum,
        "directional_jaccard": len(a & b) / len(a | b) if a | b else None,
        "market_jaccard": len(am & bm) / len(am | bm) if am | bm else None,
        "return_correlation": None,
        "method": "deduplicated observed opportunity overlap; not return correlation",
    }

"""목록을 글로 보일 때 — 앞 몇 개만 보이더라도 나머지가 있다는 것과 그 수를 함께 알린다 (말없이 자르지 않는다)."""
from __future__ import annotations


def upto(items, n: int) -> list:
    """목록의 앞 n개 — 더 있으면 '외 k개'를 붙인다 (알림·돌려보내는 글이 앞 몇 개만 보이고 나머지가 있다는 것조차 말하지 않던 곳)."""
    items = list(items or [])
    return items[:n] + ([f"외 {len(items) - n}개"] if len(items) > n else [])

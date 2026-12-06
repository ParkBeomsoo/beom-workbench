"""디자인 토큰의 색 — 디자이너는 색상(hue)과 세기만 정하고, 밝기 단계와 대비는 툴킷이 지각 색 공간(OKLCH)에서 계산한다.

모델이 색 값을 하나씩 손으로 정하면 탁하고 서로 어울리지 않는 색이 나왔다 (실험: 브랜드 이야기에서 뽑은 '잎 초록 바탕·마닐라 꼬리표·
도장 잉크' — 사물의 색을 그대로 넓은 면에 칠했다). 잘 만든 제품과 디자인 시스템(Radix·Material 의 톤 팔레트)은 색을 고르지 않고
만든다: 한 색상에서 밝기를 일정한 단계로 옮기고, 역할(바탕·면·선·글자·강조)마다 정해진 단계를 쓰고, 글자 대비를 계산으로 보장한다.
여기서 하는 일이 그것이다 — 무엇을 어떤 색상으로 할지는 디자이너의 일, 그 색이 화면에서 어울리고 읽히게 하는 일은 계산이다.
"""
from __future__ import annotations

import math

# 역할마다의 밝기(OKLCH L) — 밝은 바탕 / 어두운 바탕. 바탕에서 글자까지 일정한 간격으로 벌어진다
NEUTRAL = {
    "bg":          (0.985, 0.165),  # 화면 바탕
    "surface":     (1.000, 0.205),  # 바탕 위의 면(카드·판)
    "surface-2":   (0.960, 0.245),  # 눌린 면·줄의 강조·입력칸
    "line":        (0.915, 0.290),  # 가르는 선
    "line-strong": (0.800, 0.400),  # 누르는 것의 테두리
    "text-3":      (0.600, 0.580),  # 자리 표시·끈 글자
    "text-2":      (0.470, 0.740),  # 보조 글자
    "text":        (0.220, 0.950),  # 본문 글자
}
# 색이 든 역할 — (밝기, 세기 비율). soft: 옅은 바탕, line: 옅은 테두리, solid: 채운 면, text: 그 색의 글자
TONE = {"soft": ((0.955, 0.22), (0.270, 0.40)), "line": ((0.870, 0.50), (0.400, 0.60)),
        "solid": ((0.560, 1.00), (0.680, 1.00)), "text": ((0.450, 0.95), (0.800, 0.85))}
MEANING = {"success": 150.0, "warning": 75.0, "danger": 27.0}  # 뜻이 정해진 색의 색상 — 사람들이 이미 아는 약속
CHROMA = {"low": 0.075, "mid": 0.125, "high": 0.185}
TINT = {"none": 0.0, "low": 0.006, "mid": 0.012}  # 무채색 계열에 섞는 색 기운
MIN = {"text": 7.0, "text-2": 4.5, "text-3": 3.0}  # 바탕과의 대비 (WCAG)


def _lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _gam(v: float) -> float:
    return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _oklch_to_linear(l: float, c: float, h: float) -> tuple[float, float, float]:
    a, b = c * math.cos(math.radians(h)), c * math.sin(math.radians(h))
    l_, m_, s_ = l + 0.3963377774 * a + 0.2158037573 * b, l - 0.1055613458 * a - 0.0638541728 * b, l - 0.0894841775 * a - 1.2914855480 * b
    l3, m3, s3 = l_ ** 3, m_ ** 3, s_ ** 3
    return (4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3,
            -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3,
            -0.0041960863 * l3 - 0.7034186147 * m3 + 1.7076147010 * s3)


def to_hex(l: float, c: float, h: float) -> str:
    """OKLCH → sRGB #rrggbb. 화면이 낼 수 없는 색이면 색상·밝기는 두고 세기만 줄인다."""
    l = min(1.0, max(0.0, l))
    lo, hi = 0.0, max(0.0, c)
    rgb = _oklch_to_linear(l, hi, h)
    if any(v < -1e-4 or v > 1 + 1e-4 for v in rgb):
        for _ in range(24):
            mid = (lo + hi) / 2
            if any(v < -1e-4 or v > 1 + 1e-4 for v in _oklch_to_linear(l, mid, h)):
                hi = mid
            else:
                lo = mid
        rgb = _oklch_to_linear(l, lo, h)
    return "#" + "".join(f"{round(255 * _gam(min(1.0, max(0.0, v)))):02x}" for v in rgb)


def _in_gamut(l: float, c: float, h: float) -> bool:
    return all(-1e-4 <= v <= 1 + 1e-4 for v in _oklch_to_linear(l, c, h))


def _max_c(l: float, h: float, cap: float) -> float:
    """이 밝기·색상에서 화면이 낼 수 있는 가장 큰 세기 (cap 까지만)."""
    if _in_gamut(l, cap, h):
        return cap
    lo, hi = 0.0, cap
    for _ in range(16):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _in_gamut(l, mid, h) else (lo, mid)
    return lo


def oklch_of(hex_: str) -> tuple[float, float, float]:
    """sRGB #rrggbb → OKLCH (L, C, H°) — the inverse of to_hex, to measure colors already on a screen."""
    r, g, b = (_lin(int(hex_[i:i + 2], 16) / 255) for i in (1, 3, 5))
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    lightness = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    b2 = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return lightness, math.hypot(a, b2), math.degrees(math.atan2(b2, a)) % 360


def luminance(hex_: str) -> float:
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _reach(l: float, c: float, h: float, against: str, want: float, dark: bool) -> str:
    """대비가 want 에 닿을 때까지 밝기를 바탕에서 멀리 옮긴다."""
    step = 0.01 if dark else -0.01
    col = to_hex(l, c, h)
    for _ in range(60):
        if contrast(col, against) >= want:
            break
        l += step
        col = to_hex(l, c, h)
    return col


def palette(accent_hue: float, dark: bool = False, chroma: str = "mid", neutral_hue: float | None = None, tint: str = "low") -> dict[str, str]:
    """역할별 색 — {역할: #rrggbb}. accent_hue·neutral_hue 는 OKLCH 색상(0~360), chroma 는 강조색의 세기, tint 는 무채색에 섞는 색 기운.
    글자·강조 글자의 대비는 계산으로 맞춘다 (본문 7:1, 보조 4.5:1, 끈 글자 3:1, 채운 면 위 글자 4.5:1)."""
    i = 1 if dark else 0
    nh = accent_hue if neutral_hue is None else neutral_hue
    nc = TINT.get(tint, TINT["low"])
    c = CHROMA.get(chroma, CHROMA["mid"])
    out = {k: to_hex(v[i], nc, nh) for k, v in NEUTRAL.items()}
    # 바탕 위·면 위 어디서나 읽히게 — 둘 중 대비가 낮은 쪽에 맞춘다
    worst = min((out["bg"], out["surface"], out["surface-2"]), key=lambda x: contrast(x, out["text"]))
    for k, want in MIN.items():
        out[k] = _reach(NEUTRAL[k][i], nc * 1.6, nh, worst, want, dark)
    # 조작 요소(입력칸·단추)의 테두리 — 그것이 조작하는 곳임을 알리는 경계는 바탕과 3:1 이상 (WCAG 비텍스트 대비)
    out["line-control"] = _reach(NEUTRAL["line-strong"][i], nc * 1.6, nh, worst, 3.0, dark)

    def tones(name: str, hue: float, cc: float) -> None:
        for tone, pair in TONE.items():
            l, ratio = pair[i]
            out[f"{name}-{tone}"] = to_hex(l, cc * ratio, hue)
        out[f"{name}-text"] = _reach(TONE["text"][i][0], cc * TONE["text"][i][1], hue, worst, 4.5, dark)
        # 채운 면 — 역할의 밝기에서 (화면이 낼 수 없는 세기는 줄인다). 그 위의 글자는 흰색과 먹색 가운데 더 잘 읽히는 쪽, 모자라면 면의 밝기를 옮긴다
        sl = TONE["solid"][i][0]
        white, ink = "#ffffff", to_hex(0.18, 0.02, hue)
        solid = to_hex(sl, cc, hue)
        on = white if contrast(white, solid) >= contrast(ink, solid) else ink
        for _ in range(40):
            if contrast(on, solid) >= 4.5:
                break
            sl += -0.01 if on == white else 0.01
            solid = to_hex(sl, cc, hue)
        out[f"{name}-solid"], out[f"on-{name}"] = solid, on
    tones("accent", accent_hue, c)
    for name, hue in MEANING.items():
        tones(name, hue, CHROMA["high"])  # 뜻을 알리는 색은 강조색의 세기와 상관없이 또렷하게
    return out


def css(colors: dict[str, str], prefix: str = "c") -> str:
    """:root 에 넣을 색 변수 줄 — --c-bg: #… 꼴."""
    return "\n".join(f"  --{prefix}-{k}: {v};" for k, v in colors.items())

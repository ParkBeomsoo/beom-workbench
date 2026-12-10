"""What a round has used while it is still running — turns (sub-agents included), new tokens, and an estimated cost.

Claude Code reports the cost of a round only when the round ends (result.total_cost_usd), and its --max-turns counts the main
agent's turns only. A round that hands work to sub-agents (Task) therefore ran past both: one planning round made 437 tool calls
and spent $19 without a result, and the cost cap, measured between rounds, never saw it. The runner feeds every message of the
stream here (main and sub-agents alike) and asks before each next step whether the round is past the turn limit or the cap.

The cost is estimated from the tokens of each message and a price measured from this machine's own earlier results (the
result's modelUsage gives each model's cost and tokens). The ratios between input, output and cache tokens are the ones every
current Claude model is priced with (output 5x input, cache write 1.25x, cache read 0.1x); the level is measured, not written
here. A model never seen in a result has no price yet: its tokens still count toward the token cap.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from beom_workbench.common import jsonlines

# price ratios to one input token — the same for every current Claude model family (Opus, Sonnet, Haiku)
OUT, CACHE_WRITE, CACHE_READ = 5.0, 1.25, 0.1
_LOCK = threading.Lock()


def _file(settings) -> Path:
    return Path(settings.home) / "prices.json"


def _units(u: dict) -> float:
    return (float(u.get("input_tokens") or u.get("inputTokens") or 0)
            + CACHE_WRITE * float(u.get("cache_creation_input_tokens") or u.get("cacheCreationInputTokens") or 0)
            + CACHE_READ * float(u.get("cache_read_input_tokens") or u.get("cacheReadInputTokens") or 0)
            + OUT * float(u.get("output_tokens") or u.get("outputTokens") or 0))


def new_tokens(u: dict) -> int:
    """Tokens written anew by one call — input not read from the cache, cache writes and output (as runner.add_tokens counts)."""
    return int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + int(u.get("output_tokens") or 0)


def calibrate(settings, model_usage: dict | None) -> None:
    """Keep the price of one input-equivalent token per model, measured from a result's modelUsage (cost and tokens)."""
    found = {}
    for model, v in (model_usage or {}).items():
        if isinstance(v, dict) and float(v.get("costUSD") or 0) > 0 and _units(v) > 0:
            found[model] = float(v["costUSD"]) / _units(v)
    if not found:
        return
    with _LOCK:
        try:
            known = json.loads(_file(settings).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        known.update(found)
        try:
            _file(settings).parent.mkdir(parents=True, exist_ok=True)
            _file(settings).write_text(json.dumps(known, sort_keys=True), encoding="utf-8")
        except OSError:
            pass


def unit(settings, model: str | None) -> float | None:
    if not model:
        return None
    try:
        known = json.loads(_file(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    v = known.get(model)
    return float(v) if v else None


class Meter:
    """One round: messages by id (the stream repeats a message while it is written — the last copy holds its full usage)."""

    def __init__(self) -> None:
        self.turns: dict[str, dict] = {}
        self.sub: set[str] = set()
        self.ctx_last = 0
        self.ctx_new = 0  # agents that report only the conversation size (Codex): what each call added to it
        self.cut: str | None = None

    def turn(self, e: dict) -> None:
        key = e.get("id") or f"#{len(self.turns)}"
        self.turns[key] = e
        if e.get("sub"):
            self.sub.add(key)

    def context(self, tokens: int) -> None:
        if tokens and self.ctx_last and tokens > self.ctx_last:
            self.ctx_new += tokens - self.ctx_last
        if tokens:
            self.ctx_last = tokens

    def count(self) -> tuple[int, int]:
        """(all turns, of which sub-agent turns)."""
        return len(self.turns), len(self.sub)

    def estimate(self, settings) -> tuple[int, float | None]:
        """(new tokens, estimated cost) — cost is None when a model of this round has no measured price yet."""
        tokens, usd, priced, prices = self.ctx_new, 0.0, True, {}
        for t in self.turns.values():
            u = t.get("usage") or {}
            tokens += new_tokens(u)
            m = t.get("model")
            if m not in prices:
                prices[m] = unit(settings, m)
            if prices[m]:
                usd += prices[m] * _units(u)
            elif _units(u):
                priced = False
        return tokens, (round(usd, 4) if priced and self.turns else None)


def from_stream(settings, out: str | bytes | None) -> tuple[int, float]:
    """(new tokens, estimated cost) of a Claude stream-json output that was cut before its result event — a helper agent (studio
    designer, reviewer, rank judge) ended as stalled or over its limit. Its tokens were spent, but with no result event the cost
    used to be recorded as $0, and the first try of a stalled-then-retried call was dropped altogether. A model with no measured
    price yet adds tokens but no dollars."""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    m = Meter()
    for line in jsonlines.split(out):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "assistant":
            continue
        msg = ev.get("message") or {}
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            m.turn({"id": msg.get("id"), "model": msg.get("model"), "usage": msg["usage"]})
    tokens, usd = m.estimate(settings)
    return tokens, round(usd or 0.0, 4)


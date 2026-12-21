"""Prices and cost estimates of episode 8. Money is kept in micro-dollars (integers), so sums never drift."""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "pricing.json")


def load(path=PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class Prices:
    def __init__(self, table=None):
        self.table = table or load()

    def rates(self, model):
        r = self.table["models"].get(model, self.table["unknown_model"])
        return r["input"], r["cache_hit"], r["output"]          # USD per million tokens = micro-USD per token

    def reserve(self, model, request_bytes, max_tokens):
        """The worst case for one call, before it is sent. Input: one token per 3 bytes (errs high), all at the
        cache-miss price. Output: the whole max_tokens."""
        price_in, _, price_out = self.rates(model)
        return int(price_in * (request_bytes // 3 + 1) + price_out * max_tokens) + 1

    def actual(self, model, usage):
        """The real cost from the provider's usage block, or None if it has no usable numbers."""
        try:
            tokens_in = int(usage["input_tokens"])
            tokens_out = int(usage["output_tokens"])
            hit = int(usage.get("cache_read_input_tokens") or 0)
        except (KeyError, TypeError, ValueError):
            return None
        if min(tokens_in, tokens_out, hit) < 0:
            return None
        price_in, price_hit, price_out = self.rates(model)
        return int(price_in * tokens_in + price_hit * hit + price_out * tokens_out)


def dollars(micro):
    return round(micro / 1e6, 6)

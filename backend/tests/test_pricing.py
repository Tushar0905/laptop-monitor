import pytest
from ccc.config import DEFAULT_PRICING
from ccc.pricing import Pricing, normalize_model, family_of

P = Pricing.load(DEFAULT_PRICING)
M = 1_000_000


def c(model="claude-sonnet-5-5", **u): return P.cost_for(u, model)


def test_basic_rates():
    assert c(input=M) == pytest.approx(2.0)
    assert c(output=M) == pytest.approx(10.0)
    assert c(cache_read=M) == pytest.approx(0.1)          # sonnet 5.5 read = 0.05x of... table value 0.1
    assert c(cache_write_5m=M) == pytest.approx(2.5)
    assert c(cache_write_1h=M) == pytest.approx(4.0)


def test_cache_read_multipliers_differ_per_model():
    assert c("claude-opus-5-5", cache_read=M) == pytest.approx(0.2)
    assert c("claude-opus-4-8", cache_read=M) == pytest.approx(0.5)
    assert c("claude-haiku-5-5", cache_read=50_000) == pytest.approx(0.0005)


def test_other_cache_write_priced_as_5m():
    assert c(cache_write_other=M) == pytest.approx(2.5)


def test_dated_suffix_stripped_and_unknown_is_none():
    assert normalize_model("claude-haiku-4-5-20251001") == "claude-haiku-4-5"
    assert c("claude-haiku-4-5-20251001", input=M) == pytest.approx(1.0)
    assert c("claude-unknown-9", input=M) is None
    assert P.cost_for({}, None) is None
    assert family_of("claude-fable-5-2") == "fable" and family_of("x") == "other"


def test_haiku_long_context_threshold():
    assert c("claude-haiku-5-5", input=100_000) == pytest.approx(0.1 * 0.1)          # at threshold: standard
    assert c("claude-haiku-5-5", input=100_001) == pytest.approx(100_001 * 0.5 / M)  # above: long-context rates
    assert c("claude-haiku-5-5", input=1000, cache_read=99_000, output=M) == pytest.approx((1000 * 0.1 + 99_000 * 0.01) / M + 0.5)
    assert c("claude-haiku-5-5", input=1000, cache_write_1h=100_000) == pytest.approx((1000 * 0.5 + 100_000 * 1.0) / M)


def test_fast_mode():
    assert c("claude-opus-5-5", input=M, speed="fast") == pytest.approx(8.0)
    assert c("claude-opus-5-5", output=M, speed="fast") == pytest.approx(40.0)
    assert c("claude-opus-5-5", cache_write_5m=M, speed="fast") == pytest.approx(10.0)   # 8 * 1.25
    assert c("claude-opus-5-5", cache_write_1h=M, speed="fast") == pytest.approx(16.0)   # 8 * 2
    assert c("claude-opus-5-5", cache_read=M, speed="fast") == pytest.approx(0.4)        # 8 * (0.2/4)
    assert c("claude-sonnet-5-5", input=M, speed="fast") == pytest.approx(2.0)           # no fast table => standard


def test_us_geo_and_web_search():
    assert c(input=M, inference_geo="us") == pytest.approx(2.2)
    assert c(input=M, inference_geo="global") == pytest.approx(2.0)
    assert c(web_search=3) == pytest.approx(0.03)
    assert c(input=M, web_search=2, inference_geo="us") == pytest.approx(2.2 + 0.02)  # flat web search fee not multiplied


def test_total_mix():
    # 1M in + 100k out + 2M read + 500k 5m write on sonnet 5.5 = 2 + 1 + 0.2 + 1.25
    assert c(input=M, output=100_000, cache_read=2 * M, cache_write_5m=500_000) == pytest.approx(4.45)

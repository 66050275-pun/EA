from dataclasses import replace

import pytest

from ea.risk.sizing import floor_to_step, round_to_tick, size_position, tick_loss_per_lot
from fakes import SPECS


def test_eurusd_one_percent_of_10k_with_20_pip_stop_is_half_lot():
    spec = SPECS["EURUSD"]
    loss = tick_loss_per_lot(spec, 1.10000, 1.09800)
    assert loss == pytest.approx(200.0)
    r = size_position(risk_budget=100.0, loss_per_lot=loss, spec=spec)
    assert r.ok and r.volume == 0.5
    assert r.risk_amount == pytest.approx(100.0)


def test_gold_uses_tick_size_not_raw_price_distance():
    spec = SPECS["XAUUSD"]
    loss = tick_loss_per_lot(spec, 2400.00, 2390.00)  # $10 move = 1000 ticks
    assert loss == pytest.approx(1000.0)
    r = size_position(risk_budget=100.0, loss_per_lot=loss, spec=spec)
    assert r.volume == 0.1
    # The proposal's formula Balance*1% / (|E-SL| * TickValue) gives 100 / (10 * 1) = 10 lots,
    # i.e. 100x the intended risk. Guard against regressing to it.
    assert r.volume != pytest.approx(100.0 / (10.0 * spec.tick_value_loss))


def test_volume_is_floored_never_rounded_up():
    spec = SPECS["EURUSD"]
    assert size_position(risk_budget=100.0, loss_per_lot=333.0, spec=spec).volume == 0.30
    assert size_position(risk_budget=99.99, loss_per_lot=200.0, spec=spec).volume == 0.49
    # exact multiples survive float noise
    assert size_position(risk_budget=30.0, loss_per_lot=100.0, spec=spec).volume == 0.30


def test_rejects_when_min_lot_would_exceed_budget():
    r = size_position(risk_budget=1.0, loss_per_lot=200.0, spec=SPECS["EURUSD"])
    assert not r.ok and r.volume == 0.0
    assert "minimum volume" in (r.error or "")


def test_caps_at_volume_max():
    spec = replace(SPECS["EURUSD"], volume_max=2.0)
    assert size_position(risk_budget=100_000.0, loss_per_lot=10.0, spec=spec).volume == 2.0


def test_commission_reduces_size():
    r = size_position(risk_budget=100.0, loss_per_lot=193.0, spec=SPECS["EURUSD"], commission_per_lot=7.0)
    assert r.volume == 0.5 and r.loss_per_lot == 200.0


def test_invalid_loss_per_lot():
    assert not size_position(risk_budget=100.0, loss_per_lot=0.0, spec=SPECS["EURUSD"]).ok


def test_helpers():
    assert floor_to_step(0.129, 0.01) == 0.12
    assert floor_to_step(7.0, 0.5) == 7.0
    assert round_to_tick(2400.004, SPECS["XAUUSD"]) == 2400.0
    assert round_to_tick(1.100004, SPECS["EURUSD"]) == 1.1

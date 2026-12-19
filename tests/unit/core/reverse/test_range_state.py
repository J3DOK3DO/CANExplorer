"""Range state search (core/reverse/range_state.py), against SavvyCAN's own algorithm."""

import math
import random

import pytest

from can_explorer.core.reverse.analysis import collect
from can_explorer.core.reverse.fields import BitField
from can_explorer.core.reverse.range_state import (
    RangeStateOptions,
    find_range_signals,
    find_range_signals_by_id,
)

import can

FRAMES = 600


def payloads(seed: int = 1):
    """12-byte frames: byte 0 noise; bits 8..19 a smooth unsigned 12-bit value (Intel) and bits 20..23 constant;
    byte 3 noise; bytes 4..5 a smooth 16-bit big-endian value; byte 6 zero; bytes 7..8 a signed value swinging
    through zero (Intel); bytes 9..11 noise. Separated like this, each value is the best window over its bits."""
    rng = random.Random(seed)
    out = []
    for i in range(FRAMES):
        phase = i / FRAMES * 2 * math.pi
        smooth12 = int(2000 + 1800 * math.sin(phase))
        smooth_be = int(30000 + 20000 * math.sin(phase * 2))
        signed = int(9000 * math.sin(phase * 3)) & 0xFFFF
        noise = bytes(rng.randrange(256) for _ in range(5))
        data = (
            (noise[0] | smooth12 << 8 | 0x5 << 20).to_bytes(3, 'little')
            + noise[1:2]
            + smooth_be.to_bytes(2, 'big')
            + b'\x00'
            + signed.to_bytes(2, 'little')
            + noise[2:]
        )
        out.append(data)
    return out


def keys(candidates):
    return {c.field.key for c in candidates}


def test_finds_exact_fields_of_one_length():
    found = find_range_signals(payloads(), 0x62, options=RangeStateOptions(min_length=12, max_length=12))
    assert '062[8|12@1+]' in keys(found)
    exact = next(c for c in found if c.field.key == '062[8|12@1+]')
    assert exact.minimum >= 199 and exact.maximum <= 3800 and exact.frames == FRAMES


def test_default_search_covers_each_value_once():
    found = find_range_signals(payloads(), 0x62)
    fields = {c.field.key: c for c in found}
    # The 12-bit value inside a longer smooth window, the big-endian word, the signed word read as signed
    assert any(set(range(8, 20)) <= set(c.field.bits) and c.field.byte_order == 'little_endian' for c in found)
    assert '062[39|16@0+]' in fields  # Motorola: most significant bit 39 (byte 4 bit 7), 16 bits
    assert '062[56|16@1-]' in fields and '062[56|16@1+]' not in fields
    # No field made of a noise byte alone, no overlapping duplicates within a byte order
    noise_bytes = (0, 3, 9, 10, 11)
    assert not any({b // 8 for b in c.field.bits} <= set(noise_bytes) for c in found)
    for order in ('little_endian', 'big_endian'):
        bits = [b for c in found if c.field.byte_order == order for b in c.field.bits]
        assert len(bits) == len(set(bits))


def test_full_list_as_savvycan():
    options = RangeStateOptions(min_length=12, max_length=16, non_overlapping=False)
    full = find_range_signals(payloads(), 0x62, options=options)
    pruned = find_range_signals(payloads(), 0x62, options=RangeStateOptions(min_length=12, max_length=16))
    assert len(full) > len(pruned) and keys(pruned) <= keys(full)
    assert [c.field.length for c in full] == sorted((c.field.length for c in full), reverse=True)


def test_sensitivity_scales_the_required_range():
    # A 16-bit value spanning 2000 counts: 3 % of its range
    frames = [int(1000 + 1000 * math.sin(i / 50)).to_bytes(2, 'little') for i in range(FRAMES)]
    one_length = dict(min_length=16, max_length=16, byte_orders=('little_endian',), signedness=(False,))
    assert keys(find_range_signals(frames, 1, options=RangeStateOptions(sensitivity=10, **one_length))) == {
        '001[0|16@1+]'
    }
    assert find_range_signals(frames, 1, options=RangeStateOptions(sensitivity=250, **one_length)) == []


def test_noise_and_constants_are_not_range_signals():
    rng = random.Random(3)
    noise = [bytes(rng.randrange(256) for _ in range(8)) for _ in range(FRAMES)]
    assert find_range_signals(noise, 2, options=RangeStateOptions(sensitivity=100)) == []
    assert find_range_signals([b'\x12\x34'] * FRAMES, 3) == []
    assert find_range_signals([], 3) == [] and find_range_signals([b'\x01', b'\x02'], 3) == []


def test_frames_of_the_common_length_only():
    frames = payloads() + [b'\xff'] * 10  # A few short frames (e.g. another multiplexer page) are left out
    found = find_range_signals(frames, 0x62, options=RangeStateOptions(min_length=12, max_length=12))
    assert '062[8|12@1+]' in keys(found) and {c.frames for c in found} == {FRAMES}


def test_can_fd_payloads():
    frames = [bytes(40) + p + bytes(12) for p in payloads()]  # 64 bytes, the values moved by 40 bytes
    found = find_range_signals(frames, 0x80, options=RangeStateOptions(min_length=12, max_length=12))
    assert '080[328|12@1+]' in keys(found)


def test_by_identifier():
    messages = [can.Message(arbitration_id=0x62, is_extended_id=False, data=p) for p in payloads()]
    messages += [can.Message(arbitration_id=0x99, is_extended_id=False, data=b'\x00' * 8) for _ in range(FRAMES)]
    result = find_range_signals_by_id(collect(messages))
    assert list(result) == [(0x62, False)]
    assert find_range_signals_by_id(collect(messages), keys=[(0x99, False), (0x100, False)]) == {}


@pytest.mark.parametrize(
    'options',
    [
        dict(min_length=0),
        dict(min_length=9, max_length=8),
        dict(max_length=33),
        dict(granularity=0),
        dict(sensitivity=9),
        dict(sensitivity=251),
        dict(byte_orders=('middle',)),
        dict(signedness=()),
    ],
)
def test_invalid_options(options):
    with pytest.raises(ValueError):
        RangeStateOptions(**options)


# SavvyCAN's processSignal, line by line, for checking the vectorised search


def _lerp(a, b, t):
    return a * (1 - t) + b * t


def savvycan_process_signal(frames, field: BitField, sensitivity):
    lerp_point = (sensitivity - 10.0) / 240.0
    values = [field.raw(f) for f in frames]
    lowest, highest = min(values), max(values)
    if lowest == highest:
        return False
    value_range = highest - lowest
    max_range = (1 << (field.length - 1)) if field.signed else (1 << field.length)
    if value_range < int(_lerp(max_range * 0.01, max_range * 0.2, lerp_point)):
        return False
    scaled = [v - lowest for v in values]
    diff1 = [scaled[i - 1] - scaled[i] for i in range(1, len(scaled))]
    diff2 = [diff1[i - 1] - diff1[i] for i in range(1, len(diff1))]
    comparison = int(_lerp(value_range * 0.55, 0, lerp_point))
    if sum(abs(d) > comparison for d in diff1) > int(_lerp(len(frames) / 30.0, 2, lerp_point)):
        return False
    comparison = int(_lerp(value_range * 0.20, 1, lerp_point))
    return sum(abs(d) > comparison for d in diff2) <= int(_lerp(8, 2, lerp_point))


@pytest.mark.parametrize('sensitivity', [10, 60, 130, 250])
def test_same_result_as_savvycan(sensitivity):
    frames = payloads(seed=sensitivity)[:200]
    options = RangeStateOptions(min_length=6, max_length=10, sensitivity=sensitivity, non_overlapping=False)
    found = keys(find_range_signals(frames, 0x62, options=options))
    expected = set()
    size = len(frames[0]) * 8
    for length in range(6, 11):
        for order in ('little_endian', 'big_endian'):
            for start in range(size):
                for signed in (False, True):
                    field = BitField(0x62, False, start, length, order, signed)
                    if max(field.bits) < size and field.raw(frames[0]) is not None:
                        if savvycan_process_signal(frames, field, sensitivity):
                            expected.add(field.key)
    assert found == expected

"""Range state search: the bit fields of an identifier whose value moves smoothly through a range, like a speed, a
distance or a temperature, found by trying every field of the chosen lengths, byte orders and signedness.

Ported from SavvyCAN's Range State window (re/rangestatewindow.cpp, MIT), with its tests and thresholds. A field is
a candidate when:

1. it changes, and its values span at least a share of what its length can hold: from 1 % at the lowest
   sensitivity to 20 % at the highest (of 2^length, or 2^(length-1) when signed);
2. its value rarely jumps: few frame-to-frame changes larger than a share of its range (55 % of the range at the
   lowest sensitivity down to any change at all at the highest), at most one in 30 frames down to 2 in total;
3. its value rarely accelerates hard: few changes of the frame-to-frame change larger than 20 % of the range down
   to 1, at most 8 down to 2 in total.

`sensitivity` runs from 10 (lenient) to 250 (strict), as SavvyCAN's slider; every threshold moves linearly between
the two ends. Unlike the analysis (analysis.py), which splits the payload into fields by how often each bit changes
and classifies them, this tries every start bit and length, so it also finds a value inside a field the analysis
drew differently. Shifted and shorter windows of a smooth field are smooth too, so SavvyCAN lists the same value
many times: `non_overlapping` (on by default; off gives SavvyCAN's full list) keeps the candidates whose bits do
not overlap a kept candidate of the same byte order, taking first those with the fewest bits that never change (a
window padded with constant bits is not the value itself), then the longest, then the smoothest (the smallest mean
frame-to-frame change relative to the range).

A search without a reference cannot tell two smooth values in adjacent bits from one: a window straddling both
can be as smooth as either. The reference correlation (reference.py) settles it when a known quantity is at hand.

The payloads are those of the most common length of the identifier (CAN FD frames up to 64 bytes included);
frames of other lengths are left out.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from can_explorer.core.reverse.analysis import IdFrames, IdKey
from can_explorer.core.reverse.fields import BYTE_ORDERS, BitField, _from_motorola_index, _motorola_index

MIN_SENSITIVITY, MAX_SENSITIVITY = 10, 250
MAX_LENGTH = 32  # As SavvyCAN; values stay exact in 64-bit integers
MIN_FRAMES = 3  # Second differences need three frames


@dataclass(frozen=True)
class RangeStateOptions:
    min_length: int = 8
    max_length: int = 16
    granularity: int = 1  # Step of the start bit and of the length
    byte_orders: Tuple[str, ...] = BYTE_ORDERS
    signedness: Tuple[bool, ...] = (False, True)
    sensitivity: int = 100
    non_overlapping: bool = True

    def __post_init__(self):
        if not 1 <= self.min_length <= self.max_length <= MAX_LENGTH:
            raise ValueError(f'Lengths must satisfy 1 <= minimum <= maximum <= {MAX_LENGTH}')
        if self.granularity < 1:
            raise ValueError('The granularity must be at least 1')
        if not MIN_SENSITIVITY <= self.sensitivity <= MAX_SENSITIVITY:
            raise ValueError(f'The sensitivity must be from {MIN_SENSITIVITY} to {MAX_SENSITIVITY}')
        if not self.byte_orders or any(order not in BYTE_ORDERS for order in self.byte_orders):
            raise ValueError(f'Byte orders must be among {", ".join(BYTE_ORDERS)}')
        if not self.signedness:
            raise ValueError('Choose signed, unsigned or both')


@dataclass(frozen=True)
class RangeCandidate:
    field: BitField
    minimum: int  # Raw values (signed when the field is)
    maximum: int
    jumps: int  # Frame-to-frame changes above the threshold
    accelerations: int  # Second differences above the threshold
    frames: int
    constant_bits: int = 0  # Bits of the field that never change
    roughness: float = 0.0  # Mean frame-to-frame change relative to the range (0: perfectly smooth)

    @property
    def span(self) -> int:
        return self.maximum - self.minimum

    def describe(self) -> str:
        """E.g. '062[48|13@1+]: unsigned, raw 355 to 8131' (the field in DBC notation, as SavvyCAN lists it)."""
        sign = 'signed' if self.field.signed else 'unsigned'
        return f'{self.field.key}: {sign}, raw {self.minimum} to {self.maximum}'


def _lerp(low: float, high: float, point: float) -> float:
    return low * (1.0 - point) + high * point


def _bit_matrix(payloads: Sequence[bytes]) -> np.ndarray:
    """(frames, bits): bit n is bit n % 8 of byte n // 8, as in DBC files."""
    data = np.frombuffer(b''.join(payloads), dtype=np.uint8).reshape(len(payloads), -1)
    return np.unpackbits(data, axis=1, bitorder='little').astype(np.int64)


def _values(bits: np.ndarray, length: int, byte_order: str, starts: List[int]) -> np.ndarray:
    """(frames, len(starts)) unsigned raw values of the fields at the DBC start bits."""
    out = np.zeros((bits.shape[0], len(starts)), dtype=np.int64)
    if byte_order == 'little_endian':
        index = np.asarray(starts)
        for k in range(length):
            out += bits[:, index + k] << k
    else:
        first = np.asarray([_motorola_index(start) for start in starts])
        for k in range(length):
            out += bits[:, [_from_motorola_index(i) for i in first + k]] << (length - 1 - k)
    return out


def _starts(size: int, length: int, byte_order: str, granularity: int) -> List[int]:
    if byte_order == 'little_endian':
        return [start for start in range(0, size - length + 1, granularity)]
    return [start for start in range(0, size, granularity) if _motorola_index(start) + length <= size]


def find_range_signals(
    payloads: Sequence[bytes],
    frame_id: int = 0,
    extended: bool = False,
    options: RangeStateOptions = RangeStateOptions(),
) -> List[RangeCandidate]:
    """The range signals in the payloads of one identifier, longest first."""
    lengths = Counter(len(payload) for payload in payloads)
    if not lengths:
        return []
    size_bytes = lengths.most_common(1)[0][0]
    payloads = [bytes(payload) for payload in payloads if len(payload) == size_bytes]
    frames = len(payloads)
    if frames < MIN_FRAMES or size_bytes == 0:
        return []
    bits = _bit_matrix(payloads)
    constant = bits.min(axis=0) == bits.max(axis=0)
    size = size_bytes * 8
    point = (options.sensitivity - MIN_SENSITIVITY) / (MAX_SENSITIVITY - MIN_SENSITIVITY)
    max_jumps = int(_lerp(frames / 30.0, 2, point))
    max_accelerations = int(_lerp(8, 2, point))

    found: List[RangeCandidate] = []
    for length in range(options.max_length, options.min_length - 1, -options.granularity):
        for byte_order in options.byte_orders:
            starts = _starts(size, length, byte_order, options.granularity)
            if not starts:
                continue
            raw = _values(bits, length, byte_order, starts)
            for signed in options.signedness:
                values = np.where(raw >> (length - 1), raw - (1 << length), raw) if signed else raw
                low, high = values.min(axis=0), values.max(axis=0)
                span = high - low
                full = (1 << (length - 1)) if signed else (1 << length)
                required = int(_lerp(full * 0.01, full * 0.2, point))
                keep = (span > 0) & (span >= required)
                if not keep.any():
                    continue
                columns = np.nonzero(keep)[0]
                first = np.diff(values[:, columns], axis=0)
                second = np.diff(first, axis=0)
                spans = span[columns].astype(float)
                jump_limit = _lerp(spans * 0.55, 0, point).astype(np.int64)
                accel_limit = _lerp(spans * 0.2, 1, point).astype(np.int64)
                jumps = (np.abs(first) > jump_limit).sum(axis=0)
                accelerations = (np.abs(second) > accel_limit).sum(axis=0)
                roughness = np.abs(first).mean(axis=0) / spans
                good = (jumps <= max_jumps) & (accelerations <= max_accelerations)
                for i in np.nonzero(good)[0]:
                    column = columns[i]
                    field = BitField(frame_id, extended, starts[column], length, byte_order, signed)
                    found.append(
                        RangeCandidate(
                            field,
                            int(low[column]),
                            int(high[column]),
                            int(jumps[i]),
                            int(accelerations[i]),
                            frames,
                            int(constant[field.bits].sum()),
                            float(roughness[i]),
                        )
                    )
    if not options.non_overlapping:
        found.sort(key=lambda c: (-c.field.length, c.jumps + c.accelerations, c.field.signed, c.field.start))
        return found
    found.sort(key=lambda c: (c.constant_bits, -c.field.length, c.jumps + c.accelerations, c.roughness, c.field.start))
    return _non_overlapping(found)


def _non_overlapping(candidates: List[RangeCandidate]) -> List[RangeCandidate]:
    """In the given order, the candidates sharing no bit with a kept candidate of the same byte order."""
    used: Dict[str, set] = {order: set() for order in BYTE_ORDERS}
    kept = []
    for candidate in candidates:
        bits = set(candidate.field.bits)
        taken = used[candidate.field.byte_order]
        if bits & taken:
            continue
        taken |= bits
        kept.append(candidate)
    return kept


def find_range_signals_by_id(
    frames: Dict[IdKey, IdFrames],
    keys: Optional[Iterable[IdKey]] = None,
    options: RangeStateOptions = RangeStateOptions(),
) -> Dict[IdKey, List[RangeCandidate]]:
    """Range signals per identifier (all identifiers, or `keys`), only identifiers with candidates."""
    result = {}
    for key in keys if keys is not None else sorted(frames):
        idframes = frames.get(key)
        if idframes is None:
            continue
        candidates = find_range_signals(idframes.payloads, key[0], key[1], options)
        if candidates:
            result[key] = candidates
    return result

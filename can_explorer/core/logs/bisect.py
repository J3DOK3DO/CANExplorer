"""Non-destructive frame bisection for offline CAN/CAN FD recordings.

Inspired by SavvyCAN's Bisect Window (Collin Kidder, MIT License):
https://github.com/collin80/SavvyCAN/blob/QT6WIP/bisectwindow.cpp

This is an independent Python implementation. It never opens or writes to a bus,
transmits frames, or modifies the source messages. All payload and CAN FD flags
are retained by returning the original message objects in their original order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Protocol, Sequence, TypeVar


class FrameLike(Protocol):
    arbitration_id: int
    channel: int | str | None


FrameT = TypeVar('FrameT', bound=FrameLike)
SelectionMode = Literal['frame_count', 'percentage', 'bus', 'id_range']


@dataclass(frozen=True)
class BisectSpec:
    """Select the matching half of frames, or the complement when inverted.

    ``frame_count``: first N frames (N between 0 and len(frames)).
    ``percentage``: first floor(N * percentage/100) frames, 0 through 100.
    ``bus``: frames with an exactly matching python-can ``channel`` value.
    ``id_range``: inclusive CAN arbitration ID bounds, as a pair of integers.

    ``invert`` selects the complement, without changing the input.
    """

    mode: SelectionMode
    value: int | float | str | tuple[int, int]
    invert: bool = False


def bisect_frames(frames: Sequence[FrameT], spec: BisectSpec) -> list[FrameT]:
    """Return a selected subset, preserving frame order, identity and metadata.

    This works on already-captured frames; it performs no hardware operations.
    The caller owns any subsequent file export. Input is never mutated.
    """
    value = spec.value
    if spec.mode == 'frame_count':
        if type(value) is not int or not 0 <= value <= len(frames):
            raise ValueError('frame_count must be an integer between 0 and the recording length')
        cutoff = value
        match = lambda index, frame: index < cutoff
    elif spec.mode == 'percentage':
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError('percentage must be a finite number from 0 through 100')
        cutoff = math.floor(len(frames) * value / 100)
        match = lambda index, frame: index < cutoff
    elif spec.mode == 'bus':
        if type(value) not in (int, str):
            raise ValueError('bus must be an integer or string channel identifier')
        match = lambda index, frame: frame.channel == value
    elif spec.mode == 'id_range':
        if (not isinstance(value, tuple) or len(value) != 2 or
                any(type(bound) is not int for bound in value) or
                not 0 <= value[0] <= value[1] <= 0x1FFFFFFF):
            raise ValueError('id_range must be (start, end) within 0x0..0x1FFFFFFF')
        low, high = value
        match = lambda index, frame: low <= frame.arbitration_id <= high
    else:
        raise ValueError(f'Unknown frame bisection mode: {spec.mode!r}')

    return [frame for index, frame in enumerate(frames) if match(index, frame) != spec.invert]

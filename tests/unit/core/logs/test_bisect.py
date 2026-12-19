"""SavvyCAN-style offline frame bisection, including CAN FD metadata fidelity."""

from dataclasses import dataclass

import pytest

from can_explorer.core.logs.bisect import BisectSpec, bisect_frames


@dataclass(frozen=True)
class Frame:
    arbitration_id: int
    channel: int | str | None
    data: bytes
    is_fd: bool = False
    bitrate_switch: bool = False
    is_extended_id: bool = False
    timestamp: float = 0.0


@pytest.fixture
def frames():
    return [
        Frame(0x120, 0, b'\x01', timestamp=1.0),
        Frame(0x120, 1, bytes(range(64)), is_fd=True, bitrate_switch=True, timestamp=1.01),
        Frame(0x18DA10F1, 'camera', b'\xff' * 12, is_fd=True, is_extended_id=True, timestamp=1.02),
        Frame(0x125, 0, b'\x03', timestamp=1.03),
    ]


@pytest.mark.parametrize('count, expected', [(0, []), (1, [0]), (2, [0, 1]), (4, [0, 1, 2, 3])])
def test_bisect_frame_count(frames, count, expected):
    selected = bisect_frames(frames, BisectSpec('frame_count', count))
    assert selected == [frames[i] for i in expected]


def test_frame_count_inverted(frames):
    selected = bisect_frames(frames, BisectSpec('frame_count', 2, invert=True))
    assert selected == frames[2:]


@pytest.mark.parametrize('percentage, expected_count', [(0, 0), (25, 1), (49.9, 1), (50, 2), (100, 4)])
def test_percentage_uses_floor(frames, percentage, expected_count):
    assert bisect_frames(frames, BisectSpec('percentage', percentage)) == frames[:expected_count]


def test_bus_selection_is_exact_and_complementary(frames):
    assert bisect_frames(frames, BisectSpec('bus', 0)) == [frames[0], frames[3]]
    assert bisect_frames(frames, BisectSpec('bus', 'camera')) == [frames[2]]
    assert bisect_frames(frames, BisectSpec('bus', 0, invert=True)) == frames[1:3]


def test_id_range_uses_inclusive_arbitration_ids(frames):
    assert bisect_frames(frames, BisectSpec('id_range', (0x120, 0x125))) == [frames[0], frames[1], frames[3]]
    assert bisect_frames(frames, BisectSpec('id_range', (0x18DA10F1, 0x18DA10F1))) == [frames[2]]


def test_preserves_can_fd_payload_flags_identity_order_and_input(frames):
    original = list(frames)
    selected = bisect_frames(frames, BisectSpec('frame_count', 3))
    assert selected[1] is frames[1]
    assert len(selected[1].data) == 64 and selected[1].bitrate_switch
    assert selected[2].is_extended_id and selected[2].timestamp == 1.02
    assert frames == original
    assert [id(frame) for frame in selected] == [id(frame) for frame in frames[:3]]


def test_empty_recording():
    assert bisect_frames([], BisectSpec('frame_count', 0)) == []
    assert bisect_frames([], BisectSpec('percentage', 100)) == []


@pytest.mark.parametrize('spec', [
    BisectSpec('frame_count', -1),
    BisectSpec('frame_count', 5),
    BisectSpec('frame_count', 2.0),
    BisectSpec('percentage', -1),
    BisectSpec('percentage', 101),
    BisectSpec('percentage', float('nan')),
    BisectSpec('percentage', float('inf')),
    BisectSpec('bus', True),
    BisectSpec('id_range', (0x130, 0x120)),
    BisectSpec('id_range', (0, 0x20000000)),
    BisectSpec('id_range', (False, 1)),
    BisectSpec('missing', 0),
])
def test_invalid_spec_is_rejected(frames, spec):
    with pytest.raises(ValueError):
        bisect_frames(frames, spec)

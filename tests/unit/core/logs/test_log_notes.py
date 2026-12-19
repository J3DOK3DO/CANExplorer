"""Log notes (core/logs/log_notes.py), with SavvyCAN's own test cases (unit_tests/test_log_notes.cpp) so either
tool reads the other's notes."""

import gzip
from datetime import datetime, timedelta, timezone

import can
import pytest

from can_explorer.core.logs.canxl_logs import open_log_reader, open_log_writer
from can_explorer.core.logs.log_notes import (
    LogMarker,
    LogNotes,
    format_seconds,
    from_markdown,
    notes_from_lines,
    parse_seconds,
    read_csv_block,
    read_log_notes,
    read_sidecar,
    sidecar_path,
    with_saved_fields,
    write_csv_block,
    write_log_notes,
    write_sidecar,
)

HEADER = b'Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8'
ROW1 = b'1000,00000100,false,Rx,0,8,01,02,03,04,05,06,07,08,'
ROW2 = b'2000,00000101,false,Rx,0,8,01,02,03,04,05,06,07,08,'


def sample_notes() -> LogNotes:
    """Every field filled in, with commas, % signs, indentation and a sub-heading in the text."""
    return LogNotes(
        title='E90 HVAC flaps: AC on/off cycle, bench 2',
        author='tomdebree',
        tags=['hvac', 'lin'],
        system='BMW E90 HVAC module\nflap motors 1 to 4',
        setup='Tapped at the module connector, 120 ohm termination\nPower supply at 100% (13.8 V)',
        scenario='1. Ignition on\n2. AC on\n   - wait 5 s, then check the flaps\n3. AC off',
        observations='Motor 3 answers late.\n\n### Detail\nAbout 40 ms after the header.',
        markers=[LogMarker(2000, 'AC on'), LogMarker(3500, '')],
        saved=datetime(2026, 10, 25, 14, 3, 11, tzinfo=timezone(timedelta(hours=1))),
        savvycan_version='242',
        log_file='run1.csv',
        frame_count=4,
        unfiltered_count=10,
        span_us=(1000, 4000),
        buses=['0: PCAN-USB Pro FD (PCAN_USBBUS1), 500 kbit/s', '1: APGDT001 LIN, 9600 bit/s'],
        dbc_files=['bmw_e90.dbc (bus 0)'],
        device_configs=['Board A: mode Bridge', 'Board A: inject rule slot 0x012 cycle 3 mask 0x3f window off 2 len 4'],
        other_fields=[('bench', 'rig 2')],
        other_sections=[('Wiring', 'pin 3: CAN-H\npin 4: CAN-L')],
    )


def frames(count=4, start_us=1000, step_us=1000):
    return [
        can.Message(
            timestamp=(start_us + i * step_us) / 1e6,
            arbitration_id=0x100 + (i & 0x6FF),
            is_extended_id=False,
            data=bytes.fromhex('0102030405060708'),
        )
        for i in range(count)
    ]


def save(path, messages):
    with open_log_writer(path) as writer:
        for message in messages:
            writer.on_message_received(message)


def test_markdown_round_trip():
    notes = sample_notes()
    assert from_markdown(notes.to_markdown()) == notes
    assert from_markdown(notes.to_markdown()).to_markdown() == notes.to_markdown()
    assert from_markdown(notes.to_markdown().replace('\n', '\r\n')) == notes


def test_markdown_layout():
    lines = sample_notes().to_markdown().split('\n')
    assert lines[0] == '# SavvyCAN log notes v1'
    assert lines[1] == 'title: E90 HVAC flaps: AC on/off cycle, bench 2'
    for line in (
        'tags: hvac, lin',
        'saved: 2026-10-25T14:03:11+01:00',
        'frames: 4 (filtered from 10)',
        'span: 0.001000 s to 0.004000 s',
        'bench: rig 2',
        '## Scenario',
        '   - wait 5 s, then check the flaps',
        '- 1: APGDT001 LIN, 9600 bit/s',
        '- 0.002000 s: AC on',
        '- 0.003500 s:',
    ):
        assert line in lines
    assert lines.index('## Observations') < lines.index('## Wiring') < lines.index('## Buses')
    assert lines.index('## Buses') < lines.index('## Markers')
    assert lines[-1] == ''  # Ends with a line end


def test_empty_notes():
    notes = LogNotes()
    assert notes.is_empty() and notes.to_markdown() == '# SavvyCAN log notes v1\n'
    assert from_markdown(notes.to_markdown()).is_empty()
    notes.add_marker(LogMarker(0))
    assert not notes.is_empty()


def test_unknown_fields_kept():
    """Notes written by hand or by a newer version: keys and sections not known here survive saving again."""
    markdown = (
        '# SavvyCAN log notes v3\n'
        'title: hand written\n'
        'Test bench: rig 7\n'
        'frames: lots\n'
        '\n'
        '## Setup\n'
        'OBD port\n'
        '## Calibration\n'
        '\n'
        'offset 3\n'
        '\n'
        '## Markers\n'
        '- 1.5 s: start\n'
        'not a marker\n'
        '* -0.25 s: before the trigger\n'
    )
    notes = from_markdown(markdown)
    assert notes.title == 'hand written' and notes.setup == 'OBD port' and notes.frame_count is None
    assert notes.other_fields == [('Test bench', 'rig 7'), ('frames', 'lots')]  # 'lots' did not parse: kept
    assert notes.other_sections == [('Calibration', 'offset 3')]
    assert notes.markers == [LogMarker(1_500_000, 'start'), LogMarker(-250_000, 'before the trigger')]
    assert from_markdown(notes.to_markdown()) == notes
    assert 'Test bench: rig 7\nframes: lots\n' in notes.to_markdown()


def test_not_notes():
    assert from_markdown('') is None
    assert from_markdown('just some text\nwithout fields\n') is None


@pytest.mark.parametrize(
    'text, us, formatted',
    [
        ('0.000000', 0, '0.000000'),
        ('3', 3_000_000, '3.000000'),
        ('12.4', 12_400_000, '12.400000'),
        ('0.000001', 1, '0.000001'),
        ('1.1234567', 1_123_456, '1.123456'),
        ('-1.5', -1_500_000, '-1.500000'),
        ('-0.000250', -250, '-0.000250'),
        ('86400.000001', 86_400_000_001, '86400.000001'),
        (' 2.5 ', 2_500_000, '2.500000'),
        ('', None, ''),
        ('1.2e3', None, ''),
        ('1.2.3', None, ''),
    ],
)
def test_seconds(text, us, formatted):
    assert parse_seconds(text) == us
    if us is not None:
        assert format_seconds(us) == formatted


def test_add_marker_keeps_time_order():
    notes = LogNotes()
    for time_us, text in ((5000, 'c'), (1000, 'a'), (5000, 'd'), (3000, 'b'), (-200, 'before')):
        notes.add_marker(LogMarker(time_us, text))
    assert [marker.text for marker in notes.markers] == ['before', 'a', 'b', 'c', 'd']


def test_set_frames_and_saved_fields(tmp_path):
    notes = LogNotes(title='kept')
    notes.set_frames([0.004, 0.001, 0.003, 0.002], 10)
    assert (notes.frame_count, notes.unfiltered_count, notes.span_us) == (4, 10, (1000, 4000))
    notes.set_frames([])
    assert (notes.frame_count, notes.unfiltered_count, notes.span_us) == (0, None, None)

    saved = with_saved_fields(notes, tmp_path / 'run.blf', [1.0, 2.5], version='1.2.3')
    assert saved.title == 'kept' and saved.log_file == 'run.blf' and saved.span_us == (1_000_000, 2_500_000)
    assert saved.saved is not None and saved.other_field('canexplorer') == '1.2.3'
    assert notes.log_file == '' and notes.other_fields == []  # The original is left as it was
    assert from_markdown(saved.to_markdown()) == saved


def test_user_fields():
    user = sample_notes().user_fields()
    assert user.title and user.other_sections and not user.markers and user.frame_count is None and not user.buses
    assert not LogNotes(markers=[LogMarker(1)]).has_user_fields()


def test_native_csv_round_trip(tmp_path):
    path = tmp_path / 'run1.savvycan.csv'
    save(path, frames())
    assert write_log_notes(path, sample_notes()) == path
    assert not sidecar_path(path).exists()  # In the log itself

    data = path.read_bytes()
    lines = data.split(b'\n')
    assert lines[4].startswith(b'4000,') and lines[5].startswith(b'# # SavvyCAN log notes v1')
    for line in lines[5:]:  # No notes line has a comma for an older loader to split as a frame
        assert not line or (line.startswith(b'#') and b',' not in line)
    assert b'# Power supply at 100%25 (13.8 V)' in data
    assert b'# title: E90 HVAC flaps: AC on/off cycle%2C bench 2' in data

    with open_log_reader(path) as reader:  # The frames load as before
        loaded = list(reader)
        assert notes_from_lines(reader.notes) == sample_notes()
    assert [m.arbitration_id for m in loaded] == [0x100, 0x101, 0x102, 0x103]
    assert read_log_notes(path) == sample_notes()


def test_native_csv_replace(tmp_path):
    """Saving notes again replaces the block; empty notes remove it, leaving the log as it was saved."""
    path = tmp_path / 'run1.savvycan.csv'
    save(path, frames())
    plain = path.read_bytes()
    write_log_notes(path, sample_notes())
    second = LogNotes(title='second notes')
    write_log_notes(path, second)
    assert path.read_bytes() == plain + b'# # SavvyCAN log notes v1\n# title: second notes\n'
    assert read_log_notes(path) == second
    assert write_log_notes(path, LogNotes()) is None
    assert path.read_bytes() == plain and read_log_notes(path) is None


def test_native_csv_long_notes(tmp_path):
    """Notes bigger than the chunks the end of the file is read back in."""
    path = tmp_path / 'long.savvycan.csv'
    save(path, frames(5000, step_us=1))
    notes = sample_notes()
    notes.scenario = '\n'.join(f'{i}. step, with a comma, number {i}' for i in range(6000))  # About 200 kB
    notes.markers += [LogMarker(i * 1000, f'marker {i}') for i in range(300)]
    write_log_notes(path, notes)
    assert read_log_notes(path) == notes
    with open_log_reader(path) as reader:
        assert sum(1 for _ in reader) == 5000
    small = LogNotes(title='small')
    write_log_notes(path, small)
    assert read_log_notes(path) == small
    with open_log_reader(path) as reader:
        assert sum(1 for _ in reader) == 5000


def test_native_csv_no_frames(tmp_path):
    path = tmp_path / 'empty.savvycan.csv'
    save(path, [])
    write_log_notes(path, sample_notes())
    with open_log_reader(path) as reader:
        assert list(reader) == []
    assert read_log_notes(path) == sample_notes()


def test_native_csv_line_ends(tmp_path):
    """CRLF logs get a CRLF block; a last line without a line end gets one."""
    notes = LogNotes(title='line ends', setup='a, b')
    crlf = tmp_path / 'crlf.csv'  # A plain .csv recognised by its SavvyCAN header
    crlf.write_bytes(HEADER + b'\r\n' + ROW1 + b'\r\n' + ROW2 + b'\r\n')
    write_log_notes(crlf, notes)
    assert crlf.read_bytes() == (
        HEADER + b'\r\n' + ROW1 + b'\r\n' + ROW2 + b'\r\n'
        b'# # SavvyCAN log notes v1\r\n# title: line ends\r\n#\r\n# ## Setup\r\n# a%2C b\r\n'
    )
    assert read_log_notes(crlf) == notes

    open_end = tmp_path / 'noend.csv'
    open_end.write_bytes(HEADER + b'\n' + ROW1 + b'\n' + ROW2)
    write_log_notes(open_end, notes)
    assert open_end.read_bytes().startswith(HEADER + b'\n' + ROW1 + b'\n' + ROW2 + b'\n# # SavvyCAN log notes v1\n')
    with open_log_reader(open_end) as reader:
        assert len(list(reader)) == 2
    assert read_log_notes(open_end) == notes


def test_native_csv_foreign_comments(tmp_path):
    """'#' lines that are not notes are not read as notes, and saving notes keeps them."""
    path = tmp_path / 'comments.csv'
    log = HEADER + b'\n' + ROW1 + b'\n# exported by some script\n'
    path.write_bytes(log)
    assert read_log_notes(path) is None
    mine = LogNotes(title='mine')
    write_log_notes(path, mine)
    assert path.read_bytes() == log + b'# # SavvyCAN log notes v1\n# title: mine\n'
    assert read_log_notes(path) == mine


def test_sidecar(tmp_path):
    path = tmp_path / 'run1.log'
    save(path, frames())
    plain = path.read_bytes()
    assert write_log_notes(path, LogNotes()) is None and not sidecar_path(path).exists()  # No notes, no file
    assert write_log_notes(path, sample_notes()) == tmp_path / 'run1.log.notes.md'
    assert path.read_bytes() == plain  # The log itself is not touched
    assert 'title: E90 HVAC flaps: AC on/off cycle, bench 2' in sidecar_path(path).read_text()  # Plain commas
    assert read_log_notes(path) == sample_notes() == read_sidecar(path)
    assert read_log_notes(tmp_path / 'run1.csv') is None  # Each log has its own notes, even with the same base name


def test_block_before_sidecar(tmp_path):
    """A native CSV log's own notes win over a notes file next to it; the file is used when the log has none."""
    path = tmp_path / 'run1.savvycan.csv'
    save(path, frames())
    hand_written = LogNotes(title='written by hand')
    write_sidecar(path, hand_written)
    assert read_log_notes(path) == hand_written
    write_log_notes(path, sample_notes())
    assert read_log_notes(path) == sample_notes() and sidecar_path(path).exists()


def test_compressed_native_csv(tmp_path):
    """A gzip-compressed native CSV log is not rewritten: its notes go next to it, and a block in it is read."""
    path = tmp_path / 'run1.savvycan.csv.gz'
    save(path, frames())
    assert write_log_notes(path, LogNotes(title='beside')) == tmp_path / 'run1.savvycan.csv.gz.notes.md'
    sidecar_path(path).unlink()
    plain = tmp_path / 'plain.savvycan.csv'
    save(plain, frames())
    write_log_notes(plain, sample_notes())
    path.write_bytes(gzip.compress(plain.read_bytes()))
    assert read_log_notes(path) == sample_notes()


def test_no_notes(tmp_path):
    assert read_log_notes(tmp_path / 'missing.csv') is None
    plain = tmp_path / 'plain.savvycan.csv'
    save(plain, frames())
    assert read_log_notes(plain) is None and read_csv_block(plain) is None
    empty = tmp_path / 'empty.csv'
    empty.write_bytes(b'')
    assert read_log_notes(empty) is None
    write_csv_block(empty, LogNotes())
    assert empty.read_bytes() == b''

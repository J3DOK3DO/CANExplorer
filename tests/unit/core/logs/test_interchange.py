"""SavvyCAN native CSV and comma.ai cabana CSV (core/logs/interchange.py)."""

import gzip

import can
import pytest

from can_explorer.core.logs import interchange
from can_explorer.core.logs.canxl_logs import open_log_reader, open_log_writer
from can_explorer.core.logs.interchange import (
    CABANA,
    PYTHON_CAN,
    SAVVYCAN,
    CabanaCsvReader,
    SavvyCsvReader,
    bus_number,
    csv_dialect,
)

FD_PAYLOAD = bytes(range(64))


def read(path):
    with open_log_reader(path) as reader:
        return list(reader)


def write(path, messages):
    with open_log_writer(path) as writer:
        for msg in messages:
            writer.on_message_received(msg)


def sample_messages():
    return [
        can.Message(timestamp=1.000001, arbitration_id=0x1DF, is_extended_id=False, data=bytes([1, 2, 3]), channel=0),
        can.Message(
            timestamp=1.5,
            arbitration_id=0x62,
            is_extended_id=False,
            is_fd=True,
            bitrate_switch=True,
            data=FD_PAYLOAD,
            channel=1,
        ),
        can.Message(
            timestamp=2.25, arbitration_id=0x18DAB0F1, is_extended_id=True, data=b'\x02\x10\x03', channel=0, is_rx=False
        ),
        can.Message(timestamp=3.0, arbitration_id=0x7FF, is_extended_id=False, data=b'', channel=2),
    ]


def key(msg):
    return msg.arbitration_id, msg.is_extended_id, bytes(msg.data), msg.is_fd, msg.channel, msg.is_rx


# SavvyCAN native CSV

# Rows as SavvyCAN's nativeCSVRow (framefileio.cpp) writes them
SAVVYCAN_FILE = (
    'Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8\n'
    '1000001,000001DF,false,Rx,0,3,01,02,03,00,00,00,00,00,\n'
    '1500000,00000062,false,Rx,1,64,' + ','.join(f'{b:02X}' for b in FD_PAYLOAD) + ',FD+BRS,\n'
    '2250000,18DAB0F1,true,Tx,0,3,02,10,03,00,00,00,00,00,\n'
    '2300000,00000010,false,Rx,0,12,' + ','.join(['AA'] * 12) + ',FD+ESI,\n'
    '2400000,00000005,false,Rx,3,4,07,01,02,03,00,00,00,00,FR,\n'
    'garbage row\n'
    '\n'
    '# SavvyCAN log notes v1\n'
    '# ## Notes\n'
)


def test_savvycan_reads_classic_fd_tx_and_notes(tmp_path):
    path = tmp_path / 'capture.csv'
    path.write_text(SAVVYCAN_FILE)
    assert csv_dialect(path) == SAVVYCAN
    with SavvyCsvReader(path) as reader:
        messages = list(reader)
        assert reader.skipped_flexray == 1 and reader.malformed == 1
        assert reader.notes == ['# SavvyCAN log notes v1', '# ## Notes']
    assert len(messages) == 4
    classic, fd, tx, esi = messages
    assert classic.timestamp == pytest.approx(1.000001) and classic.data == b'\x01\x02\x03' and not classic.is_fd
    assert fd.is_fd and fd.bitrate_switch and not fd.error_state_indicator and fd.data == FD_PAYLOAD
    assert fd.channel == 1 and fd.dlc == 64
    assert tx.is_extended_id and not tx.is_rx and tx.arbitration_id == 0x18DAB0F1
    assert esi.is_fd and esi.error_state_indicator and not esi.bitrate_switch and len(esi.data) == 12


def test_savvycan_version_1(tmp_path):
    path = tmp_path / 'old.csv'
    path.write_text(
        'Time Stamp,ID,Extended,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8\n'
        '5000,00000123,false,1,2,AB,CD,00,00,00,00,00,00\n'
        '6000,00000800,false,0,1,FF,00,00,00,00,00,00,00\n'
    )
    first, second = read(path)
    assert first.arbitration_id == 0x123 and first.data == b'\xab\xcd' and first.channel == 1 and first.is_rx
    assert second.is_extended_id  # Identifiers above 0x7FF are extended even if the file says otherwise


def test_savvycan_writer_matches_savvycan_rows(tmp_path):
    path = tmp_path / 'out.savvycan.csv'
    write(path, sample_messages()[:3])
    lines = path.read_text().splitlines()
    assert lines[0] == interchange.SAVVYCAN_HEADER
    assert lines[1] == '1000001,000001DF,false,Rx,0,3,01,02,03,00,00,00,00,00,'
    assert lines[2] == '1500000,00000062,false,Rx,1,64,' + ','.join(f'{b:02X}' for b in FD_PAYLOAD) + ',FD+BRS,'
    assert lines[3] == '2250000,18DAB0F1,true,Tx,0,3,02,10,03,00,00,00,00,00,'


# cabana CSV

# As cabana's exportToCSV (tools/cabana/utils/export.cc) writes it
CABANA_FILE = (
    'time,addr,bus,data\n'
    '0.000,0x1df,0,0x010203\n'
    '0.067,0x62,1,0x' + FD_PAYLOAD.hex().upper() + '\n'
    '0.100,0x18dab0f1,128,0x021003\n'
    '0.110,0x1df,192,0x00\n'
    '0.120,0x30c,2,0x\n'
    'nonsense\n'
)


def test_cabana_reads_cabana_export(tmp_path):
    path = tmp_path / 'export.csv'
    path.write_text(CABANA_FILE)
    assert csv_dialect(path) == CABANA
    with CabanaCsvReader(path) as reader:
        messages = list(reader)
        assert reader.rejected == 1 and reader.malformed == 1
    assert len(messages) == 4
    classic, fd, tx, empty = messages
    assert classic.arbitration_id == 0x1DF and classic.data == b'\x01\x02\x03' and classic.channel == 0
    assert fd.is_fd and fd.data == FD_PAYLOAD and fd.channel == 1 and fd.timestamp == pytest.approx(0.067)
    assert not fd.bitrate_switch  # Not recorded in the format
    assert tx.is_extended_id and not tx.is_rx and tx.channel == 0
    assert empty.data == b'' and empty.channel == 2


def test_cabana_decimal_identifiers(tmp_path):
    """The older cabana CSV, and SavvyCAN's cabana writer, give the identifier in decimal and the data without 0x."""
    path = tmp_path / 'old.csv'
    path.write_text('time,addr,bus,data\n12.5,479,0,0102030405060708\n')
    (msg,) = read(path)
    assert msg.arbitration_id == 479 and msg.data == bytes(range(1, 9)) and msg.timestamp == 12.5


def test_cabana_writer_matches_cabana_export(tmp_path):
    path = tmp_path / 'out.cabana.csv'
    write(path, sample_messages()[:3])
    lines = path.read_text().splitlines()
    assert lines[0] == 'time,addr,bus,data'
    assert lines[1] == '1.000001,0x1df,0,0x010203'
    assert lines[2] == '1.500000,0x62,1,0x' + FD_PAYLOAD.hex().upper()
    assert lines[3] == '2.250000,0x18dab0f1,128,0x021003'  # Sent: the panda's 128 + bus


# Both


@pytest.mark.parametrize('suffix', ['.savvycan.csv', '.cabana.csv', '.savvycan.csv.gz', '.cabana.csv.gz'])
def test_round_trip_keeps_bus_direction_and_fd(tmp_path, suffix):
    path = tmp_path / f'trace{suffix}'
    write(path, sample_messages())
    if suffix.endswith('.gz'):
        assert gzip.open(path).read(4)  # Really compressed
    messages = read(path)
    assert [key(m) for m in messages] == [key(m) for m in sample_messages()]
    assert [m.timestamp for m in messages] == pytest.approx([m.timestamp for m in sample_messages()])
    brs = [m.bitrate_switch for m in messages if m.is_fd]
    assert brs == ([True] if 'savvycan' in suffix else [False])  # cabana CSV has no BRS flag


def test_any_csv_name_is_recognised_by_header(tmp_path):
    write(tmp_path / 'a.savvycan.csv', sample_messages())
    write(tmp_path / 'b.cabana.csv', sample_messages())
    renamed_savvy = (tmp_path / 'a.savvycan.csv').rename(tmp_path / 'from_savvycan.csv')
    renamed_cabana = (tmp_path / 'b.cabana.csv').rename(tmp_path / 'from_cabana.csv')
    assert len(read(renamed_savvy)) == len(read(renamed_cabana)) == 4


def test_python_can_csv_still_read_by_python_can(tmp_path):
    path = tmp_path / 'python.csv'
    write(path, sample_messages()[:1])
    assert csv_dialect(path) == PYTHON_CAN
    (msg,) = read(path)
    assert msg.arbitration_id == 0x1DF


def test_remote_and_error_frames_are_left_out(tmp_path):
    for suffix in ('.savvycan.csv', '.cabana.csv'):
        path = tmp_path / f'skip{suffix}'
        writer = interchange.writer_for(path)
        writer.on_message_received(can.Message(arbitration_id=1, is_remote_frame=True))
        writer.on_message_received(can.Message(is_error_frame=True))
        writer.on_message_received(can.Message(arbitration_id=2, is_extended_id=False, data=b'\x01'))
        assert writer.skipped == 2
        writer.stop()
        assert [m.arbitration_id for m in read(path)] == [2]


@pytest.mark.parametrize(
    'channel, expected',
    [
        (1, 1),
        ('1', 1),
        ('can2', 2),
        ('vcan0', 0),
        ('PCAN_USBBUS1', 1),
        (None, 0),
        ('COM5', 5),
        ('formats-d8e58d1a4079', 0),
        (300, 0),
        ('can128', 0),
        (True, 0),
    ],
)
def test_bus_number(channel, expected):
    assert bus_number(channel) == expected


def test_empty_or_missing_file(tmp_path):
    empty = tmp_path / 'empty.csv'
    empty.write_text('')
    assert csv_dialect(empty) is None and csv_dialect(tmp_path / 'missing.csv') is None

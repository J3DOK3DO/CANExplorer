"""Log formats for exchanging traces with SavvyCAN and with comma.ai's cabana: SavvyCAN's native CSV (GVRET CSV) and
the cabana CSV, both read and written as python-can readers and writers, with the bus and CAN FD kept.

Adapted from SavvyCAN's FrameFileIO (framefileio.cpp, MIT): loadNativeCSVFile / nativeCSVRow and loadCabanaFile.

SavvyCAN native CSV (`.savvycan.csv` when written; any `.csv` with its header is read)
    Header `Time Stamp,ID,Extended,Dir,Bus,LEN,D1,...,D8` (version 2; version 1 has no Dir column). A row is the
    timestamp in microseconds, the hex identifier, `true`/`false`, `Rx`/`Tx`, the bus number, the length and the
    data bytes in hex: exactly 8 columns for classic CAN, max(8, length) for CAN FD, followed by a flags column
    `FD`, `FD+BRS`, `FD+BRS+ESI` (CAN FD) or `FR...` (FlexRay, skipped here). Lines starting with `#` are
    SavvyCAN's log notes; they are kept in `SavvyCsvReader.notes`.

cabana CSV (`.cabana.csv` when written; any `.csv` with the header `time,addr,bus,data` is read)
    A row is the time in seconds, the identifier (`0x`-prefixed hex as cabana writes it, or decimal as older
    cabana and SavvyCAN write it), the panda bus number and the data in hex (with or without `0x`), any length up
    to 64 bytes. Bus numbers follow the panda: 0..127 received on that bus, 128 + n sent by the device on bus n
    (read with `is_rx=False`), 192 + n a transmission the panda's safety mode rejected, which was never on the bus
    and is skipped (counted in `CabanaCsvReader.rejected`). The format has no extended, FD or BRS flags: identifiers
    above 0x7FF are extended, frames with more than 8 bytes are CAN FD, and the bit rate switch flag is unknown and
    read as off. SavvyCAN's own cabana loader reads classic frames with decimal identifiers only; these files are
    written the way cabana itself exports them.

The bus number becomes the message's channel (an int); written channels such as `can1` or `1` give bus 1.
"""

import gzip
import io
import re
from pathlib import Path
from typing import Any, Iterator, List, Optional, TextIO, Union

import can
from can.io.generic import TextIOMessageReader, TextIOMessageWriter

from can_explorer.sys.log_handler import get_logger

logger = get_logger(__name__)

SAVVYCAN_SUFFIX = '.savvycan.csv'
CABANA_SUFFIX = '.cabana.csv'
SAVVYCAN, CABANA, PYTHON_CAN = 'savvycan', 'cabana', 'python-can'

SAVVYCAN_HEADER = 'Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8'
CABANA_HEADER = 'time,addr,bus,data'
PANDA_TX_OFFSET, PANDA_REJECTED_OFFSET = 128, 192
CAN_FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)

_NUMBERED_CHANNEL = re.compile(r'^[A-Za-z_]*(\d{1,3})$')
MAX_BUS = PANDA_TX_OFFSET - 1


def bus_number(channel: Any, default: int = 0) -> int:
    """The bus number of a python-can channel: 1 for 1, '1', 'can1', 'vcan1' or 'PCAN_USBBUS1'. Any other channel
    (a virtual bus name, a serial port, a number of 128 or more) gives `default`."""
    if channel is None or isinstance(channel, bool):
        return default
    if isinstance(channel, int):
        number = channel
    else:
        match = _NUMBERED_CHANNEL.match(str(channel).strip())
        if not match:
            return default
        number = int(match.group(1))
    return number if 0 <= number <= MAX_BUS else default


def _open_text(path: Union[str, Path]) -> TextIO:
    path = Path(path)
    if path.name.lower().endswith('.gz'):
        return gzip.open(path, mode='rt', encoding='utf-8', errors='replace', newline='')  # type: ignore[return-value]
    return open(path, encoding='utf-8', errors='replace', newline='')


def csv_dialect(path: Union[str, Path]) -> Optional[str]:
    """Which CSV a file is, from its header line: SAVVYCAN, CABANA, PYTHON_CAN, or None (empty or unreadable)."""
    try:
        with _open_text(path) as file:
            header = file.readline()
    except (OSError, EOFError, gzip.BadGzipFile):
        return None
    header = header.lstrip('\ufeff').strip().lower().replace(' ', '')
    if not header:
        return None
    columns = header.split(',')
    if columns[:3] == ['timestamp', 'id', 'extended']:
        return SAVVYCAN
    if columns[:4] == ['time', 'addr', 'bus', 'data']:
        return CABANA
    return PYTHON_CAN


# SavvyCAN native CSV


class SavvyCsvReader(TextIOMessageReader):
    """Reads SavvyCAN native CSV logs (versions 1 and 2), CAN FD rows included. FlexRay rows are skipped and
    counted (`skipped_flexray`); malformed rows are skipped and counted (`malformed`)."""

    def __init__(self, file: Union[str, Path, TextIO], **kwargs: Any) -> None:
        if isinstance(file, (str, Path)) and str(file).lower().endswith('.gz'):
            file = _open_text(file)
        super().__init__(file, mode='r')
        self.notes: List[str] = []
        self.skipped_flexray = 0
        self.malformed = 0

    def __iter__(self) -> Iterator[can.Message]:
        header = next(self.file, '').lstrip('\ufeff').upper().replace(' ', '')
        version = 2 if header.split(',')[3:4] == ['DIR'] else 1
        last_timestamp = 0.0
        for line in self.file:
            text = line.strip()
            if text.startswith('#'):
                self.notes.append(text)
                continue
            if len(text) <= 2:
                continue
            try:
                message = self._parse(text.split(','), version, last_timestamp)
            except (ValueError, IndexError):
                self.malformed += 1
                continue
            if message is None:
                continue
            last_timestamp = message.timestamp
            yield message
        if self.malformed:
            logger.warning(f'SavvyCAN CSV: skipped {self.malformed} malformed rows')
        self.stop()

    def _parse(self, tokens: List[str], version: int, last_timestamp: float) -> Optional[can.Message]:
        tokens = [token.strip() for token in tokens]
        if len(tokens) < 5:
            raise ValueError('short row')
        timestamp = int(tokens[0]) / 1e6 if len(tokens[0]) > 3 else last_timestamp
        arbitration_id = int(tokens[1], 16)
        extended = 'TRUE' in tokens[2].upper() or arbitration_id > 0x7FF
        if version == 1:
            is_rx, bus, data_start = True, int(tokens[3]), 5
            length = min(max(int(tokens[4]), 0), 8)
            flags = ''
        else:
            is_rx, bus, data_start = not tokens[3].upper().startswith('T'), int(tokens[4]), 6
            length = max(int(tokens[5]), 0)
            flags_index = data_start + max(8, length)
            flags = tokens[flags_index].upper() if flags_index < len(tokens) else ''
            if flags.startswith('FR'):
                self.skipped_flexray += 1
                return None
            length = min(length, 64)
        length = min(length, len(tokens) - data_start)
        data = bytes(int(tokens[data_start + i], 16) for i in range(length))
        fd = flags.startswith('FD') or length > 8
        return can.Message(
            timestamp=timestamp,
            arbitration_id=arbitration_id,
            is_extended_id=extended,
            is_rx=is_rx,
            channel=bus,
            is_fd=fd,
            bitrate_switch=fd and 'BRS' in flags,
            error_state_indicator=fd and 'ESI' in flags,
            dlc=len(data),
            data=data,
        )


class SavvyCsvWriter(TextIOMessageWriter):
    """Writes SavvyCAN native CSV (version 2), as SavvyCAN writes it: CAN FD rows with their FD/BRS/ESI flags.
    Remote and error frames, which the format cannot hold, are left out and counted (`skipped`)."""

    def __init__(self, file: Union[str, Path, TextIO], append: bool = False, **kwargs: Any) -> None:
        super().__init__(file, mode='a' if append else 'w')
        self.skipped = 0
        if not append:
            self.file.write(SAVVYCAN_HEADER + '\n')

    def on_message_received(self, msg: can.Message) -> None:
        if msg.is_error_frame or msg.is_remote_frame:
            self.skipped += 1
            return
        data = bytes(msg.data)
        columns = max(8, len(data)) if msg.is_fd else 8
        cells = [f'{b:02X}' for b in data[:columns]] + ['00'] * (columns - min(len(data), columns))
        row = [
            str(int(round((msg.timestamp or 0.0) * 1e6))),
            f'{msg.arbitration_id:08X}',
            'true' if msg.is_extended_id else 'false',
            'Rx' if msg.is_rx else 'Tx',
            str(bus_number(msg.channel)),
            str(len(data)),
            *cells,
        ]
        if msg.is_fd:
            row.append('FD' + ('+BRS' if msg.bitrate_switch else '') + ('+ESI' if msg.error_state_indicator else ''))
        self.file.write(','.join(row) + ',\n')


# cabana CSV


class CabanaCsvReader(TextIOMessageReader):
    """Reads cabana CSV exports (and the older decimal-identifier variant). See the module documentation for
    the panda bus numbers; rejected transmissions are skipped and counted (`rejected`)."""

    def __init__(self, file: Union[str, Path, TextIO], **kwargs: Any) -> None:
        if isinstance(file, (str, Path)) and str(file).lower().endswith('.gz'):
            file = _open_text(file)
        super().__init__(file, mode='r')
        self.rejected = 0
        self.malformed = 0

    def __iter__(self) -> Iterator[can.Message]:
        next(self.file, None)  # Header
        last_timestamp = 0.0
        for line in self.file:
            text = line.strip()
            if not text:
                continue
            try:
                message = self._parse(text.split(','), last_timestamp)
            except (ValueError, IndexError):
                self.malformed += 1
                continue
            if message is None:
                continue
            last_timestamp = message.timestamp
            yield message
        if self.malformed:
            logger.warning(f'cabana CSV: skipped {self.malformed} malformed rows')
        if self.rejected:
            logger.info(f'cabana CSV: skipped {self.rejected} transmissions the panda rejected')
        self.stop()

    def _parse(self, tokens: List[str], last_timestamp: float) -> Optional[can.Message]:
        tokens = [token.strip() for token in tokens]
        if len(tokens) < 3:
            raise ValueError('short row')
        timestamp = float(tokens[0]) if tokens[0] else last_timestamp
        address = tokens[1].lower()
        arbitration_id = int(address, 16) if address.startswith('0x') else int(address)
        if not 0 <= arbitration_id <= 0x1FFFFFFF:
            raise ValueError('identifier out of range')
        src = int(tokens[2])
        if src >= PANDA_REJECTED_OFFSET:
            self.rejected += 1
            return None
        is_rx = src < PANDA_TX_OFFSET
        bus = src if is_rx else src - PANDA_TX_OFFSET
        hex_data = tokens[3] if len(tokens) > 3 else ''
        if hex_data[:2].lower() == '0x':
            hex_data = hex_data[2:]
        data = bytes.fromhex(hex_data)
        if len(data) > 64:
            raise ValueError('more than 64 data bytes')
        return can.Message(
            timestamp=timestamp,
            arbitration_id=arbitration_id,
            is_extended_id=arbitration_id > 0x7FF,
            is_rx=is_rx,
            channel=bus,
            is_fd=len(data) > 8,
            dlc=len(data),
            data=data,
        )


class CabanaCsvWriter(TextIOMessageWriter):
    """Writes cabana CSV the way cabana exports it (`0x` identifiers, `0x` upper-case data), with microsecond
    timestamps. Sent frames (`is_rx=False`) get the panda's 128 + bus. Remote and error frames are left out and
    counted (`skipped`). Extended identifiers of 0x7FF or below cannot be told apart from standard ones in this
    format: they are written as they are and read back as standard (counted in `ambiguous_extended`)."""

    def __init__(self, file: Union[str, Path, TextIO], append: bool = False, **kwargs: Any) -> None:
        super().__init__(file, mode='a' if append else 'w')
        self.skipped = 0
        self.ambiguous_extended = 0
        if not append:
            self.file.write(CABANA_HEADER + '\n')

    def on_message_received(self, msg: can.Message) -> None:
        if msg.is_error_frame or msg.is_remote_frame:
            self.skipped += 1
            return
        if msg.is_extended_id and msg.arbitration_id <= 0x7FF:
            self.ambiguous_extended += 1
        bus = bus_number(msg.channel) + (0 if msg.is_rx else PANDA_TX_OFFSET)
        self.file.write(
            f'{msg.timestamp or 0.0:.6f},0x{msg.arbitration_id:x},{bus},0x{bytes(msg.data).hex().upper()}\n'
        )


# Opening by suffix and content


def reader_for_csv(path: Union[str, Path]) -> Optional[can.io.generic.MessageReader]:
    """The reader for a `.csv` / `.csv.gz` file chosen by its header: SavvyCAN or cabana CSV, or None for any other
    CSV (python-can's own)."""
    dialect = csv_dialect(path)
    if dialect == SAVVYCAN:
        return SavvyCsvReader(path)
    if dialect == CABANA:
        return CabanaCsvReader(path)
    return None


def writer_for(path: Union[str, Path]) -> Optional[TextIOMessageWriter]:
    """The writer for a `.savvycan.csv[.gz]` or `.cabana.csv[.gz]` file, or None for any other suffix."""
    name = Path(path).name.lower()
    compressed = name.endswith('.gz')
    base = name[:-3] if compressed else name
    for suffix, writer in ((SAVVYCAN_SUFFIX, SavvyCsvWriter), (CABANA_SUFFIX, CabanaCsvWriter)):
        if base.endswith(suffix):
            if compressed:
                return writer(io.TextIOWrapper(gzip.open(path, mode='wb'), encoding='utf-8', newline=''))
            return writer(open(path, mode='w', encoding='utf-8', newline=''))
    return None

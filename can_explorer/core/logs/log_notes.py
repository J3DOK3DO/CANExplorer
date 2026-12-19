"""Log notes: what a log is for, how it was captured, what was seen and the moments marked in it, saved with the log
so the log file needs no separate engineering notes. SavvyCAN's format (lognotes.cpp, MIT), read and written the
same way so either tool opens the other's notes:

- Markdown, starting with `# SavvyCAN log notes v1`, then `key: value` header lines (title, author, tags, saved,
  the tool's version, log file, frames, span, and any other keys), then `## ` sections: System, Setup, Scenario,
  Observations, other sections, the lists Buses, DBC files and PiFlex config (`- item` lines), and Markers
  (`- 12.400000 s: AC on`, seconds on the frames' clock).
- Inside a SavvyCAN native CSV log (.savvycan.csv), after the last frame, each line starting with `# `, commas
  written as %2C and % as %25 so no notes line looks like a frame; next to a log of any other format, in a
  `<log file>.notes.md` file (keeping the log's extension, so run1.csv and run1.blf do not share notes).

Header keys and sections not known here are kept, so saving the notes again does not drop what a newer version
wrote. CANExplorer writes its version as a `canexplorer:` header key; SavvyCAN keeps it the same way.
"""

import bisect
import gzip
import os
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

HEADING = '# SavvyCAN log notes v1'
HEADING_START = '# SavvyCAN log notes'
SIDECAR_SUFFIX = '.notes.md'
CHUNK = 64 * 1024

_FIELD = re.compile(r'^([A-Za-z][A-Za-z0-9 _-]*):\s*(.*)$')
_FRAMES = re.compile(r'^(\d+)(?:\s*\(filtered from (\d+)\))?$')
_SPAN = re.compile(r'^(\S+)\s*s\s+to\s+(\S+)\s*s$')
_MARKER = re.compile(r'^[-*]\s+(-?[0-9.]+)\s*s:?\s*(.*)$')  # The dash needs a space: "-0.5 s" is a time
_SECONDS = re.compile(r'^(-?)(\d{1,12})(?:\.(\d+))?$')


@dataclass(frozen=True)
class LogMarker:
    """A moment marked in the log ("AC on"), in microseconds on the frames' clock."""

    time_us: int
    text: str = ''

    @property
    def time(self) -> float:
        return self.time_us / 1e6


@dataclass
class LogNotes:
    # Typed by the user
    title: str = ''
    author: str = ''
    tags: List[str] = field(default_factory=list)
    system: str = ''  # Vehicle or system under test
    setup: str = ''  # How the logger was connected
    scenario: str = ''  # Steps or flows the log should capture
    observations: str = ''  # What was seen, known issues
    markers: List[LogMarker] = field(default_factory=list)
    # Filled in when saving, editable
    saved: Optional[datetime] = None
    savvycan_version: str = ''
    log_file: str = ''  # The file name the notes were saved with
    frame_count: Optional[int] = None
    unfiltered_count: Optional[int] = None  # Frames before filtering, when a filtered list was saved
    span_us: Optional[Tuple[int, int]] = None  # First and last frame time
    buses: List[str] = field(default_factory=list)
    dbc_files: List[str] = field(default_factory=list)
    device_configs: List[str] = field(default_factory=list)  # SavvyCAN's PiFlex config
    # Header keys and sections not known here, kept as they are
    other_fields: List[Tuple[str, str]] = field(default_factory=list)
    other_sections: List[Tuple[str, str]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return self == LogNotes()

    def user_fields(self) -> 'LogNotes':
        """What the user types (title to observations, and the unknown keys and sections): no markers and none of
        the fields filled in when saving. Kept for the next log."""
        return LogNotes(
            title=self.title,
            author=self.author,
            tags=list(self.tags),
            system=self.system,
            setup=self.setup,
            scenario=self.scenario,
            observations=self.observations,
            other_fields=list(self.other_fields),
            other_sections=list(self.other_sections),
        )

    def has_user_fields(self) -> bool:
        return not self.user_fields().is_empty()

    def add_marker(self, marker: LogMarker) -> None:
        """Add a marker in time order, after any others at the same time."""
        times = [m.time_us for m in self.markers]
        self.markers.insert(bisect.bisect_right(times, marker.time_us), marker)

    def set_frames(self, timestamps: Sequence[float], unfiltered_count: Optional[int] = None) -> None:
        """The frame count and time span of the frames saved (timestamps in seconds)."""
        self.frame_count = len(timestamps)
        self.unfiltered_count = unfiltered_count
        if timestamps:
            self.span_us = (seconds_to_us(min(timestamps)), seconds_to_us(max(timestamps)))
        else:
            self.span_us = None

    def other_field(self, key: str) -> str:
        return next((value for name, value in self.other_fields if name.lower() == key.lower()), '')

    def set_other_field(self, key: str, value: str) -> None:
        fields = [(name, text) for name, text in self.other_fields if name.lower() != key.lower()]
        self.other_fields = fields + ([(key, value)] if value else [])

    def to_markdown(self) -> str:
        return to_markdown(self)


def seconds_to_us(seconds: float) -> int:
    return int(round(seconds * 1e6))


def format_seconds(us: int) -> str:
    """Seconds with six decimals ('12.400000', '-0.500000')."""
    magnitude = abs(us)
    return f'{"-" if us < 0 else ""}{magnitude // 1_000_000}.{magnitude % 1_000_000:06d}'


def parse_seconds(text: str) -> Optional[int]:
    """Microseconds, or None. The fraction is read as digits, not through a float."""
    match = _SECONDS.match(text.strip())
    if not match:
        return None
    us = int(match.group(2)) * 1_000_000 + int(((match.group(3) or '') + '000000')[:6])
    return -us if match.group(1) else us


def _one_line(text: str) -> str:
    return text.replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ').strip()


def _trim_blank_lines(text: str) -> str:
    lines = text.split('\n')
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return '\n'.join(lines)


def _list_items(text: str) -> List[str]:
    items = []
    for line in text.split('\n'):
        item = line.strip()
        if item.startswith(('- ', '* ')):
            item = item[2:].strip()
        if item:
            items.append(item)
    return items


def _format_saved(saved: datetime) -> str:
    return saved.isoformat(timespec='seconds')


def _parse_saved(text: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None


def to_markdown(notes: LogNotes) -> str:
    out = [HEADING]

    def header(key: str, value: str) -> None:
        line = _one_line(value)
        if line:
            out.append(f'{key}: {line}')

    header('title', notes.title)
    header('author', notes.author)
    header('tags', ', '.join(notes.tags))
    if notes.saved is not None:
        header('saved', _format_saved(notes.saved))
    header('savvycan', notes.savvycan_version)
    header('log', notes.log_file)
    if notes.frame_count is not None:
        if notes.unfiltered_count is not None:
            header('frames', f'{notes.frame_count} (filtered from {notes.unfiltered_count})')
        else:
            header('frames', str(notes.frame_count))
    if notes.span_us is not None:
        header('span', f'{format_seconds(notes.span_us[0])} s to {format_seconds(notes.span_us[1])} s')
    for key, value in notes.other_fields:
        header(key, value)

    def section(heading: str, text: str) -> None:
        body = _trim_blank_lines(text)
        if body:
            out.extend(['', f'## {heading}', body])

    def list_section(heading: str, items: Sequence[str]) -> None:
        section(heading, '\n'.join(f'- {_one_line(item)}' for item in items))

    section('System', notes.system)
    section('Setup', notes.setup)
    section('Scenario', notes.scenario)
    section('Observations', notes.observations)
    for heading, text in notes.other_sections:
        section(heading, text)
    list_section('Buses', notes.buses)
    list_section('DBC files', notes.dbc_files)
    list_section('PiFlex config', notes.device_configs)
    section(
        'Markers',
        '\n'.join(f'- {format_seconds(m.time_us)} s: {_one_line(m.text)}'.strip() for m in notes.markers),
    )
    return '\n'.join(out) + '\n'


def from_markdown(markdown: str) -> Optional[LogNotes]:
    """The notes in the text, or None if it has nothing that could be notes."""
    notes = LogNotes()
    found = False

    def set_field(key: str, value: str) -> None:
        name, text = key.strip().lower(), value.strip()
        if name == 'title':
            notes.title = text
        elif name == 'author':
            notes.author = text
        elif name == 'tags':
            notes.tags = [tag.strip() for tag in text.split(',') if tag.strip()]
        elif name == 'savvycan':
            notes.savvycan_version = text
        elif name == 'log':
            notes.log_file = text
        else:
            # The fields read back; any that do not parse are kept as they are
            if name == 'saved':
                saved = _parse_saved(text)
                if saved is not None:
                    notes.saved = saved
                    return
            elif name == 'frames':
                match = _FRAMES.match(text)
                if match:
                    notes.frame_count = int(match.group(1))
                    notes.unfiltered_count = int(match.group(2)) if match.group(2) else None
                    return
            elif name == 'span':
                match = _SPAN.match(text)
                if match:
                    first, last = parse_seconds(match.group(1)), parse_seconds(match.group(2))
                    if first is not None and last is not None:
                        notes.span_us = (first, last)
                        return
            notes.other_fields.append((key.strip(), text))

    def set_section(heading: str, raw: str) -> None:
        name, text = heading.lower(), _trim_blank_lines(raw)
        if name == 'system':
            notes.system = text
        elif name == 'setup':
            notes.setup = text
        elif name == 'scenario':
            notes.scenario = text
        elif name == 'observations':
            notes.observations = text
        elif name == 'buses':
            notes.buses = _list_items(text)
        elif name == 'dbc files':
            notes.dbc_files = _list_items(text)
        elif name == 'piflex config':
            notes.device_configs = _list_items(text)
        elif name == 'markers':
            notes.markers = []
            for line in text.split('\n'):
                match = _MARKER.match(line.strip())
                time_us = parse_seconds(match.group(1)) if match else None
                if time_us is not None:
                    notes.markers.append(LogMarker(time_us, match.group(2).strip()))
        elif text:
            notes.other_sections.append((heading, text))

    heading: Optional[str] = None
    lines: List[str] = []
    in_header = True
    for line in markdown.replace('\r\n', '\n').split('\n'):
        if line.startswith('## '):
            if heading:
                set_section(heading, '\n'.join(lines))
            heading, lines, in_header, found = line[3:].strip(), [], False, True
        elif not in_header:
            lines.append(line)
        elif line.startswith(HEADING_START):
            found = True
        else:
            match = _FIELD.match(line)
            if match:
                set_field(match.group(1), match.group(2))
                found = True
    if heading:
        set_section(heading, '\n'.join(lines))
    return notes if found else None


# Sidecar file


def sidecar_path(log_path: str | Path) -> Path:
    return Path(str(log_path) + SIDECAR_SUFFIX)


def write_sidecar(log_path: str | Path, notes: LogNotes) -> Path:
    path = sidecar_path(log_path)
    path.write_text(notes.to_markdown(), encoding='utf-8')
    return path


def read_sidecar(log_path: str | Path) -> Optional[LogNotes]:
    path = sidecar_path(log_path)
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (FileNotFoundError, IsADirectoryError):
        return None
    return from_markdown(text)


def remove_sidecar(log_path: str | Path) -> None:
    sidecar_path(log_path).unlink(missing_ok=True)


# Block at the end of a SavvyCAN native CSV log


def escape_line(line: str) -> bytes:
    return line.encode('utf-8').replace(b'%', b'%25').replace(b',', b'%2C')


def unescape_line(data: bytes) -> str:
    return re.sub(rb'%(2[cC]|25)', lambda m: b',' if m.group(1).upper() == b'2C' else b'%', data).decode(
        'utf-8', errors='replace'
    )


def _line_content(line: bytes) -> bytes:
    """A notes block line without its '# ' (or '#')."""
    content = line[1:]
    return content[1:] if content.startswith(b' ') else content


def _block_lines(path: Path) -> List[Tuple[int, bytes]]:
    """The '#' lines (and blank lines between them) at the end of the file, with their offsets, read backwards so
    the frames are not read again."""
    lines: List[Tuple[int, bytes]] = []
    with open(path, 'rb') as file:
        file.seek(0, os.SEEK_END)
        tail_start = file.tell()
        tail = b''
        end = 0
        while end > 0 or tail_start > 0:
            line_end = end
            if line_end > 0 and tail[line_end - 1 : line_end] == b'\n':
                line_end -= 1
            newline = tail.rfind(b'\n', 0, line_end) if line_end > 0 else -1
            if newline < 0 and tail_start > 0:
                length = min(CHUNK, tail_start)
                tail_start -= length
                file.seek(tail_start)
                tail = file.read(length) + tail
                end += length
                continue
            line_start = newline + 1
            text = tail[line_start:line_end].rstrip(b'\r')
            if not text.startswith(b'#') and text.strip():
                break
            lines.insert(0, (tail_start + line_start, text))
            end = line_start
    return lines


def _block_start(lines: List[Tuple[int, bytes]]) -> Optional[int]:
    """Index of the last notes heading line; '#' lines before it are not the notes."""
    start = None
    heading = HEADING_START.encode()
    for index, (_offset, text) in enumerate(lines):
        if _line_content(text).startswith(heading):
            start = index
    return start


def read_csv_block(path: str | Path) -> Optional[LogNotes]:
    lines = _block_lines(Path(path))
    start = _block_start(lines)
    if start is None:
        return None
    return from_markdown('\n'.join(unescape_line(_line_content(text)) for _offset, text in lines[start:]))


def notes_from_lines(lines: Sequence[str]) -> Optional[LogNotes]:
    """The notes in the '#' lines of a native CSV log, as SavvyCsvReader.notes keeps them."""
    contents = [_line_content(line.encode('utf-8')).decode('utf-8') for line in lines]
    starts = [i for i, line in enumerate(contents) if line.startswith(HEADING_START)]
    if not starts:
        return None
    return from_markdown('\n'.join(unescape_line(line.encode('utf-8')) for line in contents[starts[-1] :]))


def write_csv_block(path: str | Path, notes: LogNotes) -> None:
    """Replace the notes block at the end of a native CSV log (or only remove it, for empty notes). The frames are
    left as they are; the block uses the file's line ends."""
    path = Path(path)
    lines = _block_lines(path)
    start = _block_start(lines)
    with open(path, 'r+b') as file:
        line_end = b'\r\n' if file.readline().endswith(b'\r\n') else b'\n'
        if start is not None:
            file.truncate(lines[start][0])
        if notes.is_empty():
            return
        file.seek(0, os.SEEK_END)
        if file.tell() > 0:
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b'\n':
                file.write(line_end)
        markdown = notes.to_markdown().split('\n')
        if markdown and not markdown[-1]:
            markdown.pop()
        file.write(b''.join((b'#' if not line else b'# ' + escape_line(line)) + line_end for line in markdown))


# Any log


def embeds_notes(log_path: str | Path) -> bool:
    """Whether the notes of this log go inside it (an uncompressed SavvyCAN native CSV) rather than next to it."""
    from can_explorer.core.logs.interchange import SAVVYCAN, csv_dialect

    path = Path(log_path)
    if path.name.lower().endswith('.gz') or path.suffix.lower() != '.csv':
        return False
    if path.name.lower().endswith('.savvycan.csv'):
        return True
    return csv_dialect(path) == SAVVYCAN


def read_log_notes(log_path: str | Path) -> Optional[LogNotes]:
    """The notes of a log: its own block (SavvyCAN native CSV, also gzip-compressed), else its sidecar file."""
    path = Path(log_path)
    if embeds_notes(path):
        notes = read_csv_block(path)
        if notes is not None:
            return notes
    elif path.name.lower().endswith('.csv.gz'):
        notes = _read_gzip_block(path)
        if notes is not None:
            return notes
    return read_sidecar(path)


def _read_gzip_block(path: Path) -> Optional[LogNotes]:
    try:
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as file:
            if not file.readline().lstrip('\ufeff').startswith('Time Stamp,'):
                return None
            block: List[str] = []
            for line in file:
                line = line.rstrip('\r\n')
                if line.startswith('#'):
                    block.append(line)
                elif line.strip():
                    block = []
    except (OSError, EOFError, gzip.BadGzipFile):
        return None
    return notes_from_lines(block)


def write_log_notes(log_path: str | Path, notes: LogNotes) -> Optional[Path]:
    """Save the notes with a log, as SavvyCAN does: inside an uncompressed SavvyCAN native CSV log (replacing the
    notes already there; empty notes only remove them), else as its sidecar file (nothing for empty notes). No file
    is deleted. Returns the file written, or None when nothing was written."""
    path = Path(log_path)
    if embeds_notes(path):
        write_csv_block(path, notes)
        return None if notes.is_empty() else path
    if notes.is_empty():
        return None
    return write_sidecar(path, notes)


def with_saved_fields(
    notes: LogNotes,
    log_path: str | Path,
    timestamps: Sequence[float],
    unfiltered_count: Optional[int] = None,
    version: str = '',
) -> LogNotes:
    """A copy with the fields filled in when saving: the time, the log file name, frames and span, and the
    `canexplorer:` version key."""
    result = replace(
        notes,
        tags=list(notes.tags),
        markers=list(notes.markers),
        buses=list(notes.buses),
        dbc_files=list(notes.dbc_files),
        device_configs=list(notes.device_configs),
        other_fields=list(notes.other_fields),
        other_sections=list(notes.other_sections),
        saved=datetime.now().astimezone().replace(microsecond=0),
        log_file=Path(log_path).name,
    )
    result.set_frames(timestamps, unfiltered_count)
    if version:
        result.set_other_field('canexplorer', version)
    return result

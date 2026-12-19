"""Comparing two signal databases: nodes, messages and signals that one has and the other lacks, and what changed.

Adapted from SavvyCAN's DBC comparator (re/dbccomparatorwindow.cpp, MIT) and extended: messages are paired by
identifier (and extended flag), not by name, so a renamed message is reported as renamed rather than as one
missing and one new. Signals are paired by name; a signal missing by name whose bits sit exactly where an unpaired
signal of the other message sits is reported as renamed. Any database CANExplorer can load (DBC, DBF, KCD, SYM,
ARXML and plugin formats) can be compared.

Compared per message: name, length, CAN FD, cycle time, senders (and comments with `comments=True`).
Compared per signal: start bit, length, byte order, signedness, float, factor, offset, minimum, maximum, unit,
initial value, multiplexer role and multiplexer values, value table (and comments with `comments=True`).
"""

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from cantools.database.can import Database, Message, Signal

from can_explorer.core.databases.database_io import load_database, select_bus

MessageKey = Tuple[int, bool]  # Identifier, extended


def message_key(message: Message) -> MessageKey:
    return message.frame_id, bool(message.is_extended_frame)


def key_text(key: MessageKey) -> str:
    return f'0x{key[0]:08X}' if key[1] else f'0x{key[0]:03X}'


@dataclass
class Change:
    """One property that differs: its name and the value in the first and in the second database."""

    name: str
    first: Any
    second: Any

    def text(self) -> str:
        return f'{self.name}: {_value_text(self.first)} -> {_value_text(self.second)}'


@dataclass
class SignalDiff:
    name: str
    renamed_from: Optional[str] = None  # Name in the first database when the signal was renamed
    changes: List[Change] = field(default_factory=list)


@dataclass
class MessageDiff:
    key: MessageKey
    name: str  # Name in the second database
    renamed_from: Optional[str] = None
    changes: List[Change] = field(default_factory=list)
    signals_only_in_first: List[str] = field(default_factory=list)
    signals_only_in_second: List[str] = field(default_factory=list)
    changed_signals: List[SignalDiff] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.renamed_from
            or self.changes
            or self.signals_only_in_first
            or self.signals_only_in_second
            or self.changed_signals
        )


@dataclass
class DatabaseDiff:
    first: str = ''
    second: str = ''
    nodes_only_in_first: List[str] = field(default_factory=list)
    nodes_only_in_second: List[str] = field(default_factory=list)
    messages_only_in_first: List[Tuple[MessageKey, str]] = field(default_factory=list)
    messages_only_in_second: List[Tuple[MessageKey, str]] = field(default_factory=list)
    changed_messages: List[MessageDiff] = field(default_factory=list)
    unchanged_messages: int = 0

    @property
    def identical(self) -> bool:
        return not (
            self.nodes_only_in_first
            or self.nodes_only_in_second
            or self.messages_only_in_first
            or self.messages_only_in_second
            or self.changed_messages
        )

    def summary(self) -> str:
        if self.identical:
            return f'No differences ({self.unchanged_messages} messages compared)'
        changed_signals = sum(
            len(m.changed_signals) + len(m.signals_only_in_first) + len(m.signals_only_in_second)
            for m in self.changed_messages
        )
        return (
            f'{len(self.messages_only_in_first)} messages only in the first, '
            f'{len(self.messages_only_in_second)} only in the second, {len(self.changed_messages)} changed '
            f'({changed_signals} signal differences), {self.unchanged_messages} unchanged; '
            f'{len(self.nodes_only_in_first)} nodes only in the first, {len(self.nodes_only_in_second)} only in the '
            'second'
        )

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data['messages_only_in_first'] = [{'id': key_text(k), 'name': n} for k, n in self.messages_only_in_first]
        data['messages_only_in_second'] = [{'id': key_text(k), 'name': n} for k, n in self.messages_only_in_second]
        for item, diff in zip(data['changed_messages'], self.changed_messages, strict=True):
            item['key'] = key_text(diff.key)
        data['identical'] = self.identical
        data['summary'] = self.summary()
        return data


# Comparing


def _normal(value: Any) -> Any:
    """A value comparable across formats: floats rounded to 12 significant digits, value tables as {int: str}."""
    if isinstance(value, float):
        if math.isnan(value):
            return None
        return float(f'{value:.12g}')
    if isinstance(value, dict):
        return {int(k): str(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return sorted(str(v) for v in value)
    return value


def _changes(first: Dict[str, Any], second: Dict[str, Any]) -> List[Change]:
    return [Change(name, first[name], second[name]) for name in first if _normal(first[name]) != _normal(second[name])]


def _comment(item: Any) -> Optional[str]:
    comment = getattr(item, 'comment', None)
    return comment.strip() if isinstance(comment, str) and comment.strip() else None


def signal_properties(signal: Signal, comments: bool = False) -> Dict[str, Any]:
    properties = {
        'start bit': signal.start,
        'length': signal.length,
        'byte order': signal.byte_order,
        'signed': bool(signal.is_signed),
        'float': bool(signal.is_float),
        'factor': signal.scale,
        'offset': signal.offset,
        'minimum': signal.minimum,
        'maximum': signal.maximum,
        'unit': signal.unit or '',
        'initial': getattr(signal, 'raw_initial', getattr(signal, 'initial', None)),
        'multiplexer': bool(signal.is_multiplexer),
        'multiplexer values': list(signal.multiplexer_ids or []),
        'multiplexed by': signal.multiplexer_signal,
        'value table': dict(signal.choices or {}),
    }
    if comments:
        properties['comment'] = _comment(signal)
    return properties


def message_properties(message: Message, comments: bool = False) -> Dict[str, Any]:
    properties = {
        'length': message.length,
        'CAN FD': bool(message.is_fd),
        'cycle time': message.cycle_time,
        'senders': list(message.senders or []),
    }
    if comments:
        properties['comment'] = _comment(message)
    return properties


def _layout(signal: Signal) -> Tuple[int, int, str]:
    return signal.start, signal.length, signal.byte_order


def compare_messages(first: Message, second: Message, comments: bool = False) -> MessageDiff:
    diff = MessageDiff(message_key(second), second.name)
    if first.name != second.name:
        diff.renamed_from = first.name
    diff.changes = _changes(message_properties(first, comments), message_properties(second, comments))

    first_signals = {s.name: s for s in first.signals}
    second_signals = {s.name: s for s in second.signals}
    only_first = [name for name in first_signals if name not in second_signals]
    only_second = [name for name in second_signals if name not in first_signals]
    # A signal renamed in place: the same bits, nothing else of that layout left unpaired on either side
    renamed: Dict[str, str] = {}
    for name in list(only_first):
        layout = _layout(first_signals[name])
        candidates = [other for other in only_second if _layout(second_signals[other]) == layout]
        rivals = [other for other in only_first if _layout(first_signals[other]) == layout]
        if len(candidates) == 1 and len(rivals) == 1:
            renamed[candidates[0]] = name
            only_first.remove(name)
            only_second.remove(candidates[0])
    diff.signals_only_in_first = only_first
    diff.signals_only_in_second = only_second

    for name, signal in second_signals.items():
        old_name = renamed.get(name, name)
        if old_name not in first_signals or name in only_second:
            continue
        changes = _changes(signal_properties(first_signals[old_name], comments), signal_properties(signal, comments))
        if changes or old_name != name:
            diff.changed_signals.append(SignalDiff(name, old_name if old_name != name else None, changes))
    return diff


def compare_databases(
    first: Database, second: Database, comments: bool = False, first_name: str = '', second_name: str = ''
) -> DatabaseDiff:
    """The differences between two loaded databases, from the first to the second."""
    diff = DatabaseDiff(first_name, second_name)
    first_nodes = [node.name for node in first.nodes]
    second_nodes = [node.name for node in second.nodes]
    diff.nodes_only_in_first = [name for name in first_nodes if name not in second_nodes]
    diff.nodes_only_in_second = [name for name in second_nodes if name not in first_nodes]

    first_messages = {message_key(m): m for m in first.messages}
    second_messages = {message_key(m): m for m in second.messages}
    diff.messages_only_in_first = [(k, m.name) for k, m in sorted(first_messages.items()) if k not in second_messages]
    diff.messages_only_in_second = [(k, m.name) for k, m in sorted(second_messages.items()) if k not in first_messages]
    for key in sorted(set(first_messages) & set(second_messages)):
        message_diff = compare_messages(first_messages[key], second_messages[key], comments)
        if message_diff.is_empty:
            diff.unchanged_messages += 1
        else:
            diff.changed_messages.append(message_diff)
    return diff


def compare_database_files(
    first: Union[str, Path], second: Union[str, Path], comments: bool = False, bus: Optional[str] = None
) -> Tuple[DatabaseDiff, List[str]]:
    """Load and compare two database files (any supported format). Returns the differences and load warnings."""
    warnings: List[str] = []
    databases = []
    for path in (first, second):
        database, loaded_warnings = load_database(path)
        if bus:
            select_bus(database, bus)
        warnings += [f'{Path(path).name}: {w}' for w in loaded_warnings]
        databases.append(database)
    diff = compare_databases(*databases, comments=comments, first_name=str(first), second_name=str(second))
    return diff, warnings


# Reports


def _value_text(value: Any) -> str:
    value = _normal(value)
    if value is None or value == '' or value == [] or value == {}:
        return '(none)'
    if isinstance(value, dict):
        return '{' + ', '.join(f'{k}: {v!r}' for k, v in sorted(value.items())) + '}'
    if isinstance(value, list):
        return ', '.join(value)
    return str(value)


def format_text(diff: DatabaseDiff, markdown: bool = False) -> str:
    """A readable report; with `markdown` as headings and lists for a review or pull request."""
    lines: List[str] = []

    def heading(text: str) -> None:
        lines.append(f'## {text}' if markdown else f'{text}:')

    def item(text: str, level: int = 0) -> None:
        lines.append(('  ' * level) + ('- ' if markdown else '  ') + text)

    if markdown:
        lines.append(f'# Database comparison: `{diff.first}` → `{diff.second}`' if diff.first else '# Comparison')
    else:
        lines.append(f'First:  {diff.first}\nSecond: {diff.second}' if diff.first else 'Comparison')
    lines.append(diff.summary())
    sections = (
        ('Nodes only in the first', [n for n in diff.nodes_only_in_first]),
        ('Nodes only in the second', [n for n in diff.nodes_only_in_second]),
        ('Messages only in the first', [f'{n} ({key_text(k)})' for k, n in diff.messages_only_in_first]),
        ('Messages only in the second', [f'{n} ({key_text(k)})' for k, n in diff.messages_only_in_second]),
    )
    for title, entries in sections:
        if entries:
            lines.append('')
            heading(title)
            for entry in entries:
                item(entry)
    if diff.changed_messages:
        lines.append('')
        heading('Changed messages')
        for message in diff.changed_messages:
            title = f'{message.name} ({key_text(message.key)})'
            if message.renamed_from:
                title += f', renamed from {message.renamed_from}'
            item(title)
            for change in message.changes:
                item(change.text(), 1)
            for name in message.signals_only_in_first:
                item(f'signal {name}: only in the first', 1)
            for name in message.signals_only_in_second:
                item(f'signal {name}: only in the second', 1)
            for signal in message.changed_signals:
                label = f'signal {signal.name}'
                if signal.renamed_from:
                    label += f' (renamed from {signal.renamed_from})'
                if not signal.changes:
                    item(label, 1)
                for change in signal.changes:
                    item(f'{label}: {change.text()}', 1)
    return '\n'.join(lines) + '\n'


def format_json(diff: DatabaseDiff) -> str:
    return json.dumps(diff.to_dict(), indent=2, default=str)

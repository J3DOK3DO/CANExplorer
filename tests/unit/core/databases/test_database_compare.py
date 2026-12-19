"""Comparing signal databases (core/databases/compare.py and the can-db-compare command)."""

import json

import pytest

from can_explorer.core.databases.compare import compare_database_files, format_text
from can_explorer.core.databases.database_io import convert_database
from can_explorer.db_compare import main as compare_main


@pytest.fixture
def first(data_dir):
    return data_dir / 'example.dbc'


@pytest.fixture
def second(data_dir, tmp_path):
    """example.dbc with one change of every kind."""
    text = (data_dir / 'example.dbc').read_text(encoding='utf-8')
    replacements = [
        ('BU_: ECU', 'BU_: ECU Radar'),
        # Factor and unit changed
        (
            ' SG_ EngineSpeed : 0|16@1+ (0.25,0) [0|16383.75] "rpm"',
            ' SG_ EngineSpeed : 0|16@1+ (0.5,0) [0|32767.5] "1/min"',
        ),
        # Renamed in place
        (' SG_ CoolantTemp : 16|8@1+', ' SG_ EngineCoolantTemp : 16|8@1+'),
        # Value table changed
        (
            'VAL_ 256 GearPosition 0 "Neutral" 1 "First" 2 "Second" ;',
            'VAL_ 256 GearPosition 0 "N" 1 "First" 2 "Second" ;',
        ),
        # Message removed, two added (one CAN FD), a new signal in an existing message
        (
            'BO_ 2566844926 VehicleSpeed: 8 ECU\n SG_ WheelSpeed : 8|16@1+ (0.00390625,0) [0|250.996] "km/h" Vector__XXX\n',
            'BO_ 98 OBJECT_SLOT_00: 64 Radar\n SG_ LONG_DIST : 48|13@1+ (0.05,-204.8) [-204.8|204.75] "m" Vector__XXX\n\n'
            'BO_ 512 Extra: 2 ECU\n SG_ Flag : 0|1@1+ (1,0) [0|1] "" Vector__XXX\n',
        ),
        (
            ' SG_ GearPosition : 24|4@1+ (1,0) [0|15] "" Vector__XXX\n',
            ' SG_ GearPosition : 24|4@1+ (1,0) [0|15] "" Vector__XXX\n SG_ Torque : 32|16@1- (0.1,0) [-3276.8|3276.7] "Nm" Vector__XXX\n',
        ),
    ]
    for old, new in replacements:
        assert old in text, old
        text = text.replace(old, new)
    path = tmp_path / 'second.dbc'
    path.write_text(text, encoding='utf-8')
    return path


def test_identical(first):
    diff, warnings = compare_database_files(first, first)
    assert diff.identical and diff.unchanged_messages == 2 and not warnings
    assert diff.summary().startswith('No differences')


def test_every_kind_of_difference(first, second):
    diff, _ = compare_database_files(first, second)
    assert not diff.identical
    assert diff.nodes_only_in_second == ['Radar'] and diff.nodes_only_in_first == []
    assert [name for _, name in diff.messages_only_in_first] == ['VehicleSpeed']
    assert [name for _, name in diff.messages_only_in_second] == ['OBJECT_SLOT_00', 'Extra']
    (engine,) = diff.changed_messages
    assert engine.name == 'EngineData' and engine.signals_only_in_second == ['Torque']
    assert engine.signals_only_in_first == []
    changes = {s.name: {c.name: (c.first, c.second) for c in s.changes} for s in engine.changed_signals}
    assert changes['EngineSpeed']['factor'] == (0.25, 0.5) and changes['EngineSpeed']['unit'] == ('rpm', '1/min')
    assert changes['GearPosition']['value table'][1][0] == 'N'
    renamed = [s for s in engine.changed_signals if s.renamed_from]
    assert [(s.name, s.renamed_from, s.changes) for s in renamed] == [('EngineCoolantTemp', 'CoolantTemp', [])]


def test_text_and_markdown_reports(first, second):
    diff, _ = compare_database_files(first, second)
    text = format_text(diff)
    assert 'Messages only in the first:' in text and 'VehicleSpeed (0x18FEF1FE)' in text
    assert 'signal EngineSpeed: factor: 0.25 -> 0.5' in text
    assert 'signal EngineCoolantTemp (renamed from CoolantTemp)' in text
    markdown = format_text(diff, markdown=True)
    assert markdown.startswith('# Database comparison') and '## Changed messages' in markdown


def test_across_formats(first, tmp_path):
    """The same database as DBC and KCD compares equal in what both formats hold."""
    kcd = tmp_path / 'example.kcd'
    convert_database(first, kcd)
    diff, _ = compare_database_files(first, kcd)
    assert not diff.messages_only_in_first and not diff.messages_only_in_second


def test_comments_compared_only_when_asked(first, tmp_path):
    text = first.read_text(encoding='utf-8') + '\nCM_ BO_ 256 "Engine message";\n'
    commented = tmp_path / 'commented.dbc'
    commented.write_text(text, encoding='utf-8')
    assert compare_database_files(first, commented)[0].identical
    diff, _ = compare_database_files(first, commented, comments=True)
    assert [c.name for c in diff.changed_messages[0].changes] == ['comment']


def test_command(first, second, tmp_path, capsys):
    assert compare_main([str(first), str(first)]) == 0
    assert compare_main([str(first), str(second)]) == 1
    assert 'EngineSpeed' in capsys.readouterr().out
    report = tmp_path / 'report.json'
    assert compare_main([str(first), str(second), '--format', 'json', '--output', str(report)]) == 1
    data = json.loads(report.read_text(encoding='utf-8'))
    assert data['identical'] is False and data['messages_only_in_first'][0]['id'] == '0x18FEF1FE'
    assert compare_main([str(first), str(tmp_path / 'missing.dbc')]) == 2
    assert compare_main([str(first), str(tmp_path / 'notes.txt')]) == 2

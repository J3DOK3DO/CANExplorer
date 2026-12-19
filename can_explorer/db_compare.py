"""Command line comparison of two signal databases (SavvyCAN's DBC comparator, as a command).

Usage: can-db-compare FIRST SECOND [--format text|markdown|json] [--comments] [--bus NAME] [--output FILE]

Any format CANExplorer reads can be compared (.dbc, .dbf, .kcd, .sym, .arxml and plugin formats), also across
formats. The exit code is 0 when the databases are equal, 1 when they differ and 2 on an error, like diff.
"""

import argparse
import sys
from pathlib import Path

from can_explorer.core.databases.compare import compare_database_files, format_json, format_text
from can_explorer.core.databases.database_io import READ_SUFFIXES, DatabaseFormatError
from can_explorer.core.databases.dbf import DbfError


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog='can-db-compare',
        description='Compare two CAN signal databases: nodes, messages and signals added, removed, renamed or changed.',
        epilog=f'Formats: {", ".join(READ_SUFFIXES)}. Exit code 0: equal, 1: different, 2: error.',
    )
    parser.add_argument('first', help='database to compare from (e.g. the older version)')
    parser.add_argument('second', help='database to compare to')
    parser.add_argument('--format', choices=['text', 'markdown', 'json'], default='text', help='report format')
    parser.add_argument('--comments', action='store_true', help='also compare message and signal comments')
    parser.add_argument('--bus', help='compare only this bus of databases describing several (ARXML, KCD)')
    parser.add_argument('--output', help='write the report to this file instead of the terminal')
    args = parser.parse_args(argv)
    try:
        diff, warnings = compare_database_files(args.first, args.second, comments=args.comments, bus=args.bus)
    except (OSError, DatabaseFormatError, DbfError) as e:
        print(f'error: {e}', file=sys.stderr)
        return 2
    except Exception as e:  # cantools raises various parser errors
        print(f'error: could not compare {args.first} and {args.second}: {e}', file=sys.stderr)
        return 2
    for warning in warnings:
        print(f'warning: {warning}', file=sys.stderr)
    report = format_json(diff) + '\n' if args.format == 'json' else format_text(diff, args.format == 'markdown')
    if args.output:
        Path(args.output).write_text(report, encoding='utf-8')
        print(diff.summary())
    else:
        sys.stdout.write(report)
    return 0 if diff.identical else 1


if __name__ == '__main__':
    sys.exit(main())

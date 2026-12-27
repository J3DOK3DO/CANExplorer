"""The vehicle-profile wiring of the diagnostics controller (gui/diagnostics.py)."""

import types

import pytest

from can_explorer.core.diagnostics import vehicle_profile
from can_explorer.core.diagnostics.uds_dtc import DtcRecord
from can_explorer.gui.diagnostics import DiagnosticsController

P0A7F_00 = 0x0A7F00  # J2012 'P0A7F-00'


@pytest.fixture(autouse=True)
def _reset_active_profile():
    """Keep the global overlay from leaking into other GUI tests."""
    vehicle_profile.set_active_profile(None)
    yield
    vehicle_profile.set_active_profile(None)


@pytest.fixture
def controller(qapp):
    connection = types.SimpleNamespace(is_lin=False, fd=False, can_transmit=True, session=None)
    return DiagnosticsController(connection)


def test_profiles_list_has_generic_first_then_builtins(controller):
    ids = [entry['id'] for entry in controller.profiles]
    assert ids[0] == '' and 'honda_accord_11g' in ids


def test_set_profile_overlays_labels_and_ecus(controller):
    assert controller.profile == ''
    assert controller.set_profile('honda_accord_11g') == ''
    assert controller.profile == 'honda_accord_11g'

    # Profile ECUs are exposed, with the ECM at the standard OBD address
    ecus = {row['name']: row for row in controller.profile_ecus}
    assert 'ECM' in ecus and ecus['ECM']['request'] == '7E0' and ecus['ECM']['response'] == '7E8'

    # Known DIDs still resolve the standard VIN identifier
    assert any(row['did'] == 'F190' and row['name'] == 'VIN' for row in controller.known_dids)


def test_set_profile_unknown_returns_error_and_stays_generic(controller):
    assert controller.set_profile('no_such_vehicle') != ''
    assert controller.profile == ''


def test_apply_profile_ecu_sets_addressing(controller):
    controller.set_profile('honda_accord_11g')
    assert controller.apply_profile_ecu('ECM') == ''
    assert controller.addressing_text == 'request 0x7E0, response 0x7E8'
    assert 'No ECU' in controller.apply_profile_ecu('NOPE')


def test_apply_profile_ecu_without_profile_errors(controller):
    assert 'No vehicle profile' in controller.apply_profile_ecu('ECM')


def test_dtc_rows_carry_the_profile_description(controller):
    row = controller._dtc_row(DtcRecord(P0A7F_00, 0x08))
    assert row['description'] == ''  # generic: no description

    controller.set_profile('honda_accord_11g')
    row = controller._dtc_row(DtcRecord(P0A7F_00, 0x08))
    assert 'Hybrid Battery' in row['description']


def test_clearing_profile_restores_generic(controller):
    controller.set_profile('honda_accord_11g')
    assert controller.profile_ecus
    assert controller.set_profile('') == ''
    assert controller.profile == '' and controller.profile_ecus == []

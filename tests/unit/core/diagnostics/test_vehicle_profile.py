import json

import pytest

from can_explorer.core.diagnostics import vehicle_profile
from can_explorer.core.diagnostics.uds import Dtc, did_name, dtc_description
from can_explorer.core.diagnostics.vehicle_profile import (
    EcuEntry,
    ProfileError,
    VehicleProfile,
    available_profiles,
    isotp_client_for,
    load_builtin,
    load_profile,
    set_active_profile,
)

# A 24-bit DTC whose J2012 notation is 'P0A7F-00' (base 'P0A7F'); see uds.format_dtc.
P0A7F_00 = 0x0A7F00


@pytest.fixture(autouse=True)
def _reset_active_profile():
    """Every test starts and ends with no profile overlaid, so uds.did_name/dtc_description stay generic."""
    set_active_profile(None)
    yield
    set_active_profile(None)


def test_parse_numbers_accepts_ints_and_hex_strings():
    profile = VehicleProfile.from_dict(
        {'ecus': {'ECM': {'request': '0x7E0', 'response': 2024}}, 'data_identifiers': {'0xF190': 'VIN'}}
    )
    assert profile.ecus['ECM'].request == 0x7E0
    assert profile.ecus['ECM'].response == 2024
    assert profile.data_identifiers[0xF190] == 'VIN'


def test_bad_number_and_missing_field_raise_profile_error():
    with pytest.raises(ProfileError):
        VehicleProfile.from_dict({'ecus': {'ECM': {'request': 'nope', 'response': '0x7E8'}}})
    with pytest.raises(ProfileError):
        VehicleProfile.from_dict({'ecus': {'ECM': {'response': '0x7E8'}}})  # no request
    with pytest.raises(ProfileError):
        VehicleProfile.from_dict({'data_identifiers': {'0xF190': 'VIN', 'true': 'x'}})


def test_unknown_top_level_keys_are_kept_in_extra():
    profile = VehicleProfile.from_dict({'name': 'x', 'future_key': {'a': 1}})
    assert profile.extra == {'future_key': {'a': 1}}


def test_dtc_description_prefers_full_code_over_base():
    profile = VehicleProfile.from_dict({'dtc_descriptions': {'P0A7F': 'base text', 'P0A7F-00': 'exact text'}})
    assert profile.dtc_description(P0A7F_00) == 'exact text'
    # A different failure type falls back to the base entry
    assert profile.dtc_description(P0A7F_00 + 0x01) == 'base text'


def test_builtin_honda_accord_11g_is_public_and_well_formed():
    assert 'honda_accord_11g' in available_profiles()
    profile = load_builtin('honda_accord_11g')
    assert profile.make == 'Honda' and profile.generation == '11G'
    ecm = profile.ecu('ECM')
    assert ecm.request == 0x7E0 and ecm.response == 0x7E8 and ecm.functional == 0x7DF
    assert profile.data_identifiers[0xF190] == 'VIN'
    # Generic SAE J2012 hybrid code, matched by its base
    assert 'Hybrid Battery' in profile.dtc_description(P0A7F_00)
    # No Honda-proprietary tables were shipped
    assert profile.routines == {} and profile.sessions == {}


def test_load_builtin_unknown_name_raises():
    with pytest.raises(ProfileError):
        load_builtin('no_such_vehicle')


def test_load_profile_bad_json_raises(tmp_path):
    path = tmp_path / 'broken.json'
    path.write_text('{ not json', encoding='utf-8')
    with pytest.raises(ProfileError):
        load_profile(path)


def test_set_active_profile_overlays_and_clears_uds_lookups():
    profile = VehicleProfile.from_dict(
        {'data_identifiers': {'0x1234': 'Custom measurement'}, 'dtc_descriptions': {'P0A7F': 'hybrid fault'}}
    )
    # Generic behaviour before activation
    assert did_name(0x1234) == 'DID 0x1234'
    assert dtc_description(P0A7F_00) == ''
    assert Dtc(P0A7F_00, 0).description == ''

    set_active_profile(profile)
    assert did_name(0x1234) == 'Custom measurement'
    assert did_name(0xF190) == 'VIN'  # falls through to the generic table
    assert dtc_description(P0A7F_00) == 'hybrid fault'
    assert Dtc(P0A7F_00, 0).description == 'hybrid fault'

    set_active_profile(None)
    assert did_name(0x1234) == 'DID 0x1234'
    assert dtc_description(P0A7F_00) == ''


def test_isotp_client_for_addresses_the_ecu():
    ecu = EcuEntry(name='RADAR', request=0x18DA10F1, response=0x18DAF110, extended=True)
    client = isotp_client_for(object(), ecu, fd=True, listen=False)
    assert client.tx_id == 0x18DA10F1 and client.rx_id == 0x18DAF110
    assert client.extended is True and client.fd is True


def test_builtin_profile_file_is_valid_json_with_source_note():
    path = vehicle_profile.PROFILES_DIR / 'honda_accord_11g.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    assert 'source' in data and 'J2012' in data['source']

"""Vehicle diagnostic profiles: a data file that names a vehicle's ECUs, their diagnostic addresses, and the
data identifiers, DTCs, routines and sessions that are specific to it, overlaid on the generic ISO 14229 tables of
uds.py.

The UDS client (uds.py) knows the standard: the ISO 14229 negative-response codes, the annex-C data identifiers,
the J2012 DTC notation. It does not know that on one car DID 0x? is a particular measurement, or that ECU address
0x18DA?? is the radar. That knowledge is per vehicle, so it lives here as a loadable profile instead of being
hardcoded, and a profile the user grows from their own captures is just another file.

A profile is JSON (the format of the other resource tables, e.g. resources/protocols/isobus_ddis.json):

    {
      "name": "...", "make": "...", "model": "...", "generation": "...", "years": "...",
      "description": "...", "source": "...",
      "buses":   [{"name": "F-CAN", "speed": "500k", "notes": "..."}],
      "ecus":    {"ECM": {"request": "0x7E0", "response": "0x7E8", "extended": false, "bus": "F-CAN",
                          "functional": "0x7DF", "notes": "..."}},
      "data_identifiers": {"0xF190": "VIN"},
      "dtc_descriptions": {"P0A7F": "Hybrid battery pack deterioration"},
      "routines":  {"0x0203": "..."},
      "sessions":  {"0x60": "..."}
    }

Numbers may be given as "0x.." strings or plain integers. DTC keys are J2012 codes: the base code ("P0A7F") matches
any failure type, a full code with a dash ("P0A7F-68") only that one. Unknown top-level keys are kept in `extra` so
a newer profile round-trips through an older build.

`set_active_profile(profile)` overlays it on uds.py's `did_name`, the new `uds.dtc_description`, and `Dtc.description`,
so every view and decoder that already calls those picks the profile up. Nothing here changes vehicle state: a
profile only labels what is observed and tells a scan which addresses to try.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from can_explorer.core.diagnostics.uds import format_dtc, set_did_resolver, set_dtc_describer

PROFILES_DIR = Path(__file__).resolve().parents[2] / 'resources' / 'vehicle_profiles'


class ProfileError(Exception):
    """A profile file is missing, is not valid JSON, or has a field that cannot be read."""


def _parse_int(value, what: str) -> int:
    """An address or identifier, given as an int or a '0x..'/decimal string."""
    if isinstance(value, bool):  # bool is an int subclass; a true/false here is a mistake
        raise ProfileError(f'{what}: expected a number, got {value!r}')
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError as e:
            raise ProfileError(f'{what}: {value!r} is not a number') from e
    raise ProfileError(f'{what}: expected a number or a "0x.." string, got {value!r}')


@dataclass(frozen=True)
class EcuEntry:
    """One ECU's diagnostic addressing. `request`/`response` are the ISO-TP identifiers; `extended` is True for
    29-bit addressing. `functional` is the functional request id that also reaches it, if any."""

    name: str
    request: int
    response: int
    extended: bool = False
    functional: Optional[int] = None
    bus: str = ''
    notes: str = ''

    @classmethod
    def from_json(cls, name: str, data: dict) -> 'EcuEntry':
        if not isinstance(data, dict):
            raise ProfileError(f'ECU {name!r}: expected an object, got {type(data).__name__}')
        try:
            request = _parse_int(data['request'], f'ECU {name!r} request')
            response = _parse_int(data['response'], f'ECU {name!r} response')
        except KeyError as e:
            raise ProfileError(f'ECU {name!r}: missing {e.args[0]!r}') from e
        functional = data.get('functional')
        return cls(
            name=name,
            request=request,
            response=response,
            extended=bool(data.get('extended', False)),
            functional=None if functional is None else _parse_int(functional, f'ECU {name!r} functional'),
            bus=str(data.get('bus', '')),
            notes=str(data.get('notes', '')),
        )


@dataclass(frozen=True)
class BusEntry:
    name: str
    speed: str = ''
    notes: str = ''


@dataclass
class VehicleProfile:
    """A vehicle's diagnostic profile. `data_identifiers` and `dtc_descriptions` overlay (and may override) the
    generic tables; `ecus` and `buses` describe where to find things; `extra` keeps unknown top-level keys."""

    name: str = ''
    make: str = ''
    model: str = ''
    generation: str = ''
    years: str = ''
    description: str = ''
    source: str = ''
    buses: List[BusEntry] = field(default_factory=list)
    ecus: Dict[str, EcuEntry] = field(default_factory=dict)
    data_identifiers: Dict[int, str] = field(default_factory=dict)
    dtc_descriptions: Dict[str, str] = field(default_factory=dict)
    routines: Dict[int, str] = field(default_factory=dict)
    sessions: Dict[int, str] = field(default_factory=dict)
    extra: Dict[str, object] = field(default_factory=dict)

    # --- lookups used by the uds.py overlay ---

    def did_name(self, did: int) -> Optional[str]:
        return self.data_identifiers.get(did)

    def dtc_description(self, code: int) -> Optional[str]:
        """The profile's text for a 24-bit DTC: a full 'P0A7F-68' entry wins over the base 'P0A7F'."""
        full = format_dtc(code)
        base = full.split('-', 1)[0]
        return self.dtc_descriptions.get(full) or self.dtc_descriptions.get(base)

    def ecu(self, name: str) -> Optional[EcuEntry]:
        return self.ecus.get(name)

    @classmethod
    def from_dict(cls, data: dict) -> 'VehicleProfile':
        if not isinstance(data, dict):
            raise ProfileError(f'profile: expected an object, got {type(data).__name__}')
        known = {
            'name', 'make', 'model', 'generation', 'years', 'description', 'source',
            'buses', 'ecus', 'data_identifiers', 'dtc_descriptions', 'routines', 'sessions',
        }  # fmt: skip

        buses = [
            BusEntry(name=str(b.get('name', '')), speed=str(b.get('speed', '')), notes=str(b.get('notes', '')))
            for b in data.get('buses', [])
        ]
        ecus = {name: EcuEntry.from_json(name, entry) for name, entry in data.get('ecus', {}).items()}
        dids = {
            _parse_int(did, 'data identifier'): str(label) for did, label in data.get('data_identifiers', {}).items()
        }
        dtcs = {str(code).upper(): str(text) for code, text in data.get('dtc_descriptions', {}).items()}
        routines = {_parse_int(rid, 'routine'): str(label) for rid, label in data.get('routines', {}).items()}
        sessions = {_parse_int(sid, 'session'): str(label) for sid, label in data.get('sessions', {}).items()}
        return cls(
            name=str(data.get('name', '')),
            make=str(data.get('make', '')),
            model=str(data.get('model', '')),
            generation=str(data.get('generation', '')),
            years=str(data.get('years', '')),
            description=str(data.get('description', '')),
            source=str(data.get('source', '')),
            buses=buses,
            ecus=ecus,
            data_identifiers=dids,
            dtc_descriptions=dtcs,
            routines=routines,
            sessions=sessions,
            extra={key: value for key, value in data.items() if key not in known},
        )


def load_profile(path) -> VehicleProfile:
    """Read a profile from a JSON file."""
    path = Path(path)
    try:
        text = path.read_text(encoding='utf-8')
    except OSError as e:
        raise ProfileError(f'cannot read {path}: {e}') from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ProfileError(f'{path} is not valid JSON: {e}') from e
    return VehicleProfile.from_dict(data)


def available_profiles() -> List[str]:
    """The names (file stems) of the built-in profiles under resources/vehicle_profiles."""
    if not PROFILES_DIR.is_dir():
        return []
    return sorted(p.stem for p in PROFILES_DIR.glob('*.json'))


def load_builtin(name: str) -> VehicleProfile:
    """Load a built-in profile by its file stem, e.g. 'honda_accord_11g'."""
    path = PROFILES_DIR / f'{name}.json'
    if not path.is_file():
        raise ProfileError(f'no built-in profile {name!r} (have: {", ".join(available_profiles()) or "none"})')
    return load_profile(path)


# --- addressing a profile ECU (for uds_scan / the diagnostics view) ---


def isotp_client_for(session, ecu: EcuEntry, *, fd: bool = False, **kwargs):
    """An IsoTpClient addressed at `ecu`. `fd` for CAN-FD segments; `kwargs` pass through (padding, timeout, ...)."""
    from can_explorer.core.diagnostics.isotp_client import IsoTpClient

    return IsoTpClient(session, ecu.request, ecu.response, extended=ecu.extended, fd=fd, **kwargs)


def uds_client_for(session, ecu: EcuEntry, *, fd: bool = False, timeout: Optional[float] = None, **kwargs):
    """A UdsClient talking to `ecu` over ISO-TP. Read services need nothing more; this does not change ECU state."""
    from can_explorer.core.diagnostics.uds import UdsClient

    transport = isotp_client_for(session, ecu, fd=fd, **kwargs)
    return UdsClient(transport) if timeout is None else UdsClient(transport, timeout=timeout)


# --- the active profile: overlaid on uds.py's generic lookups ---

_active: Optional[VehicleProfile] = None


def active_profile() -> Optional[VehicleProfile]:
    return _active


def set_active_profile(profile: Optional[VehicleProfile]) -> None:
    """Make `profile` the one that uds.did_name, uds.dtc_description and Dtc.description consult. None clears it and
    restores the generic behaviour."""
    global _active
    _active = profile
    if profile is None:
        set_did_resolver(None)
        set_dtc_describer(None)
    else:
        set_did_resolver(profile.did_name)
        set_dtc_describer(profile.dtc_description)

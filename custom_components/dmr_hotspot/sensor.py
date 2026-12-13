"""Last-heard sensors with per-timeslot and POCSAG views."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .model import CALL_FIELDS

FIELD_NAMES = {
    "callsign": "Callsign", "name": "Name", "country": "Country", "mode": "Mode",
    "network": "Network", "talkgroup": "Talkgroup", "source": "Source",
    "timestamp": "Timestamp", "duration": "Duration", "loss": "Loss", "ber": "BER",
}


async def async_setup_entry(hass, entry, async_add_entities):
    """Create distinct entities under each hotspot device."""
    specs = [
        ("status", "Status", lambda data: "Connected", None),
        ("temperature", "Temperature", lambda data: data.temperature, None),
        ("entry_count", "Entry count", lambda data: data.count, None),
        ("last_heard", "Last heard", lambda data: data.latest.callsign if data.latest else None,
         lambda data: data.latest),
        ("pocsag_last_heard", "POCSAG Last heard",
         lambda data: data.pocsag.callsign if data.pocsag else None, lambda data: data.pocsag),
    ]
    for field in CALL_FIELDS:
        specs.append((
            field, FIELD_NAMES[field],
            lambda data, field=field: data.latest.fields[field] if data.latest else None,
            None,
        ))
    for slot in (1, 2):
        for state, label in (("current", "Current"), ("last", "Last")):
            def slot_call(data, slot=slot, state=state):
                return getattr(data, state)[slot - 1]

            specs.append((
                f"ts{slot}_{state}_caller", f"TS{slot} {label} Caller",
                lambda data, get=slot_call: get(data).callsign if get(data) else None,
                slot_call,
            ))
            for key, name in (("talkgroup_id", "Talkgroup ID"), ("talkgroup_name", "Talkgroup Name")):
                specs.append((
                    f"ts{slot}_{state}_{key}", f"TS{slot} {label} {name}",
                    lambda data, get=slot_call, attr=key: getattr(get(data), attr, None),
                    None,
                ))
    async_add_entities(HotspotSensor(entry, *spec) for spec in specs)


class HotspotSensor(CoordinatorEntity, SensorEntity):
    """Represent one aspect of a WPSD API snapshot."""

    _attr_has_entity_name = True

    def __init__(self, entry, key, name, value_fn, call_fn):
        super().__init__(entry.runtime_data)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = name
        self._key = key
        self._value_fn = value_fn
        self._call_fn = call_fn
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title, manufacturer="WPSD",
            model="MMDVM Hotspot", configuration_url=str(self.coordinator.client.url),
        )
        if key == "temperature":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def native_value(self):
        """Return the state shown in Home Assistant."""
        return self._value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self):
        """Expose metadata for the selected caller."""
        if self._key == "status":
            return {
                "activity_update": self.coordinator.data.activity_update,
                "talkgroup_lookup": self.coordinator.data.talkgroup_lookup,
                "talkgroup_unresolved_ids": list(self.coordinator.data.talkgroup_unresolved_ids),
            }
        if self._call_fn is not None and (call := self._call_fn(self.coordinator.data)):
            return call.attributes()
        return None


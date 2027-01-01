"""Create scheduled Life360 events from Home Assistant."""

from typing import Any, cast
from uuid import uuid4

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SERVICE_CREATE_CIRCLE_EVENT
from .coordinator import L360ConfigEntry

_NON_EMPTY_TEXT = vol.All(cv.string, str.strip, vol.Length(min=1))
_CREATE_EVENT_SCHEMA = vol.Schema(
    {
        vol.Required("circle"): _NON_EMPTY_TEXT,
        vol.Required("title"): _NON_EMPTY_TEXT,
        vol.Required("start"): cv.datetime,
        vol.Optional("end"): cv.datetime,
        vol.Optional("description"): cv.string,
        vol.Optional("location_name"): _NON_EMPTY_TEXT,
        vol.Optional("location"): vol.Schema(
            {
                vol.Required("latitude"): cv.latitude,
                vol.Required("longitude"): cv.longitude,
            }
        ),
    }
)


@callback
def async_register_circle_event_action(hass: HomeAssistant) -> None:
    """Register the create circle event action."""

    async def create_circle_event(call: ServiceCall) -> None:
        """Create an event in a configured Life360 circle."""
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="circle_event_not_loaded"
            )
        entry = cast(L360ConfigEntry, entries[0])

        timezone = hass.config.time_zone
        tzinfo = dt_util.get_time_zone(timezone) or dt_util.DEFAULT_TIME_ZONE
        start = call.data["start"]
        if start.tzinfo is None:
            start = start.replace(tzinfo=tzinfo)
        start = dt_util.as_utc(start)

        event: dict[str, Any] = {
            "id": str(uuid4()),
            "title": call.data["title"],
            "startTime": start.isoformat().replace("+00:00", "Z"),
            "timezone": timezone,
        }
        if (end := call.data.get("end")) is not None:
            if end.tzinfo is None:
                end = end.replace(tzinfo=tzinfo)
            end = dt_util.as_utc(end)
            if end <= start:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="circle_event_invalid_time_range",
                )
            event["endTime"] = end.isoformat().replace("+00:00", "Z")
        if "description" in call.data:
            event["description"] = call.data["description"]

        location = call.data.get("location")
        location_name = call.data.get("location_name")
        if (location is None) != (location_name is None):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="circle_event_location_incomplete",
            )
        if location is not None:
            event["location"] = {**location, "label": location_name}

        await entry.runtime_data.coordinator.async_create_circle_event(
            call.data["circle"], event
        )

    hass.services.async_register(
        DOMAIN, SERVICE_CREATE_CIRCLE_EVENT, create_circle_event, _CREATE_EVENT_SCHEMA
    )

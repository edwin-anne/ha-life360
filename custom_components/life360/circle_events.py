"""Create scheduled Life360 events from Home Assistant."""

from datetime import datetime, tzinfo
from typing import Any, cast
from uuid import UUID, uuid4

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SERVICE_CREATE_CIRCLE_EVENT
from .coordinator import L360ConfigEntry

_NON_EMPTY_TEXT = vol.All(cv.string, str.strip, vol.Length(min=1))
_ADVANCED_SCHEMA = vol.Schema(
    {
        vol.Optional("id"): vol.All(_NON_EMPTY_TEXT, vol.Coerce(UUID)),
        vol.Optional("timezone"): cv.time_zone,
        vol.Optional("classification"): vol.In(("PUBLIC", "PRIVATE", "CONFIDENTIAL")),
        vol.Optional("transp"): vol.In(("OPAQUE", "TRANSPARENT")),
        vol.Optional("activeWindowLead"): cv.positive_time_period,
        vol.Optional("visibility"): vol.Schema(
            {
                vol.Required("scope"): vol.In(
                    ("CIRCLE", "CREATOR_ONLY", "SELECTED_MEMBERS")
                ),
                vol.Optional("memberIds"): [_NON_EMPTY_TEXT],
            }
        ),
        vol.Optional("links"): [cv.url],
        vol.Optional("recurrence"): vol.Schema(
            {
                vol.Optional("rrule"): _NON_EMPTY_TEXT,
                vol.Optional("rdate"): [_NON_EMPTY_TEXT],
                vol.Optional("exdate"): [_NON_EMPTY_TEXT],
            }
        ),
        vol.Optional("locationShared"): cv.boolean,
        vol.Optional("shareWindowStart"): cv.datetime,
        vol.Optional("shareWindowEnd"): cv.datetime,
    }
)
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
                vol.Optional("radius"): cv.positive_float,
            }
        ),
        vol.Optional("invite_mode"): vol.In(("everyone", "only_me", "selected")),
        vol.Optional("invitees"): [_NON_EMPTY_TEXT],
        vol.Optional("advanced"): _ADVANCED_SCHEMA,
    }
)


def _as_utc(value: datetime, timezone: tzinfo) -> datetime:
    """Interpret a datetime with no offset in the event time zone."""
    return dt_util.as_utc(
        value if value.tzinfo is not None else value.replace(tzinfo=timezone)
    )


def _format_utc(value: datetime) -> str:
    """Serialize a UTC instant for Life360."""
    return value.isoformat().replace("+00:00", "Z")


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

        advanced = dict(call.data.get("advanced", {}))
        timezone = advanced.pop("timezone", hass.config.time_zone)
        tzinfo = dt_util.get_time_zone(timezone) or dt_util.DEFAULT_TIME_ZONE
        start = _as_utc(call.data["start"], tzinfo)

        event: dict[str, Any] = {
            "id": str(advanced.pop("id", None) or uuid4()),
            "title": call.data["title"],
            "startTime": _format_utc(start),
            "timezone": timezone,
        }
        if (end := call.data.get("end")) is not None:
            end = _as_utc(end, tzinfo)
            if end <= start:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="circle_event_invalid_time_range",
                )
            event["endTime"] = _format_utc(end)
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

        invitees = call.data.get("invitees")
        invite_mode = call.data.get(
            "invite_mode", "selected" if invitees else "everyone"
        )
        if (invite_mode == "selected") != bool(invitees):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="circle_event_invite_mode"
            )
        if invite_mode != "everyone":
            event["invitees"] = invitees or []

        if (lead := advanced.get("activeWindowLead")) is not None:
            seconds = f"{lead.total_seconds():f}".rstrip("0").rstrip(".")
            advanced["activeWindowLead"] = f"PT{seconds}S"
        share_start = advanced.get("shareWindowStart")
        share_end = advanced.get("shareWindowEnd")
        if (share_start is not None or share_end is not None) and not advanced.get(
            "locationShared"
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="circle_event_share_disabled",
            )
        if share_start is not None:
            share_start = _as_utc(share_start, tzinfo)
            advanced["shareWindowStart"] = _format_utc(share_start)
        if share_end is not None:
            share_end = _as_utc(share_end, tzinfo)
            advanced["shareWindowEnd"] = _format_utc(share_end)
        if (
            share_start is not None
            and share_end is not None
            and share_end <= share_start
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="circle_event_share_time_range",
            )

        await entry.runtime_data.coordinator.async_create_circle_event(
            call.data["circle"], event | advanced
        )

    hass.services.async_register(
        DOMAIN, SERVICE_CREATE_CIRCLE_EVENT, create_circle_event, _CREATE_EVENT_SCHEMA
    )

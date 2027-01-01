"""Test creating Life360 circle events from a Home Assistant action."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

from aiohttp import ClientConnectionError
from custom_components.life360.circle_events import async_register_circle_event_action
from custom_components.life360.coordinator import CirclesMembersDataUpdateCoordinator
from custom_components.life360.helpers import (
    AccountID,
    CircleData,
    CircleID,
    CirclesMembersData,
)
import pytest

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError


async def test_create_circle_event() -> None:
    """Resolve the circle, normalize times and send one authenticated JSON request."""
    cid = CircleID("test-circle")
    aid = AccountID("test-account")
    post = MagicMock()
    post.return_value.__aenter__.return_value = SimpleNamespace(status=201)
    coordinator = object.__new__(CirclesMembersDataUpdateCoordinator)
    coordinator.data = CirclesMembersData({cid: CircleData("Family", {aid})})
    coordinator._acct_data = {
        aid: SimpleNamespace(
            session=SimpleNamespace(post=post),
            api=SimpleNamespace(
                authorization="Bearer test-token",
                get_me=AsyncMock(return_value={"id": "owner"}),
                get_circle_members=AsyncMock(
                    return_value=[
                        {"id": "owner"},
                        {"id": "guest", "firstName": "Alex", "lastName": "Martin"},
                        {"id": "other", "firstName": "Other"},
                    ]
                ),
            ),
            failed=asyncio.Event(),
        )
    }
    entry = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=coordinator))
    hass = SimpleNamespace(
        config=SimpleNamespace(time_zone="Europe/Paris"),
        config_entries=SimpleNamespace(async_loaded_entries=lambda _: [entry]),
        services=MagicMock(),
    )
    async_register_circle_event_action(hass)
    domain, action, handle, schema = hass.services.async_register.call_args.args
    assert (domain, action) == ("life360", "create_circle_event")

    data = {
        "circle": "family",
        "title": "Family dinner",
        "start": "2027-06-18 19:00:00",
        "end": "2027-06-18T18:30:00Z",
        "description": "Meet at home",
    }
    await handle(SimpleNamespace(data=schema(data)))
    post.assert_called_once()
    assert post.call_args.args == (
        "https://happenings.life360.com/v2/circles/test-circle/events",
    )
    kwargs = post.call_args.kwargs
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"
    assert not kwargs["allow_redirects"]
    event = kwargs["json"]
    assert UUID(event.pop("id")).version == 4
    assert event == {
        "title": "Family dinner",
        "startTime": "2027-06-18T17:00:00Z",
        "endTime": "2027-06-18T18:30:00Z",
        "timezone": "Europe/Paris",
        "classification": "PRIVATE",
        "locationShared": False,
        "transp": "OPAQUE",
        "activeWindowLead": "PT1H",
        "invitees": ["guest", "other"],
        "description": "Meet at home",
    }

    with pytest.raises(ServiceValidationError) as invalid:
        await handle(SimpleNamespace(data=schema(data | {"end": data["start"]})))
    assert invalid.value.translation_key == "circle_event_invalid_time_range"
    post.assert_called_once()

    with pytest.raises(ServiceValidationError) as incomplete:
        await handle(SimpleNamespace(data=schema(data | {"location_name": "Venue"})))
    assert incomplete.value.translation_key == "circle_event_location_incomplete"
    post.assert_called_once()

    await handle(
        SimpleNamespace(
            data=schema(
                data
                | {
                    "location_name": "Venue",
                    "location": {
                        "latitude": "48.8584",
                        "longitude": "2.2945",
                        "radius": 120,
                    },
                    "invite_mode": "selected",
                    "invitees": ["alex martin", "guest"],
                    "advanced": {
                        "id": "51568645-4dd1-445a-8930-2bf2da05bf90",
                        "timezone": "UTC",
                        "classification": "CONFIDENTIAL",
                        "transp": "TRANSPARENT",
                        "visibility": {
                            "scope": "SELECTED_MEMBERS",
                            "memberIds": ["Alex Martin"],
                        },
                        "links": ["https://example.com/meet"],
                        "recurrence": {
                            "rrule": "FREQ=WEEKLY;COUNT=4",
                            "rdate": ["20270620T190000Z"],
                            "exdate": ["20270625T190000Z"],
                        },
                        "activeWindowLead": {"minutes": 30},
                        "locationShared": True,
                        "shareWindowStart": "2027-06-18 17:00:00",
                        "shareWindowEnd": "2027-06-18 18:00:00",
                    },
                    "end": "2027-06-18T19:30:00Z",
                }
            )
        )
    )
    request = post.call_args.kwargs["json"]
    assert request == {
        "id": "51568645-4dd1-445a-8930-2bf2da05bf90",
        "title": "Family dinner",
        "description": "Meet at home",
        "timezone": "UTC",
        "startTime": "2027-06-18T19:00:00Z",
        "endTime": "2027-06-18T19:30:00Z",
        "classification": "CONFIDENTIAL",
        "transp": "TRANSPARENT",
        "visibility": {"scope": "SELECTED_MEMBERS", "memberIds": ["guest"]},
        "links": ["https://example.com/meet"],
        "recurrence": {
            "rrule": "FREQ=WEEKLY;COUNT=4",
            "rdate": ["20270620T190000Z"],
            "exdate": ["20270625T190000Z"],
        },
        "activeWindowLead": "PT1800S",
        "locationShared": True,
        "shareWindowStart": "2027-06-18T17:00:00Z",
        "shareWindowEnd": "2027-06-18T18:00:00Z",
        "invitees": ["guest"],
        "location": {
            "label": "Venue",
            "latitude": 48.8584,
            "longitude": 2.2945,
            "radius": 120,
        },
    }
    assert post.call_count == 2

    await handle(SimpleNamespace(data=schema(data | {"invite_mode": "only_me"})))
    assert post.call_args.kwargs["json"]["invitees"] == []

    with pytest.raises(ServiceValidationError) as unknown:
        await handle(SimpleNamespace(data=schema(data | {"invitees": ["unknown"]})))
    assert unknown.value.translation_key == "circle_event_unknown_member"

    with pytest.raises(ServiceValidationError) as sharing:
        await handle(
            SimpleNamespace(
                data=schema(
                    data | {"advanced": {"shareWindowStart": "2027-06-18 19:00:00"}}
                )
            )
        )
    assert sharing.value.translation_key == "circle_event_share_disabled"

    coordinator.data.circles[CircleID("second-circle")] = CircleData("Family", {aid})
    with pytest.raises(ServiceValidationError) as ambiguous:
        await handle(SimpleNamespace(data=schema(data)))
    assert ambiguous.value.translation_key == "circle_event_ambiguous_circle"
    assert post.call_count == 3

    post.reset_mock()
    post.side_effect = ClientConnectionError("offline")
    with pytest.raises(HomeAssistantError) as failed:
        await handle(SimpleNamespace(data=schema(data | {"circle": cid})))
    assert failed.value.translation_key == "circle_event_connection_error"
    post.assert_called_once()

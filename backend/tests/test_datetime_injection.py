"""F — date/time context injection (docs/TODO.md F).

format/strip unit, runtime wire-stamp (opt-in per agent, clean on any
lookup miss), and memory-ingest stripping of the stamped echo.
"""

from datetime import datetime, timezone

from octave.pi_bridge.datetime_ctx import format_stamp, resolve_tz_name, strip_stamp
from octave.pi_bridge.runtime import PiRuntime


def test_format_stamp_shape() -> None:
    stamp = format_stamp(
        "America/Los_Angeles", datetime(2027, 1, 5, 23, 4, tzinfo=timezone.utc)
    )
    # zone labeled explicitly, always
    assert stamp == "[ctx: 2027-01-05 Tue 15:04 America/Los_Angeles]"


def test_format_stamp_bad_zone_falls_back_to_utc() -> None:
    stamp = format_stamp(
        "Not/AZone", datetime(2027, 1, 5, 23, 4, tzinfo=timezone.utc)
    )
    assert stamp.endswith("UTC]")


def test_resolve_tz_name_prefers_user_then_utc() -> None:
    assert resolve_tz_name("Europe/Berlin") == "Europe/Berlin"
    assert isinstance(resolve_tz_name(None), str) and resolve_tz_name(None)
    assert resolve_tz_name("Mars/Olympus") == resolve_tz_name(None)


def test_strip_stamp_round_trip() -> None:
    stamped = format_stamp("UTC") + "\nhello world"
    assert strip_stamp(stamped) == "hello world"
    assert strip_stamp("no stamp, untouched") == "no stamp, untouched"
    # only a LEADING stamp is stripped
    assert strip_stamp("hi\n[ctx: 2027-01-05 Tue 15:04 UTC]") == "hi\n[ctx: 2027-01-05 Tue 15:04 UTC]"


# -- runtime wire stamp ---------------------------------------------------------


def _runtime_with(factory) -> PiRuntime:
    rt = PiRuntime.__new__(PiRuntime)  # exercise _stamp_datetime in isolation
    rt._session_factory = factory
    return rt


async def test_stamp_only_when_agent_opts_in(session_factory) -> None:
    from octave.db.models import Agent, Session, User

    async with session_factory() as db:
        db.add(User(id="u_f", username="flo", display_name="Flo",
                    timezone="Europe/Berlin"))
        db.add(Agent(id="ag_on", name="on", assignments={"inject_datetime": True}))
        db.add(Agent(id="ag_off", name="off", assignments={}))
        db.add(Session(id="s_on", title="t", created_by_user_id="u_f",
                       agent_id="ag_on"))
        db.add(Session(id="s_off", title="t", created_by_user_id="u_f",
                       agent_id="ag_off"))
        await db.commit()

    rt = _runtime_with(session_factory)
    stamped = await rt._stamp_datetime("s_on", "what day is it?")
    assert stamped.startswith("[ctx: ")
    assert stamped.split("\n", 1)[1] == "what day is it?"

    clean = await rt._stamp_datetime("s_off", "hello")
    assert clean == "hello"

    # unknown session / empty text degrade clean, never raise
    assert await rt._stamp_datetime("s_missing", "hello") == "hello"
    assert await rt._stamp_datetime("s_on", "   ") == "   "


def test_ingest_strips_stamped_user_echo() -> None:
    import json

    from octave.ingest.transcripts import parse_transcript_lines

    row = {
        "type": "message",
        "timestamp": "2027-01-05T12:00:00Z",
        "message": {
            "role": "user",
            "content": [
                {"type": "text",
                 "text": "[ctx: 2027-01-05 Tue 15:04 Europe/Berlin]\n"
                         "the project kickoff went well and we decided things"}
            ],
        },
    }
    chunks = parse_transcript_lines([json.dumps(row)])
    assert chunks, "chunk expected"
    assert chunks[0].text == "the project kickoff went well and we decided things"

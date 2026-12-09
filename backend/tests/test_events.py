import asyncio

from app.core.events import ORGANIZATION_CREATED, EventDispatcher


def test_sync_and_async_handlers_receive_payload():
    dispatcher = EventDispatcher()
    seen = []

    def sync_handler(payload):
        seen.append(("sync", payload["id"]))

    async def async_handler(payload):
        seen.append(("async", payload["id"]))

    dispatcher.subscribe(ORGANIZATION_CREATED, sync_handler)
    dispatcher.subscribe(ORGANIZATION_CREATED, async_handler)
    asyncio.run(dispatcher.publish(ORGANIZATION_CREATED, {"id": 7}))

    assert seen == [("sync", 7), ("async", 7)]


def test_failing_handler_does_not_stop_others():
    dispatcher = EventDispatcher()
    seen = []

    def bad(_):
        raise RuntimeError("boom")

    dispatcher.subscribe("x", bad)
    dispatcher.subscribe("x", lambda payload: seen.append(payload))
    asyncio.run(dispatcher.publish("x", {"ok": True}))

    assert seen == [{"ok": True}]


def test_publish_without_subscribers_is_a_noop():
    asyncio.run(EventDispatcher().publish("nobody.listens"))


def test_unsubscribe():
    dispatcher = EventDispatcher()
    seen = []
    handler = seen.append
    dispatcher.subscribe("x", handler)
    dispatcher.unsubscribe("x", handler)
    asyncio.run(dispatcher.publish("x", {"a": 1}))
    assert seen == []

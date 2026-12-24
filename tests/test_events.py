"""事件派发、退订和异常隔离。"""

from threading import Thread

from core.events import EVENT_STATUS_CHANGED


def test_后台发布按订阅顺序投递并支持退订(bus):
    received = []

    def first(status):
        received.append(("first", status))

    bus.on(EVENT_STATUS_CHANGED, first)
    bus.on(EVENT_STATUS_CHANGED, lambda status: received.append(("second", status)))
    publisher = Thread(target=bus.emit, args=(EVENT_STATUS_CHANGED,), kwargs={"status": "running"})
    publisher.start()
    publisher.join(timeout=2)
    bus.flush()
    bus.off(EVENT_STATUS_CHANGED, first)
    bus.emit(EVENT_STATUS_CHANGED, status="stopped")
    bus.flush()

    assert received == [("first", "running"), ("second", "running"), ("second", "stopped")]


def test_回调异常不影响其他订阅者(bus):
    received = []

    def fail(value):
        raise RuntimeError("模拟订阅者异常")

    bus.on("test", fail)
    bus.on("test", lambda value: received.append(value))
    bus.emit("test", value=42)
    bus.flush()
    assert received == [42]

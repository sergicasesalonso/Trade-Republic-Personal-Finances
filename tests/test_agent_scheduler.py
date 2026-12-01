from finanzas.agent.scheduler import BUSY, ERROR, HOUR, LOGIN_REQUIRED, OK, Scheduler, Timing

T0 = 1_000_000.0


def _run(s: Scheduler, start: float, end: float, step: float = 60.0) -> list[float]:
    """Ticks regulares de ``start`` a ``end``; devuelve los instantes en que tocaba sincronizar
    (y apunta un OK en cada uno)."""
    due, t = [], start
    while t <= end:
        go, _ = s.tick(t)
        if go:
            due.append(t)
            s.record(OK, t)
        t += step
    return due


def test_syncs_shortly_after_start_then_every_interval():
    s = Scheduler(T0, interval_hours=3)
    assert s.tick(T0 + 1) == (False, False)
    due = _run(s, T0 + 60, T0 + 7 * HOUR)
    assert due[0] == T0 + 60  # startup_delay = 30 s → primer tick tras arrancar
    assert [round((b - a) / HOUR, 2) for a, b in zip(due, due[1:], strict=False)] == [3.0, 3.0]


def test_interval_change_applies_to_the_next_sync():
    s = Scheduler(T0, interval_hours=3)
    s.record(OK, T0)
    s.set_interval(1, T0 + 10)
    assert s.next_at == T0 + HOUR
    s.set_interval(1, T0 + 2 * HOUR)  # ya se pasó: lo antes posible
    assert s.next_at == T0 + 2 * HOUR


def test_wake_from_sleep_is_detected_by_a_clock_jump():
    s = Scheduler(T0, interval_hours=3)
    s.record(OK, T0)
    assert s.tick(T0 + 60) == (False, False)
    assert s.tick(T0 + 120) == (False, False)
    # El PC duerme 40 minutos: el siguiente tick llega muy tarde.
    woke_at = T0 + 120 + 40 * 60
    assert s.tick(woke_at) == (False, True)
    assert s.next_at == woke_at + 30
    assert s.tick(woke_at + 60) == (True, False)


def test_a_slightly_late_tick_is_not_a_wake():
    s = Scheduler(T0)
    s.tick(T0)
    assert s.tick(T0 + 150)[1] is False


def test_exponential_backoff_on_errors_capped_at_the_interval():
    s = Scheduler(T0, interval_hours=1)
    waits = []
    for _ in range(6):
        s.record(ERROR, T0)
        waits.append(s.next_at - T0)
    assert waits == [300, 600, 1200, 2400, 3600, 3600]
    s.record(OK, T0)
    assert s.failures == 0 and s.next_at == T0 + HOUR


def test_busy_retries_soon_without_counting_as_failure():
    s = Scheduler(T0)
    s.record(BUSY, T0)
    assert s.next_at == T0 + 120 and s.failures == 0


def test_login_required_waits_for_the_interval():
    s = Scheduler(T0, interval_hours=3)
    s.record(LOGIN_REQUIRED, T0)
    assert s.login_needed and s.next_at == T0 + 3 * HOUR
    s.request_now(T0 + 5)
    assert s.tick(T0 + 5)[0]
    s.record(OK, T0 + 5)
    assert not s.login_needed


def test_login_prompt_at_most_every_12_hours_unless_asked():
    s = Scheduler(T0, timing=Timing())
    assert s.should_prompt_login(T0)
    s.prompted(T0)
    assert not s.should_prompt_login(T0 + 11 * HOUR)
    assert s.should_prompt_login(T0 + 11 * HOUR, user_requested=True)
    assert s.should_prompt_login(T0 + 12 * HOUR)
    restored = Scheduler(T0 + HOUR, last_login_prompt=T0)
    assert not restored.should_prompt_login(T0 + HOUR)

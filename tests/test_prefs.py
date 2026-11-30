from finanzas import prefs


def test_defaults_and_overrides(tmp_path):
    path = tmp_path / "finanzas.db"
    assert prefs.get(prefs.SYNC_INTERVAL_HOURS, path) == 3
    assert prefs.get(prefs.DAILY_NOTIFY_HOUR, path) == 9
    prefs.put(prefs.SYNC_INTERVAL_HOURS, 6, path)
    prefs.put(prefs.DAILY_NOTIFY, False, path)
    assert prefs.all_prefs(path)[prefs.SYNC_INTERVAL_HOURS] == 6
    assert prefs.get(prefs.DAILY_NOTIFY, path) is False
    prefs.put(prefs.DAILY_NOTIFY, None, path)
    assert prefs.get(prefs.DAILY_NOTIFY, path) is True


def test_sync_interval_is_clamped(tmp_path):
    path = tmp_path / "finanzas.db"
    prefs.put(prefs.SYNC_INTERVAL_HOURS, "no", path)
    assert prefs.sync_interval_hours(path) == 3
    prefs.put(prefs.SYNC_INTERVAL_HOURS, 0, path)
    assert prefs.sync_interval_hours(path) == 0.5

from finanzas.agent import toast


def test_toast_uses_the_app_id_and_click_callback():
    calls, clicked = [], []

    def fake_toast(title, body, **kw):
        calls.append((title, body, kw))
        kw["on_click"]({"arguments": "finanzas"})

    n = toast.Notifier(toaster=fake_toast)
    n.show("Hola", "Cuerpo", on_click=lambda: clicked.append(1)).join(5)
    title, body, kw = calls[0]
    assert (title, body) == ("Hola", "Cuerpo") and kw["app_id"] == "Finanzas"
    assert 'activationType="foreground"' in kw["xml"] and clicked == [1]


def test_falls_back_to_the_tray_notification():
    shown = []

    def broken(*a, **kw):
        raise OSError("sin WinRT")

    n = toast.Notifier(fallback=lambda t, b: shown.append((t, b)), toaster=broken)
    n.show("Hola", "Cuerpo").join(5)
    assert shown == [("Hola", "Cuerpo")]

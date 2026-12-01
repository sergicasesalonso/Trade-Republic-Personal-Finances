"""Pruebas de humo del panel con ``streamlit.testing`` (sin red ni cuenta real)."""

import pytest
from streamlit.testing.v1 import AppTest

from finanzas import config, demo, jobs
from finanzas.tr import credentials

PAGES = ["app_pages/inicio.py", "app_pages/gastos.py", "app_pages/objetivos.py",
         "app_pages/movimientos.py", "app_pages/cartera.py", "app_pages/ajustes.py"]


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "datos"
    monkeypatch.setattr(config, "DATA_DIR", d)
    monkeypatch.setattr(config, "DB_PATH", d / "finanzas.db")
    monkeypatch.setattr(config, "EVENTS_FILE", d / "raw" / "all_events.json")
    monkeypatch.setattr(config, "COOKIES_FILE", d / "tr_cookies.txt")
    monkeypatch.setattr(config, "LOCK_FILE", d / "sync.lock")
    monkeypatch.setattr(config, "DEMO_DIR", d / "demo")
    return d


def _app() -> AppTest:
    return AppTest.from_file("../app.py", default_timeout=30)


def _texts(at: AppTest) -> str:
    return " ".join(str(h.proto.body) for h in at.get("html")) + " ".join(b.label for b in at.button)


def test_onboarding_when_there_is_no_account(data_dir):
    at = _app().run()
    assert not at.exception
    text = _texts(at)
    assert "Conecta tu cuenta" in text and "Administrador de credenciales" in text
    assert "Ver con datos de ejemplo" in text
    assert [t.label for t in at.text_input] == ["Teléfono", "PIN"]


def test_onboarding_validates_the_form_without_connecting(data_dir, monkeypatch):
    started = []
    monkeypatch.setattr(jobs.LoginFlow, "start", lambda self: started.append(self) or self)
    at = _app().run()
    at.text_input(key="onb_phone").input("600 12 34 56")
    at.text_input(key="onb_pin").input("12")
    at.button[0].click().run()
    assert "4 cifras" in _texts(at) and not started


def test_onboarding_offers_saved_phone(data_dir):
    credentials.save("+34600123456", "1234")
    at = _app().run()
    assert "+34*******56" in _texts(at)
    assert not at.text_input


def test_demo_button_opens_the_dashboard(data_dir):
    at = _app().run()
    next(b for b in at.button if b.label == "Ver con datos de ejemplo").click().run()
    assert not at.exception
    assert at.session_state["use_demo"] is True
    assert "Estás viendo datos de ejemplo" in _texts(at)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_demo_data(data_dir, page):
    demo.build_demo()
    at = _app()
    at.session_state["use_demo"] = True
    at.run()
    at.switch_page(page).run()
    assert not at.exception, at.exception
    assert "tr-title" in _texts(at)


def test_dashboard_with_account_shows_status_bar(data_dir):
    credentials.save("+34600123456", "1234")
    data_dir.mkdir(parents=True, exist_ok=True)
    config.COOKIES_FILE.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    at = _app().run()
    assert not at.exception
    text = _texts(at)
    assert "Aún no se ha sincronizado" in text and "Sincronizar ahora" in text


def test_settings_show_account_sync_and_history(data_dir):
    from finanzas import db

    demo.build_demo()
    with db.connect(config.DB_PATH) as conn:
        db.log_sync(conn, "2026-11-30T10:00:00", "2026-11-30T10:01:00", "ok", 4, 1)
        db.log_sync(conn, "2026-11-30T13:00:00", "2026-11-30T13:00:02", "login_required",
                    message="Hay que iniciar sesión")
    at = _app()
    at.session_state["use_demo"] = True
    at.run()
    at.switch_page("app_pages/ajustes.py").run()
    assert not at.exception
    text = _texts(at)
    for expected in ("Cuenta de Trade Republic", "Sincronización automática", "Historial de sincronizaciones",
                     "4 nuevos, 1 actualizados", "Había que confirmar el acceso", "Iniciar con Windows"):
        assert expected in text or expected in " ".join(t.label for t in at.toggle), expected
    assert "pytr" not in text


def test_movements_edit_mode_renders(data_dir):
    demo.build_demo()
    at = _app()
    at.session_state["use_demo"] = True
    at.session_state["merchant_offers"] = [("Mercadona", "Supermercado")]
    at.run()
    at.switch_page("app_pages/movimientos.py").run()
    at.segmented_control(key="tx_mode").set_value("Editar categorías").run()
    assert not at.exception
    assert any(b.label == "Aplicar siempre a Mercadona" for b in at.button)


class _StaticFlow:
    """Un login detenido en un estado, para pintar la pantalla de conexión."""

    def __init__(self, state):
        self.state = state
        self.codes = []

    def snapshot(self):
        return state_of(self.state)

    def submit_code(self, code):
        self.codes.append(code)

    def cancel(self):
        pass


def state_of(state):
    return jobs.FlowState(state, "Descargando movimientos… (página 2)", remaining=95.0)


@pytest.mark.parametrize("state,expected", [
    (jobs.WAITING, "Abre la app de Trade Republic en tu móvil y confirma el acceso."),
    (jobs.NEED_CODE, "Código de verificación"),
    (jobs.SYNCING, "Descargando movimientos… (página 2)"),
])
def test_login_flow_screens(data_dir, state, expected):
    flow = _StaticFlow(state)
    flow_id = jobs.register(flow)
    try:
        at = _app()
        at.session_state["login_flow_id"] = flow_id
        at.run()
        assert not at.exception
        text = _texts(at)
        assert expected in text
        if state == jobs.WAITING:
            assert "1:35" in text
        if state == jobs.NEED_CODE:
            at.text_input(key="flow_code_input").input("123456")
            next(b for b in at.button if b.label == "Confirmar").click().run()
            assert flow.codes == ["123456"]
    finally:
        jobs.forget_flow(flow_id)

import pytest
import requests
from fake_tr import FakeApi, factory

from finanzas.tr import credentials
from finanzas.tr.session import (
    ConnectionProblem,
    CredentialsRejected,
    LoginCancelled,
    LoginError,
    LoginExpired,
    TRSession,
    _TimeoutSession,
    make_api,
    repair_cookie_file,
)

CREDS = credentials.Credentials("+34600000000", "1234")
COOKIE_HEADER = "# Netscape HTTP Cookie File\n\n"
COOKIE_LINE = ".traderepublic.com\tTRUE\t/\tTRUE\t0\tsession\tvalor\n"


def _session(tmp_path, api, **kw):
    return TRSession(CREDS, cookies_file=tmp_path / "tr_cookies.txt", api_factory=factory(api),
                     pytr_dir=tmp_path / "pytr", sleep=lambda s: None, **kw)


def test_resume_with_valid_session(tmp_path):
    api = FakeApi(valid_session=True)
    s = _session(tmp_path, api)
    assert s.resume() is True
    assert "initiate" not in api.calls and api.saved == 1


def test_resume_without_credentials_does_not_touch_the_api(tmp_path):
    s = TRSession(None, cookies_file=tmp_path / "c.txt", api_factory=factory(FakeApi(valid_session=True)))
    assert s.resume() is False


def test_resume_network_error_is_not_login_required(tmp_path):
    s = _session(tmp_path, FakeApi(resume_error=requests.ConnectionError("sin red")))
    with pytest.raises(ConnectionProblem):
        s.resume()


def test_login_with_app_confirmation(tmp_path):
    api = FakeApi(statuses=("PENDING", "PENDING", "CONFIRMED"))
    s = _session(tmp_path, api)
    assert s.resume() is False
    challenge = s.start_login()
    assert not challenge.needs_code and 0 < challenge.expires_in <= 120
    polls = []
    s.wait_for_confirmation(timeout=30, poll_cb=polls.append)
    assert len(polls) == 2 and api.saved == 1


def test_login_can_be_cancelled_and_reports_rejection(tmp_path):
    s = _session(tmp_path, FakeApi(statuses=("PENDING",)))
    s.start_login()
    with pytest.raises(LoginCancelled):
        s.wait_for_confirmation(poll_cb=lambda remaining: False)

    s = _session(tmp_path, FakeApi(statuses=("PENDING", "REJECTED")))
    s.start_login()
    with pytest.raises(LoginError):
        s.wait_for_confirmation()

    s = _session(tmp_path, FakeApi(statuses=("GONE",)))
    s.start_login()
    with pytest.raises(LoginExpired, match="expired"):
        s.wait_for_confirmation()

    s = _session(tmp_path, FakeApi(statuses=("PENDING", "EXPIRED")))
    s.start_login()
    with pytest.raises(LoginExpired):
        s.wait_for_confirmation()


def test_wrong_pin_is_a_credentials_error(tmp_path):
    class WrongPin(FakeApi):
        def initiate_weblogin(self):
            response = requests.Response()
            response.status_code = 401
            raise requests.HTTPError("401", response=response)

    with pytest.raises(CredentialsRejected):
        _session(tmp_path, WrongPin()).start_login()


def test_login_times_out(tmp_path):
    s = _session(tmp_path, FakeApi(statuses=("PENDING",)))
    s.start_login()
    with pytest.raises(TimeoutError):
        s.wait_for_confirmation(timeout=0)


def test_login_with_authenticator_code(tmp_path):
    api = FakeApi(needs_code=True)
    s = _session(tmp_path, api)
    assert s.start_login().needs_code
    with pytest.raises(LoginError):
        s.wait_for_confirmation()
    with pytest.raises(LoginError, match="not correct"):
        s.submit_code("000000")
    s.submit_code(" 123456 ")
    assert ("complete", "123456") in api.calls


def test_corrupt_cookie_file_is_set_aside(tmp_path):
    cookies = tmp_path / "tr_cookies.txt"
    cookies.write_text(COOKIE_HEADER + COOKIE_LINE + "fragmento-suelto\n")
    s = _session(tmp_path, FakeApi(valid_session=False))
    assert s.resume() is False
    assert not cookies.exists() and (tmp_path / "tr_cookies.txt.corrupt").exists()
    assert s.notices


def test_repair_cookie_file_keeps_valid_files(tmp_path):
    good = tmp_path / "ok.txt"
    good.write_text(COOKIE_HEADER + COOKIE_LINE)
    assert repair_cookie_file(good) is None and good.exists()
    assert repair_cookie_file(tmp_path / "no-existe.txt") is None


def test_adopts_existing_pytr_session_without_moving_it(tmp_path):
    legacy = tmp_path / "pytr" / f"cookies.{CREDS.phone}.txt"
    legacy.parent.mkdir()
    legacy.write_text(COOKIE_HEADER + COOKIE_LINE)
    s = _session(tmp_path, FakeApi(valid_session=True))
    assert s.resume() is True
    assert legacy.exists() and (tmp_path / "tr_cookies.txt").read_text() == legacy.read_text()


def test_logout_forgets_session_and_credentials(tmp_path):
    credentials.save(CREDS.phone, CREDS.pin)
    cookies = tmp_path / "tr_cookies.txt"
    cookies.write_text(COOKIE_HEADER + COOKIE_LINE)
    s = TRSession(cookies_file=cookies, api_factory=factory(FakeApi()))
    assert s.has_credentials
    s.logout()
    assert not cookies.exists() and credentials.load() is None


def test_make_api_does_not_share_class_level_state(tmp_path):
    from pytr.api import TradeRepublicApi

    a = make_api("+34600000000", "1234", tmp_path / "a.txt")
    b = make_api("+34600000000", "1234", tmp_path / "b.txt")
    a.subscriptions["1"] = {"type": "cash"}
    a._previous_responses["1"] = "{}"
    assert b.subscriptions == {} and b._previous_responses == {}
    assert TradeRepublicApi.subscriptions == {} and TradeRepublicApi._previous_responses == {}
    assert a._lock is not b._lock
    assert isinstance(a._websession, _TimeoutSession) and a._websession is not b._websession

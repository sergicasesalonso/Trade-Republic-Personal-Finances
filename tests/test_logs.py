import logging

from finanzas import config, logs
from finanzas.tr.session import make_api


def test_pytr_logs_go_to_the_file_not_the_console(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    api = make_api("+34600000000", "1234", tmp_path / "cookies.txt")
    log = api.log
    assert log.level == logging.WARNING
    assert not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
                   for h in log.handlers)
    log.info("Trying to resume websession...")
    log.warning("algo raro")
    for h in log.handlers:
        h.flush()
    captured = capsys.readouterr()
    assert "websession" not in captured.out + captured.err and "algo raro" not in captured.err
    text = (tmp_path / "logs" / "cli.log").read_text(encoding="utf-8")
    assert "algo raro" in text and "websession" not in text


def test_setup_writes_to_its_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(logs, "_current", logs._current)
    logger = logs.setup("agent.log")
    try:
        logger.info("hola")
        for h in logger.handlers:
            h.flush()
        assert "hola" in (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    finally:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()

from finanzas.tr import credentials


def test_save_load_and_clear():
    assert credentials.load() is None
    credentials.save(" +34600000000 ", "1234")
    assert credentials.load() == credentials.Credentials("+34600000000", "1234")
    credentials.clear()
    assert credentials.load() is None


def test_imports_pytr_credentials_once_without_touching_the_file(tmp_path, _isolated_secrets):
    pytr_file = tmp_path / "credentials"
    pytr_file.write_text("+34600000000\n4321\n", encoding="utf-8")

    assert credentials.load(pytr_file) == credentials.Credentials("+34600000000", "4321")
    assert pytr_file.read_text(encoding="utf-8") == "+34600000000\n4321\n"
    assert any("4321" in v for v in _isolated_secrets.store.values())

    # Tras olvidarlas no se vuelven a importar.
    credentials.clear()
    assert credentials.load(pytr_file) is None
    assert pytr_file.exists()


def test_ignores_missing_or_incomplete_pytr_file(tmp_path):
    assert credentials.load(tmp_path / "no-existe") is None
    incomplete = tmp_path / "credentials"
    incomplete.write_text("+34600000000\n", encoding="utf-8")
    assert credentials.load(incomplete) is None


def test_repr_hides_the_pin():
    text = repr(credentials.Credentials("+34600123456", "9876"))
    assert "9876" not in text and "123" not in text

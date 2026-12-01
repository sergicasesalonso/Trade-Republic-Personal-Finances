from finanzas import config


def test_data_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANZAS_DATA_DIR", str(tmp_path / "x"))
    assert config.default_data_dir() == tmp_path / "x"


def test_data_dir_default_is_user_data_dir(monkeypatch):
    monkeypatch.delenv("FINANZAS_DATA_DIR", raising=False)
    assert config.default_data_dir().name == "Finanzas"


def test_migrate_legacy_data_copies_once_and_keeps_source(tmp_path):
    legacy, new = tmp_path / "data", tmp_path / "nuevo"
    (legacy / "demo").mkdir(parents=True)
    (legacy / "finanzas.db").write_bytes(b"antigua")
    (legacy / "demo" / "finanzas.db").write_bytes(b"demo")

    copied = config.migrate_legacy_data(legacy, new)

    assert sorted(p.name for p in copied) == ["demo", "finanzas.db"]
    assert (new / "finanzas.db").read_bytes() == b"antigua"
    assert (new / "demo" / "finanzas.db").read_bytes() == b"demo"
    assert (legacy / "finanzas.db").exists()

    # La segunda vez no pisa lo que ya hay en la carpeta nueva.
    (new / "finanzas.db").write_bytes(b"nueva")
    assert config.migrate_legacy_data(legacy, new) == []
    assert (new / "finanzas.db").read_bytes() == b"nueva"


def test_migrate_legacy_data_without_legacy_does_nothing(tmp_path):
    assert config.migrate_legacy_data(tmp_path / "no-existe", tmp_path / "nuevo") == []
    assert not (tmp_path / "nuevo").exists()


def test_packaged_categories_match_the_shared_source():
    # scripts/sync_shared.sh mantiene la copia que se instala con el paquete.
    packaged = config.PACKAGED_SHARED_DIR / "categories.json"
    assert packaged.read_bytes() == (config.REPO_SHARED_DIR / "categories.json").read_bytes()


def test_shared_dir_falls_back_to_the_packaged_copy(tmp_path):
    assert config.shared_dir() == config.REPO_SHARED_DIR
    assert config.shared_dir(tmp_path / "sin-repo") == config.PACKAGED_SHARED_DIR

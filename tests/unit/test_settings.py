import json

from application.settings import AppSettings, SettingsManager, MAX_RECENT_PROJECTS
from core import paths


def test_paths_follow_kes_home(isolated_home):
    assert paths.app_data_dir() == isolated_home
    assert paths.database_path().parent == isolated_home
    paths.ensure_app_dirs()
    assert paths.log_dir().is_dir()
    assert paths.backup_dir().is_dir()


def test_settings_defaults_when_missing():
    mgr = SettingsManager()
    assert mgr.settings.theme == "dark"
    assert mgr.settings.recent_projects == []


def test_settings_roundtrip():
    mgr = SettingsManager()
    mgr.settings.theme = "light"
    mgr.settings.kicad_cli_path = r"C:\kicad\kicad-cli.exe"
    mgr.save()
    again = SettingsManager()
    assert again.settings.theme == "light"
    assert again.settings.kicad_cli_path == r"C:\kicad\kicad-cli.exe"


def test_corrupt_settings_fall_back_to_defaults():
    p = paths.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json", encoding="utf-8")
    mgr = SettingsManager()
    assert mgr.settings == AppSettings()
    assert p.with_suffix(".json.bad").exists()


def test_invalid_theme_rejected():
    p = paths.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"theme": "purple"}), encoding="utf-8")
    assert SettingsManager().settings.theme == "dark"


def test_recent_projects_dedup_and_limit():
    s = AppSettings()
    for i in range(15):
        s.add_recent_project(f"C:/p{i}/p{i}.kicad_pro")
    s.add_recent_project("C:/p3/p3.kicad_pro")
    assert len(s.recent_projects) == MAX_RECENT_PROJECTS
    assert s.recent_projects[0].endswith("p3.kicad_pro")
    assert sum("p3.kicad_pro" in x for x in s.recent_projects) == 1

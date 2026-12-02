"""配置读取：个人 config.toml 优先，没有时用入库的模板 config.example.toml，都没有时用默认值。"""
import tomllib

from eeeyse.core import config

TEMPLATE = config.ROOT / "config.example.toml"


def test_personal_config_wins(tmp_path):
    (tmp_path / "config.example.toml").write_text('[board]\ntop_n = 7\n', encoding="utf-8")
    (tmp_path / "config.toml").write_text('[board]\ntop_n = 3\n', encoding="utf-8")
    assert config.config_file(tmp_path) == tmp_path / "config.toml"
    assert config.load(tmp_path).top_n == 3


def test_falls_back_to_template(tmp_path):
    (tmp_path / "config.example.toml").write_text('[board]\ntop_n = 7\n', encoding="utf-8")
    assert config.config_file(tmp_path) == tmp_path / "config.example.toml"
    assert config.load(tmp_path).top_n == 7


def test_defaults_without_any_file(tmp_path):
    assert config.config_file(tmp_path) is None
    cfg = config.load(tmp_path)
    assert cfg.top_n == 10 and cfg.snapshots == tmp_path / "data" / "snapshots"


def test_template_is_generic():
    """入库的模板只用相对路径，不含个人目录，开箱可运行。"""
    text = TEMPLATE.read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    gh = raw["sources"]["github_ai"]
    for key in ("snapshots", "rules", "board", "summaries"):
        assert not gh[key].startswith(("~", "/")) and ":" not in gh[key], key
    assert "/Users/" not in text and "~/" not in text
    assert raw["paths"]["db"] == "data/eeeyse.db"

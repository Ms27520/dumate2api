import time

from dumate2api import caps


def test_parse_cap_three_upstream_shapes():
    assert caps.parse_cap("parameter check failed, max_tokens range is [1, 393216]") == 393216
    assert caps.parse_cap("max_tokens参数非法：限制数值范围[1,131072]") == 131072
    assert caps.parse_cap("Range of max_tokens should be [1, 131072]") == 131072
    assert caps.parse_cap("some other error") is None


def test_clamp_prefers_catalog_and_learned(tmp_path, monkeypatch):
    monkeypatch.setenv("DUMATE_CAPS_FILE", str(tmp_path / "caps.json"))
    catalog = {"glm-5.4": 128000, "deepseek-v4-pro": 384000}
    assert caps.clamp("glm-5.4", 200000, catalog) == (128000, 128000, True)
    assert caps.clamp("glm-5.4", 1000, catalog) == (1000, 128000, False)
    assert caps.clamp("unknown-model", 999999, catalog) == (999999, None, False)
    # 400 学到的值优先于目录声明
    caps.learn("glm-5.4", "max_tokens range is [1, 65536]")
    assert caps.clamp("glm-5.4", 200000, catalog) == (65536, 65536, True)


def test_learn_persists_and_expires(tmp_path, monkeypatch):
    path = tmp_path / "caps.json"
    monkeypatch.setenv("DUMATE_CAPS_FILE", str(path))
    caps.learn("kimi-k3.1-pro", "Range of max_tokens should be [1, 1048576]")
    assert path.exists()
    assert caps.load_caps()["kimi-k3.1-pro"] == 1048576
    path.write_text(
        '{"kimi-k3.1-pro": {"cap": 1048576, "at": %d}}' % int(time.time() - caps.TTL_SECONDS - 1),
        encoding="utf-8",
    )
    assert "kimi-k3.1-pro" not in caps.load_caps()
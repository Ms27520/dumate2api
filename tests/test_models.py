from dumate2api import app


def test_modalities_prefer_upstream_video():
    upstream = {"modalities": {"input": ["text", "image", "video"], "output": ["text"]}}
    result = app._modalities_of(upstream, vision=False)
    assert result["input"] == ["text", "image", "video"]
    assert result["tool_result"] == ["text"]


def test_model_entry_marks_multimodal_and_limits():
    entry = app._model_entry(
        "glm-5.4", "GLM-5.4", 1000000, 128000, True,
        upstream={"modalities": {"input": ["text", "image", "video"]}},
    )
    assert entry["multimodal"] is True
    assert entry["attachment"] is True
    assert entry["modalities"]["input"] == ["text", "image", "video"]
    assert entry["limit"] == {"input": 1000000, "output": 128000}
    assert entry["context_window"] == 1000000
    assert entry["max_output"] == 128000

    text_only = app._model_entry("deepseek-v4-pro", "", 1000000, 384000, False)
    assert text_only["multimodal"] is False
    assert text_only["modalities"]["input"] == ["text"]


def test_curated_merges_gateway_video_and_canonical_id():
    curated = [{
        "modelID": "glm-54",
        "displayName": "GLM-5.4",
        "supportsImageUnderstanding": True,
        "contextTokens": 1000000,
        "outputTokens": 128000,
        "thinkingMode": "never",
    }]
    gateway = {"glm-54": {"id": "glm-54", "modalities": {"input": ["text", "image", "video"]}}}
    [entry] = app._normalize_curated(curated, gateway)
    assert entry["id"] == "glm-5.4"
    assert "video" in entry["modalities"]["input"]
    assert entry["multimodal"] is True


def test_gateway_normalization_adds_openai_aliases():
    [entry] = app._normalize_gateway([{
        "id": "glm-54",
        "limit": {"input": 1000000, "output": 128000},
        "modalities": {"input": ["text", "image", "video"], "output": ["text"]},
    }])
    assert entry["id"] == "glm-5.4"
    assert entry["context_window"] == 1000000
    assert entry["max_output"] == 128000
    assert entry["multimodal"] is True

def test_dynamic_modelsdev_ids_cover_compressed_versions():
    cases = {
        "glm-53": "glm-5.3",
        "glm-54": "glm-5.4",
        "glm-53-flash": "glm-5.3-flash",
        "kimi-k31": "kimi-k3.1",
        "qwen38-flash": "qwen3.8-flash",
        "deepseek-v41-flash": "deepseek-v4.1-flash",
        "ernie-v55-flash-preview": "ernie-v5.5-flash-preview",
        "deepseek-v41-flash-1017": "deepseek-v4.1-flash-1017",
    }
    for raw, expected in cases.items():
        assert app._dynamic_modelsdev_id(raw) == expected


def test_dynamic_mapping_does_not_touch_sizes_dates_or_dotted_ids():
    unchanged = [
        "qwen3-30b-a3b",
        "qwen3-32b",
        "qwen3.5-35b-a3b",
        "qwen3.5-397b-a17b",
        "glm-4-32b-0414-128k",
        "deepseek-v4-flash-0731",
        "gpt-4o-2024-11",
        "command-r-plus-08-2024",
        "qwen-max-2025-01-25",
        "qwen2.5-vl-32b-instruct",
        "claude-3-5-sonnet",
    ]
    for raw in unchanged:
        assert app._dynamic_modelsdev_id(raw) == raw


def test_dynamic_mapping_roundtrips_via_registry():
    assert app._canonical_model_id("kimi-k31") == "kimi-k3.1-pro"
    canonical = app._canonical_model_id("qwen38-flash")
    assert canonical == "qwen3.8-flash"
    assert app._upstream_model_id(canonical) == "qwen38-flash"
    canonical = app._canonical_model_id("glm-54")
    assert canonical == "glm-5.4"
    assert app._upstream_model_id("glm-5.4") == "glm-54"


def test_display_host_maps_wildcard():
    original = app.HOST
    try:
        app.HOST = "0.0.0.0"
        assert app._display_host() == "127.0.0.1"
        app.HOST = "192.168.1.10"
        assert app._display_host() == "192.168.1.10"
    finally:
        app.HOST = original


def test_auto_launch_modes(monkeypatch):
    monkeypatch.setenv("DUMATE_AUTO_LAUNCH", "true")
    assert app._auto_launch_mode() == "headless"
    monkeypatch.setenv("DUMATE_AUTO_LAUNCH", "gui")
    assert app._auto_launch_mode() == "gui"
    monkeypatch.setenv("DUMATE_AUTO_LAUNCH", "false")
    assert app._auto_launch_mode() == "off"


def test_headless_login_env_enterprise_and_personal():
    ent = app._headless_login_env({
        "is_enterprise": True,
        "user_id": "u1",
        "bce_account_id": "a1",
        "display_name": "n",
        "tenant_id": "t1",
        "tenant_name": "江苏联合银行",
        "enterprise_base_url": "https://jsrcb.dumate.cn",
    })
    assert ent["DUMATE_LOGIN_MODE"] == "enterprise"
    assert ent["DUMATE_LOGIN_TENANT_ID"] == "t1"
    assert ent["DUMATE_ENTERPRISE_APP_BASE_URL"] == "https://jsrcb.dumate.cn"
    per = app._headless_login_env({"is_enterprise": False, "user_id": "u2", "bce_account_id": "a2"})
    assert per["DUMATE_LOGIN_MODE"] == "standalone"
    assert "DUMATE_LOGIN_TENANT_ID" not in per


def test_ensure_utf8_streams_reconfigures_pipes(monkeypatch):
    calls = []

    class FakeStream:
        encoding = "cp936"

        def isatty(self):
            return False

        def reconfigure(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(app.sys, "stdout", FakeStream())
    monkeypatch.setattr(app.sys, "stderr", FakeStream())
    app._ensure_utf8_streams()
    assert calls
    assert calls[0]["encoding"] == "utf-8"

from dumate2api import media


def test_image_payload_shapes():
    built = media.build_image_payload({"prompt": "red square", "size": "1024x1024", "n": 9})
    assert built["model"] == media.DEFAULT_IMAGE_MODEL
    assert built["payload"]["size"] == "1024x1024"
    assert built["payload"]["maxImagesNum"] == 4
    built = media.build_image_payload({"prompt": "cat", "size": "2k", "image_urls": ["data:image/png;base64,AA"]})
    assert built["payload"]["resolution"] == "2K"
    assert built["payload"]["aspectRatio"] == "1:1"
    assert built["payload"]["imageUrls"] == ["data:image/png;base64,AA"]
    assert media.build_image_payload({"prompt": ""}).get("error")


def test_image_model_normalization_case_insensitive():
    assert media.normalize_image_model("DUMATE-IMAGE2.1") == "dumate-image2.1"
    assert media.normalize_image_model("dumate/dumate-image0.1") == "dumate-image0.1"
    assert media.normalize_image_model("nope") == media.DEFAULT_IMAGE_MODEL


def test_tts_payload_voice_format_and_speed():
    built = media.build_tts_payload({"input": "你好", "voice": "alloy", "speed": 9, "response_format": "wav"})
    assert built["format"] == "wav"
    assert built["payload"]["voice_setting"]["voice_id"] == media.VOICE_MAP["alloy"]
    assert built["payload"]["voice_setting"]["speed"] == 2
    assert built["payload"]["audio_setting"]["format"] == "wav"
    assert media.build_tts_payload({"input": "x", "response_format": "flac"}).get("error")


def test_video_payload_requires_prompt():
    assert media.build_video_payload({}).get("error")
    built = media.build_video_payload({"prompt": "海浪", "model": "Dumate-Video3.0"})
    assert built["model"] == "dumate-video3.0"
    assert built["payload"]["model_parameters"]["prompt"] == "海浪"


def test_submit_parses_both_task_id_shapes_and_codes():
    ok_top = media._submit_ok({"status": 200, "json": {"code": 0, "task_id": "t1"}})
    assert ok_top == {"ok": True, "task_id": "t1"}
    ok_nested = media._submit_ok({"status": 200, "json": {"data": {"task_id": "t2"}}})
    assert ok_nested == {"ok": True, "task_id": "t2"}
    assert media._submit_ok({"status": 200, "json": {"code": 1, "message": "bad"}})["status"] == 400
    assert media._submit_ok({"status": 200, "json": {"code": 0}})["status"] == 502
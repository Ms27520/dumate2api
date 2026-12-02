import json

from dumate2api import responses


def test_input_messages_instructions_and_content():
    body = {
        "instructions": "你是助手",
        "input": [
            {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "看图"},
                {"type": "input_image", "image_url": "data:image/png;base64,AA"},
            ]},
        ],
    }
    messages = responses.input_to_messages(body)
    assert messages[0] == {"role": "system", "content": "你是助手"}
    assert messages[1]["role"] == "user"
    assert messages[1]["content"][0] == {"type": "text", "text": "看图"}
    assert messages[1]["content"][1]["type"] == "image_url"


def test_function_call_and_output_roundtrip():
    body = {"input": [
        {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": '{"cmd":"ls"}'},
        {"type": "function_call_output", "call_id": "c1", "output": "ok"},
    ]}
    messages = responses.input_to_messages(body)
    assert messages[0]["role"] == "assistant"
    assert messages[0]["tool_calls"][0]["function"]["name"] == "shell"
    assert messages[1] == {"role": "tool", "tool_call_id": "c1", "content": "ok"}


def test_custom_tool_call_wrapped_as_single_input():
    body = {"input": [
        {"type": "custom_tool_call", "call_id": "c2", "name": "apply_patch", "input": "*** Begin Patch"},
        {"type": "custom_tool_call_output", "call_id": "c2", "output": "done"},
    ]}
    messages = responses.input_to_messages(body)
    assert json.loads(messages[0]["tool_calls"][0]["function"]["arguments"]) == {"input": "*** Begin Patch"}
    assert messages[1]["role"] == "tool"


def test_tools_and_reasoning_and_budget():
    body = {
        "model": "glm-5.4",
        "input": "hi",
        "tools": [{"type": "function", "name": "shell", "description": "run", "parameters": {"type": "object"}}],
        "tool_choice": {"type": "function", "name": "shell"},
        "reasoning": {"effort": "high"},
        "max_output_tokens": 200000,
    }
    model, chat = responses.responses_to_chat(body, stream=True, catalog_caps={"glm-5.4": 128000})
    assert model == "glm-5.4"
    assert chat["stream"] is True
    assert chat["max_tokens"] == 128000
    assert chat["reasoning_effort"] == "high"
    assert chat["tools"][0]["function"]["name"] == "shell"
    assert chat["tool_choice"] == {"type": "function", "function": {"name": "shell"}}


def test_openai_to_response_output_items():
    chat = {
        "id": "x",
        "model": "glm-54",
        "choices": [{"message": {
            "reasoning_content": "thinking",
            "content": "hello",
            "tool_calls": [{"id": "c1", "function": {"name": "shell", "arguments": '{"cmd":"ls"}'}}],
        }}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
                  "prompt_tokens_details": {"cached_tokens": 3},
                  "completion_tokens_details": {"reasoning_tokens": 2}},
    }
    out = responses.openai_to_response(chat, "glm-5.4")
    types = [item["type"] for item in out["output"]]
    assert types == ["reasoning", "function_call", "message"]
    assert out["output_text"] == "hello"
    assert out["usage"]["input_tokens_details"]["cached_tokens"] == 3
    assert out["usage"]["output_tokens_details"]["reasoning_tokens"] == 2


def _sse(*chunks):
    lines = [("data: " + json.dumps(c) + "\n").encode() for c in chunks]
    lines.append(b"data: [DONE]\n")
    return lines


def test_stream_text_and_tool_events():
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "想"}}]},
        {"choices": [{"delta": {"content": "你好"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1",
            "function": {"name": "shell", "arguments": '{"cmd":'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"ls"}'}}]}}],
         "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]
    stream = responses.ResponsesStream("glm-5.4")
    events = [(kind, payload) for kind, payload in stream.events(_sse(*chunks))]
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "response.created"
    assert "response.output_text.delta" in kinds
    assert "response.function_call_arguments.delta" in kinds
    assert "response.function_call_arguments.done" in kinds
    assert kinds[-1] == "response.completed"
    completed = events[-1][1]["response"]
    assert completed["status"] == "completed"
    assert completed["output_text"] == "你好"
    assert completed["usage"]["total_tokens"] == 3


def test_stream_truncated_arguments_is_incomplete():
    chunks = [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1",
            "function": {"name": "shell", "arguments": '{"cmd":"echo'}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "length"}]},
    ]
    stream = responses.ResponsesStream("glm-5.4")
    events = list(stream.events(_sse(*chunks)))
    completed = events[-1][1]["response"]
    assert completed["status"] == "incomplete"


def test_stream_error_before_upstream_bytes_fails():
    stream = responses.ResponsesStream("glm-5.4")
    events = list(stream.events((), error="backend down"))
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "response.created"
    assert kinds[-1] == "response.failed"
    assert events[-1][1]["response"]["error"]["message"] == "backend down"

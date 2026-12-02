"""OpenAI Responses API (/v1/responses) -> Chat Completions 适配层。

Codex 0.155+ 只支持 `wire_api = "responses"`（chat 已被移除），而搭子上游
只有 chat/completions。这里负责双向翻译：

- 请求：instructions / input（字符串或 item 数组）/ tools / tool_choice /
  max_output_tokens / reasoning.effort -> chat completions 请求
- 响应：chat completion -> Responses 对象；流式则把 chat SSE 翻译成
  response.created / output_item.added / output_text.delta /
  function_call_arguments.delta / response.completed 等事件

上游无状态：previous_response_id / store 不实现（Codex 在 store=false 时
会回传完整 input）。local_shell 等上游没有的工具跳过，由 Codex 侧 fallback。
"""

import json
import time
import uuid

from . import caps


def _rid(prefix):
    return f"{prefix}_{int(time.time() * 1000):x}{uuid.uuid4().hex[:8]}"


def _text_from_content(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
    return "\n".join(p for p in parts if p)


def _image_parts(content):
    """把 input_image / image_url 统一成 OpenAI image_url part（搭子上游认）。"""
    if not isinstance(content, list):
        return []
    out = []
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = part.get("type") or ""
        url = ""
        if kind in ("input_image", "image_url"):
            value = part.get("image_url")
            if isinstance(value, str):
                url = value
            elif isinstance(value, dict):
                url = value.get("url") or ""
            url = url or part.get("url") or ""
        if url:
            out.append({"type": "image_url", "image_url": {"url": url}})
    return out


def convert_tools(tools):
    if not isinstance(tools, list) or not tools:
        return None
    out = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") != "function":
            # local_shell / custom 等上游没有对应实现，留给 Codex 自己处理
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        if not fn.get("name"):
            continue
        out.append({
            "type": "function",
            "function": {
                "name": fn["name"],
                "description": fn.get("description") or "",
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            },
        })
    return out or None


def input_to_messages(body):
    messages = []
    instructions = body.get("instructions")
    if isinstance(instructions, str) and instructions.strip():
        messages.append({"role": "system", "content": instructions})

    payload = body.get("input")
    if isinstance(payload, str):
        if payload.strip():
            messages.append({"role": "user", "content": payload})
        return messages
    if not isinstance(payload, list):
        return messages

    pending_calls = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind in (None, "message"):
            role = item.get("role")
            role = "assistant" if role == "assistant" else ("system" if role in ("system", "developer") else "user")
            text = _text_from_content(item.get("content"))
            images = _image_parts(item.get("content")) if role == "user" else []
            if role == "system":
                if text:
                    messages.append({"role": "system", "content": text})
            elif images:
                parts = [{"type": "text", "text": text}] if text else []
                parts.extend(images)
                messages.append({"role": role, "content": parts})
            elif text:
                messages.append({"role": role, "content": text})
        elif kind == "function_call":
            call_id = item.get("call_id") or item.get("id") or _rid("call")
            arguments = item.get("arguments")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments if arguments is not None else {})
            pending_calls[call_id] = {
                "id": call_id,
                "type": "function",
                "function": {"name": item.get("name") or "", "arguments": arguments},
            }
        elif kind in ("function_call_output", "custom_tool_call_output"):
            call_id = item.get("call_id") or item.get("id") or ""
            if pending_calls:
                messages.append({"role": "assistant", "content": None,
                                 "tool_calls": list(pending_calls.values())})
                pending_calls.clear()
            output = item.get("output")
            if not isinstance(output, str):
                output = json.dumps(output if output is not None else "")
            messages.append({"role": "tool", "tool_call_id": call_id, "content": output})
        elif kind == "custom_tool_call":
            call_id = item.get("call_id") or item.get("id") or _rid("call")
            pending_calls[call_id] = {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": item.get("name") or "",
                    "arguments": json.dumps({"input": "" if item.get("input") is None else str(item.get("input"))}),
                },
            }
        # reasoning / local_shell_call 等：上游不认，丢弃
    if pending_calls:
        messages.append({"role": "assistant", "content": None, "tool_calls": list(pending_calls.values())})
    return messages


def responses_to_chat(body, stream, catalog_caps=None):
    model = body.get("model") or "deepseek-v4-pro"
    messages = input_to_messages(body)
    tools = convert_tools(body.get("tools"))
    request = {"model": model, "messages": messages, "stream": bool(stream)}
    if body.get("max_output_tokens") is not None:
        value, _cap, _clamped = caps.clamp(model, body["max_output_tokens"], catalog_caps)
        request["max_tokens"] = value
    if body.get("temperature") is not None:
        request["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        request["top_p"] = body["top_p"]
    reasoning = body.get("reasoning") if isinstance(body.get("reasoning"), dict) else {}
    if reasoning.get("effort") is not None:
        request["reasoning_effort"] = str(reasoning["effort"])
    if tools:
        request["tools"] = tools
        choice = body.get("tool_choice")
        if choice in ("auto", "none", "required"):
            request["tool_choice"] = choice
        elif isinstance(choice, dict) and choice.get("name"):
            request["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}}
        elif isinstance(choice, dict) and isinstance(choice.get("function"), dict) and choice["function"].get("name"):
            request["tool_choice"] = {"type": "function", "function": {"name": choice["function"]["name"]}}
    return model, request


def _usage_from(usage):
    usage = usage or {}
    cached = ((usage.get("prompt_tokens_details") or {}).get("cached_tokens")
              or usage.get("cached_tokens") or 0)
    reasoning = ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
                 or usage.get("reasoning_tokens") or 0)
    return {
        "input_tokens": usage.get("prompt_tokens") or 0,
        "input_tokens_details": {"cached_tokens": cached},
        "output_tokens": usage.get("completion_tokens") or 0,
        "output_tokens_details": {"reasoning_tokens": reasoning},
        "total_tokens": usage.get("total_tokens") or 0,
    }


def _arguments_text(arguments):
    if isinstance(arguments, str):
        return arguments
    if arguments is None:
        return ""
    return json.dumps(arguments, ensure_ascii=False)


def openai_to_response(chat, model):
    choice = (chat.get("choices") or [{}])[0] or {}
    message = choice.get("message") or {}
    output = []

    reasoning = message.get("reasoning_content")
    if reasoning:
        output.append({
            "type": "reasoning",
            "id": _rid("rs"),
            "summary": [{"type": "summary_text", "text": reasoning}],
        })

    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        output.append({
            "type": "function_call",
            "id": _rid("fc"),
            "call_id": call.get("id") or "",
            "name": fn.get("name") or "",
            "arguments": _arguments_text(fn.get("arguments")),
            "status": "completed",
        })

    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text") or "" for part in content if isinstance(part, dict))
    if content:
        output.append({
            "type": "message",
            "id": _rid("msg"),
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": content, "annotations": [], "logprobs": []}],
        })

    finish_reason = choice.get("finish_reason")
    truncated = any(
        truncated_arguments((call.get("function") or {}).get("arguments"))
        for call in message.get("tool_calls") or []
    )
    incomplete = finish_reason == "length" or truncated
    details = None
    if incomplete:
        details = {"reason": "max_output_tokens" if finish_reason == "length" else "tool_arguments_truncated"}

    return {
        "id": chat.get("id") or _rid("resp"),
        "object": "response",
        "created_at": chat.get("created") or int(time.time()),
        "status": "incomplete" if incomplete else "completed",
        "model": model or chat.get("model") or "",
        "output": output,
        "output_text": content or "",
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": _usage_from(chat.get("usage")),
        "error": None,
        "incomplete_details": details,
        "instructions": None,
        "metadata": {},
        "temperature": None,
        "top_p": None,
    }


def truncated_arguments(arguments):
    text = str(arguments or "").strip()
    if not text:
        return False
    try:
        value = json.loads(text)
        return not isinstance(value, (dict, list))
    except Exception:
        return True


class ResponsesStream:
    """把 chat SSE 增量翻译成 Responses SSE 事件。

    `events()` 是生成器：服务端逐个 `(event, payload)` 写出即可。收尾时
    根据 finish_reason / usage 决定 completed 还是 incomplete/failed。
    """

    def __init__(self, model, response_id=None, created_at=None):
        self.model = model or ""
        self.response_id = response_id or _rid("resp")
        self.created_at = created_at or int(time.time())
        self.seq = 0
        self.next_output_index = 0
        self.text_item = None
        self.text_index = -1
        self.text = ""
        self.reasoning_item = None
        self.reasoning_index = -1
        self.reasoning = ""
        self.reasoning_closed = False
        self.calls = {}
        self.usage = None
        self.finish_reason = None
        self.ended = False

    def _event(self, kind, payload):
        payload = dict(payload)
        payload.setdefault("type", kind)
        payload["sequence_number"] = self.seq
        self.seq += 1
        return kind, payload

    def _base(self, status, output=None):
        return {
            "id": self.response_id,
            "object": "response",
            "created_at": self.created_at,
            "status": status,
            "model": self.model,
            "output": output or [],
            "output_text": "",
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": None,
            "error": None,
            "incomplete_details": None,
            "instructions": None,
            "metadata": {},
            "temperature": None,
            "top_p": None,
        }

    def _close_reasoning(self):
        if not self.reasoning_item or self.reasoning_closed:
            return
        self.reasoning_closed = True
        yield self._event("response.reasoning_summary_text.done", {
            "item_id": self.reasoning_item,
            "output_index": self.reasoning_index,
            "summary_index": 0,
            "text": self.reasoning,
        })
        yield self._event("response.output_item.done", {
            "output_index": self.reasoning_index,
            "item": {"type": "reasoning", "id": self.reasoning_item,
                     "summary": [{"type": "summary_text", "text": self.reasoning}]},
        })

    def _close_text(self):
        if not self.text_item:
            return
        item_id, index = self.text_item, self.text_index
        self.text_item = None
        yield self._event("response.output_text.done", {
            "item_id": item_id,
            "output_index": index,
            "content_index": 0,
            "text": self.text,
        })
        yield self._event("response.output_item.done", {
            "output_index": index,
            "item": {"type": "message", "id": item_id, "status": "completed", "role": "assistant",
                     "content": [{"type": "output_text", "text": self.text,
                                  "annotations": [], "logprobs": []}]},
        })

    def _start_reasoning(self):
        self.reasoning_item = _rid("rs")
        self.reasoning_index = self.next_output_index
        self.next_output_index += 1
        yield self._event("response.output_item.added", {
            "output_index": self.reasoning_index,
            "item": {"type": "reasoning", "id": self.reasoning_item, "summary": []},
        })

    def _start_text(self):
        self.text_item = _rid("msg")
        self.text_index = self.next_output_index
        self.next_output_index += 1
        yield self._event("response.output_item.added", {
            "output_index": self.text_index,
            "item": {"type": "message", "id": self.text_item, "status": "in_progress",
                     "role": "assistant", "content": []},
        })
        yield self._event("response.content_part.added", {
            "item_id": self.text_item,
            "output_index": self.text_index,
            "content_index": 0,
            "part": {"type": "output_text", "text": "", "annotations": [], "logprobs": []},
        })

    def events(self, upstream_lines, error=None):
        yield self._event("response.created", {"response": self._base("in_progress")})
        yield self._event("response.in_progress", {"response": self._base("in_progress")})
        if error is not None:
            yield self._failed(error)
            return

        buffer = ""
        try:
            for raw in upstream_lines:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", "replace")
                buffer += raw
                lines = buffer.split("\n")
                buffer = lines.pop()
                for line in lines:
                    for event in self._consume_line(line):
                        yield event
        except Exception as exc:  # 上游流中途断开
            yield self._failed(str(exc))
            return

        if buffer.strip():
            for event in self._consume_line(buffer):
                yield event
        for event in self._close_reasoning():
            yield event
        for event in self._close_text():
            yield event
        for entry in self.calls.values():
            yield self._event("response.function_call_arguments.done", {
                "item_id": entry["item_id"],
                "output_index": entry["output_index"],
                "arguments": entry["args"],
            })
            yield self._event("response.output_item.done", {
                "output_index": entry["output_index"],
                "item": {"type": "function_call", "id": entry["item_id"],
                         "call_id": entry["id"], "name": entry["name"],
                         "arguments": entry["args"], "status": "completed"},
            })

        truncated = any(truncated_arguments(entry["args"]) for entry in self.calls.values())
        hit_length = self.finish_reason == "length"
        empty_truncated = not self.text and bool(self.finish_reason) \
            and self.finish_reason not in ("stop", "tool_calls")
        usage = self.usage or {}
        reasoning_tokens = ((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
                            or usage.get("reasoning_tokens") or 0)
        output_tokens = usage.get("completion_tokens") or 0
        reasoning_burned_all = (not self.text and reasoning_tokens > 0
                               and (hit_length or reasoning_tokens >= output_tokens))
        if reasoning_burned_all:
            failed = self._base("failed")
            failed.update({
                "usage": _usage_from(usage),
                "error": {"code": "reasoning_budget_exhausted",
                          "message": "模型把整轮输出预算全部用在思考上，未产出正文。"},
            })
            yield self._event("response.failed", {"response": failed})
            return

        incomplete = hit_length or empty_truncated or truncated
        final = self._base("incomplete" if incomplete else "completed")
        final.update({
            "output_text": self.text,
            "usage": _usage_from(usage),
            "incomplete_details": {"reason": "max_output_tokens"} if incomplete else None,
        })
        yield self._event("response.completed", {"response": final})

    def _failed(self, message):
        response = self._base("failed")
        response["error"] = {"code": "server_error", "message": str(message)[:500]}
        return self._event("response.failed", {"response": response})

    def _consume_line(self, line):
        line = line.strip()
        if not line.startswith("data: "):
            return
        data = line[6:].strip()
        if not data or data == "[DONE]":
            return
        try:
            chunk = json.loads(data)
        except Exception:
            return
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        choice = (chunk.get("choices") or [{}])[0] or {}
        if choice.get("finish_reason"):
            self.finish_reason = choice["finish_reason"]
        delta = choice.get("delta") or {}

        reasoning_delta = delta.get("reasoning_content")
        if reasoning_delta:
            if not self.reasoning_item:
                yield from self._start_reasoning()
            self.reasoning += reasoning_delta
            yield self._event("response.reasoning_summary_text.delta", {
                "item_id": self.reasoning_item,
                "output_index": self.reasoning_index,
                "summary_index": 0,
                "delta": reasoning_delta,
            })

        for call in delta.get("tool_calls") or []:
            index = call.get("index", 0)
            entry = self.calls.get(index)
            if entry is None:
                # function_call 与 reasoning 是并列 item，先收尾 reasoning，
                # 否则 Codex 会在 arguments.done 之前收到 reasoning 的 done。
                yield from self._close_reasoning()
                entry = {
                    "id": call.get("id") or _rid("call"),
                    "item_id": _rid("fc"),
                    "name": (call.get("function") or {}).get("name") or "",
                    "args": "",
                    "output_index": self.next_output_index,
                }
                self.next_output_index += 1
                self.calls[index] = entry
                yield self._event("response.output_item.added", {
                    "output_index": entry["output_index"],
                    "item": {"type": "function_call", "id": entry["item_id"],
                             "call_id": entry["id"], "name": entry["name"],
                             "arguments": "", "status": "in_progress"},
                })
            if call.get("id"):
                entry["id"] = call["id"]
            fn = call.get("function") or {}
            if fn.get("name"):
                entry["name"] = fn["name"]
            delta_args = fn.get("arguments") or ""
            if delta_args:
                entry["args"] += delta_args
                yield self._event("response.function_call_arguments.delta", {
                    "item_id": entry["item_id"],
                    "output_index": entry["output_index"],
                    "delta": delta_args,
                })

        content_delta = delta.get("content")
        if content_delta:
            if not self.text_item:
                yield from self._close_reasoning()
                yield from self._start_text()
            self.text += content_delta
            yield self._event("response.output_text.delta", {
                "item_id": self.text_item,
                "output_index": self.text_index,
                "content_index": 0,
                "delta": content_delta,
                "logprobs": [],
            })
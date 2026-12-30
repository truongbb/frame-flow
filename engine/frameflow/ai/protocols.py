"""Convert normalized workflow messages to provider request and response shapes."""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any
from uuid import uuid4

from frameflow.ai.contracts import AITurn
from frameflow.api.schemas.ai_connections import AIConnectionView
from frameflow.errors import ErrorCode, FrameFlowError, ValidationFailed

_AUDIO_FORMATS = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/mp3": "mp3", "audio/mpeg": "mp3"}


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _content_parts(content: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return content


def _media(part: dict[str, Any]) -> tuple[str, str]:
    mime, data = part["mime_type"], part["data_base64"]
    if not re.fullmatch(rf"{part['type']}/[A-Za-z0-9.+-]+", mime):
        raise ValidationFailed("The evidence MIME type does not match the message part")
    try:
        if not base64.b64decode(data, validate=True):
            raise ValueError
    except (ValueError, binascii.Error):
        raise ValidationFailed("The evidence does not contain valid base64 media") from None
    return mime, data


def _gemini_part(part: dict[str, Any]) -> dict[str, Any]:
    if part["type"] == "text":
        return {"text": part["text"]}
    if part["type"] in ("image", "audio", "video"):
        mime, data = _media(part)
        return {"inlineData": {"mimeType": mime, "data": data}}
    raise ValidationFailed("Unsupported Gemini message part")


def _function_result(content: object) -> dict[str, Any]:
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            pass
    return content if isinstance(content, dict) else {"result": content}


def _gemini_request(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    system_parts: list[dict[str, Any]] = []
    contents: list[dict[str, Any]] = []
    response_parts: list[dict[str, Any]] = []
    native_ids: set[str] = set()
    for message in messages:
        role = message["role"]
        if role != "tool" and response_parts:
            contents.append({"role": "user", "parts": response_parts})
            response_parts = []
        if role == "system":
            for part in _content_parts(message["content"]):
                if part["type"] != "text":
                    raise ValidationFailed("System messages must be text")
                system_parts.append({"text": part["text"]})
        elif role == "tool":
            result = {
                "name": message["name"],
                "response": _function_result(message["content"]),
            }
            call_id = message["tool_call_id"]
            if call_id in native_ids:
                result["id"] = call_id
            response_parts.append({"functionResponse": result})
        elif role == "assistant" and "provider_parts" in message:
            parts = message["provider_parts"]
            native_ids = {
                part["functionCall"]["id"]
                for part in parts
                if part.get("functionCall", {}).get("id")
            }
            contents.append({"role": "model", "parts": parts})
        elif role in ("assistant", "user"):
            parts = [_gemini_part(part) for part in _content_parts(message["content"])]
            # Normalized assistant history from an injected provider has no opaque parts.
            if role == "assistant":
                calls = message.get("tool_calls", [])
                native_ids = {call["id"] for call in calls}
                parts.extend(
                    {
                        "functionCall": {
                            "id": call["id"],
                            "name": call["name"],
                            "args": call["arguments"],
                        }
                    }
                    for call in calls
                )
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
        else:
            raise ValidationFailed("Unsupported AI conversation role")
    if response_parts:
        contents.append({"role": "user", "parts": response_parts})
    body: dict[str, Any] = {"contents": contents}
    if system_parts:
        body["systemInstruction"] = {"parts": system_parts}
    if tools:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": tool["name"],
                        "description": tool["description"],
                        "parametersJsonSchema": tool["parameters"],
                    }
                    for tool in tools
                ]
            }
        ]
    return body


def _chat_part(part: dict[str, Any]) -> dict[str, Any]:
    kind = part["type"]
    if kind == "text":
        return {"type": "text", "text": part["text"]}
    if kind in ("image", "audio"):
        mime, data = _media(part)
        if kind == "image":
            return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}
        audio_format = _AUDIO_FORMATS.get(mime)
        if audio_format:
            return {"type": "input_audio", "input_audio": {"data": data, "format": audio_format}}
    raise ValidationFailed("This chat protocol accepts images and WAV or MP3 audio")


def _anthropic_part(part: dict[str, Any]) -> dict[str, Any]:
    kind = part["type"]
    if kind == "text":
        return {"type": "text", "text": part["text"]}
    if kind == "image":
        mime, data = _media(part)
        return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}
    raise ValidationFailed("Anthropic Messages accepts text and image evidence")


def _anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    system: list[str] = []
    result: list[dict[str, Any]] = []
    for message in messages:
        role = message["role"]
        if role == "system":
            content = message["content"]
            if isinstance(content, str):
                system.append(content)
            else:
                system.extend(part["text"] for part in content if part["type"] == "text")
            continue
        if role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message["tool_call_id"],
                "content": message["content"] if isinstance(message["content"], str) else _json(message["content"]),
            }
            if result and result[-1]["role"] == "user":
                result[-1]["content"].append(block)
            else:
                result.append({"role": "user", "content": [block]})
            continue
        if role not in ("user", "assistant"):
            raise ValidationFailed("Unsupported Anthropic conversation role")
        if "provider_parts" in message and role == "assistant":
            content = message["provider_parts"]
        else:
            content = [_anthropic_part(part) for part in _content_parts(message.get("content", ""))]
            if role == "assistant":
                content.extend(
                    {"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["arguments"]}
                    for call in message.get("tool_calls", [])
                )
        result.append({"role": role, "content": content})
    return ("\n".join(system) if system else None), result


def _anthropic_request(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    system, normalized = _anthropic_messages(messages)
    body = {"messages": normalized, "max_tokens": 1024}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = [
            {"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
            for tool in tools
        ]
    return body


def _chat_message(message: dict[str, Any]) -> dict[str, Any]:
    role = message["role"]
    content = message.get("content")
    if role == "tool":
        return {
            "role": role,
            "tool_call_id": message["tool_call_id"],
            "content": content if isinstance(content, str) else _json(content),
        }
    if role not in ("system", "user", "assistant"):
        raise ValidationFailed("Unsupported AI conversation role")
    value = {
        "role": role,
        "content": [_chat_part(part) for part in content] if isinstance(content, list) else content,
    }
    if role == "assistant" and message.get("tool_calls"):
        if "provider_tool_calls" in message:
            value["tool_calls"] = message["provider_tool_calls"]
        else:
            value["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": _json(call["arguments"])},
                }
                for call in message["tool_calls"]
            ]
    if role == "assistant" and "reasoning_content" in message:
        value["reasoning_content"] = message["reasoning_content"]
    return value


def generation_request(
    connection: AIConnectionView, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> tuple[str, dict[str, Any]]:
    if connection.protocol == "gemini_native":
        return (
            f"{connection.base_url}/models/{connection.model}:generateContent",
            _gemini_request(messages, tools),
        )
    if connection.protocol == "anthropic_messages":
        body = _anthropic_request(messages, tools)
        body["model"] = connection.model
        return f"{connection.base_url}/messages", body
    body = {
        "model": connection.model,
        "messages": [_chat_message(message) for message in messages],
    }
    if tools:
        body["tools"] = [{"type": "function", "function": tool} for tool in tools]
    return f"{connection.base_url}/chat/completions", body


def _token_counts(usage: object, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(usage, dict):
        return {}
    normalized = ("input_tokens", "output_tokens", "total_tokens")
    return {
        target: usage[source]
        for source, target in zip(keys, normalized)
        if type(usage.get(source)) is int and usage[source] >= 0
    }


def _turn_usage(connection: AIConnectionView, data: dict[str, Any]) -> dict[str, Any]:
    if connection.protocol == "gemini_native":
        metadata = data.get("usageMetadata")
        usage = _token_counts(
            metadata, ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")
        )
        thoughts = metadata.get("thoughtsTokenCount") if isinstance(metadata, dict) else None
        if type(thoughts) is int and thoughts >= 0:
            usage["reasoning_tokens"] = thoughts
        return usage
    if connection.protocol == "anthropic_messages":
        return _token_counts(data.get("usage"), ("input_tokens", "output_tokens"))
    return _token_counts(data.get("usage"), ("prompt_tokens", "completion_tokens", "total_tokens"))


def _call(call_id: str, name: str, arguments: object) -> dict[str, Any]:
    if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
        raise ValueError
    if not isinstance(arguments, dict):
        raise TypeError
    # Reject non-JSON numbers before history can be persisted or dispatched.
    _json(arguments)
    return {"id": call_id, "name": name, "arguments": arguments}


def _gemini_turn(data: dict[str, Any], usage: dict[str, Any]) -> AITurn:
    candidate = data["candidates"][0]
    if candidate.get("finishReason") not in (None, "STOP"):
        raise ValueError
    parts = candidate["content"]["parts"]
    calls = []
    texts = []
    for part in parts:
        if "functionCall" in part:
            call = part["functionCall"]
            calls.append(
                _call(call.get("id") or f"gemini-{uuid4()}", call["name"], call.get("args", {}))
            )
        if "text" in part and not part.get("thought"):
            texts.append(part["text"])
    return AITurn(
        {
            "role": "assistant",
            "content": "\n".join(texts),
            "tool_calls": calls,
            "provider_parts": parts,
        },
        calls,
        usage,
    )


def _chat_turn(data: dict[str, Any], usage: dict[str, Any]) -> AITurn:
    choice = data["choices"][0]
    if choice.get("finish_reason") not in (None, "stop", "tool_calls"):
        raise ValueError
    message = choice["message"]
    wire_calls = message.get("tool_calls") or []
    calls = []
    for call in wire_calls:
        if call.get("type") != "function":
            raise ValueError
        function = call["function"]
        calls.append(_call(call["id"], function["name"], json.loads(function["arguments"])))
    if choice.get("finish_reason") == "tool_calls" and not calls:
        raise ValueError
    content = message.get("content")
    if content is not None and not isinstance(content, str):
        raise ValueError
    assistant = {"role": "assistant", "content": content, "tool_calls": calls}
    if wire_calls:
        assistant["provider_tool_calls"] = wire_calls
    if isinstance(message.get("reasoning_content"), str):
        assistant["reasoning_content"] = message["reasoning_content"]
    return AITurn(assistant, calls, usage)


def _anthropic_turn(data: dict[str, Any], usage: dict[str, Any]) -> AITurn:
    if data.get("stop_reason") not in (None, "end_turn", "tool_use"):
        raise ValueError
    parts = data["content"]
    calls = []
    texts = []
    for part in parts:
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif part.get("type") == "tool_use":
            calls.append(_call(part["id"], part["name"], part.get("input", {})))
    return AITurn(
        {"role": "assistant", "content": "\n".join(texts), "tool_calls": calls, "provider_parts": parts},
        calls,
        usage,
    )


def parse_turn(connection: AIConnectionView, data: dict[str, Any]) -> AITurn:
    usage = _turn_usage(connection, data)
    try:
        if connection.protocol == "gemini_native":
            turn = _gemini_turn(data, usage)
        elif connection.protocol == "anthropic_messages":
            turn = _anthropic_turn(data, usage)
        else:
            turn = _chat_turn(data, usage)
        if len({call["id"] for call in turn.tool_calls}) != len(turn.tool_calls):
            raise ValueError
        if not turn.tool_calls and not (turn.assistant_message["content"] or "").strip():
            raise ValueError
        return turn
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        raise FrameFlowError(
            ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
            "The model returned an incomplete or unsupported response",
            status_code=502,
            details={
                "response_received": True,
                "auto_retry": True,
                **({"usage": usage} if usage else {}),
            },
        ) from None

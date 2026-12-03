from abc import ABC, abstractmethod
import json
import re
import urllib.error
import urllib.request


def stream_openai_sse(url: str, headers: dict, payload: dict, timeout: float, on_chunk=None, error_prefix: str = "API"):
    """Stream deltas from an OpenAI-compatible SSE `/chat/completions` endpoint."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    tag_filter = ThinkTagStreamFilter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            while True:
                raw_line = response.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue
                choice0 = choices[0]
                delta = (choice0.get("delta") or {}).get("content")
                if delta is None:
                    delta = (choice0.get("message") or {}).get("content")
                if delta:
                    clean = tag_filter.feed(delta)
                    if clean:
                        if on_chunk:
                            on_chunk(clean)
                        yield clean
            trailing = tag_filter.flush()
            if trailing:
                if on_chunk:
                    on_chunk(trailing)
                yield trailing
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{error_prefix} HTTP Error {e.code}: {body}")


class ThinkTagStreamFilter:
    """Incrementally strips `<think>...</think>` blocks from streamed tokens."""

    def __init__(self):
        self._in_think = False
        self._pending = ""

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        text = self._pending + str(chunk)
        self._pending = ""
        out = []
        i = 0
        while i < len(text):
            if self._in_think:
                end = text.find("</think>", i)
                if end == -1:
                    # Keep at most partial "</think>" suffix
                    tail = min(len(text) - i, len("</think>") - 1)
                    self._pending = text[len(text) - tail:]
                    break
                self._in_think = False
                i = end + len("</think>")
            else:
                start = text.find("<think>", i)
                if start == -1:
                    # Hold only if trailing substring could be a prefix of "<think>"
                    hold = 0
                    for k in range(min(len("<think>") - 1, len(text) - i), 0, -1):
                        if "<think>".startswith(text[len(text) - k:]):
                            hold = k
                            break
                    if hold:
                        out.append(text[i:len(text) - hold])
                        self._pending = text[len(text) - hold:]
                    else:
                        out.append(text[i:])
                    break
                out.append(text[i:start])
                self._in_think = True
                i = start + len("<think>")
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._pending = ""
            return ""
        rem = self._pending
        self._pending = ""
        return rem


def strip_think_tags(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.DOTALL).strip()


class BaseModel(ABC):

    @abstractmethod
    def generate(self, prompt: str, timeout: float = None) -> str:
        pass
        
    def chat_with_tools(self, prompt: str, tool_schemas: list, executor, timeout: float = None) -> tuple[str, list[str]]:
        raise NotImplementedError()
        
    def is_healthy(self) -> bool:
        return True
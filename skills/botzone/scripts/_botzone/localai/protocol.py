"""Translate one LocalAI request at a time to the Botzone player protocol."""

import json

from .client import header

# LocalAI prefers simple I/O even for games that also define JSON moves.
COORDINATES = {
    "Amazons": ("x0", "y0", "x1", "y1", "x2", "y2"),
    "Ataxx": ("x0", "y0", "x1", "y1"),
}


def compact(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def coordinate_object(keys, text):
    try:
        values = list(map(int, text.split()))
    except ValueError:
        raise ValueError("Coordinates must be integers.") from None
    if len(values) != len(keys):
        raise ValueError(f"Expected {len(keys)} coordinates.")
    return dict(zip(keys, values))


def coordinate_line(keys, obj):
    if not isinstance(obj, dict) or not all(type(obj.get(k)) is int for k in keys):
        raise ValueError(f"Expected {len(keys)} coordinates.")
    return " ".join(str(obj[k]) for k in keys)


class Conversation:
    def __init__(self, game, protocol):
        self.keys = COORDINATES.get(game)
        self.json = protocol == "json"
        self.requests = []
        self.responses = []
        self.saved = {}
        self.wire_json = False

    def receive(self, raw, continuing):
        request = raw
        self.wire_json = False
        if self.json or raw.lstrip().startswith(("{", "[", '"')):
            try:
                request = json.loads(raw)
                self.wire_json = True
            except json.JSONDecodeError:
                # LocalAI also carries unquoted simple moves on the same wire.
                pass
        if self.keys:
            if isinstance(request, dict) and set(request) == {"request"}:
                request = request["request"]
            if self.json and isinstance(request, str):
                request = coordinate_object(self.keys, request)
            elif not self.json and isinstance(request, dict):
                request = coordinate_line(self.keys, request)
        if not self.json and (not isinstance(request, str) or not request.strip()
                              or "\n" in request or "\r" in request):
            raise ValueError("Cannot convert this request to simple I/O. Check the game and protocol.")
        self.requests.append(request)
        if self.json:
            value = request if continuing else dict(requests=self.requests, responses=self.responses, **self.saved)
            return compact(value) + "\n"
        if continuing:
            return request + "\n"
        lines = [str(len(self.requests))]
        for pair in zip(self.requests, self.responses):
            lines.extend(pair)
        lines.extend([request, self.saved.get("data", ""), self.saved.get("globaldata", "")])
        return "\n".join(lines) + "\n"

    def reply(self, lines, persistent):
        if not lines or not lines[0].strip():
            raise ValueError("The local engine returned no response.")
        if self.json:
            if len(lines) != 1:
                raise ValueError("A JSON response must occupy exactly one line.")
            item = json.loads(lines[0])
            if not isinstance(item, dict) or "response" not in item:
                raise ValueError("The JSON reply is missing the response field.")
            response = item["response"]
            self.saved = {key: item[key] for key in ("data", "globaldata") if key in item}
        else:
            response = lines[0]
            # The second line is debug text. Only data and globaldata are fed back.
            self.saved = dict(data=lines[2] if len(lines) > 2 else "", globaldata="\n".join(lines[3:]))
        if persistent:
            self.saved.clear()
        self.responses.append(response)
        if self.keys and self.wire_json and not self.json:
            response = coordinate_object(self.keys, response)
        elif self.keys and not self.wire_json and self.json:
            response = coordinate_line(self.keys, response)
        if self.wire_json:
            response = compact(response)
        elif not isinstance(response, str):
            raise ValueError("Botzone expects simple I/O. No JSON adapter is available for this game.")
        if not response.strip() or len(response) > 8192:
            raise ValueError("The local engine response is empty or too long.")
        return header(response)

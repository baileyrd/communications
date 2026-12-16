"""Independent second implementation of the Communications 0.1-draft contract (#797, M04).

Written from docs/CONTRACT-SCHEMA.txt and docs/RECORD-SCHEMA.txt only; the Rust sources were
not read while writing it. Python standard library only. Supports the JSON control and CSR/1.
CBOR is not implemented here (generic CBOR interoperability is not claimed; see WIRE-FORMATS.md).

API: decode_json / encode_json / decode_csr / encode_csr. Every failure raises Reject.
"""
from __future__ import annotations

import json
import re
import struct

VERSION = "0.1-draft"
MAX_PAYLOAD = 1_048_576
MAX_TEXT = 65_536
MAX_COUNT = 4_096
I64 = (-(1 << 63), (1 << 63) - 1)
LITERALS = {"boolean": bool, "text": str, "integer": int}
SHA = re.compile(r"[0-9a-f]{64}")


class Reject(ValueError):
    """The payload is not a valid contract."""


def _need(ok: bool, why: str) -> None:
    if not ok:
        raise Reject(why)


def _is_int(v: object) -> bool:
    return type(v) is int and I64[0] <= v <= I64[1]


def _text(v: object, what: str) -> str:
    _need(type(v) is str, f"{what}: not text")
    _need(not any(0xD800 <= ord(c) <= 0xDFFF for c in v), f"{what}: lone surrogate")
    _need(len(v.encode("utf-8")) <= MAX_TEXT, f"{what}: text too long")
    return v


def _exact(obj: object, keys: tuple[str, ...], what: str) -> dict:
    _need(type(obj) is dict, f"{what}: not an object")
    _need(set(obj) == set(keys), f"{what}: fields must be exactly {keys}")
    return obj


def validate(c: dict) -> dict:
    """Structural and referential validation of a parsed contract; returns it unchanged."""
    _exact(c, ("version", "entities", "relations", "evidence", "assertions"), "contract")
    _need(c["version"] == VERSION, "unknown version")
    ents, rels, evid, asserts = c["entities"], c["relations"], c["evidence"], c["assertions"]
    for name, m in (("entities", ents), ("relations", rels), ("evidence", evid)):
        _need(type(m) is dict, f"{name}: bad map")
    _need(type(asserts) is list, "assertions: bad list")
    for k, e in ents.items():
        _text(k, "entity id")
        _text(_exact(e, ("kind",), "entity")["kind"], "entity kind")
    for k, r in rels.items():
        _text(k, "relation id")
        _exact(r, ("subject_kind", "object_kind"), "relation")
        _text(r["subject_kind"], "subject_kind")
        _text(r["object_kind"], "object_kind")
    for k, e in evid.items():
        _text(k, "evidence id")
        _exact(e, ("sha256", "locator"), "evidence")
        _need(type(e["sha256"]) is str and SHA.fullmatch(e["sha256"]), "bad sha256")
        _text(e["locator"], "locator")
    seen: set[str] = set()
    for a in asserts:
        _validate_assertion(_exact(a, ("id", "subject", "predicate", "object", "uncertainty",
                                       "provenance", "times"), "assertion"), ents, rels, evid, seen)
    return c


def _validate_assertion(a: dict, ents: dict, rels: dict, evid: dict, seen: set[str]) -> None:
    aid = _text(a["id"], "assertion id")
    _need(aid not in seen, "duplicate assertion id")
    seen.add(aid)
    _need(type(a["subject"]) is str and a["subject"] in ents, "unresolved subject")
    _need(type(a["predicate"]) is str and a["predicate"] in rels, "unresolved predicate")
    rel = rels[a["predicate"]]
    _need(ents[a["subject"]]["kind"] == rel["subject_kind"], "subject kind mismatch")
    obj = _exact(a["object"], ("type", "value"), "object")
    if obj["type"] == "entity":
        _need(type(obj["value"]) is str and obj["value"] in ents, "unresolved object")
        _need(ents[obj["value"]]["kind"] == rel["object_kind"], "object kind mismatch")
    else:
        _need(type(obj["type"]) is str and obj["type"] in LITERALS, "unknown object type")
        _need(rel["object_kind"] == obj["type"], "object kind mismatch")
        if obj["type"] == "integer":
            _need(_is_int(obj["value"]), "integer out of range")
        else:
            _need(type(obj["value"]) is LITERALS[obj["type"]], "object value type")
            if obj["type"] == "text":
                _text(obj["value"], "object text")
    u = a["uncertainty"]
    _need(type(u) is dict and u.get("kind") in ("unknown", "confidence"), "bad uncertainty")
    if u["kind"] == "unknown":
        _exact(u, ("kind",), "uncertainty")
    else:
        _exact(u, ("kind", "permille"), "uncertainty")
        _need(type(u["permille"]) is int and 0 <= u["permille"] <= 1000, "permille out of range")
    p = _exact(a["provenance"], ("asserted_by", "method", "evidence"), "provenance")
    _need(type(p["asserted_by"]) is str and p["asserted_by"] in ents, "unresolved asserted_by")
    _need(p["method"] in ("observed", "reported", "inferred"), "bad method")
    refs = p["evidence"]
    _need(type(refs) is list and refs, "evidence refs empty")
    _need(all(type(r) is str and r in evid for r in refs), "unresolved evidence")
    _need(len(set(refs)) == len(refs), "duplicate evidence ref")
    t = _exact(a["times"], ("event_ms", "record_ms", "interpretation_ms"), "times")
    _need(t["event_ms"] is None or _is_int(t["event_ms"]), "bad event_ms")
    _need(_is_int(t["record_ms"]) and _is_int(t["interpretation_ms"]), "bad time")


# ---- JSON ----------------------------------------------------------------------------------

def _no_dupes(pairs: list[tuple[str, object]]) -> dict:
    d = dict(pairs)
    _need(len(d) == len(pairs), "duplicate key")
    return d


def _no_float(s: str) -> object:
    raise Reject("float not allowed")


def _int(s: str) -> int:
    # "-0" is a JSON integer but serde reads it as the float -0.0 and the Rust probe rejects it;
    # the spec is silent, so the stricter reading is used (finding F1 in docs/M04-VALIDATION.md).
    _need(s != "-0", "negative zero")
    return int(s)


def _no_const(s: str) -> object:
    raise Reject("non-finite number")


def decode_json(data: bytes) -> dict:
    _need(len(data) <= MAX_PAYLOAD, "payload exceeds 1 MiB")
    try:
        text = data.decode("utf-8")
        _need(not text.startswith("﻿"), "byte order mark")
        c = json.loads(text, object_pairs_hook=_no_dupes, parse_float=_no_float, parse_int=_int,
                       parse_constant=_no_const)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise Reject(f"not JSON: {e}") from e
    return validate(c)


def _canon(c: dict) -> dict:
    out = {"version": c["version"],
           "entities": {k: {"kind": v["kind"]} for k, v in sorted(c["entities"].items())},
           "relations": {k: {"subject_kind": v["subject_kind"], "object_kind": v["object_kind"]}
                         for k, v in sorted(c["relations"].items())},
           "evidence": {k: {"sha256": v["sha256"], "locator": v["locator"]}
                        for k, v in sorted(c["evidence"].items())},
           "assertions": []}
    for a in sorted(c["assertions"], key=lambda a: a["id"]):
        u, p, t = a["uncertainty"], a["provenance"], a["times"]
        out["assertions"].append({
            "id": a["id"], "subject": a["subject"], "predicate": a["predicate"],
            "object": {"type": a["object"]["type"], "value": a["object"]["value"]},
            "uncertainty": {"kind": "unknown"} if u["kind"] == "unknown"
            else {"kind": "confidence", "permille": u["permille"]},
            "provenance": {"asserted_by": p["asserted_by"], "method": p["method"],
                           "evidence": sorted(p["evidence"])},
            "times": {"event_ms": t["event_ms"], "record_ms": t["record_ms"],
                      "interpretation_ms": t["interpretation_ms"]}})
    return out


def encode_json(c: dict) -> bytes:
    out = json.dumps(_canon(validate(c)), ensure_ascii=False, separators=(",", ":")).encode()
    _need(len(out) <= MAX_PAYLOAD, "payload exceeds 1 MiB")
    return out


# ---- CSR/1 ---------------------------------------------------------------------------------

MAGIC = b"CSR\x01"
METHODS = ("observed", "reported", "inferred")


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.d, self.i = data, 0

    def take(self, n: int) -> bytes:
        _need(self.i + n <= len(self.d), "truncated")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u8(self) -> int:
        return self.take(1)[0]

    def count(self) -> int:
        n = struct.unpack("<I", self.take(4))[0]
        _need(n <= MAX_COUNT, "count over limit")
        return n

    def text(self) -> str:
        n = struct.unpack("<I", self.take(4))[0]
        _need(n <= MAX_TEXT, "text over limit")
        try:
            return self.take(n).decode("utf-8")
        except UnicodeDecodeError as e:
            raise Reject("invalid UTF-8") from e

    def i64(self) -> int:
        return struct.unpack("<q", self.take(8))[0]

    def tag(self, want: int) -> None:
        _need(self.u8() == want, "unknown or misplaced tag")


def _sorted_unique(keys: list[str], what: str) -> None:
    _need(all(a < b for a, b in zip(keys, keys[1:])), f"{what}: not sorted and unique")


def decode_csr(data: bytes) -> dict:
    _need(len(data) <= MAX_PAYLOAD, "payload exceeds 1 MiB")
    r = _Reader(data)
    _need(r.take(4) == MAGIC, "bad magic")
    _need(r.text() == VERSION, "unknown version")
    ents, rels, evid, asserts = {}, {}, {}, []
    for _ in range(r.count()):
        r.tag(0x10)
        k = r.text()
        _put(ents, k, {"kind": r.text()}, "entities")
    for _ in range(r.count()):
        r.tag(0x11)
        k = r.text()
        _put(rels, k, {"subject_kind": r.text(), "object_kind": r.text()}, "relations")
    for _ in range(r.count()):
        r.tag(0x12)
        k = r.text()
        _put(evid, k, {"sha256": r.take(32).hex(), "locator": r.text()}, "evidence")
    for _ in range(r.count()):
        asserts.append(_read_assertion(r))
        _need(len(asserts) < 2 or asserts[-2]["id"] < asserts[-1]["id"], "assertions: order")
    _need(r.i == len(data), "trailing bytes")
    for a in asserts:
        refs = a["provenance"]["evidence"]
        _sorted_unique(refs, "evidence refs")
    return validate({"version": VERSION, "entities": ents, "relations": rels, "evidence": evid,
                     "assertions": asserts})


def _put(m: dict, key: str, value: dict, what: str) -> None:
    """Insert keeping the wire order strictly increasing (so unique and sorted)."""
    _need(not m or next(reversed(m)) < key, f"{what}: not sorted and unique")
    m[key] = value


def _read_assertion(r: _Reader) -> dict:
    r.tag(0x13)
    aid, subj, pred = r.text(), r.text(), r.text()
    ot = r.u8()
    if ot == 0x20:
        obj = {"type": "entity", "value": r.text()}
    elif ot == 0x21:
        b = r.u8()
        _need(b in (0, 1), "bad boolean byte")
        obj = {"type": "boolean", "value": bool(b)}
    elif ot == 0x22:
        obj = {"type": "text", "value": r.text()}
    elif ot == 0x23:
        obj = {"type": "integer", "value": r.i64()}
    else:
        raise Reject("unknown object tag")
    ut = r.u8()
    if ut == 0:
        unc = {"kind": "unknown"}
    elif ut == 1:
        unc = {"kind": "confidence", "permille": struct.unpack("<H", r.take(2))[0]}
    else:
        raise Reject("unknown uncertainty tag")
    by = r.text()
    m = r.u8()
    _need(m < len(METHODS), "unknown method")
    refs = [r.text() for _ in range(r.count())]
    et = r.u8()
    _need(et in (0, 1), "bad event tag")
    event = r.i64() if et == 1 else None
    return {"id": aid, "subject": subj, "predicate": pred, "object": obj, "uncertainty": unc,
            "provenance": {"asserted_by": by, "method": METHODS[m], "evidence": refs},
            "times": {"event_ms": event, "record_ms": r.i64(), "interpretation_ms": r.i64()}}


def _t(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<I", len(b)) + b


def encode_csr(c: dict) -> bytes:
    c = _canon(validate(c))
    # The 4,096 cap is a CSR/1 rule (RECORD-SCHEMA.txt); JSON and CBOR do not enforce it.
    _need(max(len(c["entities"]), len(c["relations"]), len(c["evidence"]), len(c["assertions"]),
              *(len(a["provenance"]["evidence"]) for a in c["assertions"]), 0) <= MAX_COUNT,
          "record collection exceeds 4096")
    out = [MAGIC, _t(VERSION)]
    out.append(struct.pack("<I", len(c["entities"])))
    out += [b"\x10" + _t(k) + _t(v["kind"]) for k, v in c["entities"].items()]
    out.append(struct.pack("<I", len(c["relations"])))
    out += [b"\x11" + _t(k) + _t(v["subject_kind"]) + _t(v["object_kind"])
            for k, v in c["relations"].items()]
    out.append(struct.pack("<I", len(c["evidence"])))
    out += [b"\x12" + _t(k) + bytes.fromhex(v["sha256"]) + _t(v["locator"])
            for k, v in c["evidence"].items()]
    out.append(struct.pack("<I", len(c["assertions"])))
    for a in c["assertions"]:
        o, u, p, t = a["object"], a["uncertainty"], a["provenance"], a["times"]
        ob = {"entity": lambda v: b"\x20" + _t(v), "boolean": lambda v: b"\x21" + bytes([v]),
              "text": lambda v: b"\x22" + _t(v),
              "integer": lambda v: b"\x23" + struct.pack("<q", v)}[o["type"]](o["value"])
        ub = b"\x00" if u["kind"] == "unknown" else b"\x01" + struct.pack("<H", u["permille"])
        ev = b"\x00" if t["event_ms"] is None else b"\x01" + struct.pack("<q", t["event_ms"])
        out.append(b"\x13" + _t(a["id"]) + _t(a["subject"]) + _t(a["predicate"]) + ob + ub
                   + _t(p["asserted_by"]) + bytes([METHODS.index(p["method"])])
                   + struct.pack("<I", len(p["evidence"])) + b"".join(_t(e) for e in p["evidence"])
                   + ev + struct.pack("<qq", t["record_ms"], t["interpretation_ms"]))
    data = b"".join(out)
    _need(len(data) <= MAX_PAYLOAD, "payload exceeds 1 MiB")
    return data

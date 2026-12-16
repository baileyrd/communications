"""M04 (#797) cross-implementation tests: the independent Python codec against the Rust probe.

    python3 scripts/test-m04-interop.py            # run the tests
    M04_WRITE=1 python3 scripts/test-m04-interop.py  # regenerate fixtures/m04/{negative,mutants,accept}.json

fixtures/m04/positive.json is written by Rust (M04_WRITE=1 cargo test --test m04_interop); the other
two are written here. tests/m04_interop.rs checks the same files against the Rust codecs.
"""
from __future__ import annotations

import base64
import copy
import json
import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import m04_interop as m  # noqa: E402

FX = ROOT / "fixtures" / "m04"
BASE = json.loads((ROOT / "fixtures" / "contract.json").read_text())
EXT = json.loads((FX / "extremes.contract.json").read_text())
b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731


def jb(o: object) -> bytes:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode()


# ---- negatives -----------------------------------------------------------------------------

def _mut(path: tuple, value: object, base: dict = BASE) -> bytes:
    c = copy.deepcopy(base)
    node = c
    for p in path[:-1]:
        node = node[p]
    if value is DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return jb(c)


DELETE = object()
A1 = ("assertions", 0)
JSON_NEG: list[tuple[str, bytes]] = [
    ("empty", b""), ("array", b"[]"), ("null", b"null"),
    ("unknown top field", _mut(("extra",), 1)),
    ("missing top field", _mut(("evidence",), DELETE)),
    ("unknown nested field", _mut((*A1, "times", "extra"), 1)),
    ("missing event_ms", _mut((*A1, "times", "event_ms"), DELETE)),
    ("version 0.2", _mut(("version",), "0.2")),
    ("version null", _mut(("version",), None)),
    ("permille 1001", _mut((*A1, "uncertainty", "permille"), 1001)),
    ("permille -1", _mut((*A1, "uncertainty", "permille"), -1)),
    ("permille true", _mut((*A1, "uncertainty", "permille"), True)),
    ("permille float", _mut((*A1, "uncertainty", "permille"), 800.5)),
    ("unknown with permille", _mut((*A1, "uncertainty"), {"kind": "unknown", "permille": 1})),
    ("record_ms 2^63", _mut((*A1, "times", "record_ms"), 1 << 63)),
    ("record_ms string", _mut((*A1, "times", "record_ms"), "1")),
    ("event_ms float", _mut((*A1, "times", "event_ms"), 1.5)),
    ("sha uppercase", _mut(("evidence", "e1", "sha256"), "A" * 64)),
    ("sha 63 chars", _mut(("evidence", "e1", "sha256"), "a" * 63)),
    ("dangling subject", _mut((*A1, "subject"), "nope")),
    ("dangling predicate", _mut((*A1, "predicate"), "nope")),
    ("dangling asserted_by", _mut((*A1, "provenance", "asserted_by"), "nope")),
    ("dangling evidence", _mut((*A1, "provenance", "evidence"), ["nope"])),
    ("empty evidence list", _mut((*A1, "provenance", "evidence"), [])),
    ("duplicate evidence ref", _mut((*A1, "provenance", "evidence"), ["e1", "e1"])),
    ("subject kind mismatch", _mut((*A1, "subject"), "r1")),
    ("object type mismatch", _mut((*A1, "object"), {"type": "text", "value": "x"})),
    ("object value type", _mut((*A1, "object", "value"), "true")),
    ("unknown object type", _mut((*A1, "object", "type"), "float")),
    ("entity object wrong kind", _mut(("assertions", 1, "object", "value"), "observer")),
    ("bad method", _mut((*A1, "provenance", "method"), "guessed")),
    ("duplicate assertion id", _mut(("assertions", 1, "id"), "a1")),
]
_raw = json.dumps(BASE, separators=(",", ":"), ensure_ascii=False)
JSON_NEG += [
    ("duplicate top key", _raw.replace('"version":', '"version":"0.1-draft","version":', 1).encode()),
    ("duplicate nested key", _raw.replace('"kind":"person"', '"kind":"person","kind":"valve"', 1).encode()),
    ("duplicate entity id", _raw.replace('"r1":{', '"v1":{"kind":"room"},"r1":{', 1).encode()),
    ("trailing garbage", _raw.encode() + b" x"),
    ("two documents", _raw.encode() + _raw.encode()),
    ("byte order mark", b"\xef\xbb\xbf" + _raw.encode()),
    ("invalid utf-8", _raw.replace("fixtures", "fix\x00").encode().replace(b"fix\x00", b"fix\xff")),
    ("lone surrogate", _raw.replace("fixtures/observation.txt", "\\ud800").encode()),
    ("NaN", _raw.replace("800", "NaN", 1).encode()),
    ("leading zero", _raw.replace("800", "0800", 1).encode()),
    ("exponent as float", _raw.replace("800", "8e2", 1).encode()),
    ("negative zero integer", _raw.replace('"record_ms":1700000001000', '"record_ms":-0', 1).encode()),
    ("oversize 1 MiB + 1", _raw.encode() + b" " * (m.MAX_PAYLOAD - len(_raw) + 1)),
]

_t = m._t


def _raw_csr(ents: list, rels: list, evid: list, asserts: list[bytes], version: str = m.VERSION,
             magic: bytes = m.MAGIC) -> bytes:
    out = [magic, _t(version), struct.pack("<I", len(ents))]
    out += [b"\x10" + _t(i) + _t(k) for i, k in ents]
    out.append(struct.pack("<I", len(rels)))
    out += [b"\x11" + _t(i) + _t(s) + _t(o) for i, s, o in rels]
    out.append(struct.pack("<I", len(evid)))
    out += [b"\x12" + _t(i) + bytes.fromhex(h) + _t(loc) for i, h, loc in evid]
    out.append(struct.pack("<I", len(asserts)))
    return b"".join(out + asserts)


def _rec(aid: str = "a1", obj: bytes = b"\x21\x01", unc: bytes = b"\x00", method: int = 1,
         refs: tuple = ("e1",), event: bytes = b"\x00") -> bytes:
    return (b"\x13" + _t(aid) + _t("v1") + _t("open") + obj + unc + _t("observer") + bytes([method])
            + struct.pack("<I", len(refs)) + b"".join(_t(r) for r in refs) + event
            + struct.pack("<qq", 1, 2))


E = [("observer", "person"), ("v1", "valve")]
R = [("open", "valve", "boolean")]
V = [("e1", "ab" * 32, "loc")]


def _good(**kw) -> bytes:
    return _raw_csr(E, R, V, [_rec()], **kw)


CSR_BASE = m.encode_csr(BASE)
CSR_NEG: list[tuple[str, bytes]] = [
    ("empty", b""),
    ("bad magic revision", _good(magic=b"CSR\x02")), ("bad magic", _good(magic=b"XSR\x01")),
    ("version 0.2", _good(version="0.2")), ("trailing byte", _good() + b"\x00"),
    ("boolean byte 2", _raw_csr(E, R, V, [_rec(obj=b"\x21\x02")])),
    ("unknown object tag", _raw_csr(E, R, V, [_rec(obj=b"\x24")])),
    ("unknown uncertainty tag", _raw_csr(E, R, V, [_rec(unc=b"\x02")])),
    ("permille 1001", _raw_csr(E, R, V, [_rec(unc=b"\x01" + struct.pack("<H", 1001))])),
    ("method 3", _raw_csr(E, R, V, [_rec(method=3)])),
    ("event tag 2", _raw_csr(E, R, V, [_rec(event=b"\x02")])),
    ("empty evidence list", _raw_csr(E, R, V, [_rec(refs=())])),
    ("duplicate evidence ref", _raw_csr(E, R, V, [_rec(refs=("e1", "e1"))])),
    ("dangling evidence", _raw_csr(E, R, V, [_rec(refs=("e9",))])),
    ("entities unsorted", _raw_csr(E[::-1], R, V, [_rec()])),
    ("entities duplicate", _raw_csr(E + [E[1]], R, V, [_rec()])),
    ("evidence refs unsorted", _raw_csr(E, R, V + [("e2", "00" * 32, "l")], [_rec(refs=("e2", "e1"))])),
    ("assertions unsorted", _raw_csr(E, R, V, [_rec("a2"), _rec("a1")])),
    ("assertions duplicate id", _raw_csr(E, R, V, [_rec(), _rec()])),
    ("kind mismatch", _raw_csr([("observer", "person"), ("v1", "room")], R, V, [_rec()])),
    ("count 4097 with no data", m.MAGIC + _t(m.VERSION) + struct.pack("<I", 4097)),
    ("text length 2^32-1", m.MAGIC + _t(m.VERSION) + struct.pack("<I", 1) + b"\x10"
     + struct.pack("<I", 0xFFFFFFFF)),
    ("text length 65537", m.MAGIC + _t(m.VERSION) + struct.pack("<I", 1) + b"\x10"
     + struct.pack("<I", 65537) + b"a" * 65537 + _t("k")),
    ("invalid utf-8 id", _good().replace(b"observer", b"observ\xff\xff", 1)),
    ("oversize 1 MiB + 1", CSR_BASE + b"\x00" * (m.MAX_PAYLOAD - len(CSR_BASE) + 1)),
] + [(f"truncated at {n}", CSR_BASE[:n]) for n in list(range(1, len(CSR_BASE), 9)) + [len(CSR_BASE) - 1]]


def build_negative() -> list[dict]:
    rows = [{"format": "json", "name": n, "b64": b64(b)} for n, b in JSON_NEG]
    rows += [{"format": "csr", "name": n, "b64": b64(b)} for n, b in CSR_NEG]
    return rows


# ---- semantic (valid -> valid) mutants -----------------------------------------------------

def _edit(base: dict, fn) -> dict:
    c = copy.deepcopy(base)
    fn(c)
    return c


def _set(path: tuple, value: object):
    def go(c: dict) -> None:
        node = c
        for p in path[:-1]:
            node = node[p]
        node[path[-1]] = value
    return go


def _swap_times(c: dict) -> None:
    t = c["assertions"][0]["times"]
    t["record_ms"], t["interpretation_ms"] = t["interpretation_ms"], t["record_ms"]


def _conflict(c: dict) -> None:
    a = copy.deepcopy(c["assertions"][0])
    a["id"], a["object"]["value"] = "a1b", False
    c["assertions"].append(a)


def _second_evidence(c: dict) -> None:
    c["evidence"]["e2"] = {"sha256": "1" * 64, "locator": "other"}
    c["assertions"][0]["provenance"]["evidence"] = ["e2"]


MUTANTS: list[tuple[str, str, object]] = [
    ("swap record and interpretation time", "base", _swap_times),
    ("confidence 800 to 200", "base", _set((*A1, "uncertainty", "permille"), 200)),
    ("confidence to unknown", "base", _set((*A1, "uncertainty"), {"kind": "unknown"})),
    ("method reported to observed", "base", _set((*A1, "provenance", "method"), "observed")),
    ("object true to false", "base", _set((*A1, "object", "value"), False)),
    ("asserter swapped to v1", "base", _set((*A1, "provenance", "asserted_by"), "v1")),
    ("evidence ref e1 to e2", "base", _second_evidence),
    ("event time to null", "base", _set((*A1, "times", "event_ms"), None)),
    ("evidence locator changed", "base", _set(("evidence", "e1", "locator"), "fixtures/other.txt")),
    ("evidence digest one digit", "base", _set(("evidence", "e1", "sha256"), "5" + BASE["evidence"]["e1"]["sha256"][1:])),
    ("drop second assertion", "base", lambda c: c["assertions"].pop()),
    ("add conflicting assertion", "base", _conflict),
    ("text NFC to NFD", "extremes", _set(("assertions", 2, "object", "value"), "é ≠ é\n\\\"\u0000\U0001F600")),
    ("integer max to max-1", "extremes", _set(("assertions", 3, "object", "value"), (1 << 63) - 2)),
    ("integer min to min+1", "extremes", _set(("assertions", 4, "object", "value"), -(1 << 63) + 1)),
    ("empty text to space", "extremes", _set(("assertions", 6, "object", "value"), " ")),
]


def _shuffled(o: object) -> object:
    """Valid non-canonical input: reversed key order (assertion list order kept)."""
    if isinstance(o, dict):
        return {k: _shuffled(v) for k, v in reversed(list(o.items()))}
    if isinstance(o, list):
        return [_shuffled(v) for v in o]
    return o


def build_mutants() -> list[dict]:
    bases = {"base": BASE, "extremes": EXT}
    rows = []
    for name, b, fn in MUTANTS:
        c = _edit(bases[b], fn)
        rows.append({"name": name, "base": b, "input": json.dumps(_shuffled(c), indent=1, ensure_ascii=False),
                     "canonical": m.encode_json(c).decode(), "csr_b64": b64(m.encode_csr(c))})
    return rows


_pretty = json.dumps(BASE, indent="\t")
_canon_base = m.encode_json(BASE).decode()
ACCEPT_IN: list[tuple[str, bytes]] = [
    ("tab indent and newlines", _pretty.encode()),
    ("CRLF whitespace", _pretty.replace("\n", "\r\n").encode()),
    ("escaped slash and unicode", _raw.replace("fixtures/observation.txt", "fixtures\\/obs\\u00e9").encode()),
    ("ascii-escaped astral pair", _raw.replace("fixtures/observation.txt", "\\ud83d\\ude00").encode()),
    ("escaped NUL in text", _raw.replace("fixtures/observation.txt", "a\\u0000b").encode()),
]


def build_accept() -> list[dict]:
    return [{"name": n, "b64": b64(b), "canonical": m.encode_json(m.decode_json(b)).decode()}
            for n, b in ACCEPT_IN]


def load(name: str) -> list[dict]:
    return json.loads((FX / name).read_text())


class Interop(unittest.TestCase):
    def test_positive_vectors_from_rust(self) -> None:
        rows = load("positive.json")
        self.assertGreaterEqual(len(rows), 8)
        for r in rows:
            with self.subTest(r["name"]):
                c = m.decode_json(r["json"].encode())
                self.assertEqual(m.encode_json(c).decode(), r["json"])
                self.assertEqual(b64(m.encode_csr(c)), r["csr_b64"])
                self.assertEqual(m.decode_csr(base64.b64decode(r["csr_b64"])), c)

    def test_negative_vectors_rejected(self) -> None:
        for r in load("negative.json"):
            with self.subTest(r["format"] + ": " + r["name"]):
                decode = m.decode_json if r["format"] == "json" else m.decode_csr
                with self.assertRaises(m.Reject):
                    decode(base64.b64decode(r["b64"]))

    def test_semantic_mutants_stay_distinct(self) -> None:
        rows = load("mutants.json")
        canon = {r["canonical"] for r in rows}
        self.assertEqual(len(canon), len(rows), "two mutants collapsed to the same wire form")
        for r in rows:
            with self.subTest(r["name"]):
                c = m.decode_json(r["input"].encode())
                self.assertEqual(m.encode_json(c).decode(), r["canonical"])
                self.assertEqual(m.decode_csr(base64.b64decode(r["csr_b64"])), m._canon(c))
                base = {"base": BASE, "extremes": EXT}[r["base"]]
                self.assertNotEqual(m.encode_json(base).decode(), r["canonical"])

    def test_lenient_json_normalizes(self) -> None:
        for r in load("accept.json"):
            with self.subTest(r["name"]):
                c = m.decode_json(base64.b64decode(r["b64"]))
                self.assertEqual(m.encode_json(c).decode(), r["canonical"])

    def test_generated_files_are_current(self) -> None:
        self.assertEqual(load("negative.json"), build_negative())
        self.assertEqual(load("mutants.json"), build_mutants())
        self.assertEqual(load("accept.json"), build_accept())

    def test_every_negative_is_one_fault_away_from_valid(self) -> None:
        """The hand-built CSR builder must produce a valid payload when nothing is wrong."""
        c = m.decode_csr(_good())
        self.assertEqual(c["assertions"][0]["id"], "a1")
        m.decode_csr(_raw_csr(E, R, V + [("e2", "00" * 32, "l")], [_rec(), _rec("a2", refs=("e1", "e2"))]))

    def test_count_limit_is_4096_per_section(self) -> None:
        big = copy.deepcopy(BASE)
        for i in range(m.MAX_COUNT - len(big["entities"])):
            big["entities"][f"x{i:05d}"] = {"kind": "k"}
        self.assertEqual(len(big["entities"]), m.MAX_COUNT)
        m.decode_csr(m.encode_csr(big))
        big["entities"]["zzz"] = {"kind": "k"}
        with self.assertRaises(m.Reject):
            m.encode_csr(big)
        m.decode_json(jb(big))  # JSON has no count cap: a valid contract CSR/1 cannot carry


if __name__ == "__main__":
    if os.environ.get("M04_WRITE"):
        for name, rows in (("negative.json", build_negative()), ("mutants.json", build_mutants()), ("accept.json", build_accept())):
            (FX / name).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
        print("written")
    else:
        unittest.main()

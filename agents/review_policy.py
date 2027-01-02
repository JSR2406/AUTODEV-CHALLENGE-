"""Structural allowlists for draft generation; never an execution sandbox."""
import hashlib
import hmac
import json
import os
import re
from pathlib import PurePosixPath
from fastapi import Header, HTTPException

MAX_ITEMS = 30
MAX_FILE_BYTES = 128 * 1024
MAX_BUNDLE_BYTES = 1024 * 1024
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}\Z")
_COMPONENT = re.compile(r"[A-Z][A-Za-z0-9]{0,63}\Z")
_PATH = re.compile(r"/api(?:/[a-z][a-z0-9_]{0,48}|/\{[a-z][a-z0-9_]{0,48}\}){1,5}\Z")
_TYPES = re.compile(r"(?:SERIAL|BIGSERIAL|INTEGER|BIGINT|BOOLEAN|TEXT|JSONB|TIMESTAMP|DATE|VARCHAR\([1-9][0-9]{0,3}\))\Z")
_REFERENCE = re.compile(r"REFERENCES [a-z_][a-z0-9_]{0,62}\([a-z_][a-z0-9_]{0,62}\)\Z")
_CONSTRAINTS = {"", "PRIMARY KEY", "UNIQUE", "NOT NULL", "UNIQUE NOT NULL", "NOT NULL UNIQUE", "DEFAULT NOW()"}
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}

def require_agent_key(x_autodev_agent_key: str | None = Header(None)) -> None:
    secret = os.getenv("AUTODEV_AGENT_KEY", "")
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Private agent access unavailable")
    if not isinstance(x_autodev_agent_key, str) or not hmac.compare_digest(secret.encode('utf-8'), x_autodev_agent_key.encode('utf-8')):
        raise HTTPException(status_code=401, detail="Private agent access required")

def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)

def _list(values, name):
    _assert(isinstance(values, list) and len(values) <= MAX_ITEMS, f"Invalid {name} count")
    return values

def _shape(value, allowed):
    _assert(isinstance(value, dict) and set(value) <= set(allowed), "Unexpected tool or plan field")

def validate_components(components):
    _list(components, "component")
    _assert(all(isinstance(c,str) and _COMPONENT.fullmatch(c) for c in components), "Invalid component name")
    _assert(len({c.lower() for c in components}) == len(components), "Duplicate component names")

def validate_endpoints(endpoints):
    _list(endpoints, "endpoint")
    seen = set()
    for endpoint in endpoints:
        _shape(endpoint, ("path","method","auth_required","description"))
        path, method = endpoint.get("path"), endpoint.get("method")
        _assert(isinstance(path,str) and _PATH.fullmatch(path), "Invalid API route")
        _assert(isinstance(method,str) and method in _METHODS, "Invalid HTTP method")
        _assert(type(endpoint.get("auth_required",False)) is bool, "Invalid auth flag")
        _assert((path,method) not in seen, "Duplicate endpoint")
        seen.add((path,method))

def validate_tables(tables):
    _list(tables, "table")
    seen=set()
    for table in tables:
        _shape(table, ("name","columns"))
        name=table.get("name")
        _assert(isinstance(name,str) and _IDENTIFIER.fullmatch(name), "Invalid table name")
        _assert(name not in seen, "Duplicate table name")
        seen.add(name)
        cols=_list(table.get("columns"),"column")
        _assert(bool(cols), "Table needs columns")
        names=set()
        for col in cols:
            _shape(col, ("name","type","constraints"))
            col_name=col.get("name")
            _assert(isinstance(col_name,str) and _IDENTIFIER.fullmatch(col_name), "Invalid column name")
            _assert(col_name not in names,"Duplicate column")
            names.add(col_name)
            typ=col.get("type")
            _assert(isinstance(typ,str) and _TYPES.fullmatch(typ), "Invalid column type")
            constraint=col.get("constraints") or ""
            _assert(isinstance(constraint,str) and (constraint in _CONSTRAINTS or _REFERENCE.fullmatch(constraint)), "Invalid SQL constraint")

def validate_architecture(architecture):
    _shape(architecture, ("database","backend","frontend","dependency_graph"))
    _shape(architecture.get("database"), ("tables","relationships"))
    _shape(architecture.get("backend"), ("endpoints","middleware"))
    _shape(architecture.get("frontend"), ("components","state_management","routing"))
    _shape(architecture.get("dependency_graph"), ("nodes","edges"))
    validate_tables(architecture["database"]["tables"])
    validate_endpoints(architecture["backend"]["endpoints"])
    validate_components(architecture["frontend"]["components"])
    graph = architecture["dependency_graph"]
    nodes = _list(graph.get("nodes"), "graph node")
    _assert(all(isinstance(n,str) and n in {"database","backend","frontend","testing"} for n in nodes), "Unknown graph action")
    for edge in _list(graph.get("edges"), "graph edge"):
        _shape(edge, ("from_node","to"))
        _assert(edge.get("from_node") in nodes and edge.get("to") in nodes, "Unknown graph edge")

def digest(value) -> str:
    encoded=json.dumps(value, sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    _assert(len(encoded) <= MAX_BUNDLE_BYTES, "Draft exceeds bundle cap")
    return hashlib.sha256(encoded).hexdigest()

def review_manifest(files, prefix_allowlist):
    _list(files, "artifact")
    seen=set()
    manifest=[]
    total=0
    for item in files:
        _shape(item, ("file_path","content","language","sha256"))
        path=item.get("file_path"); content=item.get("content"); language=item.get("language")
        _assert(isinstance(path,str) and len(path)<=180 and "\\" not in path and all(ord(ch)<128 and ord(ch)>=32 for ch in path), "Invalid artifact path")
        pure=PurePosixPath(path)
        _assert(not pure.is_absolute() and ".." not in pure.parts and pure.as_posix()==path, "Unsafe artifact path")
        _assert(any(path.startswith(prefix) if prefix.endswith('/') else path == prefix for prefix in prefix_allowlist), "Artifact outside review scope")
        expected_language={".py":"python",".sql":"sql",".tsx":"typescript"}.get(pure.suffix)
        _assert(expected_language is not None and language == expected_language, "Artifact extension and declared language must match")
        _assert(path.lower() not in seen, "Artifact path collision")
        seen.add(path.lower())
        _assert(isinstance(content,str), "Invalid artifact content")
        raw=content.encode("utf-8")
        total+=len(raw)
        _assert(len(raw)<=MAX_FILE_BYTES and total<=MAX_BUNDLE_BYTES, "Artifact exceeds byte limit")
        checksum=hashlib.sha256(raw).hexdigest()
        _assert("sha256" not in item or item["sha256"] == checksum, "Artifact hash mismatch")
        manifest.append({"file_path":path,"content":content,"language":language,"sha256":checksum})
    return manifest

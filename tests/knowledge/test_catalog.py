import hashlib
import json
from pathlib import Path

import pytest

from tommy.knowledge.catalog import CatalogError, load_catalog, parse_document
from tommy.knowledge.chunking import ChunkBudget, chunk_source


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_entry(path: Path, /, **overrides):
    return {
        "source_id": "synthetic-policy",
        "version": "v1",
        "locator": "Synthetic policy",
        "format": "markdown",
        "sha256": digest(path.read_bytes()),
        "path": path.name,
        "classification": "synthetic",
        "approval": "approved",
        "roles": ["PM", "SUP"],
        "applicability": "CURRENT",
        "effective_at": "2026-01-01T00:00:00Z",
        **overrides,
    }


def write_manifest(root: Path, entries: list[dict], **overrides):
    path = root / "manifest.json"
    raw = json.dumps({
        "schema_version": 1, "runtime_ingestion_approved": False, "sources": entries, **overrides,
    }).encode()
    path.write_bytes(raw)
    return path, digest(raw)


def test_stable_chunks(tmp_path):
    policy = tmp_path / "policy.md"
    policy.write_text(
        "# Độ phủ\n\nChỉ cập nhật trạng thái READY_OK.\n\n"
        "Ngoại lệ: nếu thiếu chứng cứ thì giữ nguyên.\n\n"
        "| Mã | Điều kiện |\n| --- | --- |\n| READY_OK | đủ chứng cứ |\n",
        encoding="utf-8",
    )
    args = write_manifest(tmp_path, [source_entry(policy)])
    catalog = load_catalog(args[0], tmp_path, args[1], demo=True)
    first, table = chunk_source(catalog.assets[0])
    second, _ = chunk_source(catalog.assets[0])
    assert first.chunk_id == second.chunk_id and first.source.locator == second.source.locator
    assert "Chỉ cập nhật" in first.text and "Ngoại lệ" in first.text
    assert "Mã | Điều kiện" in table.text and "READY_OK" in table.text
    assert first.headings == ("Độ phủ",)
    assert first.source.kind == "fixture"
    policy.write_text("Changed", encoding="utf-8")
    with pytest.raises(CatalogError, match="source hash mismatch"):
        load_catalog(args[0], tmp_path, args[1], demo=True)


@pytest.mark.parametrize("path", ["../outside.md", "x/../../outside.md", "C:/secret.md",
                                     "safe.md:secret", ".env", "archive.zip", "raw/record.md",
                                     "credentials.json"])
def test_rejects_unsafe_paths(tmp_path, path):
    ok = tmp_path / "ok.md"
    ok.write_bytes(b"sample")
    manifest, expected = write_manifest(tmp_path, [source_entry(ok, path=path)])
    with pytest.raises(CatalogError):
        load_catalog(manifest, tmp_path, expected, demo=True)


def test_rejects_manifest_under_private_ancestor_before_read(tmp_path, monkeypatch):
    from tommy.knowledge import catalog

    directory = tmp_path / "credentials"
    directory.mkdir()
    path, expected = write_manifest(directory, [])

    def unexpected_read(*args):
        pytest.fail("attempted to read a protected path")

    monkeypatch.setattr(catalog, "_read_bounded", unexpected_read)
    with pytest.raises(CatalogError, match="unsafe catalog path"):
        load_catalog(path, directory, expected, demo=True)


def test_rejects_symlink_before_read(tmp_path, monkeypatch):
    path = tmp_path / "policy.md"
    path.write_bytes(b"sample")
    manifest, expected = write_manifest(tmp_path, [source_entry(path)])
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda current: current == path or original(current))
    with pytest.raises(CatalogError, match="unsafe source path"):
        load_catalog(manifest, tmp_path, expected, demo=True)


def test_table_row_carries_trailing_and_subheading_conditions(tmp_path):
    path = tmp_path / "policy.md"
    path.write_text(
        "# Chính sách\n\n| Mã | Điều kiện |\n| --- | --- |\n| READY_OK | yêu cầu ảnh |\n\n"
        "## Ngoại lệ\n\nNếu thiếu ảnh thì giữ nguyên.\n",
        encoding="utf-8",
    )
    manifest, expected = write_manifest(tmp_path, [source_entry(path)])
    catalog = load_catalog(manifest, tmp_path, expected, demo=True)
    assert any(
        "READY_OK" in chunk.text and "thiếu ảnh thì giữ nguyên" in chunk.text
        for chunk in chunk_source(catalog.assets[0], target_chars=30)
    )


def test_symlink_and_research_sources_are_never_read(tmp_path, monkeypatch):
    ok = tmp_path / "ok.md"
    ok.write_bytes(b"sample")
    manifest, expected = write_manifest(tmp_path, [source_entry(ok, approval="research_only")])
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path != ok
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    assert not load_catalog(manifest, tmp_path, expected, demo=True).assets
    with pytest.raises(CatalogError, match="catalog hash mismatch"):
        load_catalog(manifest, tmp_path, "0" * 64, demo=True)


def test_manifest_authority_and_demo_are_separate(tmp_path):
    ok = tmp_path / "ok.md"
    ok.write_bytes(b"sample")
    manifest, expected = write_manifest(tmp_path, [source_entry(ok)])
    assert not load_catalog(manifest, tmp_path, expected).assets
    manifest, expected = write_manifest(tmp_path, [source_entry(ok, classification="internal")])
    assert not load_catalog(manifest, tmp_path, expected).assets
    assert not load_catalog(manifest, tmp_path, expected, demo=True).assets


@pytest.mark.parametrize(("raw", "format"), [
    (b"a: !!python/object:bad {}", "yaml"),
    (b"a: &alias [1]\nb: *alias", "yaml"),
    (b'{"a": 1, "a": 2}', "json"),
    (b"a: 1\na: 2", "yaml"),
    (b"[" * 80 + b"0" + b"]" * 80, "json"),
    (br'{"value": "\ud800"}', "json"),
])
def test_parse_limits_and_safe_loaders(raw, format):
    with pytest.raises(CatalogError):
        parse_document(raw, format)


def test_duplicate_source_and_missing_table_header(tmp_path):
    ok = tmp_path / "ok.md"
    ok.write_bytes(b"| --- | --- |\n| READY_OK | yes |")
    entry = source_entry(ok)
    manifest, expected = write_manifest(tmp_path, [entry, entry])
    with pytest.raises(CatalogError, match="duplicate source version"):
        load_catalog(manifest, tmp_path, expected, demo=True)
    manifest, expected = write_manifest(tmp_path, [entry])
    catalog = load_catalog(manifest, tmp_path, expected, demo=True)
    with pytest.raises(CatalogError, match="table header"):
        chunk_source(catalog.assets[0])


def test_openapi_operation_preserves_refs_and_does_not_resolve(tmp_path):
    api = tmp_path / "api.json"
    api.write_text(json.dumps({
        "openapi": "3.1.0",
        "security": [{"session": []}],
        "paths": {"/items/{id}": {"get": {
            "x-code": "READY_OK",
            "responses": {"200": {"$ref": "#/components/responses/Example"}},
        }}},
    }), encoding="utf-8")
    manifest, expected = write_manifest(tmp_path, [source_entry(api, format="openapi-json")])
    (chunk,) = chunk_source(load_catalog(manifest, tmp_path, expected, demo=True).assets[0])
    assert "GET /items/{id}" in chunk.source.locator
    assert all(word in chunk.text for word in ("session", "#/components/responses/Example", "READY_OK"))


def test_invalid_openapi_locator_is_rejected(tmp_path):
    path = tmp_path / "bad-path.json"
    path.write_text(json.dumps({"openapi": "3.1.0", "paths": {"/item\ninvalid": {"get": {}}}}))
    manifest, expected = write_manifest(tmp_path, [source_entry(path, format="openapi-json")])
    catalog = load_catalog(manifest, tmp_path, expected, demo=True)
    with pytest.raises(CatalogError, match="invalid OpenAPI path"):
        chunk_source(catalog.assets[0])


def test_chunk_budget_rejects_amplified_table(tmp_path):
    path = tmp_path / "table.md"
    path.write_text("| Name | Status |\n| --- | --- |\n| A | Ready |\n| B | Wait |")
    manifest, expected = write_manifest(tmp_path, [source_entry(path)])
    catalog = load_catalog(manifest, tmp_path, expected, demo=True)
    with pytest.raises(CatalogError, match="chunk budget"):
        chunk_source(catalog.assets[0], budget=ChunkBudget(chunks_left=1))


def test_structured_steps_keep_conditions_and_enum(tmp_path):
    path = tmp_path / "workflow.yaml"
    path.write_text(
        "workflow: demo\nrequires: evidence\nsteps:\n"
        "- id: ON\n  condition: checked\n- id: OFF\n  condition: missing\n",
    )
    manifest, expected = write_manifest(tmp_path, [source_entry(path, format="yaml")])
    catalog = load_catalog(manifest, tmp_path, expected, demo=True)
    first, second = chunk_source(catalog.assets[0])
    assert "/steps/0" in first.source.locator and "/steps/1" in second.source.locator
    assert all(word in first.text for word in ('"ON"', '"checked"', '"requires": "evidence"'))
    assert all(word in second.text for word in ('"OFF"', '"missing"', '"requires": "evidence"'))

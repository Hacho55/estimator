"""Parser de la PLACSP: offline, contra una fixture ATOM/CODICE sintética."""

from __future__ import annotations

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "placsp_sample.atom"

_spec = importlib.util.spec_from_file_location("fetch_placsp", ROOT / "scripts" / "fetch_placsp.py")
placsp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(placsp)


def _records() -> dict[str, dict]:
    with FIXTURE.open("rb") as fh:
        recs = [placsp.parse_entry(e) for e in placsp.safe_iterparse(fh)]
    return {r["tender_id"]: r for r in recs if r}


def test_filtra_solo_cpv_72():
    assert set(_records()) == {"EXP-001/2026", "EXP-003/2026"}


def test_campos_extraidos():
    r = _records()["EXP-001/2026"]
    assert r["title"] == "Desarrollo de aplicacion de gestion"
    assert r["contracting_body"] == "Ayuntamiento de Ejemplo"
    assert r["cpv_codes"] == ["72212000"]
    assert r["budget_without_tax"] == 100000.0
    assert r["budget_with_tax"] == 121000.0
    assert r["awarded_amount"] == 95000.0
    assert r["awardee"] == "Tecnologias Ejemplo, S.L."
    assert r["awardee_may_be_person"] is False
    assert r["status"] == "Adjudicada"
    assert r["procedure_type"] == "Abierto"
    assert r["place"] == {"name": "Madrid", "nuts": "ES300"}
    assert {d["name"] for d in r["pliego_links"]} == {"PCAP", "PPT"}
    assert all(d["url"].startswith("https://") for d in r["pliego_links"])


def test_sin_importes_ni_pliegos():
    r = _records()["EXP-003/2026"]
    assert r["budget_without_tax"] is None and r["budget_with_tax"] is None
    assert r["pliego_links"] == []


def test_adjudicatario_persona_se_borra_y_se_marca():
    r = _records()["EXP-003/2026"]
    assert r["awardee"] is None
    assert r["awardee_may_be_person"] is True


def test_sin_datos_de_contacto():
    dump = json.dumps(_records(), ensure_ascii=False)
    for pii in ("Maria Responsable", "contacto@example.invalid", "900 000 000", "Juan Perez"):
        assert pii not in dump


@pytest.mark.parametrize("name,person", [("Construcciones Lopez SLU", False), ("Ayuntamiento de Leon", False), ("Ana Gomez Ruiz", True)])
def test_heuristica_persona(name, person):
    assert placsp.looks_like_person(name) is person


@pytest.mark.parametrize("decl", ["<!DOCTYPE feed>", '<!DOCTYPE feed [<!ENTITY x "y">]>'])
def test_rechaza_doctype(decl):
    xml = f'<?xml version="1.0"?>\n{decl}\n<feed><entry/></feed>'.encode()
    with pytest.raises(placsp.UnsafeXMLError):
        list(placsp.safe_iterparse(io.BytesIO(xml)))


def test_zip_extremo_a_extremo(tmp_path):
    zp = tmp_path / "licitacionesPerfilesContratanteCompleto3_202601.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("a.atom", FIXTURE.read_bytes())
        zf.writestr("b.atom", b'<!DOCTYPE x [<!ENTITY a "b">]><feed/>')
    out = tmp_path / "sample"
    assert placsp.main(["--zip", str(zp), "--out", str(out), "--limit", "1"]) == 0
    manifest_text = (out / "_manifest.json").read_text(encoding="utf-8")
    assert json.loads(manifest_text)["source_url"] == zp.name
    assert str(tmp_path) not in manifest_text  # la ruta local llevaría el usuario
    manifest = json.loads((out / "_manifest.json").read_text())
    assert manifest["month"] == "202601" and manifest["cpv_filter"] == "72*"
    assert manifest["tenders_cpv72_unique"] == 2 and manifest["written"] == 1
    assert len(list(out.glob("EXP-*.json"))) == 1


def test_host_no_oficial_rechazado():
    assert not placsp._host_ok("https://evil.example.com/x.zip")
    assert not placsp._host_ok("http://contrataciondelsectorpublico.gob.es/x.zip")
    assert placsp._host_ok(placsp.ZIP_URL.format(month="202610"))

import contextlib
import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pikepdf
import pytest
from fake_scanner import Faults, photo_sheet, text_sheet
from PIL import Image
from service_bench import Fake, Service
from zxanner_service import schema


@pytest.fixture
def document(service: Service, fake: Fake) -> dict[str, Any]:
    """Three pages from the feeder."""
    device = service.connect(fake(sheets=3))
    id = service.run(device, "feeder", name="Stack")["document"]["id"]
    found: dict[str, Any] = service.http.get(f"/documents/{id}").json()
    return found


def size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as image:
        return image.size


def test_masters_and_renders(service: Service, document: dict[str, Any]) -> None:
    page = document["pages"][0]["page"]
    record = service.http.get(f"/pages/{page}").json()
    master = service.http.get(f"/pages/{page}/master")
    assert master.headers["content-type"] == record["mime"]
    assert master.headers["etag"] == f'"{record["sha256"]}"'
    whole = service.http.get(f"/pages/{page}/render")
    assert size(whole.content) == (record["width"], record["height"])
    small = service.http.get(f"/pages/{page}/render", params={"longest": 400, "rotate": 90})
    assert max(size(small.content)) == 400
    tag = whole.headers["etag"]
    again = service.http.get(f"/pages/{page}/render", headers={"If-None-Match": tag})
    assert (again.status_code, again.content) == (304, b"")
    other = service.http.get(f"/pages/{page}/render", params={"recipe": "document-bw"})
    assert other.headers["etag"] != tag
    assert service.http.get(f"/pages/{page}/render", params={"recipe": "nope"}).status_code == 404


def test_trying_a_recipe_before_saving_it(service: Service, document: dict[str, Any]) -> None:
    page = document["pages"][0]["page"]
    recipe = {"stages": [{"stage": "deskew"}, {"stage": "levels", "black": 0.2}]}
    answer = service.http.post(
        f"/pages/{page}/render", json={"recipe": recipe, "longest": 500}
    ).json()
    assert [r["stage"] for r in answer["reports"]] == ["deskew", "levels"]
    image = service.http.get(answer["image"].removeprefix("/api"))
    assert max(size(image.content)) == 500
    saved = service.http.put("/recipes/mine", json=recipe).json()
    assert (saved["name"], saved["version"]) == ("mine", 1)
    assert service.http.put("/recipes/mine", json={"stages": []}).json()["version"] == 2
    assert service.http.put("/recipes/Not%20a%20name", json={"stages": []}).status_code == 422
    wrong = {"recipe": {"stages": [{"stage": "sparkle"}]}}
    assert service.http.post(f"/pages/{page}/render", json=wrong).status_code == 422
    assert service.http.get("/renders/nothing").status_code == 404


def test_changing_a_document(service: Service, document: dict[str, Any]) -> None:
    where = f"/documents/{document['id']}"
    first, second, third = document["pages"]
    pages = [third, first | {"rotate": 90, "recipe": "document-bw"}]
    body = {"revision": document["revision"], "pages": pages, "name": "Two"}
    changed = service.http.patch(where, json=body)
    assert changed.status_code == 200
    assert [p["page"] for p in changed.json()["pages"]] == [third["page"], first["page"]]
    assert changed.json()["recipe"] == document["recipe"]
    late = service.http.patch(where, json=body)
    assert (late.status_code, late.json()["code"]) == (409, "document_conflict")
    assert service.http.get(f"/pages/{second['page']}/master").status_code == 200
    unknown = {"revision": changed.json()["revision"], "pages": [{"page": "nope"}]}
    assert service.http.patch(where, json=unknown).json()["code"] == "page_not_found"
    assert service.http.get("/documents").json()[0]["name"] == "Two"
    copy = service.http.post("/documents", json={"name": "Copy", "pages": pages})
    assert copy.status_code == 201
    assert service.http.delete(where).status_code == 204
    assert service.http.get(where).status_code == 404


def test_exporting_to_download_and_to_a_destination(
    service: Service, document: dict[str, Any]
) -> None:
    where = f"/documents/{document['id']}/export"
    body = {"settings": {"format": "pdfa"}, "destination": ""}
    made = service.http.post(where, json=body).json()
    assert Path(made["written"][0]).parent == service.data / "exports"
    (file,) = made["files"]
    got = service.http.get(file["url"].removeprefix("/api"))
    assert 'attachment; filename="Stack.pdf"' in got.headers["content-disposition"]
    with pikepdf.open(io.BytesIO(got.content)) as pdf:
        assert len(pdf.pages) == 3
    pictures = service.http.post(where, json={"settings": {"format": "png"}}).json()
    assert [f["name"] for f in pictures["files"]] == [
        "Stack-01.png",
        "Stack-02.png",
        "Stack-03.png",
    ]
    assert pictures["written"] == []
    nowhere = service.http.post(where, json={"destination": "moon"})
    assert (nowhere.status_code, nowhere.json()["code"]) == (404, "destination_not_found")
    assert service.http.get("/exports/..%2F..%2Fx/0").status_code == 404
    assert service.http.get("/destinations").json() == ["exports"]
    empty = service.http.post("/documents", json={}).json()["id"]
    assert (
        service.http.post(f"/documents/{empty}/export", json={}).json()["code"] == "document_empty"
    )


def test_a_destination_that_cannot_be_written(service: Service, document: dict[str, Any]) -> None:
    (service.data / "exports").write_text("a file where the folder should be")
    answer = service.http.post(f"/documents/{document['id']}/export", json={"destination": ""})
    assert (answer.status_code, answer.json()["code"]) == (409, "destination_unwritable")


def test_manual_duplex(service: Service, fake: Fake) -> None:
    scanner = fake(sheets=3)
    device = service.connect(scanner)
    document = service.run(device, "feeder", workflow="manual_duplex")["document"]["id"]
    where = f"/documents/{document}"
    assert len(service.http.get(where).json()["duplex"]["fronts"]) == 3
    service.http.post(f"{where}/turn-over")
    scanner.load(2)
    service.run(device, "feeder", workflow="manual_duplex", document=document)
    answer = service.http.post(f"{where}/finish-duplex", json={})
    assert answer.status_code == 409
    assert (answer.json()["code"], answer.json()["fronts"], answer.json()["backs"]) == (
        "duplex_count_mismatch", 3, 2,
    )  # fmt: skip
    service.http.post(f"{where}/turn-over")
    scanner.load(3)
    service.run(device, "feeder", workflow="manual_duplex", document=document)
    assert len(service.http.post(f"{where}/finish-duplex", json={}).json()["pages"]) == 6
    assert (
        service.http.post(f"{where}/finish-duplex", json={}).json()["code"] == "document_not_duplex"
    )


def test_photos(service: Service, fake: Fake) -> None:
    device = service.connect(fake(platen=photo_sheet(3)))
    accepted = service.run(device, workflow="photo_split")
    page = accepted["jobs"][0]["pages"][0]
    photos = service.http.get(f"/pages/{page}/photos").json()
    assert len(photos) == 3
    two = service.http.post(f"/pages/{page}/split", json={"name": "Trip", "photos": photos[:2]})
    assert (two.status_code, len(two.json()["pages"])) == (201, 2)
    plain = service.run(service.connect(fake(platen=text_sheet(""))))
    assert service.http.get(f"/pages/{plain['jobs'][0]['pages'][0]}/photos").status_code == 200


def test_presets(service: Service) -> None:
    listed = service.http.get("/presets").json()
    assert {p["preset"]["name"] for p in listed if p["built_in"]} >= {"contract", "receipt"}
    body = service.http.get("/presets/contract").json()["preset"]
    for key in ("name", "version"):
        body.pop(key)
    saved = service.http.put("/presets/mine", json=body | {"description": "Mine"})
    assert saved.json()["version"] == 1
    assert not service.http.get("/presets/mine").json()["built_in"]
    assert service.http.delete("/presets/mine").status_code == 204
    assert service.http.delete("/presets/contract").json()["code"] == "preset_built_in"
    nothing = body | {"recipe": "nothing"}
    assert service.http.put("/presets/mine", json=nothing).json()["code"] == "recipe_not_found"


def test_stages_come_with_their_parameters(service: Service) -> None:
    stages = {s["stage"]: s for s in service.http.get("/stages").json()}
    assert "minimum" in stages["levels"]["parameters"]["properties"]["black"]
    assert service.http.get("/recipes").json()


def test_a_warning_on_a_page_is_in_its_record(service: Service, fake: Fake) -> None:
    device = service.connect(fake(faults=Faults(deliver_dpi=300)))
    page = service.run(device)["jobs"][0]["pages"][0]
    (warning,) = service.http.get(f"/pages/{page}").json()["warnings"]
    assert warning["delivered"] == {"x": 300, "y": 300}


def test_the_committed_contract_is_what_the_code_says(tmp_path: Path) -> None:
    for name, text in schema.contract().items():
        committed = Path(__file__).resolve().parents[3] / "docs" / name
        assert committed.read_text(encoding="utf-8") == text, f"{name} is stale: run `make openapi`"
    assert schema.main([str(tmp_path), "--check"]) == 1
    assert schema.main([str(tmp_path)]) == 0
    assert schema.main([str(tmp_path), "--check"]) == 0


def test_the_contract_names_every_failure() -> None:
    document = json.loads(schema.contract()["openapi.json"])
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            assert {"4XX", "5XX"} <= operation["responses"].keys(), f"{method} {path}"


def test_passes_are_combined(service: Service, fake: Fake) -> None:
    device = service.connect(fake(platen=photo_sheet(3)))
    accepted = service.run(device, workflow="multi_pass", passes=4)
    assert [job["state"] for job in accepted["jobs"]] == ["completed"] * 4
    where = f"/documents/{accepted['document']['id']}"
    assert len(service.http.get(where).json()["pages"]) == 4
    combined = service.http.post(f"{where}/combine", json={}).json()
    (page,) = combined["pages"]
    stage = page["recipe"]["stages"][0]
    assert (stage["stage"], len(stage["pages"])) == ("average", 3)
    again = service.http.post(f"{where}/combine", json={})
    assert (again.status_code, again.json()["code"]) == (409, "passes_differ")
    too_many = service.scan(device, passes=99)
    assert too_many.json()["code"] == "invalid_request"


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_what_json_has_no_word_for_is_refused(service: Service, number: str) -> None:
    stage = f'{{"stage": "extract", "x": {number}}}'
    body = f'{{"name": "x", "recipe": {{"name": "a", "stages": [{stage}]}}}}'
    headers = {"Content-Type": "application/json"}
    refused = service.http.post("/documents", content=body, headers=headers)
    assert (refused.status_code, refused.json()["code"]) == (422, "invalid_request")
    assert service.http.get("/documents").json() == []


def test_a_document_that_cannot_be_read_does_not_hide_the_others(service: Service) -> None:
    good = service.http.post("/documents", json={"name": "good"}).json()["id"]
    bad = service.http.post("/documents", json={"name": "bad"}).json()["id"]
    with sqlite3.connect(service.data / "zxanner.sqlite") as index:
        index.execute("UPDATE documents SET body = '{}' WHERE id = ?", (bad,))
    assert [d["id"] for d in service.http.get("/documents").json()] == [good]


def test_a_text_that_no_file_can_hold_is_not_stored(service: Service) -> None:
    body = b'{"description": "\\ud800", "stages": []}'
    headers = {"Content-Type": "application/json"}
    refused = service.http.put("/recipes/odd", content=body, headers=headers)
    assert 400 <= refused.status_code < 500
    assert service.http.get("/recipes").status_code == 200
    assert "odd" not in {r["name"] for r in service.http.get("/recipes").json()}


def test_a_request_has_a_size(service: Service) -> None:
    large = b" " * 5_000_000
    headers = {"Content-Type": "application/json"}
    stated = service.http.post("/documents", content=large, headers=headers)
    assert (stated.status_code, stated.json()["code"]) == (413, "too_large")
    parts = (large[i : i + 65536] for i in range(0, len(large), 65536))
    with contextlib.suppress(httpx.WriteError):  # it may hang up before all has been sent
        assert service.http.post("/documents", content=parts, headers=headers).status_code == 413
    small = iter([b'{"name": ', b'"in parts"}'])
    assert service.http.post("/documents", content=small, headers=headers).status_code == 201


def test_one_request_makes_a_bounded_number_of_jobs(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    region = {"x": 0, "y": 0, "width": 50, "height": 50}
    request = service.request(device, regions=[region] * 30)
    refused = service.scan(device, request=request, passes=16)
    assert refused.status_code == 422
    assert service.http.get("/jobs").json() == []

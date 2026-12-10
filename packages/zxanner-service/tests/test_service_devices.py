import sqlite3

import httpx
from service_bench import Fake, Service


def test_two_devices_with_what_they_can_do(service: Service, fake: Fake) -> None:
    one, two = service.connect(fake()), service.connect(fake("duplex-adf"))
    listed = service.http.get("/devices").json()["devices"]
    assert {d["device"]["id"] for d in listed} == {one, two}
    assert all(d["connected"] for d in listed)

    def offered(device: str) -> set[str]:
        found = service.http.get(f"/devices/{device}/workflows").json()
        return {w["name"] for w in found if w["available"]}

    assert "manual_duplex" in offered(one)
    assert offered(two) == {"batch", "duplex"}
    sources = service.http.get(f"/devices/{two}/capabilities").json()["sources"]
    assert [s["name"] for s in sources] == ["feeder", "feeder_duplex"]
    assert service.http.get(f"/devices/{one}/status").json()["state"] == "idle"
    assert service.http.get(f"/devices/{one}/preview").json()["resolution"] == {"x": 75, "y": 75}
    assert service.http.get(f"/devices/{two}/preview").json() is None


def test_devices_are_known_after_a_restart(service: Service, fake: Fake) -> None:
    scanner = fake()
    device = service.connect(scanner)
    service.stop()
    service.start()
    (listed,) = service.http.get("/devices").json()["devices"]
    assert (listed["device"]["id"], listed["connected"]) == (device, False)
    assert service.http.get(f"/devices/{device}/status").status_code == 200
    assert service.http.get("/devices").json()["devices"][0]["connected"]
    service.stop()
    service.start()
    scanner.stop()
    answer = service.http.get(f"/devices/{device}/status")
    assert (answer.status_code, answer.json()["code"]) == (503, "unreachable")


def test_suggesting_and_validating(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    request = service.request(device, color="grey")
    good = service.http.post(f"/devices/{device}/validate", json=request).json()
    assert good["problems"] == []
    assert good["request"]["bits"] == 8
    wrong = request | {"resolution": {"x": 200, "y": 200}}
    (problem,) = service.http.post(f"/devices/{device}/validate", json=wrong).json()["problems"]
    assert problem["supported"] == [{"x": 150, "y": 150}, {"x": 300, "y": 300}]


def test_every_failure_has_the_same_shape(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    post, get = service.http.post, service.http.get
    answers = {
        (404, "not_found", "device_unknown"): get("/devices/nobody/status"),
        (404, "not_found", "not_found"): get("/no/such/thing"),
        (405, "invalid", "method_not_allowed"): service.http.put("/devices"),
        (404, "not_found", "job_not_found"): get("/jobs/nope"),
        (404, "not_found", "backend_missing"): post(
            "/devices/connect", json={"address": "x", "backend": "y"}
        ),
        (422, "invalid", "invalid_request"): post("/scans", json={"device": device}),
        (404, "not_found", "preset_not_found"): post(
            "/scans", json={"device": device, "preset": "nope"}
        ),
        (422, "rejected", "resolution_unsupported"): post(
            "/scans", json={"device": device, "request": service.request(device, dpi=1)}
        ),
    }
    for (status, kind, code), answer in answers.items():
        body = answer.json()
        assert (answer.status_code, body["kind"], body["code"]) == (status, kind, code), answer.text
        assert body["detail"]


def test_backends_and_health(service: Service) -> None:
    assert {"name": "escl", "available": True, "detail": ""} in service.http.get("/backends").json()
    assert service.http.get("/health").json()["status"] == "ok"
    with sqlite3.connect(service.data / "zxanner.sqlite") as index:
        index.execute("ALTER TABLE documents RENAME TO gone")
    ill = service.http.get("/health")
    assert (ill.status_code, ill.json()["code"]) == (503, "storage_unusable")
    with sqlite3.connect(service.data / "zxanner.sqlite") as index:
        index.execute("ALTER TABLE gone RENAME TO documents")


def test_a_name_that_is_not_the_services_is_refused(service: Service) -> None:
    def ask(host: str) -> int:
        return httpx.get(f"{service.url}/api/health", headers={"Host": host}).status_code

    assert [
        ask(h) for h in ("localhost:8420", "10.0.0.5:8420", "[::1]:8420", "scans.local", "nas")
    ] == [200] * 5
    assert [ask(h) for h in ("evil.example", "evil.example:8420", "localhost.evil.example")] == [
        421
    ] * 3

import json
import subprocess
import sys
import threading
import time
from typing import Any

import pytest
from fake_scanner import FakeScanner, Faults
from service_bench import Fake, Service
from zxanner_core.records import JobState
from zxanner_core.storage import Storage


def until(condition: Any, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


def slow(fake: Fake, name: str = "flatbed-adf") -> FakeScanner:
    return fake(name, sheets=30, faults=Faults(page_delay=0.1))


def test_a_scan_from_request_to_events(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    accepted = service.scan(device, name="Letter").json()
    (job,) = accepted["jobs"]
    assert (accepted["queue_position"], accepted["document"]["name"]) == (0, "Letter")
    events = list(service.events(job["id"]))
    assert [kind for _, kind, _ in events] == ["state_changed"] * 4 + [
        "page_received",
        "state_changed",
    ]
    assert events[-1][2]["state"] == "completed"
    ended = service.http.get(f"/jobs/{job['id']}").json()
    assert (ended["job"]["state"], len(ended["job"]["pages"])) == ("completed", 1)
    assert service.http.get("/jobs").json()[0]["id"] == job["id"]
    # One who was away asks for what came after the last event they saw.
    third = events[2][0]
    later = list(service.events(job["id"], headers={"Last-Event-ID": str(third)}))
    assert later == events[3:]
    assert list(service.events(job["id"], headers={"Last-Event-ID": str(events[-1][0])})) == []


def test_a_preset_is_resolved_for_the_device(service: Service, fake: Fake) -> None:
    device = service.connect(fake("duplex-adf", sheets=1))
    body = {"device": device, "preset": "contract"}
    accepted = service.http.post("/scans", json=body).json()
    job = service.wait(accepted["jobs"][0]["id"])
    assert (job["workflow"], job["request"]["source"], len(job["pages"])) == (
        "duplex",
        "feeder_duplex",
        2,
    )
    assert accepted["document"]["recipe"] == "document-clean@1"
    refused = service.http.post("/scans", json=body | {"preset": "receipt"})
    assert refused.status_code == 422
    assert refused.json()["code"] == "preset_unresolvable"
    assert refused.json()["closest"]["source"] == "feeder"
    dry = service.http.post("/presets/contract/resolve", params={"device": device}).json()
    assert dry["workflow"] == "duplex"


def test_a_busy_device_says_so_with_the_place_in_the_queue(service: Service, fake: Fake) -> None:
    device = service.connect(slow(fake))
    first = service.scan(device, "feeder").json()["jobs"][0]
    second = service.scan(device)
    assert second.status_code == 409
    assert (second.json()["code"], second.json()["queue_position"]) == ("busy", 1)
    queued = service.scan(device, queue=True)
    assert (queued.status_code, queued.json()["queue_position"]) == (202, 1)
    assert service.scan(device).json()["queue_position"] == 2
    service.http.delete(f"/jobs/{first['id']}")
    assert service.wait(queued.json()["jobs"][0]["id"])["state"] == "completed"
    until(lambda: service.scan(device).status_code == 202)


def test_a_job_can_be_cancelled_while_it_waits(service: Service, fake: Fake) -> None:
    scanner = slow(fake)
    device = service.connect(scanner)
    first = service.scan(device, "feeder").json()["jobs"][0]["id"]
    waiting = service.scan(device, queue=True).json()["jobs"][0]["id"]
    assert service.http.delete(f"/jobs/{waiting}").json()["state"] == "cancelled"
    assert service.http.delete(f"/jobs/{first}").json()["state"] == "cancelled"
    service.run(device)
    assert len(scanner.jobs) == 2  # the one cancelled in the queue never got there


def test_two_devices_scan_at_the_same_time(service: Service, fake: Fake) -> None:
    scanners = [
        fake(sheets=5, faults=Faults(page_delay=0.1)),
        fake("duplex-adf", sheets=5, faults=Faults(page_delay=0.1)),
    ]
    ids = [service.connect(s) for s in scanners]
    jobs = [service.scan(device, "feeder").json()["jobs"][0]["id"] for device in ids]
    times: dict[str, list[float]] = {job: [] for job in jobs}

    def listen(job: str) -> None:
        for _, kind, _ in service.events(job):
            if kind == "page_received":
                times[job].append(time.monotonic())

    threads = [threading.Thread(target=listen, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    one, two = times.values()
    assert len(one) == len(two) == 5
    assert max(one[0], two[0]) < min(one[-1], two[-1]), "one waited for the other"
    ended = [service.http.get(f"/jobs/{job}").json()["job"] for job in jobs]
    assert [job["device"] for job in ended] == ids
    assert not set(ended[0]["pages"]) & set(ended[1]["pages"])


def test_a_client_that_goes_away_takes_its_job_along(service: Service, fake: Fake) -> None:
    scanner = slow(fake)
    device = service.connect(scanner)
    job = service.scan(device, "feeder").json()["jobs"][0]["id"]
    for _, kind, _ in service.events(job, params={"owner": "true"}):
        if kind == "page_received":
            break  # closes the connection
    until(lambda: service.http.get(f"/jobs/{job}").json()["job"]["state"] == "cancelled_by_client")
    assert len(scanner.deleted) == 1
    assert service.http.get(f"/jobs/{job}").json()["job"]["pages"]


def test_a_page_that_is_reloaded_keeps_its_job(service: Service, fake: Fake) -> None:
    scanner = fake(sheets=12, faults=Faults(page_delay=0.1))
    device = service.connect(scanner)
    job = service.scan(device, "feeder").json()["jobs"][0]["id"]
    last = 0
    for id, kind, _ in service.events(job, params={"owner": "true"}):
        last = id
        if kind == "page_received":
            break
    again = list(
        service.events(job, params={"owner": "true"}, headers={"Last-Event-ID": str(last)})
    )
    assert again[-1][2]["state"] == "completed"
    assert scanner.deleted == []


def test_someone_who_only_watches_does_not_end_the_job(service: Service, fake: Fake) -> None:
    device = service.connect(fake(sheets=8, faults=Faults(page_delay=0.1)))
    job = service.scan(device, "feeder").json()["jobs"][0]["id"]
    for _ in service.events(job):
        break
    assert service.wait(job)["state"] == "completed"


def test_a_jam_and_going_on(service: Service, fake: Fake) -> None:
    scanner = fake(sheets=3, faults=Faults(jam_after=1))
    device = service.connect(scanner)
    accepted = service.run(device, "feeder")
    job = accepted["jobs"][0]
    assert job["state"] == "jam"
    assert service.http.get(f"/jobs/{job['id']}").json()["resumable"]
    scanner.clear_jam()
    again = service.http.post(f"/jobs/{job['id']}/resume")
    assert again.status_code == 202
    ended = service.wait(again.json()["id"])
    assert (ended["state"], ended["document"]) == ("completed", accepted["document"]["id"])
    assert len(ended["pages"]) == 2


def test_several_regions_become_several_jobs(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    regions = [{"width": 50, "height": 50}, {"x": 60, "width": 50, "height": 50}]
    request = service.request(device, regions=regions)
    accepted = service.http.post("/scans", json={"device": device, "request": request}).json()
    assert [service.wait(j["id"])["state"] for j in accepted["jobs"]] == ["completed"] * 2


def test_a_preview_makes_no_document(service: Service, fake: Fake) -> None:
    accepted = service.run(service.connect(fake()), workflow="preview")
    assert accepted["document"] is None
    assert len(accepted["jobs"][0]["pages"]) == 1


def test_stopping_the_service_lets_go_of_the_device(service: Service, fake: Fake) -> None:
    scanner = slow(fake)
    device = service.connect(scanner)
    job = service.scan(device, "feeder").json()["jobs"][0]["id"]
    until(lambda: scanner.jobs and scanner.jobs[0].delivered)
    service.stop()
    assert len(scanner.deleted) == 1
    service.start()
    assert service.http.get(f"/jobs/{job}").json()["job"]["state"] == "interrupted"


def test_a_job_that_a_crash_left_behind_ends_for_those_who_listen(
    service: Service, fake: Fake
) -> None:
    device = service.connect(fake())
    (job,) = service.run(device)["jobs"]
    service.stop()
    with Storage(service.data) as storage:
        left = storage.job(job["id"]).model_copy(update={"state": JobState.RECEIVING})
        storage.store_job(left)
        storage._index.execute("DELETE FROM events")
        storage._index.commit()
    service.start()
    assert [e[2]["state"] for e in service.events(job["id"])] == ["interrupted"]
    service.stop()
    with Storage(service.data) as storage:
        storage.reindex()  # which has no events to find
    service.start()
    assert [e[2]["state"] for e in service.events(job["id"])] == ["interrupted"]


def test_a_job_that_another_process_runs_can_be_followed(
    service: Service, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("zxanner_service.jobs.KEEP_ALIVE", 0.05)
    device = service.connect(fake())
    (job,) = service.run(device)["jobs"]
    with Storage(service.data) as storage:
        record = storage.job(job["id"])
        elsewhere = record.model_copy(update={"id": "elsewhere", "state": JobState.RECEIVING})
        storage.store_job(elsewhere)

        def end() -> None:
            storage.store_job(elsewhere.model_copy(update={"state": JobState.COMPLETED}))
            storage.add_event("elsewhere", "state_changed", '{"state": "completed", "detail": ""}')

        threading.Timer(0.3, end).start()
        assert [e[2]["state"] for e in service.events("elsewhere")] == ["completed"]


def test_the_service_shows_its_log() -> None:
    code = (
        "import logging; logging.basicConfig(level=logging.ERROR);"
        "from zxanner_service.main import show_log; show_log();"
        "logging.getLogger('zxanner_core.runner').info('a job ended');"
        "logging.getLogger('httpx').info('a question')"
    )
    said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert "a job ended" in said.stderr
    assert "a question" not in said.stderr


def test_several_jobs_in_one_stream(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    jobs = [job["id"] for job in service.scan(device, passes=3).json()["jobs"]]
    ended = []
    with service.http.stream("GET", "/events", params={"job": jobs}) as answer:
        for line in answer.iter_lines():
            if line.startswith("data: ") and '"completed"' in line:
                ended.append(json.loads(line.removeprefix("data: "))["job"])
    assert ended == jobs
    assert service.http.get("/events", params={"job": ["nobody"]}).status_code == 404


def test_the_owner_of_several_jobs_takes_them_all_along(service: Service, fake: Fake) -> None:
    device = service.connect(slow(fake))
    feeder = service.request(device, "feeder")
    jobs = [job["id"] for job in service.scan(device, request=feeder, passes=3).json()["jobs"]]
    with service.http.stream("GET", "/events", params={"job": jobs, "owner": True}) as answer:
        next(answer.iter_lines())
    until(
        lambda: (
            {service.http.get(f"/jobs/{job}").json()["job"]["state"] for job in jobs}
            == {"cancelled_by_client"}
        )
    )


def test_passes_take_one_region(service: Service, fake: Fake) -> None:
    device = service.connect(fake())
    region = {"x": 0, "y": 0, "width": 50, "height": 50}
    request = service.request(device, regions=[region, region])
    assert service.scan(device, request=request, passes=2).status_code == 422

import inspect
import threading
from pathlib import Path

import pytest
from core_samples import DEVICE, add_page, capabilities
from PIL import Image
from zxanner_core import maintenance
from zxanner_core.records import DocumentPage, JobRecord, JobState
from zxanner_core.storage import Conflict, Damaged, NotFound, Storage
from zxanner_device.errors import ErrorCode


def entry(page: str, **more: object) -> DocumentPage:
    return DocumentPage.model_validate({"page": page} | more)


def test_a_page_comes_back_as_it_went_in(storage: Storage) -> None:
    page = add_page(storage)
    assert storage.page(page.id) == page
    assert storage.pages("job1") == [page]
    assert (page.lossless, page.device, page.capabilities.model) == (True, DEVICE, "One")
    assert Path(storage.root / "masters" / page.file).stat().st_mode & 0o222 == 0


def test_a_lossy_master_says_so(storage: Storage) -> None:
    assert add_page(storage, data=b"jpeg", mime="image/jpeg").lossless is False


def test_storage_has_no_way_to_change_or_delete_a_master() -> None:
    names = {name for name, _ in inspect.getmembers(Storage, inspect.isfunction)}
    about_pages = {n for n in names if "page" in n or "master" in n} - {"append_pages"}
    assert about_pages == {"store_page", "page", "pages", "master", "_check_pages", "_index_page"}


def test_a_master_that_was_tampered_with_is_noticed(storage: Storage) -> None:
    page = add_page(storage)
    path = storage.root / "masters" / page.file
    path.chmod(0o644)
    path.write_bytes(b"something else")
    with pytest.raises(Damaged):
        storage.master(page)
    assert len(maintenance.verify(storage)) == 1


def test_documents(storage: Storage) -> None:
    one, two = add_page(storage), add_page(storage)
    document = storage.create_document((entry(one.id),), name="Letter")
    document = storage.append_pages(document.id, (entry(two.id, rotate=90),))
    assert [p.page for p in document.pages] == [one.id, two.id]
    assert document.revision == 2
    turned = storage.update_document(document.model_copy(update={"pages": document.pages[::-1]}))
    assert storage.document(document.id) == turned
    assert storage.documents() == [turned]
    storage.delete_document(document.id)
    assert storage.documents() == []
    assert storage.master(one)


def test_two_editors_do_not_overwrite_each_other(storage: Storage) -> None:
    document = storage.create_document(name="First")
    storage.update_document(document.model_copy(update={"name": "Second"}))
    with pytest.raises(Conflict):
        storage.update_document(document.model_copy(update={"name": "Third"}))
    assert storage.document(document.id).name == "Second"


def test_what_is_not_there(storage: Storage) -> None:
    with pytest.raises(NotFound):
        storage.create_document((entry("nope"),))
    for id in ("nope", "../../etc/passwd", ""):
        for look in (storage.page, storage.document, storage.job, storage.capabilities):
            with pytest.raises(NotFound):
                look(id)


def test_the_index_is_built_again_from_the_files(storage: Storage) -> None:
    page = add_page(storage)
    storage.store_device(DEVICE, capabilities())
    storage.create_document((entry(page.id),), name="Letter")
    storage.store_job(JobRecord(id="job1", device=DEVICE.id, state=JobState.COMPLETED))

    def everything() -> tuple[object, ...]:
        return storage.devices(), storage.pages(), storage.documents(), storage.jobs()

    before = everything()
    assert storage.reindex() == []
    assert everything() == before
    (storage.root / "masters" / page.file).unlink()
    (storage.root / "documents" / "broken.json").write_text("{")
    assert len(storage.reindex()) == 2
    assert storage.pages() == []


def test_earlier_capabilities_are_kept_when_they_change(storage: Storage) -> None:
    storage.store_device(DEVICE, capabilities())
    storage.store_device(DEVICE, capabilities())
    history = storage.device_folder(DEVICE.id) / "history"
    assert not history.exists()
    storage.store_device(DEVICE, capabilities("One B"))
    assert storage.capabilities(DEVICE.id).model == "One B"
    assert len(list(history.iterdir())) == 1


def test_events_continue_after_a_given_one(storage: Storage) -> None:
    ids = [storage.add_event("job1", "page_received", str(n)) for n in range(3)]
    storage.add_event("job2", "page_received", "other")
    assert [body for _, _, body in storage.events("job1", ids[0])] == ["1", "2"]


def test_jobs_left_running_are_closed(storage: Storage) -> None:
    storage.store_job(JobRecord(id="a", device="d", state=JobState.RECEIVING))
    storage.store_job(JobRecord(id="b", device="d", state=JobState.COMPLETED))
    assert [j.id for j in storage.close_interrupted_jobs()] == ["a"]
    assert storage.job("a").state is JobState.INTERRUPTED


def test_every_error_ends_a_job() -> None:
    assert all(JobState.after(code).terminal for code in ErrorCode)
    assert JobState.after(ErrorCode.JAM).resumable
    assert JobState.after(ErrorCode.PROTOCOL_ERROR) is JobState.DEVICE_ERROR


def test_concurrent_writers(storage: Storage) -> None:
    document = storage.create_document()
    with Storage(storage.root) as other:  # a second connection, as another process has

        def work(target: Storage) -> None:
            for _ in range(10):
                page = add_page(target, Image.new("RGB", (4, 4)))
                while True:
                    try:
                        target.append_pages(document.id, (entry(page.id),))
                        break
                    except Conflict:
                        continue

        threads = [
            threading.Thread(target=work, args=(s,)) for s in (storage, storage, other, other)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert len(storage.document(document.id).pages) == len(storage.pages()) == 40
    assert storage.reindex() == []
    assert len(storage.document(document.id).pages) == 40


def test_maintenance_deletes_only_what_nothing_holds(storage: Storage) -> None:
    held, loose = add_page(storage), add_page(storage)
    storage.create_document((entry(held.id),))
    assert maintenance.unused_pages(storage) == [loose.id]
    with pytest.raises(maintenance.InUse):
        maintenance.delete_master(storage, held.id)
    maintenance.delete_master(storage, loose.id)
    assert [p.id for p in storage.pages()] == [held.id]
    assert storage.reindex() == []
    (storage.root / "derived" / "x.png").write_bytes(b"12345")
    assert maintenance.clear_derived(storage) == 5

from app.services.usage_history import (
    clear_usage_history,
    record_document_uploaded,
    record_provider_call,
    remove_history_item,
    usage_snapshot,
)


def test_usage_snapshot_counts_documents_and_provider_calls():
    clear_usage_history()
    record_document_uploaded(doc_id="d1", filename="a.txt", language="zh", segment_count=2, editable_count=2)
    record_provider_call(input_chars=20, output_chars=30, candidate_call=True)

    snapshot = usage_snapshot()

    assert snapshot["documents_uploaded"] == 1
    assert snapshot["provider_calls"] == 1
    assert snapshot["candidate_calls"] == 1
    assert snapshot["input_chars"] == 20
    assert snapshot["output_chars"] == 30
    assert snapshot["estimated_input_words"] >= 1


def test_history_items_are_capped_and_most_recent_first():
    clear_usage_history()
    for index in range(25):
        record_document_uploaded(
            doc_id=f"d{index}",
            filename=f"f{index}.txt",
            language="zh",
            segment_count=1,
            editable_count=1,
        )

    items = list(_history_items())

    assert len(items) == 20
    # Most recent upload appears first; the oldest five were evicted.
    assert items[0]["doc_id"] == "d24"
    assert all(item["doc_id"] != "d0" for item in items)


def test_record_task_status_updates_existing_history_entry():
    clear_usage_history()
    record_document_uploaded(doc_id="d1", filename="a.txt", language="zh", segment_count=2, editable_count=2)

    from app.services.usage_history import record_task_started, record_task_status

    record_task_started(doc_id="d1", task_id="t1")
    record_task_status(doc_id="d1", status="completed")

    items = list(_history_items())
    entry = next(item for item in items if item["doc_id"] == "d1")
    assert entry["task_status"] == "completed"


def test_remove_history_item_drops_only_that_document():
    clear_usage_history()
    record_document_uploaded(doc_id="d1", filename="a.txt", language="zh", segment_count=2, editable_count=2)
    record_document_uploaded(doc_id="d2", filename="b.txt", language="zh", segment_count=1, editable_count=1)

    remove_history_item("d1")

    items = list(_history_items())
    assert [item["doc_id"] for item in items] == ["d2"]


def _history_items(retention_hours: int = 1):
    from app.services.usage_history import history_items

    return history_items(retention_hours)

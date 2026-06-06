from app.models.document import Document


DOCUMENTS: dict[str, Document] = {}
TASKS: dict[str, dict] = {}


def delete_document_and_tasks(doc_id: str) -> tuple[bool, int]:
    """Delete one document and every task that references it."""
    existed = DOCUMENTS.pop(doc_id, None) is not None
    linked_task_ids = [
        task_id
        for task_id, task in TASKS.items()
        if task.get("doc_id") == doc_id
    ]
    for task_id in linked_task_ids:
        TASKS.pop(task_id, None)
    return existed, len(linked_task_ids)

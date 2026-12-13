from frameflow.jobs.cleanup import enqueue_cleanup_if_due
def test_enqueue_cleanup_idempotent(app_db, project):
    with app_db.transaction() as tx:
        a=enqueue_cleanup_if_due(tx, project.id); b=enqueue_cleanup_if_due(tx, project.id)
    assert a is not None and b is None

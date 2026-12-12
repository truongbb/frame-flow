from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
from frameflow.domain.render import default_render_spec_value


def test_new_database_and_defaults(tmp_path):
    db = Database(tmp_path / "frameflow.db")
    assert migrate(db) == 3
    assert default_render_spec_value().transform.speed == 1.0
    db.close()

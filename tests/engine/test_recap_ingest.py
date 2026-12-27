from pathlib import Path
import pytest
from frameflow.services.recap.ingest import import_local_video

def test_local_ingest_containment(project, app_db):
 with pytest.raises(Exception):
  with app_db.transaction() as tx: import_local_video(project,'00000000-0000-4000-8000-000000000000','/tmp/nope',tx)

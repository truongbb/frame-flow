import pytest
from frameflow.services.recap.jobs import enqueue_recap_stage


def test_unknown_stage_rejected():
    with pytest.raises(ValueError): enqueue_recap_stage(None,'p','r',None,'bogus',None)

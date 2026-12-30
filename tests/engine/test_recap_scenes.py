from frameflow.services.recap.scenes import build_scene_map


def test_gap_boundaries():
    out=build_scene_map('',[{'start_ms':0,'end_ms':100},{'start_ms':2000,'end_ms':2100}]); assert len(out)==2
def test_empty(): assert build_scene_map('',[]) == []

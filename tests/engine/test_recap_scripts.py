import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.ai.contracts import AITurn
from frameflow.db.repositories import recap as repo
from frameflow.domain.recap import RecapArtifact, RecapItem, RecapUnderstanding
from frameflow.domain.types import new_id
from frameflow.errors import ValidationFailed
from frameflow.services.recap import scripts

S={"scene_id":"1","start_ms":0,"end_ms":1000,"text":"Cô đi."}
T=dict(S,scene_id="2",start_ms=1000,end_ms=2000)
SCENES=[{"scene_id":"1","start_ms":0,"end_ms":1000},{"scene_id":"2","start_ms":1000,"end_ms":2000}]

@pytest.mark.parametrize("raw",["bad",json.dumps([S]),'{"segments":[]}',json.dumps({"segments":[dict(S,text=" ")]}),json.dumps({"segments":[dict(S,start_ms=False)]}),json.dumps({"segments":[dict(S,extra=1)]})])
def test_strict(raw):
    with pytest.raises(ValidationFailed):
        scripts.parse_provider_script(raw)

def test_budget():
    assert scripts.validate_script_segments([S],SCENES,2000).needs_review
    assert scripts.validate_script_segments([dict(S,text='a'*16),T],SCENES,2000).speed_factor == pytest.approx(16/14)
    result=scripts.validate_script_segments([dict(S,text="a"*17),T],SCENES,2000)
    assert result.blocking and result.speed_factor==1.2

def test_versions(api_client, project, project_headers, app_context,monkeypatch):
    ctx=app_context
    ctx.settings=replace(ctx.settings,ai_recap_studio=True)
    base=f"/projects/{project.id}/recap"
    def post(path, **data):
        return api_client.post(path,headers=project_headers,json=data)
    rid=post(base,ai_connection_id="ai").json()["id"]
    other=post(base,name='Other').json()["id"]
    item,aid=new_id(),new_id()
    rel=f"recap/{rid}/items/{item}/transcript.json"
    path=Path(project.root_path)/rel
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"language":"ja","cues":[{"text":"証拠"}]}))
    with ctx.db.transaction() as tx:
        repo.insert_recap_item(tx,project.id,RecapItem(id=item,recap_project_id=rid,ordinal=0,source_kind="local",duration_ms=2000))
        repo.insert_recap_artifact(tx,RecapArtifact(id=aid,project_id=project.id,recap_project_id=rid,item_id=item,kind="transcript",rel_path=rel,sha256=sha256(path.read_bytes()).hexdigest(),size_bytes=path.stat().st_size))
        repo.insert_understanding(tx,project.id,rid,RecapUnderstanding(recap_item_id=item,transcript_artifact_id=aid,scene_map={"scenes":SCENES},model_id="local",config_hash="hash"))
    monkeypatch.setattr(scripts,"get_connection",lambda *_:SimpleNamespace(model="model",revision=4))
    replies=iter([[S],[dict(S,text="a"*50),T],[S,T]])
    calls=[]
    def generate(ctx,cid,messages,tools,expected_revision,timeout_s):
        assert timeout_s == 300
        assert cid=="ai" and not tools and expected_revision==4 and "証拠" in str(messages)
        calls.append(messages)
        return AITurn({"content":json.dumps({"segments":next(replies)})},[],{})
    monkeypatch.setattr(scripts,"generate_turn",generate)
    assert post(f"{base}/{other}/items/{item}/scripts").status_code==404
    draft=post(f"{base}/{rid}/items/{item}/scripts").json()
    assert draft["status"]=="needs_review"
    url=f"{base}/{rid}/scripts/"
    def put(script,**body):
        return api_client.put(url+script["id"],headers=project_headers,json=body)
    assert put(draft,approve=True).json()==draft
    with pytest.raises(ValidationFailed):
        scripts.require_approved_script(ctx,item,draft["id"])
    edit=put(draft,scene_segments=[S,T]).json()
    assert edit["version"]==2 and edit["status"]=="draft"
    assert repo.get_recap_script(ctx.db.connection(),draft["id"]).status=="needs_review"
    assert put(draft, scene_segments=[S, T]).status_code == 422
    assert put(draft, scene_segments=[dict(S, text="Stale"), T]).status_code == 422
    assert put(draft, approve=True).status_code == 422
    assert put(edit, scene_segments=[S, T]).json() == edit
    approved=put(edit,approve=True).json()
    assert put(approved,approve=True).json()==approved
    assert approved["version"] == 3
    assert post(url+edit["id"]+"/regenerate",instructions="short").status_code == 422
    assert scripts.require_approved_script(ctx,item,approved["id"]).status=="approved"
    regenerated=post(url+approved["id"]+"/regenerate",instructions="short").json()
    assert regenerated["version"]==4 and regenerated["status"]=="draft"
    assert len(calls)==3 and regenerated["scene_segments"]["raw_provider_text"]
    with pytest.raises(ValidationFailed):
        scripts.require_approved_script(ctx,item,approved["id"])

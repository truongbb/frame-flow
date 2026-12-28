from frameflow.domain.types import new_id

def test_recap_create_get_list(api_client, project, project_headers, app_context):
 from dataclasses import replace
 app_context.settings = replace(app_context.settings, ai_recap_studio=True)
 r=api_client.post(f'/projects/{project.id}/recap',headers=project_headers,json={'name':'R','rights_acknowledged':True}); assert r.status_code==201
 rid=r.json()['id']; assert api_client.get(f'/projects/{project.id}/recap/{rid}',headers=project_headers).status_code==200
 assert api_client.get(f'/projects/{project.id}/recap/{rid}/items',headers=project_headers).json()==[]

def test_recap_url_list_persists_jobs_and_bad_item_isolated(api_client, project, project_headers,app_context):
 from dataclasses import replace
 app_context.settings=replace(app_context.settings,ai_recap_studio=True)
 r=api_client.post(f'/projects/{project.id}/recap',headers=project_headers,json={'rights_acknowledged':True}); rid=r.json()['id']
 r=api_client.post(f'/projects/{project.id}/recap/{rid}/items/import',headers=project_headers,json={'urls':'notaurl\nhttps://www.youtube.com/watch?v=abcdefghijk'}); assert r.status_code==200
 assert r.json()[0]['status']=='failed'; assert r.json()[1]['source_kind']=='url'
 assert len(api_client.get(f'/projects/{project.id}/recap/{rid}/items',headers=project_headers).json())==1

def test_recap_cross_project_rejected(api_client, project, make_project, project_headers, app_context):
 from dataclasses import replace
 app_context.settings = replace(app_context.settings, ai_recap_studio=True)
 other=make_project(); r=api_client.post(f'/projects/{other.id}/recap',headers=project_headers,json={}); assert r.status_code==404


def test_recap_openapi_declares_item_script_and_job_responses(api_client):
    schema = api_client.app.openapi()
    components = schema["components"]["schemas"]
    assert {"RecapItemResponse", "RecapScriptResponse", "RecapJobResponse", "RecapTranscriptCue"} <= components.keys()
    assert schema["paths"]["/projects/{project_id}/recap/{recap_id}/items"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["items"]["$ref"].endswith("/RecapItemResponse")

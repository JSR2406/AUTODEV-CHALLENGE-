"""Synthetic review-only tests: never execute generated Python/SQL/JS."""
import ast
import copy
import os
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient
from agents import backend_agent, database_agent, frontend_agent, planning_agent, testing_agent
from agents.review_policy import review_manifest, digest
from orchestrator import SimpleOrchestrator

KEY="synthetic-private-agent-key-0123456789"
HEAD={"X-AutoDev-Agent-Key":KEY}
BASE={"task_id":"fixture-task","story_id":"fixture-story","session_id":"fixture-session"}
STORY={"id":"fixture","title":"Example draft","description":"Synthetic user story","acceptance_criteria":[],"tech_hints":{}}
PLAN={"database":{"tables":[{"name":"items","columns":[{"name":"id","type":"SERIAL","constraints":"PRIMARY KEY"}]}],"relationships":[]},
      "backend":{"endpoints":[{"path":"/api/items","method":"GET","auth_required":True}],"middleware":[]},
      "frontend":{"components":["ItemList"],"state_management":"zustand","routing":"react-router"},
      "dependency_graph":{"nodes":["database","backend","frontend","testing"],"edges":[]}}

@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("AUTODEV_AGENT_KEY",KEY)
    monkeypatch.delenv("AUTODEV_ALLOW_PROVIDER",raising=False)

def test_agent_auth_required_and_missing_config_fails_closed(monkeypatch):
    for module,route,body in (
        (backend_agent,"backend",{"endpoints":[]}),
        (database_agent,"database",{"tables":[]}),
        (frontend_agent,"frontend",{"components":[]}),
        (testing_agent,"testing",{"code_layers":[]}),
    ):
        client=TestClient(module.app)
        assert client.post("/agents/"+route,json={**BASE,**body}).status_code==401
        assert client.post("/agents/"+route,json={**BASE,**body},headers={"X-AutoDev-Agent-Key":"wrong"}).status_code==401
    assert TestClient(planning_agent.app).get("/agents/planning/fixture").status_code==401
    monkeypatch.delenv("AUTODEV_AGENT_KEY")
    assert TestClient(backend_agent.app).post("/agents/backend",json={**BASE,"endpoints":[]},headers=HEAD).status_code==503

def test_template_input_injection_and_unapproved_tool_fields_denied():
    backend=TestClient(backend_agent.app)
    for endpoint in ({"path":"/api/../../x","method":"GET"},{"path":'/api/x"','method':"GET"},
                     {"path":"/api/x","method":"EXEC"},{"path":"/api/x","method":"GET","command":"synthetic"}):
        assert backend.post("/agents/backend",headers=HEAD,json={**BASE,"endpoints":[endpoint]}).status_code==422
    assert backend.post("/agents/backend",headers=HEAD,json={**BASE,"endpoints":[],"tool":"synthetic"}).status_code==422
    front=TestClient(frontend_agent.app)
    for name in ("../Unsafe","x;Unsafe","Bad\"Name"):
        assert front.post("/agents/frontend",headers=HEAD,json={**BASE,"components":[name]}).status_code==422
    db=TestClient(database_agent.app)
    for col in ({"name":"id","type":"TEXT; INVALID"},{"name":"id","type":"TEXT","constraints":"arbitrary statement"}):
        assert db.post("/agents/database",headers=HEAD,json={**BASE,"tables":[{"name":"items","columns":[col]}]}).status_code==422

def test_generated_drafts_not_executed_and_fake_coverage_removed():
    response=TestClient(backend_agent.app).post("/agents/backend",headers=HEAD,json={**BASE,"endpoints":[
        {"path":"/api/items","method":"GET","auth_required":True},
        {"path":"/api/items","method":"POST","auth_required":False}]})
    assert response.status_code==200
    files=response.json()["generated_files"]
    assert len(set(f["file_path"] for f in files))==2
    for artifact in files:
        ast.parse(artifact["content"])  # parse only; never import/execute generated code
        assert "HTTPException" in artifact["content"]
        assert "user_id" not in artifact["content"]
        assert len(artifact["sha256"])==64
    tests=TestClient(testing_agent.app).post("/agents/testing",headers=HEAD,json={**BASE,"code_layers":["backend","frontend"]}).json()
    assert tests["execution_status"]=="not_run" and tests["coverage"] is None and not tests["tests_passed"]
    frontend=TestClient(frontend_agent.app).post("/agents/frontend",headers=HEAD,json={**BASE,"components":["ItemList"]}).json()
    assert "fetch(" not in frontend["generated_files"][0]["content"]

def test_immutable_draft_manifest_and_stage_authz():
    seen=[]
    def transport(stage,payload):
        seen.append(stage)
        if stage=="planning":
            return {"status":"success","story_id":STORY["id"],"session_id":"server-fixture","architecture":copy.deepcopy(PLAN)}
        if stage=="testing":
            return {"status":"success","task_id":payload["task_id"],"test_files":[],"tests_passed":False,"coverage":None,"execution_status":"not_run"}
        path={"database":"database/schema.sql","backend":"app/routes/items.py","frontend":"src/components/ItemList.tsx"}[stage]
        return {"status":"success","task_id":payload["task_id"],"generated_files":[{"file_path":path,"content":"synthetic inert draft","language":{"database":"sql","backend":"python","frontend":"typescript"}[stage]}]}
    result=SimpleOrchestrator(transport).process_story(STORY)
    assert result["status"]=="review_required" and result["execution_status"]=="not_run"
    assert seen==["planning","database","backend","frontend","testing"]
    assert result["input_sha256"]==digest(STORY)
    bundle={k:v for k,v in result.items() if k not in ("status","bundle_sha256")}
    assert result["bundle_sha256"]==digest(bundle)
    with pytest.raises(ValueError):
        review_manifest([{"file_path":"app/routes/../x.py","content":"fixture","language":"python"}],("app/routes/",))
    with pytest.raises(ValueError):
        review_manifest([{"file_path":"app/routes/x.py","content":"fixture","language":"python","sha256":"bad"}],("app/routes/",))

def test_injected_tool_response_and_false_test_pass_block_all_further_actions():
    calls=[]
    def fake(stage,payload):
        calls.append(stage)
        if stage=="planning":
            return {"status":"success","story_id":STORY["id"],"session_id":"fixture","architecture":copy.deepcopy(PLAN),"tool":"synthetic"}
        raise AssertionError("Should not call a later stage")
    assert SimpleOrchestrator(fake).process_story(STORY)["status"]=="blocked"
    assert calls==["planning"]
    def false_claim(stage,payload):
        if stage=="planning":
            return {"status":"success","story_id":STORY["id"],"session_id":"fixture","architecture":copy.deepcopy(PLAN)}
        if stage=="testing":
            return {"status":"success","task_id":payload["task_id"],"test_files":[],"tests_passed":True,"coverage":99.0,"execution_status":"completed"}
        return {"status":"success","task_id":payload["task_id"],"generated_files":[]}
    result=SimpleOrchestrator(false_claim).process_story(STORY)
    assert result["status"]=="blocked" and result["stage"]=="testing"

def test_planner_mints_non_overwritable_draft_id_and_defaults_to_mock():
    assert planning_agent.openai_client is None
    request={"story_id":"story","session_id":"caller-chosen","title":"Fixture draft","description":"Synthetic fixture",
             "acceptance_criteria":[],"tech_hints":{},"project_id":"local"}
    with patch.object(planning_agent,"log_execution",new_callable=AsyncMock), \
         patch.object(planning_agent.redis_client,"set",return_value=True) as cache:
        result=TestClient(planning_agent.app).post("/agents/planning",headers=HEAD,json=request)
        assert result.status_code==200
        sid=result.json()["session_id"]
        assert sid!="caller-chosen" and len(sid)==48
        assert cache.call_args.kwargs["nx"] is True

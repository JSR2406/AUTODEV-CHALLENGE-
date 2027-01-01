"""Private draft-only orchestrator; generated artifacts are never executed."""
import json
import os
import secrets
from types import MappingProxyType
from typing import Dict
import requests
from agents.review_policy import validate_architecture, review_manifest, digest

_ENDPOINTS = MappingProxyType({
    "planning":"http://127.0.0.1:8000/agents/planning",
    "database":"http://127.0.0.1:8003/agents/database",
    "backend":"http://127.0.0.1:8002/agents/backend",
    "frontend":"http://127.0.0.1:8001/agents/frontend",
    "testing":"http://127.0.0.1:8004/agents/testing",
})
_PREFIXES = MappingProxyType({
    "database":("database/schema.sql","app/models.py"),
    "backend":("app/routes/",),
    "frontend":("src/components/",),
    "testing":("tests/","src/components/__tests__/"),
})
_MAX_RESPONSE=1024*1024

class SimpleOrchestrator:
    def __init__(self, transport=None):
        # Test injection only; production uses fixed loopback services.
        self._transport = transport or self._post

    @staticmethod
    def _post(stage, payload):
        key=os.getenv("AUTODEV_AGENT_KEY","")
        if len(key)<32:
            raise ValueError("Private agent key not configured")
        with requests.Session() as client:
            client.trust_env=False
            with client.post(_ENDPOINTS[stage],json=payload,
                             headers={"X-AutoDev-Agent-Key":key},
                             timeout=(3,30),stream=True,allow_redirects=False) as response:
                if not 200<=response.status_code<300:
                    raise ValueError("Agent request failed")
                chunks=[]; count=0
                for chunk in response.iter_content(8192):
                    count+=len(chunk)
                    if count>_MAX_RESPONSE:
                        raise ValueError("Agent response exceeds limit")
                    chunks.append(chunk)
                return json.loads(b"".join(chunks))

    @staticmethod
    def _check_response(result, allowed, task_id=None):
        if not isinstance(result,dict) or set(result)-set(allowed):
            raise ValueError("Unexpected response/tool action")
        if result.get("status") != "success":
            raise ValueError("Agent did not produce a draft")
        if task_id is not None and result.get("task_id") != task_id:
            raise ValueError("Mismatched agent task")

    def process_story(self, story: Dict) -> Dict:
        """Fixed stage order; no dynamic tools, shell, writes, publishing or deploys."""
        stage="input"
        try:
            # Detach caller's object before passing any data to the stages.
            input_hash=digest(story)
            story=json.loads(json.dumps(story))
            stage="planning"
            initial_session=secrets.token_hex(24)
            result=self._transport(stage,{
                "story_id":story["id"],"session_id":initial_session,
                "title":story["title"],"description":story["description"],
                "acceptance_criteria":story.get("acceptance_criteria",[]),
                "tech_hints":story.get("tech_hints",{}),"project_id":"review-draft",
            })
            self._check_response(result,("status","story_id","session_id","architecture","execution_time_seconds"))
            if result.get("story_id") != story["id"]:
                raise ValueError("Mismatched story")
            architecture=json.loads(json.dumps(result["architecture"]))
            validate_architecture(architecture)
            plan_hash=digest(architecture)
            session_id=result["session_id"]
            if not isinstance(session_id,str) or len(session_id)>128 or not session_id:
                raise ValueError("Invalid session")
            artifact_list=[]
            path_set=set()
            for stage,data in (
                ("database",{"tables":architecture["database"]["tables"]}),
                ("backend",{"endpoints":architecture["backend"]["endpoints"]}),
                ("frontend",{"components":architecture["frontend"]["components"]}),
                ("testing",{"code_layers":["database","backend","frontend"]}),
            ):
                task_id=secrets.token_hex(16)
                response=self._transport(stage,{"task_id":task_id,"story_id":story["id"],"session_id":session_id,
                                                **json.loads(json.dumps(data))})
                if stage=="testing":
                    self._check_response(response,("status","task_id","tests_passed","coverage","total_tests","test_files","execution_status"),task_id)
                    if response.get("execution_status")!="not_run" or response.get("tests_passed") is not False or response.get("coverage") is not None:
                        raise ValueError("Unverified test execution claim")
                    artifacts=response["test_files"]
                else:
                    self._check_response(response,("status","task_id","generated_files"),task_id)
                    artifacts=response["generated_files"]
                for artifact in review_manifest(artifacts,_PREFIXES[stage]):
                    if artifact["file_path"].lower() in path_set:
                        raise ValueError("Conflicting output artifact")
                    path_set.add(artifact["file_path"].lower())
                    artifact_list.append(artifact)
            # Verify the plan was not mutated across stages. Return a detached
            # content-addressed draft; never claim test execution or deployment.
            if digest(architecture)!=plan_hash:
                raise ValueError("Plan changed during generation")
            bundle={"story_id":story["id"],"session_id":session_id,"input_sha256":input_hash,
                    "architecture":architecture,"architecture_sha256":plan_hash,
                    "artifacts":artifact_list,"execution_status":"not_run","tests_passed":False,"coverage":None}
            return {"status":"review_required",**bundle,"bundle_sha256":digest(bundle)}
        except (ValueError, KeyError, TypeError, requests.RequestException, UnicodeError):
            return {"status":"blocked","stage":stage,"error":"Draft failed validation or agent unavailable"}

# Example usage
if __name__ == "__main__":
    orchestrator = SimpleOrchestrator()
    
    # Sample user story
    sample_story = {
        "id": "US-001",
        "title": "User Authentication",
        "description": "As a user, I want to log in with email and password so that I can access my account",
        "acceptance_criteria": [
            {"id": 1, "text": "User can enter email and password", "priority": "must-have"},
            {"id": 2, "text": "System validates credentials", "priority": "must-have"},
            {"id": 3, "text": "User receives JWT token on success", "priority": "must-have"}
        ],
        "tech_hints": {
            "requires_auth": True,
            "requires_database": True,
            "requires_api": True,
            "requires_ui": True,
            "complexity": "medium"
        }
    }
    
    result = orchestrator.process_story(sample_story)
    
    print("\n📊 Final Result:")
    print(json.dumps(result, indent=2))

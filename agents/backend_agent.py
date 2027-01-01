"""
Backend Agent - Generates FastAPI endpoints
"""

from fastapi import FastAPI, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Dict
try:
    from .review_policy import require_agent_key, review_manifest, validate_endpoints
except ImportError:
    from review_policy import require_agent_key, review_manifest, validate_endpoints
import logging
from datetime import datetime

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Backend Agent")

class BackendTask(BaseModel):
    model_config = {"extra": "forbid"}
    task_id: str
    story_id: str
    session_id: str
    endpoints: List[Dict]

class BackendResponse(BaseModel):
    status: str
    task_id: str
    generated_files: List[Dict[str, str]]

def generate_fastapi_endpoint(endpoint: Dict) -> str:
    """Generate a nonfunctional review stub; no mock authorization or writes."""
    validate_endpoints([endpoint])
    path = endpoint["path"]
    method = endpoint["method"]
    # Auth-required endpoints deny access until a real identity integration exists.
    status = 503 if endpoint.get("auth_required", False) else 501
    detail = "Authentication not configured" if status == 503 else "Draft endpoint not implemented"
    return (
        "# REVIEW ONLY - do not deploy without architecture and security review.\n"
        "from fastapi import APIRouter, HTTPException\n"
        "router = APIRouter()\n"
        f"@router.{method.lower()}({path!r})\n"
        f"async def draft_endpoint():\n    raise HTTPException(status_code={status}, detail={detail!r})\n"
    )

@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": "backend-agent",
        "timestamp": datetime.utcnow().isoformat()
    }

@app.post("/agents/backend", response_model=BackendResponse, dependencies=[Depends(require_agent_key)])
async def generate_backend(task: BackendTask):
    logger.info(f"Backend generation for task: {task.task_id}")
    
    try:
        validate_endpoints(task.endpoints)
        generated_files = []
        
        for endpoint in task.endpoints:
            code = generate_fastapi_endpoint(endpoint)
            path_name = endpoint["path"].replace("/", "_").replace("{", "").replace("}", "") + "_" + endpoint["method"].lower()
            
            generated_files.append({
                "file_path": f"app/routes/{path_name.lstrip('_')}.py",
                "content": code,
                "language": "python"
            })
        
        logger.info(f"Generated {len(generated_files)} endpoints")
        
        return BackendResponse(
            status="success",
            task_id=task.task_id,
            generated_files=review_manifest(generated_files, ('app/routes/',))
        )
        
    except ValueError:
        raise HTTPException(status_code=422, detail="Draft input violates generation policy")
    except Exception as e:
        logger.error(f"Backend generation failed: {str(e)}")
        raise HTTPException(status_code=500, detail="Draft generation failed")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)

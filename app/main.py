from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.settings import get_settings

# Settings must exist before route imports construct DB/provider infrastructure.
get_settings()

from app.api.routes.assistant import router as assistant_router
from app.api.routes.cases import router as cases_router
from app.api.routes.exports import router as exports_router
from app.api.routes.research import router as research_router
from app.api.routes.sources import router as sources_router
from app.config import REPORT_DIR
from app.services.ai_model_gateway import AIProviderError, initialize_ai_gateway
from fastapi.responses import JSONResponse
from app.services.case_contracts import CaseTerminalError
from app.services.case_domain_event_service import MandatoryProjectionError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Eager process client construction. OpenAI() does not perform I/O.
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    initialize_ai_gateway()
    yield


app = FastAPI(title="GrievanceHub", lifespan=lifespan)
from app.api.local_boundary import LocalBoundaryMiddleware

app.add_middleware(LocalBoundaryMiddleware)


@app.exception_handler(AIProviderError)
async def ai_provider_failed(_request, error):
    return JSONResponse(status_code=504 if error.category == "timeout" else 503,
        content={"detail": {"code": error.category,
            "message": "AI processing is temporarily unavailable or exceeded its budget. This does not establish that authority is missing.",
            "correlation_id": error.trace_id}})


@app.exception_handler(CaseTerminalError)
async def terminal_conflict(_request, error):
    return JSONResponse(status_code=409, content={"detail": str(error)})


@app.exception_handler(MandatoryProjectionError)
async def mandatory_projection_failed(_request, error):
    return JSONResponse(status_code=500, content={"detail": str(error)})


app.include_router(assistant_router)
app.include_router(sources_router)
app.include_router(research_router)
app.include_router(cases_router)
app.include_router(exports_router)



@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "GrievanceHub",
    }

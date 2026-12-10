"""API routes for 3-Model ML Evaluation, What-If Predictions, and Online Feedback Retraining."""

from fastapi import APIRouter, Request
from backend.models import MLWhatIfRequest

router = APIRouter(prefix="/api/ml", tags=["ml"])


@router.get("/evaluation")
def get_ml_evaluation(request: Request) -> dict:
    return {"evaluation": request.app.state.risk_engine.evaluation_report}


@router.post("/predict")
def predict_what_if(payload: MLWhatIfRequest, request: Request) -> dict:
    features = payload.model_dump()
    features["touches_database"] = int(payload.touches_database)
    features["touches_api"] = int(payload.touches_api)
    features["touches_frontend"] = int(payload.touches_frontend)
    prediction = request.app.state.risk_engine.predict(features)
    return {"features": features, "prediction": prediction}


@router.post("/retrain")
def retrain_on_feedback(request: Request) -> dict:
    """Retrain ML models incorporating logged dry-run failures/passes and rollbacks."""
    report = request.app.state.service.retrain_ml_from_feedback()
    return {"status": "retrained", "evaluation": report}

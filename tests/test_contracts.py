from cadagent.schemas import (
    AgentResponse,
    AgentStatus,
    CheckSpec,
    Feature,
    ModelPlan,
    RequirementState,
    Slot,
    SlotSource,
    SlotStatus,
)


def test_requirement_state_roundtrip():
    state = RequirementState(
        slots={
            "device_size": Slot(
                name="device_size",
                value=[160.0, 78.0, 12.0],
                unit="mm",
                source=SlotSource.USER,
                status=SlotStatus.CONFIRMED,
            )
        },
        ready_to_plan=True,
    )
    payload = state.model_dump(mode="json")
    assert payload["slots"]["device_size"]["source"] == "user"
    assert RequirementState.model_validate(payload).ready_to_plan is True


def test_model_plan_and_response():
    plan = ModelPlan(
        params={"base_w": 120.0, "angle": 65.0},
        features=[Feature(op="stand_body")],
        checks=[CheckSpec(id="bbox_x", expected=120.0, tol=0.5)],
    )
    response = AgentResponse(
        status=AgentStatus.MODEL_READY,
        message="ok",
        plan=plan,
        run_id="r1",
        version=1,
    )
    assert response.plan is not None
    assert response.model_dump(mode="json")["status"] == "model_ready"

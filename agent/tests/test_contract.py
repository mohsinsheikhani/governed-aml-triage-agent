"""The names the API calls the workflow by. The API imports no agent code, so a rename here breaks it silently."""
import temporalio.workflow

from src.workflows import activities, triage


def test_names_the_api_uses():
    definition = temporalio.workflow._Definition.must_from_class(triage.TriageWorkflow)
    assert definition.name == "TriageWorkflow"
    assert "status" in definition.queries
    assert "approve_close" in definition.updates
    assert {"pause", "resume"} <= set(definition.signals)


def test_error_types_the_api_maps():
    assert (triage.FORBIDDEN, triage.CONFLICT, triage.INVALID) == ("Forbidden", "Conflict", "Invalid")


def test_activity_names_the_workflow_calls():
    names = {a.__temporal_activity_definition.name for a in activities.ALL}
    assert names == {"load_approvers", "write_draft", "act", "record_decision", "expire_close_request"}

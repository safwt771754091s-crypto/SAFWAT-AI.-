from backend.app.policy import ActionClass, requires_approval


def test_read_does_not_require_approval():
    assert not requires_approval(ActionClass.READ)


def test_workspace_write_does_not_require_approval():
    assert not requires_approval(ActionClass.WORKSPACE_WRITE)


def test_sensitive_actions_require_approval():
    for action in (ActionClass.EXTERNAL_SEND, ActionClass.DESTRUCTIVE, ActionClass.PRODUCTION_DEPLOY, ActionClass.CREDENTIAL_CHANGE):
        assert requires_approval(action)

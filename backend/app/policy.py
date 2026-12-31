from enum import StrEnum


class ActionClass(StrEnum):
    READ = "read"
    WORKSPACE_WRITE = "workspace_write"
    EXTERNAL_SEND = "external_send"
    DESTRUCTIVE = "destructive"
    PRODUCTION_DEPLOY = "production_deploy"
    CREDENTIAL_CHANGE = "credential_change"


APPROVAL_REQUIRED = {
    ActionClass.EXTERNAL_SEND,
    ActionClass.DESTRUCTIVE,
    ActionClass.PRODUCTION_DEPLOY,
    ActionClass.CREDENTIAL_CHANGE,
}


def requires_approval(action: ActionClass) -> bool:
    return action in APPROVAL_REQUIRED

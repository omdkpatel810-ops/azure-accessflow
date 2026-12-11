"""The Log Analytics tables the rules read, as the Kusto check builds them (names and types)."""

SIGNINS = [("TimeGenerated", "datetime"), ("UserPrincipalName", "string"), ("UserId", "string"), ("ResultType", "string"), ("AppDisplayName", "string"), ("IPAddress", "string")]
TABLES = {
    "SigninLogs": SIGNINS,
    "AADNonInteractiveUserSignInLogs": SIGNINS,
    "AuditLogs": [("TimeGenerated", "datetime"), ("OperationName", "string"), ("InitiatedBy", "dynamic"), ("TargetResources", "dynamic"), ("Result", "string")],
    "AccessFlow_CL": [
        ("TimeGenerated", "datetime"),
        ("WorkerId", "string"),
        ("AccountId", "string"),
        ("Upn", "string"),
        ("Action", "string"),
        ("Target", "string"),
        ("Reason", "string"),
        ("LeftAt", "datetime"),
        ("DueAt", "datetime"),
        ("OutlivedSeconds", "real"),
    ],
}

# Sentinel: Entra ID's sign-in and audit logs, the workflows' own records (AccessFlow_CL, through the Logs
# Ingestion API), and the six rules in detections/, rendered into rules.json.

resource "azurerm_sentinel_log_analytics_workspace_onboarding" "af" {
  workspace_id = azurerm_log_analytics_workspace.af.id
}

resource "azurerm_monitor_aad_diagnostic_setting" "entra" {
  name                       = "accessflow-entra"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.af.id

  dynamic "enabled_log" {
    for_each = ["SignInLogs", "NonInteractiveUserSignInLogs", "AuditLogs"]
    content {
      category = enabled_log.value
    }
  }
}

locals {
  audit_columns = [
    { name = "TimeGenerated", type = "datetime" },
    { name = "WorkerId", type = "string" },
    { name = "AccountId", type = "string" },
    { name = "Upn", type = "string" },
    { name = "Action", type = "string" },
    { name = "Target", type = "string" },
    { name = "Reason", type = "string" },
    { name = "LeftAt", type = "datetime" },
    { name = "DueAt", type = "datetime" },
    { name = "OutlivedSeconds", type = "real" },
  ]
}

resource "azapi_resource" "audit_table" {
  type      = "Microsoft.OperationalInsights/workspaces/tables@2022-10-01"
  name      = "AccessFlow_CL"
  parent_id = azurerm_log_analytics_workspace.af.id

  body = {
    properties = {
      plan            = "Analytics"
      retentionInDays = 365
      schema          = { name = "AccessFlow_CL", columns = local.audit_columns }
    }
  }
}

resource "azurerm_monitor_data_collection_endpoint" "af" {
  name                = "dce-accessflow"
  resource_group_name = local.rg
  location            = local.home
  tags                = local.tags
}

resource "azurerm_monitor_data_collection_rule" "audit" {
  name                        = "dcr-accessflow-audit"
  resource_group_name         = local.rg
  location                    = local.home
  data_collection_endpoint_id = azurerm_monitor_data_collection_endpoint.af.id
  description                 = "The workflows' audit records, into AccessFlow_CL."
  tags                        = local.tags

  destinations {
    log_analytics {
      name                  = "workspace"
      workspace_resource_id = azurerm_log_analytics_workspace.af.id
    }
  }

  stream_declaration {
    stream_name = "Custom-AccessFlow"
    dynamic "column" {
      for_each = local.audit_columns
      content {
        name = column.value.name
        type = column.value.type
      }
    }
  }

  data_flow {
    streams       = ["Custom-AccessFlow"]
    destinations  = ["workspace"]
    transform_kql = "source"
    output_stream = "Custom-AccessFlow_CL"
  }

  depends_on = [azapi_resource.audit_table]
}

locals {
  rules = { for r in jsondecode(file("${path.module}/rules.json")) : r.id => merge(r, {
    # The rules that tell the workflows from people by the identity that made a change.
    query = replace(r.query, "{{workflows_app_id}}", data.azuread_service_principal.workflows.client_id)
  }) }
  entity_mappings = { for k, r in local.rules : k => { for t in distinct([for e in r.entities : e.type]) : t => [for e in r.entities : e if e.type == t] } }
}

resource "azurerm_sentinel_alert_rule_nrt" "rule" {
  for_each = { for k, r in local.rules : k => r if r.kind == "nrt" }

  name                       = each.key
  log_analytics_workspace_id = azurerm_sentinel_log_analytics_workspace_onboarding.af.workspace_id
  display_name               = each.value.name
  description                = each.value.description
  severity                   = each.value.severity
  query                      = each.value.query
  tactics                    = each.value.tactics
  techniques                 = each.value.techniques

  dynamic "entity_mapping" {
    for_each = local.entity_mappings[each.key]
    content {
      entity_type = entity_mapping.key
      dynamic "field_mapping" {
        for_each = entity_mapping.value
        content {
          identifier  = field_mapping.value.identifier
          column_name = field_mapping.value.column
        }
      }
    }
  }

  event_grouping {
    aggregation_method = "AlertPerResult"
  }

  depends_on = [azapi_resource.audit_table]
}

resource "azurerm_sentinel_alert_rule_scheduled" "rule" {
  for_each = { for k, r in local.rules : k => r if r.kind == "scheduled" }

  name                       = each.key
  log_analytics_workspace_id = azurerm_sentinel_log_analytics_workspace_onboarding.af.workspace_id
  display_name               = each.value.name
  description                = each.value.description
  severity                   = each.value.severity
  query                      = each.value.query
  query_frequency            = each.value.frequency
  query_period               = each.value.period
  trigger_operator           = "GreaterThan"
  trigger_threshold          = 0
  tactics                    = each.value.tactics
  techniques                 = each.value.techniques

  dynamic "entity_mapping" {
    for_each = local.entity_mappings[each.key]
    content {
      entity_type = entity_mapping.key
      dynamic "field_mapping" {
        for_each = entity_mapping.value
        content {
          identifier  = field_mapping.value.identifier
          column_name = field_mapping.value.column
        }
      }
    }
  }

  event_grouping {
    aggregation_method = "AlertPerResult"
  }

  depends_on = [azapi_resource.audit_table]
}

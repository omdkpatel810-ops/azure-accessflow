# The two function apps on Flex Consumption, each with its own identity. The HR system's API lets in the
# workflows' identity and nobody else (App Service authentication).

resource "azurerm_log_analytics_workspace" "af" {
  name                = "log-accessflow-${local.suffix}"
  resource_group_name = local.rg
  location            = local.home
  sku                 = "PerGB2018"
  retention_in_days   = 90
  tags                = local.tags
}

resource "azurerm_application_insights" "af" {
  name                = "appi-accessflow"
  resource_group_name = local.rg
  location            = local.home
  workspace_id        = azurerm_log_analytics_workspace.af.id
  application_type    = "other"
  tags                = local.tags
}

resource "azurerm_service_plan" "app" {
  #checkov:skip=CKV_AZURE_212:Flex Consumption scales from zero; a missed queue message is retried, and the sweep catches anything due.
  #checkov:skip=CKV_AZURE_225:As above: one zone is enough for a lab.
  for_each = toset(["hr", "workflows"])

  name                = "asp-accessflow-${each.key}"
  resource_group_name = local.rg
  location            = local.home
  os_type             = "Linux"
  sku_name            = "FC1"
  tags                = local.tags
}

locals {
  common_settings = {
    AzureWebJobsStorage__accountName             = azurerm_storage_account.af.name
    AccessFlowStorage__queueServiceUri           = azurerm_storage_account.af.primary_queue_endpoint
    ACCESSFLOW_STORAGE                           = azurerm_storage_account.af.name
    ACCESSFLOW_YEAR                              = "2027"
    ACCESSFLOW_SEED                              = "2027"
    ACCESSFLOW_REPLAY_BEGAN                      = tostring(time_static.replay.unix)
    ACCESSFLOW_REPLAY_SPEED                      = tostring(var.replay_speed)
    APPLICATIONINSIGHTS_AUTHENTICATION_STRING    = "Authorization=AAD"
    WEBSITE_AUTH_AAD_ALLOWED_TENANTS             = data.azurerm_client_config.current.tenant_id
    MICROSOFT_PROVIDER_AUTHENTICATION_SECRET_SET = "false"
  }
  settings = {
    hr = local.common_settings
    workflows = merge(local.common_settings, {
      ACCESSFLOW_HR_URL           = "https://func-accessflow-hr-${local.suffix}.azurewebsites.net"
      ACCESSFLOW_HR_AUDIENCE      = one(azuread_application.hr_api.identifier_uris)
      ACCESSFLOW_ADMIN_UNIT       = azuread_administrative_unit.accessflow.object_id
      ACCESSFLOW_UPN_DOMAIN       = local.upn_domain
      ACCESSFLOW_DCE              = azurerm_monitor_data_collection_endpoint.af.logs_ingestion_endpoint
      ACCESSFLOW_DCR              = azurerm_monitor_data_collection_rule.audit.immutable_id
      ACCESSFLOW_BASE_URL         = "https://func-accessflow-workflows-${local.suffix}.azurewebsites.net/api"
      ACCESSFLOW_LINK_KEY         = "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.af.name};SecretName=link-signing-key)"
      ACCESSFLOW_VID_CALLBACK_KEY = "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.af.name};SecretName=verified-id-callback-key)"
      ACCESSFLOW_VID_AUTHORITY    = var.verified_id_authority
      ACCESSFLOW_VID_CONTRACT     = var.employee_contract
      ACCESSFLOW_VID_ISSUERS      = join(",", var.identity_issuers)
    })
  }
}

resource "azurerm_function_app_flex_consumption" "workflows" {
  name                        = "func-accessflow-workflows-${local.suffix}"
  resource_group_name         = local.rg
  location                    = local.home
  service_plan_id             = azurerm_service_plan.app["workflows"].id
  storage_container_type      = "blobContainer"
  storage_container_endpoint  = "${azurerm_storage_account.af.primary_blob_endpoint}deploy-workflows"
  storage_authentication_type = "SystemAssignedIdentity"
  runtime_name                = "python"
  runtime_version             = "3.12"
  maximum_instance_count      = 40
  instance_memory_in_mb       = 2048
  https_only                  = true
  app_settings                = local.settings.workflows
  tags                        = local.tags

  identity {
    type = "SystemAssigned"
  }

  site_config {
    application_insights_connection_string = azurerm_application_insights.af.connection_string
    minimum_tls_version                    = "1.2"
  }
}

resource "azurerm_function_app_flex_consumption" "hr" {
  name                        = "func-accessflow-hr-${local.suffix}"
  resource_group_name         = local.rg
  location                    = local.home
  service_plan_id             = azurerm_service_plan.app["hr"].id
  storage_container_type      = "blobContainer"
  storage_container_endpoint  = "${azurerm_storage_account.af.primary_blob_endpoint}deploy-hr"
  storage_authentication_type = "SystemAssignedIdentity"
  runtime_name                = "python"
  runtime_version             = "3.12"
  maximum_instance_count      = 10
  instance_memory_in_mb       = 2048
  https_only                  = true
  app_settings                = local.settings.hr
  tags                        = local.tags

  identity {
    type = "SystemAssigned"
  }

  site_config {
    application_insights_connection_string = azurerm_application_insights.af.connection_string
    minimum_tls_version                    = "1.2"
  }

  # The HR API: Entra ID sign-in required, and only the workflows' identity allowed in.
  auth_settings_v2 {
    auth_enabled           = true
    require_authentication = true
    unauthenticated_action = "Return401"

    active_directory_v2 {
      client_id                  = azuread_application.hr_api.client_id
      tenant_auth_endpoint       = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
      allowed_audiences          = azuread_application.hr_api.identifier_uris
      allowed_applications       = [data.azuread_service_principal.workflows.client_id]
      client_secret_setting_name = "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET_SET"
    }

    login {
      token_store_enabled = false
    }
  }
}

# --- who may do what -------------------------------------------------------------------------------------------------

locals {
  roles = {
    "hr/blob"             = { principal = local.hr_principal, role = "Storage Blob Data Owner", scope = azurerm_storage_account.af.id }
    "hr/queue"            = { principal = local.hr_principal, role = "Storage Queue Data Contributor", scope = azurerm_storage_account.af.id }
    "workflows/blob"      = { principal = local.workflows_principal, role = "Storage Blob Data Owner", scope = azurerm_storage_account.af.id }
    "workflows/queue"     = { principal = local.workflows_principal, role = "Storage Queue Data Contributor", scope = azurerm_storage_account.af.id }
    "workflows/table"     = { principal = local.workflows_principal, role = "Storage Table Data Contributor", scope = azurerm_storage_account.af.id }
    "workflows/secrets"   = { principal = local.workflows_principal, role = "Key Vault Secrets User", scope = azurerm_key_vault.af.id }
    "workflows/ingest"    = { principal = local.workflows_principal, role = "Monitoring Metrics Publisher", scope = azurerm_monitor_data_collection_rule.audit.id }
    "hr/telemetry"        = { principal = local.hr_principal, role = "Monitoring Metrics Publisher", scope = azurerm_application_insights.af.id }
    "workflows/telemetry" = { principal = local.workflows_principal, role = "Monitoring Metrics Publisher", scope = azurerm_application_insights.af.id }
  }
}

resource "azurerm_role_assignment" "app" {
  for_each = local.roles

  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = each.value.principal
  principal_type       = "ServicePrincipal"
}

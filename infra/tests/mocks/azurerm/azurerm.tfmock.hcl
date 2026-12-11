# Shared stand-ins for Azure, used by every test file.

mock_data "azurerm_client_config" {
  defaults = {
    tenant_id       = "00000000-0000-0000-0000-00000000aaaa"
    subscription_id = "00000000-0000-0000-0000-00000000bbbb"
    object_id       = "00000000-0000-0000-0000-00000000cccc"
  }
}

mock_data "azurerm_resource_group" {
  defaults = {
    id       = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod"
    location = "canadacentral"
    tags     = { owner = "platform-lead@example.com", "cost-center" = "cc-7500", environment = "prod", team = "accessflow" }
  }
}

mock_resource "azurerm_storage_account" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Storage/storageAccounts/staccessflow", primary_blob_endpoint = "https://staccessflow.blob.core.windows.net/", primary_queue_endpoint = "https://staccessflow.queue.core.windows.net/" }
}

mock_resource "azurerm_storage_container" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Storage/storageAccounts/staccessflow/blobServices/default/containers/audit" }
}

mock_resource "azurerm_key_vault" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.KeyVault/vaults/kv-accessflow" }
}

mock_resource "azurerm_log_analytics_workspace" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.OperationalInsights/workspaces/log-accessflow" }
}

mock_resource "azurerm_sentinel_log_analytics_workspace_onboarding" {
  defaults = { workspace_id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.OperationalInsights/workspaces/log-accessflow" }
}

mock_resource "azurerm_application_insights" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Insights/components/appi-accessflow", connection_string = "InstrumentationKey=00000000-0000-0000-0000-000000000000" }
}

mock_resource "azurerm_service_plan" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Web/serverFarms/asp-accessflow" }
}

mock_resource "azurerm_monitor_data_collection_endpoint" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Insights/dataCollectionEndpoints/dce-accessflow", logs_ingestion_endpoint = "https://dce-accessflow.canadacentral-1.ingest.monitor.azure.com" }
}

mock_resource "azurerm_monitor_data_collection_rule" {
  defaults = { id = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Insights/dataCollectionRules/dcr-accessflow-audit", immutable_id = "dcr-00000000000000000000000000000000" }
}

mock_resource "azurerm_function_app_flex_consumption" {
  defaults = {
    id       = "/subscriptions/00000000-0000-0000-0000-00000000bbbb/resourceGroups/rg-accessflow-prod/providers/Microsoft.Web/sites/func-accessflow"
    identity = { principal_id = "11111111-1111-1111-1111-111111111111", tenant_id = "00000000-0000-0000-0000-00000000aaaa", type = "SystemAssigned", identity_ids = [] }
  }
}

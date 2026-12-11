output "github_variables" {
  description = "The variables the GitHub environment `production` needs for the Deploy workflow (none is secret)."
  value = {
    AZURE_TENANT_ID       = data.azurerm_client_config.current.tenant_id
    AZURE_SUBSCRIPTION_ID = data.azurerm_client_config.current.subscription_id
    HR_APP                = azurerm_function_app_flex_consumption.hr.name
    WORKFLOWS_APP         = azurerm_function_app_flex_consumption.workflows.name
  }
}

output "administrative_unit" {
  description = "The unit every AccessFlow account and app group lives in."
  value       = azuread_administrative_unit.accessflow.object_id
}

output "onboarding_url" {
  description = "Where new hires' links point."
  value       = local.settings.workflows.ACCESSFLOW_BASE_URL
}

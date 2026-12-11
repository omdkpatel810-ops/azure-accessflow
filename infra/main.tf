# The two function apps (the HR system and the workflows), their storage, the audit trail, and the keys.

data "azurerm_client_config" "current" {}

data "azurerm_resource_group" "af" {
  name = var.resource_group_name
}

locals {
  rg     = data.azurerm_resource_group.af.name
  home   = data.azurerm_resource_group.af.location
  suffix = substr(sha1("${data.azurerm_client_config.current.subscription_id}-accessflow"), 0, 8)
  tags   = { for k in ["owner", "cost-center", "environment", "team"] : k => data.azurerm_resource_group.af.tags[k] if contains(keys(data.azurerm_resource_group.af.tags), k) }

  workflows_principal = azurerm_function_app_flex_consumption.workflows.identity[0].principal_id
  hr_principal        = azurerm_function_app_flex_consumption.hr.identity[0].principal_id
}

# When the HR system's replay began: its year's 1 January is mapped onto this moment.
resource "time_static" "replay" {}

# --- storage: queues, the state table, the audit trail, the outbox --------------------------------------------------

# tflint-ignore: azurerm_resources_missing_prevent_destroy # the audit trail is protected by its immutability policy, not by Terraform
resource "azurerm_storage_account" "af" {
  #checkov:skip=CKV_AZURE_33:Queue logs go to the workspace through the diagnostic setting below.
  #checkov:skip=CKV_AZURE_43:Checkov can't read the interpolated name; it's "staccessflow" and 8 hex characters, 20 in all.
  #checkov:skip=CKV_AZURE_59:Flex Consumption apps outside a network reach it over the internet, signed in with Entra ID; there are no keys.
  #checkov:skip=CKV_AZURE_206:Locally redundant is enough for a lab; the audit trail's copy in Log Analytics is the second.
  #checkov:skip=CKV2_AZURE_1:Microsoft-managed keys are enough for this data.
  #checkov:skip=CKV2_AZURE_33:A private endpoint would need the apps in a network; see README.
  #checkov:skip=CKV2_AZURE_40:Shared keys are off: shared_access_key_enabled = false.
  #checkov:skip=CKV2_AZURE_41:There are no keys to sign a SAS with.
  name                            = "staccessflow${local.suffix}"
  resource_group_name             = local.rg
  location                        = local.home
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags

  blob_properties {
    versioning_enabled = true # required for container immutability with versioning
    delete_retention_policy {
      days = 7
    }
  }
}

# tflint-ignore: azurerm_resources_missing_prevent_destroy # messages live minutes to days; the sweep and the nightly pass rebuild anything lost
resource "azurerm_storage_queue" "q" {
  for_each = toset(["hr-events", "timers"])

  name               = each.key
  storage_account_id = azurerm_storage_account.af.id
}

# tflint-ignore: azurerm_resources_missing_prevent_destroy # the audit container's immutability policy protects it; the rest are deploy packages and an outbox
resource "azurerm_storage_container" "c" {
  #checkov:skip=CKV2_AZURE_21:Blob reads are logged by the account's diagnostic setting.
  for_each = toset(["audit", "outbox", "deploy-hr", "deploy-workflows"])

  name                  = each.key
  storage_account_id    = azurerm_storage_account.af.id
  container_access_type = "private"
}

# Records can be added to the audit trail, but not changed or deleted, by the workflows or anyone else, for a year.
# Left unlocked while this is a lab, so the policy itself can still change; lock it before relying on it.
resource "azurerm_storage_container_immutability_policy" "audit" {
  storage_container_resource_manager_id = azurerm_storage_container.c["audit"].id
  immutability_period_in_days           = 365
  protected_append_writes_all_enabled   = true # append blobs can still grow
  locked                                = false
}

resource "azapi_resource" "state_table" {
  type      = "Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01"
  name      = "state"
  parent_id = "${azurerm_storage_account.af.id}/tableServices/default"
  body      = {}
}

resource "azurerm_monitor_diagnostic_setting" "queues" {
  name                       = "accessflow-queues"
  target_resource_id         = "${azurerm_storage_account.af.id}/queueServices/default"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.af.id

  enabled_log {
    category_group = "allLogs"
  }
}

# --- keys: the onboarding links' signing key, and Verified ID's callback key ----------------------------------------

# tflint-ignore: azurerm_resources_missing_prevent_destroy # both keys are Terraform's own and remade with the vault
resource "azurerm_key_vault" "af" {
  #checkov:skip=CKV_AZURE_109:The function apps resolve their Key Vault references over the internet (they aren't in a network); access is by Entra ID role only.
  #checkov:skip=CKV_AZURE_189:As above.
  #checkov:skip=CKV2_AZURE_32:As above: a private endpoint would need the apps in a network.
  name                       = "kv-accessflow-${local.suffix}"
  resource_group_name        = local.rg
  location                   = local.home
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = true
  soft_delete_retention_days = 7
  tags                       = local.tags

  network_acls {
    default_action = "Allow"
    bypass         = "AzureServices"
  }
}

resource "random_password" "key" {
  for_each = toset(["link-signing-key", "verified-id-callback-key"])

  length  = 64
  special = false
}

resource "azurerm_role_assignment" "deployer_writes_keys" {
  scope                = azurerm_key_vault.af.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

# tflint-ignore: azurerm_resources_missing_prevent_destroy # Terraform makes these keys and can make them again
resource "azurerm_key_vault_secret" "key" {
  #checkov:skip=CKV_AZURE_41:The keys don't expire on a date: rotating one is a terraform apply -replace.
  for_each = random_password.key

  name         = each.key
  key_vault_id = azurerm_key_vault.af.id
  value        = each.value.result
  content_type = "AccessFlow's ${each.key}"

  depends_on = [azurerm_role_assignment.deployer_writes_keys]
}

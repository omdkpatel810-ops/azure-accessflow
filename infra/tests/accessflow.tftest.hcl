# Offline tests: every provider is mocked, so these need no Azure account or tenant.

mock_provider "azurerm" {
  source = "./tests/mocks/azurerm"
}

mock_provider "azuread" {
  source = "./tests/mocks/azuread"
}

mock_provider "azapi" {}

mock_provider "random" {}

mock_provider "time" {}

run "the_workflows_stay_inside_their_administrative_unit" {
  command = apply

  assert {
    condition     = length(azuread_administrative_unit_role_member.workflows) == 3 && alltrue([for m in values(azuread_administrative_unit_role_member.workflows) : m.administrative_unit_object_id == azuread_administrative_unit.accessflow.object_id && m.member_object_id == local.workflows_principal])
    error_message = "User, Groups and Authentication Administrator, scoped to the unit only."
  }

  assert {
    condition     = toset(keys(azuread_app_role_assignment.workflows_graph)) == toset(["User.Read.All", "GroupMember.Read.All"])
    error_message = "Across the tenant the workflows can only read users and memberships."
  }

  assert {
    condition     = alltrue([for g in values(azuread_group.app) : g.administrative_unit_ids == toset([azuread_administrative_unit.accessflow.object_id])])
    error_message = "Every app group is in the unit, so the workflows may change its members."
  }
}

run "apps_are_reached_through_groups" {
  command = apply

  assert {
    condition     = length(azuread_group.app) == 13 && contains(keys(azuread_group.app), "app-pos-manager")
    error_message = "One group per app role, named for it."
  }

  assert {
    condition     = length(azuread_app_role_assignment.group) == 13 && azuread_app_role_assignment.group["app-payroll-admin"].principal_object_id == azuread_group.app["app-payroll-admin"].object_id
    error_message = "Each group holds its role in its app."
  }

  assert {
    condition     = alltrue([for sp in values(azuread_service_principal.app) : sp.app_role_assignment_required])
    error_message = "Only people in one of an app's groups get into it."
  }
}

run "only_the_workflows_reach_the_hr_api" {
  command = apply

  assert {
    condition     = azurerm_function_app_flex_consumption.hr.auth_settings_v2[0].require_authentication && azurerm_function_app_flex_consumption.hr.auth_settings_v2[0].active_directory_v2[0].allowed_applications == tolist([data.azuread_service_principal.workflows.client_id])
    error_message = "The HR API requires sign-in, and lets in the workflows' identity alone."
  }

  assert {
    condition     = length(azurerm_function_app_flex_consumption.workflows.auth_settings_v2) == 0
    error_message = "The workflows app serves the onboarding page to anyone with a valid link."
  }
}

run "keyless_storage_and_an_immutable_audit_trail" {
  command = apply

  assert {
    condition     = !azurerm_storage_account.af.shared_access_key_enabled
    error_message = "The storage account has no keys."
  }

  assert {
    condition     = azurerm_storage_container_immutability_policy.audit.immutability_period_in_days == 365 && azurerm_storage_container_immutability_policy.audit.protected_append_writes_all_enabled
    error_message = "The audit trail can grow but not change, for a year."
  }

  assert {
    condition     = azurerm_function_app_flex_consumption.workflows.app_settings["ACCESSFLOW_LINK_KEY"] == "@Microsoft.KeyVault(VaultName=${azurerm_key_vault.af.name};SecretName=link-signing-key)"
    error_message = "The links' signing key is a Key Vault reference, never a value in app settings."
  }

  assert {
    condition     = azurerm_function_app_flex_consumption.workflows.app_settings["ACCESSFLOW_UPN_DOMAIN"] == "northwind.onmicrosoft.com"
    error_message = "With no upn_domain, accounts get the tenant's default domain."
  }
}

run "the_rules_name_the_workflows_identity" {
  command = apply

  assert {
    condition     = length(azurerm_sentinel_alert_rule_nrt.rule) == 3 && length(azurerm_sentinel_alert_rule_scheduled.rule) == 3
    error_message = "Six rules: three near-real-time, three scheduled."
  }

  assert {
    condition     = strcontains(azurerm_sentinel_alert_rule_nrt.rule["enabled-by-hand"].query, "!= \"8a3d2f61-4c1e-4b9a-9f7d-2e5c6b1a0d34\"") && !strcontains(azurerm_sentinel_alert_rule_nrt.rule["app-access-by-hand"].query, "{{")
    error_message = "The rules tell the workflows from people by the workflows' own client ID."
  }

  assert {
    condition     = azurerm_monitor_data_collection_rule.audit.data_flow[0].output_stream == "Custom-AccessFlow_CL" && one(azurerm_monitor_data_collection_rule.audit.stream_declaration).column[0].name == "TimeGenerated"
    error_message = "The workflows' records stream into AccessFlow_CL."
  }

  assert {
    condition     = length(azuread_app_role_assignment.workflows_verified_id) == 0
    error_message = "Without a Verified ID authority, no Verified ID permissions."
  }
}

run "verified_id_once_set_up" {
  command = apply

  variables {
    verified_id_authority = "did:web:northwind.example.com"
    employee_contract     = "northwind-employee"
    identity_issuers      = ["did:web:idcheck.example.com"]
  }

  assert {
    condition     = length(azuread_app_role_assignment.workflows_verified_id) == 2 && azurerm_function_app_flex_consumption.workflows.app_settings["ACCESSFLOW_VID_ISSUERS"] == "did:web:idcheck.example.com"
    error_message = "With an authority: permission to issue, present and revoke, and the settings to do it."
  }
}

run "refuses_bad_settings" {
  command = plan

  variables {
    verified_id_authority = "northwind"
    identity_issuers      = ["idcheck"]
    replay_speed          = 1000
  }

  expect_failures = [var.verified_id_authority, var.identity_issuers, var.replay_speed]
}

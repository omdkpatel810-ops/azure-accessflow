# Entra ID: the administrative unit the workflows work inside, a group per app role (assigned that role in its
# app), and what the workflows' identity may do: User, Groups and Authentication Administrator inside the unit
# only, and read users and memberships across the tenant. They can't touch anyone they didn't create.

data "azuread_domains" "default" {
  only_default = true
}

locals {
  company    = jsondecode(file("${path.module}/company.json"))
  upn_domain = var.upn_domain != "" ? var.upn_domain : data.azuread_domains.default.domains[0].domain_name
  app_roles  = merge([for app, a in local.company.apps : { for role, group in a.roles : group => { app = app, role = role } }]...)
}

resource "azuread_administrative_unit" "accessflow" {
  display_name = "AccessFlow"
  description  = "Every account and app group the AccessFlow workflows manage, and nothing else."
}

resource "azuread_group" "app" {
  for_each = local.app_roles

  display_name            = each.key
  description             = "Gives ${local.company.apps[each.value.app].name}'s ${each.value.role} role. Membership is managed by AccessFlow: changes made by hand are undone overnight."
  security_enabled        = true
  administrative_unit_ids = [azuread_administrative_unit.accessflow.object_id]
}

# Each app, with its roles: the apps the company's people sign in to (stand-ins, with no code of their own).
# Role IDs are derived from the group's name, so they never change between applies.
locals {
  role_ids = { for group, _ in local.app_roles : group => uuidv5("url", "https://accessflow.example.com/roles/${group}") }
}

resource "azuread_application" "app" {
  for_each = local.company.apps

  display_name     = "Northwind ${each.value.name}"
  sign_in_audience = "AzureADMyOrg"

  dynamic "app_role" {
    for_each = each.value.roles
    content {
      allowed_member_types = ["User"]
      description          = "${each.value.name}: ${app_role.key}"
      display_name         = app_role.key
      id                   = local.role_ids[app_role.value]
      value                = app_role.key
      enabled              = true
    }
  }
}

resource "azuread_service_principal" "app" {
  for_each = local.company.apps

  client_id                    = azuread_application.app[each.key].client_id
  app_role_assignment_required = true # only people in one of its groups get in
}

resource "azuread_app_role_assignment" "group" {
  for_each = local.app_roles

  app_role_id         = local.role_ids[each.key]
  principal_object_id = azuread_group.app[each.key].object_id
  resource_object_id  = azuread_service_principal.app[each.value.app].object_id
}

# --- the workflows' rights ----------------------------------------------------------------------------------------

resource "azuread_directory_role" "scoped" {
  for_each = toset(["User Administrator", "Groups Administrator", "Authentication Administrator"])

  display_name = each.key
}

resource "azuread_administrative_unit_role_member" "workflows" {
  for_each = azuread_directory_role.scoped

  role_object_id                = each.value.object_id
  administrative_unit_object_id = azuread_administrative_unit.accessflow.object_id
  member_object_id              = local.workflows_principal
}

data "azuread_service_principal" "graph" {
  client_id = "00000003-0000-0000-c000-000000000000"
}

data "azuread_service_principal" "verified_id" {
  for_each = toset(["3db474b9-6a0c-4840-96ac-1fceb342124f", "6a8b4b39-c021-437c-b060-5a14a3fd65f3"]) # request service, admin API

  client_id = each.key
}

locals {
  graph_roles = ["User.Read.All", "GroupMember.Read.All"] # across the tenant: read only
  verified_id_roles = {
    request = { sp = "3db474b9-6a0c-4840-96ac-1fceb342124f", role = "VerifiableCredential.Create.All" }
    admin   = { sp = "6a8b4b39-c021-437c-b060-5a14a3fd65f3", role = "VerifiableCredential.Authority.ReadWrite" }
  }
}

resource "azuread_app_role_assignment" "workflows_graph" {
  for_each = toset(local.graph_roles)

  app_role_id         = data.azuread_service_principal.graph.app_role_ids[each.key]
  principal_object_id = local.workflows_principal
  resource_object_id  = data.azuread_service_principal.graph.object_id
}

resource "azuread_app_role_assignment" "workflows_verified_id" {
  for_each = var.verified_id_authority == "" ? {} : local.verified_id_roles

  app_role_id         = data.azuread_service_principal.verified_id[each.value.sp].app_role_ids[each.value.role]
  principal_object_id = local.workflows_principal
  resource_object_id  = data.azuread_service_principal.verified_id[each.value.sp].object_id
}

# --- the HR API: only the workflows may call it ---------------------------------------------------------------------

resource "azuread_application" "hr_api" {
  display_name     = "AccessFlow HR API"
  sign_in_audience = "AzureADMyOrg"
  identifier_uris  = ["api://accessflow-hr-${local.suffix}"]

  api {
    requested_access_token_version = 2
  }
}

resource "azuread_service_principal" "hr_api" {
  client_id                    = azuread_application.hr_api.client_id
  app_role_assignment_required = true
}

data "azuread_service_principal" "workflows" {
  object_id = local.workflows_principal
}

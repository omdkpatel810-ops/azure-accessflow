# Stand-ins for Entra ID. The real app role IDs come from each service principal at plan time.

mock_data "azuread_client_config" {
  defaults = { tenant_id = "00000000-0000-0000-0000-00000000aaaa", object_id = "00000000-0000-0000-0000-00000000cccc" }
}

mock_data "azuread_domains" {
  defaults = { domains = [{ domain_name = "northwind.onmicrosoft.com", is_default = true, admin_managed = true, authentication_type = "Managed", initial = true, root = true, verified = true, supports_services = [] }] }
}

mock_data "azuread_service_principal" {
  defaults = {
    object_id = "44444444-4444-4444-4444-444444444444"
    client_id = "8a3d2f61-4c1e-4b9a-9f7d-2e5c6b1a0d34"
    app_role_ids = {
      "User.Read.All"                            = "df021288-bdef-4463-88db-98f22de89214"
      "GroupMember.Read.All"                     = "98830695-27a2-44f7-8c18-0c3ebc9698f6"
      "VerifiableCredential.Create.All"          = "00000000-0000-0000-0000-000000000001"
      "VerifiableCredential.Authority.ReadWrite" = "00000000-0000-0000-0000-000000000002"
    }
  }
}

mock_resource "azuread_administrative_unit" {
  defaults = { object_id = "55555555-5555-5555-5555-555555555555" }
}

mock_resource "azuread_directory_role" {
  defaults = { object_id = "66666666-6666-6666-6666-666666666666" }
}

mock_resource "azuread_group" {
  defaults = { object_id = "77777777-7777-7777-7777-777777777777" }
}

mock_resource "azuread_application" {
  defaults = { client_id = "88888888-8888-8888-8888-888888888888" }
}

mock_resource "azuread_service_principal" {
  defaults = { object_id = "99999999-9999-9999-9999-999999999999" }
}

variable "resource_group_name" {
  description = "AccessFlow's resource group, vended by Guardrails from environments/accessflow-prod.json."
  type        = string
  default     = "rg-accessflow-prod"
}

variable "upn_domain" {
  description = "The sign-in domain for new accounts: one the tenant owns. Empty: the tenant's default domain."
  type        = string
  default     = ""
}

variable "verified_id_authority" {
  description = "The Verified ID authority's DID (did:web:...), once it's set up in the portal. Empty: onboarding stays off."
  type        = string
  default     = ""

  validation {
    condition     = var.verified_id_authority == "" || startswith(var.verified_id_authority, "did:")
    error_message = "A DID, like did:web:northwind.example.com."
  }
}

variable "employee_contract" {
  description = "The NorthwindEmployee credential contract's ID in Verified ID."
  type        = string
  default     = ""
}

variable "identity_issuers" {
  description = "The DIDs of the identity verification services whose identity check credential is accepted."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for d in var.identity_issuers : startswith(d, "did:")])
    error_message = "Each one a DID."
  }
}

variable "replay_speed" {
  description = "How fast the HR system replays its year: 1 is real time, 365 a year a day (the timers and the sweep then cover more simulated time each)."
  type        = number
  default     = 1

  validation {
    condition     = var.replay_speed >= 1 && var.replay_speed <= 365
    error_message = "From 1 (real time) to 365 (a year a day)."
  }
}

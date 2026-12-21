terraform {
  required_version = "= 1.13.5"
}

variable "artifact_digest" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{64}$", var.artifact_digest))
    error_message = "Use a lowercase SHA-256 digest."
  }
}

output "artifact_digest" {
  value = var.artifact_digest
}
